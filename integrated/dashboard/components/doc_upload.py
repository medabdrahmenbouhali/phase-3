"""
Document upload — real extraction via Claude API (multimodal).
Reads CLAUDE_API_KEY from environment.
Falls back to structured mock if no API key or on error.
"""

import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st


MOCK_EXTRACTIONS = {
    "invoice": {
        "date": "2026-03-15",
        "supplier": "STEG",
        "invoice_number": "INV-2026-0315",
        "site": "Usine Pharmaceutique - Zone Alpha",
        "energy_quantity": 128_400,
        "unit": "kWh",
        "total_cost_TND": 19_260.0,
        "notes": "Facture mensuelle consommation électrique — forfait BP2",
    },
    "gas_bill": {
        "date": "2026-03-01",
        "supplier": "STEG Gaz",
        "invoice_number": "GZ-2026-0301",
        "site": "Usine Pharmaceutique",
        "energy_quantity": 45_820,
        "unit": "Nm³",
        "total_cost_TND": 34_120.5,
        "notes": "Consommation gaz naturel — moteur trigénération",
    },
}

# Claude extraction prompt
_EXTRACTION_PROMPT = (
    "You are an energy document analyst. Extract structured data from this "
    "energy invoice or utility bill document.\n\n"
    "Return ONLY valid JSON (no markdown, no preamble, no explanation) with "
    "exactly these fields (use null if a field is not found):\n"
    "{\n"
    '  "date": "YYYY-MM-DD",\n'
    '  "supplier": "string",\n'
    '  "invoice_number": "string",\n'
    '  "site": "string",\n'
    '  "energy_quantity": number,\n'
    '  "unit": "string (kWh, MWh, Nm³, th, BTU, etc.)",\n'
    '  "total_cost_TND": number,\n'
    '  "notes": "string — any relevant context"\n'
    "}\n\n"
    "Important:\n"
    "- energy_quantity must be a raw number, not a string\n"
    "- total_cost_TND must be a raw number, not a string\n"
    "- If the document is in French or Arabic, still return field names in English\n"
    "- Extract ALL line items if multiple exist, but return the main/total values"
)

# Map upload MIME types to Claude-compatible MIME types
_MIME_MAP = {
    "application/pdf": "application/pdf",
    "image/jpeg": "image/jpeg",
    "image/png": "image/png",
    "image/webp": "image/webp",
}


def _data_dir() -> Path:
    configured = os.environ.get("EXTRACTION_STORE_DIR")
    if configured:
        return Path(configured)

    docker_data = Path("/data")
    if docker_data.exists():
        return docker_data

    return Path(__file__).resolve().parents[2] / "data"


def _stored_raw_path() -> Path:
    return Path(os.environ.get(
        "UPLOADED_EXTRACTIONS_PATH",
        str(_data_dir() / "uploaded_extractions.jsonl"),
    ))


def _stored_normalized_path() -> Path:
    return Path(os.environ.get(
        "UPLOADED_NORMALIZED_PATH",
        str(_data_dir() / "uploaded_normalized.csv"),
    ))


def _clean_unit(unit: object) -> str:
    text = str(unit or "kWh").strip()
    replacements = {
        "Nm³": "Nm3",
        "NmÂ³": "Nm3",
        "m³": "m3",
        "mÂ³": "m3",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def _infer_energy_type(result: dict) -> str:
    unit = _clean_unit(result.get("unit")).lower().replace(" ", "")
    context = " ".join(str(result.get(k, "") or "") for k in ("supplier", "notes", "site")).lower()

    if "trigen" in context or "tri-gen" in context or "self_trigen" in context:
        return "electricity_trigen"
    if unit in {"nm3", "m3", "th"} or "gaz" in context or "gas" in context:
        return "natural_gas"
    if "cooling" in context or "froid" in context or "glacee" in context or "glacée" in context:
        return "cooling"
    if "heat" in context or "chaud" in context or "vapeur" in context:
        return "heat"
    return "electricity_steg"


def _infer_zone(site: object) -> str:
    site_text = str(site or "").lower()
    for zone in ("Alpha", "Beta", "Gamma"):
        if zone.lower() in site_text:
            return zone
    return "Uploaded"


def _to_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^0-9,.\-]", "", str(value)).replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")


def _append_normalized_upload(result: dict, filename: str, source: str) -> pd.DataFrame | None:
    value = _to_float(result.get("energy_quantity"))
    if value is None:
        return None

    pipeline_dir = Path(__file__).resolve().parents[2] / "pipeline"
    if str(pipeline_dir) not in sys.path:
        sys.path.insert(0, str(pipeline_dir))

    from emissions import add_co2_column
    from mock_data import ENERGY_TYPE_TO_TRACKB
    from units import normalize_dataframe

    energy_type = _infer_energy_type(result)
    carrier, mapped_supplier = ENERGY_TYPE_TO_TRACKB.get(energy_type, ("electricity", "STEG"))
    timestamp = pd.to_datetime(result.get("date"), errors="coerce")
    if pd.isna(timestamp):
        timestamp = pd.Timestamp.now().floor("s")

    confidence = _to_float(result.get("confidence"))
    if confidence is None:
        confidence = 0.90 if source == "Claude API" else 0.70

    row = {
        "timestamp": timestamp,
        "value": value,
        "unit": _clean_unit(result.get("unit")),
        "energy_type": energy_type,
        "site": result.get("site") or "UsinePharmaceutique",
        "zone": _infer_zone(result.get("site")),
        "source": "uploaded_extraction",
        "document_name": filename,
        "confidence": confidence,
        "period_start": result.get("date"),
        "period_end": result.get("date"),
        "quality": "ok",
        "energy_carrier": carrier,
        "supplier": mapped_supplier,
    }

    normalized = normalize_dataframe(pd.DataFrame([row]))
    normalized = add_co2_column(normalized)
    normalized["anomaly_score"] = 0.0
    normalized["is_anomaly"] = False
    normalized["is_forecast"] = False

    output_path = _stored_normalized_path()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    normalized.to_csv(
        output_path,
        mode="a",
        index=False,
        header=not output_path.exists() or output_path.stat().st_size == 0,
    )
    return normalized


def _persist_extraction(result: dict, filename: str, source: str) -> pd.DataFrame | None:
    stored_at = datetime.now().isoformat(timespec="seconds")
    _append_jsonl(_stored_raw_path(), {
        "stored_at": stored_at,
        "filename": filename,
        "source": source,
        "extraction": result,
    })
    return _append_normalized_upload(result, filename, source)


def _get_api_key() -> str | None:
    """Get Claude API key from environment."""
    return os.environ.get("CLAUDE_API_KEY", "").strip() or None


def _call_claude(file_bytes: bytes, mime: str) -> dict | None:
    """Call Claude API for document extraction."""
    api_key = _get_api_key()
    if not api_key:
        return None

    claude_mime = _MIME_MAP.get(mime)
    if not claude_mime:
        return None

    try:
        import base64
        import urllib.request

        b64 = base64.b64encode(file_bytes).decode()

        # Build content block based on type
        if claude_mime == "application/pdf":
            content_block = {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": b64,
                },
            }
        else:
            content_block = {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": claude_mime,
                    "data": b64,
                },
            }

        payload = json.dumps({
            "model": "claude-haiku-4-5-20251001",
            "max_tokens": 4096,
            "messages": [{
                "role": "user",
                "content": [
                    content_block,
                    {"type": "text", "text": _EXTRACTION_PROMPT},
                ],
            }],
        }).encode()

        url = "https://api.anthropic.com/v1/messages"

        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )

        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())

        # Extract text from Claude response
        text = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                text += block.get("text", "")

        text = text.strip()
        # Strip any accidental markdown fences
        text = re.sub(r"^```json\s*|^```\s*$", "", text, flags=re.MULTILINE).strip()

        # Try direct parse, then extract first JSON object if extra text present
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Extract first JSON object using brace matching
            idx = text.find('{')
            if idx >= 0:
                depth = 0
                for i in range(idx, len(text)):
                    if text[i] == '{': depth += 1
                    elif text[i] == '}':
                        depth -= 1
                        if depth == 0:
                            return json.loads(text[idx:i+1])
            return None

    except Exception as e:
        st.warning(f"⚠️ Claude API error: {e}")
        return None


def render_doc_upload():
    st.markdown("## 📄 Document Extraction")

    api_key = _get_api_key()
    if api_key:
        st.markdown(
            "Upload an energy invoice (PDF or image) for **automatic field extraction** "
            "powered by **Claude API**."
        )
    else:
        st.warning(
            "⚠️ **CLAUDE_API_KEY not set** — extraction will use mock data.\n\n"
            "To enable real extraction, set the `CLAUDE_API_KEY` environment variable "
            "in your `.env` file or `docker-compose.yml`."
        )

    uploaded = st.file_uploader(
        "Upload invoice / bill",
        type=["pdf", "jpg", "jpeg", "png", "webp"],
        help="Accepts STEG bills, gas invoices, scanned documents (PDF or image)",
    )

    if uploaded is None:
        st.info("👆 Drop a file to see extraction in action.")
        _show_example()
        return

    file_bytes = uploaded.read()
    mime = uploaded.type
    fingerprint = hashlib.sha256(file_bytes).hexdigest()

    with st.spinner("🔍 Extracting fields with Claude…"):
        result = _call_claude(file_bytes, mime)

        if result is not None:
            source = "Claude API"
        else:
            # Deterministic mock based on filename hint
            key = (
                "gas_bill"
                if "gaz" in uploaded.name.lower() or "gas" in uploaded.name.lower()
                else "invoice"
            )
            result = MOCK_EXTRACTIONS[key].copy()
            if not api_key:
                source = "mock (no API key configured)"
            else:
                source = "mock (API call failed — check key & quota)"

    st.success(f"✅ Extraction complete — source: **{source}**")

    save_key = f"{uploaded.name}:{len(file_bytes)}:{fingerprint}"
    if st.session_state.get("last_saved_upload") != save_key:
        saved_row = _persist_extraction(result, uploaded.name, source)
        st.session_state["last_saved_upload"] = save_key
        st.cache_data.clear()
        if saved_row is not None:
            st.info("Saved to data store: raw extraction JSONL + normalized dashboard row.")
        else:
            st.warning(
                "Extraction saved as raw JSON, but no normalized row was created "
                "because energy_quantity is missing."
            )

    col1, col2 = st.columns(2)
    display_left = ["date", "supplier", "invoice_number", "site"]
    display_right = ["energy_quantity", "unit", "total_cost_TND", "notes"]

    with col1:
        for k in display_left:
            v = result.get(k, "—")
            st.markdown(f"**{k.replace('_', ' ').title()}:** {v}")
    with col2:
        for k in display_right:
            v = result.get(k, "—")
            if k == "energy_quantity" and v is not None:
                try:
                    v = f"{float(v):,.0f}"
                except (ValueError, TypeError):
                    pass
            st.markdown(f"**{k.replace('_', ' ').title()}:** {v}")

    # Show normalized value
    try:
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).parent.parent.parent / "pipeline"))
        from units import to_kwh
        kwh = to_kwh(float(result["energy_quantity"]), result["unit"])
        st.metric("Normalized value", f"{kwh:,.0f} kWh",
                  help="Converted using Track B unit normalization")
    except Exception:
        pass

    # Show raw JSON
    with st.expander("🔎 Raw JSON output"):
        st.json(result)

    st.markdown("---")


def _show_example():
    """Show a static example extraction to demo the feature."""
    st.markdown("#### Example extraction output")
    ex = MOCK_EXTRACTIONS["invoice"]
    cols = st.columns(2)
    items = list(ex.items())
    mid = len(items) // 2
    with cols[0]:
        for k, v in items[:mid]:
            st.markdown(f"**{k.replace('_', ' ').title()}:** {v}")
    with cols[1]:
        for k, v in items[mid:]:
            st.markdown(f"**{k.replace('_', ' ').title()}:** {v}")
    st.markdown("---")
