"""
Phase A — Data Extraction Pipeline.

Extracts energy data from three source types:
  1. Excel (.xlsx) — tri-generation operational reports (parsed directly with openpyxl)
  2. PDF (.pdf)    — energy invoices / audit documents (sent to Claude API for extraction)
  3. Images (.jpeg/.png/.webp) — scanned invoices / meter photos (sent to Claude API)

Output:
  gemini_extraction_output.json — compatibility filename for the canonical JSON
  schema consumed by the pipeline. This script uses Claude for PDF/image
  extraction; it does not call Gemini or Mistral.

Usage:
  python extract_data.py --data-dir "path/to/nrtf data" --output /data/gemini_extraction_output.json
"""

import argparse
import base64
import json
import logging
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

# Claude API config
CLAUDE_API_KEY = os.environ.get("CLAUDE_API_KEY", "")
# Use Haiku for batch extraction (faster, cheaper); Sonnet for complex docs
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-4-5-20251001")
CLAUDE_API_URL = "https://api.anthropic.com/v1/messages"

# ---------------------------------------------------------------------------
# Excel extraction — direct parsing (no AI needed)
# ---------------------------------------------------------------------------

# Row mapping for the tri-generation Excel BILAN TOTAL sheet
# All values are cumulative meter readings; we compute hourly deltas.
EXCEL_ROW_MAP = {
    "gas_nm3":            12,  # Consommation du gaz naturel moteur en Nm3 (Volume)
    "gas_flow_nm3h":      14,  # Débit du gaz naturel moteur en Nm3/h
    "elec_aux_kwh":       15,  # Energie électrique auxiliaire en KWh
    "elec_brute_kw":      16,  # Puissance électrique Brute en KW
    "run_hours":          17,  # heure de fonctionnement
    "elec_alternator_kwh": 18, # Energie électrique au borne de l'alternateur en KWh
    "cold_water_kwh":     29,  # Energie en kWh (eau glacée)
    "hot_water_kwh":      34,  # Energie en kWh (eau chaude récupérée)
    "hot_alpha_san_kwh":  39,  # Energie en kWh (eau chaude Alpha Sanitaire)
    "hot_alpha_kwh":      46,  # Energie en kWh (eau chaude Alpha)
    "hot_gamma_kwh":      53,  # Energie en kWh (eau chaude Gamma)
    "steg_pos_kwh":       60,  # Energie Positive Steg KWh
    "steg_neg_kwh":       61,  # Energie Negative Steg KWh
    "prod_pos_kwh":       62,  # Energie Positive Production KWh
    "prod_neg_kwh":       63,  # Energie Negative Production KWh
}

# Date row = 10, Time row = 11, Data starts at column E (index 5)
DATE_ROW = 10
TIME_ROW = 11
DATA_START_COL = 5  # Column E


def _parse_date_from_filename(filename: str) -> str | None:
    """Try to extract a date hint from the filename for fallback."""
    # Patterns like "FIN JUILLET 2025", "janvier-report_2342026", "avril-report1_2442026"
    month_map = {
        "janvier": "01", "jan": "01", "fevrier": "02", "fev": "02", "février": "02",
        "mars": "03", "mar": "03", "avril": "04", "avr": "04",
        "mai": "05", "juin": "06", "jun": "06", "july": "07",
        "juillet": "07", "jul": "07", "aout": "08", "août": "08",
        "septembre": "09", "sep": "09", "october": "10", "oct": "10",
        "octobre": "10", "novembre": "11", "nov": "11",
        "decembre": "12", "dec": "12", "décembre": "12",
    }
    fn_lower = filename.lower()
    for month_name, month_num in month_map.items():
        if month_name in fn_lower:
            # Try to find year
            year_match = re.search(r'20(\d{2})', fn_lower)
            if year_match:
                year = f"20{year_match.group(1)}"
                return f"{year}-{month_num}-01"
    return None


def _parse_date_value(date_val) -> datetime | None:
    """Parse a date value that could be a datetime, string, or other format."""
    if isinstance(date_val, datetime):
        return date_val
    if isinstance(date_val, str):
        date_str = date_val.strip()
        if not date_str:
            return None
        # Try DD/MM/YYYY format (common in French Excel)
        for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y",
                    "%d/%m/%y", "%Y/%m/%d"):
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue
        # Try to extract date pattern
        m = re.match(r'(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})', date_str)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if y < 100:
                y += 2000
            try:
                return datetime(y, mo, d)
            except ValueError:
                try:
                    return datetime(y, d, mo)  # swapped day/month
                except ValueError:
                    pass
    return None


def extract_excel(filepath: Path) -> list[dict]:
    """Extract energy records from a tri-generation Excel report.

    The Excel files have a BILAN TOTAL sheet with:
    - Row 10: dates (datetime or DD/MM/YYYY string), Row 11: times (time)
    - Rows 12-63: various cumulative meter readings across columns E onwards
    - Data columns are ~10-minute intervals (cumulative values)

    We compute deltas between successive readings and aggregate to hourly records.
    """
    try:
        import openpyxl
    except ImportError:
        log.error("openpyxl not installed. Run: pip install openpyxl")
        return []

    records = []
    filename = filepath.name
    date_hint = _parse_date_from_filename(filename)

    try:
        wb = openpyxl.load_workbook(str(filepath), data_only=True, read_only=True)
    except Exception as e:
        log.error("Failed to open Excel file %s: %s", filepath, e)
        return []

    # Find the BILAN TOTAL sheet (or first sheet)
    sheet_name = None
    for name in wb.sheetnames:
        if "bilan" in name.lower() or "total" in name.lower():
            sheet_name = name
            break
    if sheet_name is None:
        sheet_name = wb.sheetnames[0]

    ws = wb[sheet_name]
    log.info("Processing Excel: %s / Sheet: %s", filename, sheet_name)

    # Read all rows into memory for read_only workbook
    all_rows = list(ws.rows)
    if len(all_rows) < max(EXCEL_ROW_MAP.values()):
        log.warning("Sheet %s has only %d rows, expected at least %d. Skipping.",
                     sheet_name, len(all_rows), max(EXCEL_ROW_MAP.values()))
        wb.close()
        return []

    # Collect timestamps from rows 10 and 11 (0-indexed: 9 and 10)
    date_row_cells = all_rows[DATE_ROW - 1] if len(all_rows) >= DATE_ROW else []
    time_row_cells = all_rows[TIME_ROW - 1] if len(all_rows) >= TIME_ROW else []

    # Build timestamp list for data columns
    max_col = len(date_row_cells)
    timestamps = []
    last_known_date = None  # Track the last successfully parsed date

    for col_idx in range(DATA_START_COL - 1, max_col):
        date_val = date_row_cells[col_idx].value if col_idx < len(date_row_cells) else None
        time_val = time_row_cells[col_idx].value if col_idx < len(time_row_cells) else None

        ts = None

        # Parse the date (handles datetime objects and string formats)
        parsed_date = _parse_date_value(date_val)
        if parsed_date is not None:
            last_known_date = parsed_date
            ts = parsed_date
        elif last_known_date is not None:
            # Carry forward the last known date (merged cells)
            ts = last_known_date

        # Apply the time component if available
        if ts is not None and time_val is not None:
            try:
                from datetime import time as dt_time
                if isinstance(time_val, dt_time):
                    new_ts = ts.replace(hour=time_val.hour, minute=time_val.minute,
                                        second=time_val.second)
                    # Check if we need to advance the day (time went backwards)
                    if len(timestamps) > 0 and timestamps[-1] is not None:
                        if new_ts <= timestamps[-1]:
                            new_ts += timedelta(days=1)
                            last_known_date = new_ts.replace(hour=0, minute=0, second=0)
                    ts = new_ts
                elif isinstance(time_val, datetime):
                    new_ts = ts.replace(hour=time_val.hour, minute=time_val.minute,
                                        second=time_val.second)
                    if len(timestamps) > 0 and timestamps[-1] is not None:
                        if new_ts <= timestamps[-1]:
                            new_ts += timedelta(days=1)
                            last_known_date = new_ts.replace(hour=0, minute=0, second=0)
                    ts = new_ts
            except Exception:
                pass

        timestamps.append(ts)

    log.info("Found %d data columns, %d with valid timestamps",
             len(timestamps), sum(1 for t in timestamps if t is not None))

    # Read meter values for each key row
    meter_data: dict[str, list[float | None]] = {}
    for key, row_num in EXCEL_ROW_MAP.items():
        row_cells = all_rows[row_num - 1] if len(all_rows) >= row_num else []
        values = []
        for col_idx in range(DATA_START_COL - 1, max_col):
            if col_idx < len(row_cells):
                val = row_cells[col_idx].value
                if val is not None:
                    try:
                        values.append(float(val))
                    except (ValueError, TypeError):
                        values.append(None)
                else:
                    values.append(None)
            else:
                values.append(None)
        meter_data[key] = values

    wb.close()

    # Compute hourly aggregated records from cumulative data
    # Group by hour and compute deltas
    hourly_data: dict[str, dict[str, float]] = {}  # hour_ts_str -> {metric: delta_sum}

    for i in range(1, len(timestamps)):
        ts = timestamps[i]
        prev_ts = timestamps[i - 1]
        if ts is None or prev_ts is None:
            continue

        hour_key = ts.strftime("%Y-%m-%dT%H:00:00")

        if hour_key not in hourly_data:
            hourly_data[hour_key] = {}

        for key in ["gas_nm3", "elec_alternator_kwh", "cold_water_kwh",
                     "hot_water_kwh", "steg_pos_kwh", "steg_neg_kwh",
                     "prod_pos_kwh", "prod_neg_kwh"]:
            curr = meter_data[key][i] if i < len(meter_data[key]) else None
            prev = meter_data[key][i - 1] if (i - 1) < len(meter_data[key]) else None
            if curr is not None and prev is not None and curr >= prev and prev > 0:
                # Skip when prev=0 (initial placeholder) to avoid huge spurious deltas
                delta = curr - prev
                if delta >= 0:
                    hourly_data[hour_key][key] = hourly_data[hour_key].get(key, 0) + delta

    # Convert to extraction records
    for hour_ts, metrics in sorted(hourly_data.items()):
        # Gas consumption record
        gas_delta = metrics.get("gas_nm3", 0)
        if gas_delta > 0:
            records.append({
                "document_name": filename,
                "date": hour_ts[:10],
                "period_start": hour_ts,
                "period_end": hour_ts,
                "supplier": "gas_supplier",
                "site": "Societe Adwya",
                "energy_quantity": round(gas_delta, 3),
                "unit": "Nm3",
                "energy_type": "gas",
                "confidence": 0.95,
                "evidence_text": f"Excel cumulative meter delta, row {EXCEL_ROW_MAP['gas_nm3']}",
            })

        # Trigen electrical production
        elec_delta = metrics.get("elec_alternator_kwh", 0)
        if elec_delta > 0:
            records.append({
                "document_name": filename,
                "date": hour_ts[:10],
                "period_start": hour_ts,
                "period_end": hour_ts,
                "supplier": "self_trigen",
                "site": "Societe Adwya",
                "energy_quantity": round(elec_delta, 3),
                "unit": "kWh",
                "energy_type": "electricity",
                "confidence": 0.95,
                "evidence_text": f"Excel cumulative meter delta, row {EXCEL_ROW_MAP['elec_alternator_kwh']}",
            })

        # STEG grid electricity (net import = positive - negative)
        steg_pos = metrics.get("steg_pos_kwh", 0)
        steg_neg = metrics.get("steg_neg_kwh", 0)
        steg_net = steg_pos - steg_neg
        if steg_net > 0:
            records.append({
                "document_name": filename,
                "date": hour_ts[:10],
                "period_start": hour_ts,
                "period_end": hour_ts,
                "supplier": "STEG",
                "site": "Societe Adwya",
                "energy_quantity": round(steg_net, 3),
                "unit": "kWh",
                "energy_type": "electricity",
                "confidence": 0.95,
                "evidence_text": f"Excel STEG meter delta (pos row {EXCEL_ROW_MAP['steg_pos_kwh']}, neg row {EXCEL_ROW_MAP['steg_neg_kwh']})",
            })

        # Thermal energy (cold water)
        cold_delta = metrics.get("cold_water_kwh", 0)
        if cold_delta > 0:
            records.append({
                "document_name": filename,
                "date": hour_ts[:10],
                "period_start": hour_ts,
                "period_end": hour_ts,
                "supplier": None,
                "site": "Societe Adwya",
                "energy_quantity": round(cold_delta, 3),
                "unit": "kWh",
                "energy_type": "cooling",
                "confidence": 0.90,
                "evidence_text": f"Excel cold water energy delta, row {EXCEL_ROW_MAP['cold_water_kwh']}",
            })

        # Hot water recovered
        hot_delta = metrics.get("hot_water_kwh", 0)
        if hot_delta > 0:
            records.append({
                "document_name": filename,
                "date": hour_ts[:10],
                "period_start": hour_ts,
                "period_end": hour_ts,
                "supplier": None,
                "site": "Societe Adwya",
                "energy_quantity": round(hot_delta, 3),
                "unit": "kWh",
                "energy_type": "heat",
                "confidence": 0.90,
                "evidence_text": f"Excel hot water energy delta, row {EXCEL_ROW_MAP['hot_water_kwh']}",
            })

    log.info("Excel %s: extracted %d records from %d hourly slots",
             filename, len(records), len(hourly_data))
    return records


# ---------------------------------------------------------------------------
# Claude API — PDF and Image extraction
# ---------------------------------------------------------------------------

_EXTRACTION_PROMPT = """You are an energy document analyst for a Tunisian pharmaceutical factory (Société Adwya).
Extract ALL structured energy data from this document.

Return ONLY valid JSON (no markdown fences, no preamble) with this exact schema:
{
  "records": [
    {
      "date": "YYYY-MM-DD",
      "period_start": "YYYY-MM-DD or null",
      "period_end": "YYYY-MM-DD or null",
      "supplier": "string or null (e.g. STEG, gas_supplier, self_trigen)",
      "site": "string or null",
      "energy_quantity": number,
      "unit": "string (kWh, MWh, Nm3, th, BTU, Gcal, m3, etc.)",
      "energy_type": "electricity | gas | fuel | steam | heat | cooling | unknown",
      "confidence": number (0.0 to 1.0),
      "evidence_text": "string — the original text snippet supporting this extraction"
    }
  ]
}

Rules:
- Extract ALL energy consumption/production line items. Each row of data = one record.
- energy_quantity must be a raw number, never a string
- If the document is in French or Arabic, still return field names in English
- For invoices: extract total consumption AND any sub-readings if available
- For meter readings: extract each reading with its date
- If multiple energy types are present (electricity, gas, thermal), create separate records
- confidence should reflect how clear the data point is (1.0 = perfectly clear)
- For STEG (Tunisian grid) invoices, set supplier to "STEG" and energy_type to "electricity"
- For natural gas, set supplier to "gas_supplier" and energy_type to "gas"
- If you see "thermie" or "th", use unit "th"
- If you see "Nm3" or "m3", use the unit as written
- Return an empty records array [] if no energy data can be extracted
"""


def _call_claude_api(file_bytes: bytes, mime_type: str, filename: str) -> dict | None:
    """Call Claude API for document extraction."""
    api_key = CLAUDE_API_KEY
    if not api_key:
        log.warning("No CLAUDE_API_KEY set, skipping Claude extraction for %s", filename)
        return None

    import urllib.request
    import urllib.error

    b64_data = base64.b64encode(file_bytes).decode("utf-8")

    # Map MIME types
    mime_map = {
        "application/pdf": "application/pdf",
        "image/jpeg": "image/jpeg",
        "image/png": "image/png",
        "image/webp": "image/webp",
    }
    claude_mime = mime_map.get(mime_type, mime_type)

    # Build the content based on document type
    if claude_mime == "application/pdf":
        content_block = {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": b64_data,
            },
        }
    else:
        content_block = {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": claude_mime,
                "data": b64_data,
            },
        }

    payload = json.dumps({
        "model": CLAUDE_MODEL,
        "max_tokens": 8192,
        "messages": [{
            "role": "user",
            "content": [
                content_block,
                {
                    "type": "text",
                    "text": f"Document filename: {filename}\n\n{_EXTRACTION_PROMPT}",
                },
            ],
        }],
    }).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }

    req = urllib.request.Request(CLAUDE_API_URL, data=payload, headers=headers)

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())

        # Extract text from Claude response
        text = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                text += block.get("text", "")

        text = text.strip()
        # Strip markdown fences if present
        text = re.sub(r"^```json\s*|^```\s*$", "", text, flags=re.MULTILINE).strip()

        # Try parsing the whole text first
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            # Claude sometimes appends explanation text after the JSON.
            # Extract the first valid JSON object by finding matching braces.
            json_match = re.search(r'\{', text)
            if json_match:
                start = json_match.start()
                depth = 0
                end = start
                for i in range(start, len(text)):
                    if text[i] == '{':
                        depth += 1
                    elif text[i] == '}':
                        depth -= 1
                        if depth == 0:
                            end = i + 1
                            break
                json_str = text[start:end]
                try:
                    result = json.loads(json_str)
                except json.JSONDecodeError:
                    log.warning("Could not extract JSON from Claude response for %s. Returning empty.", filename)
                    return {"records": []}
            else:
                log.warning("No JSON found in Claude response for %s. Returning empty.", filename)
                return {"records": []}

        log.info("Claude extraction for %s: %d records",
                 filename, len(result.get("records", [])))
        return result

    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        log.error("Claude API HTTP %d for %s: %s", e.code, filename, body[:500])
        return None
    except json.JSONDecodeError as e:
        log.error("Claude response not valid JSON for %s: %s\nRaw: %s",
                  filename, e, text[:500] if 'text' in dir() else "N/A")
        return None
    except Exception as e:
        log.error("Claude API call failed for %s: %s", filename, e)
        return None


def extract_pdf(filepath: Path) -> list[dict]:
    """Extract energy data from a PDF using Claude API."""
    filename = filepath.name
    file_bytes = filepath.read_bytes()

    # Check file size — Claude has limits (~32MB for base64 payload)
    size_mb = len(file_bytes) / (1024 * 1024)
    if size_mb > 25:
        log.warning("PDF %s is %.1f MB — too large for Claude API. Skipping.", filename, size_mb)
        return []

    result = _call_claude_api(file_bytes, "application/pdf", filename)
    if result is None:
        return []

    records = result.get("records", [])
    # Add document_name to each record
    for rec in records:
        rec["document_name"] = filename
    return records


def extract_image(filepath: Path) -> list[dict]:
    """Extract energy data from an image using Claude API."""
    filename = filepath.name
    file_bytes = filepath.read_bytes()

    ext = filepath.suffix.lower()
    mime_map = {".jpeg": "image/jpeg", ".jpg": "image/jpeg",
                ".png": "image/png", ".webp": "image/webp"}
    mime = mime_map.get(ext, "image/jpeg")

    result = _call_claude_api(file_bytes, mime, filename)
    if result is None:
        return []

    records = result.get("records", [])
    for rec in records:
        rec["document_name"] = filename
    return records


# ---------------------------------------------------------------------------
# Batch processing — process all files in the data directory
# ---------------------------------------------------------------------------

def process_data_directory(data_dir: str | Path, output_path: str | Path) -> dict:
    """Process all data files in the given directory tree.

    Scans recursively for:
      - .xlsx files → extract_excel()
      - .pdf files → extract_pdf() via Claude
      - .jpeg/.jpg/.png/.webp files → extract_image() via Claude

    Writes output to output_path as JSON with {"records": [...]} schema.
    """
    data_dir = Path(data_dir)
    output_path = Path(output_path)

    if not data_dir.exists():
        log.error("Data directory not found: %s", data_dir)
        return {"records": [], "errors": [f"Directory not found: {data_dir}"]}

    all_records: list[dict] = []
    errors: list[str] = []
    stats = {"excel": 0, "pdf": 0, "image": 0, "skipped": 0}

    # Collect all files recursively
    files = sorted(data_dir.rglob("*"))
    log.info("Found %d files in %s", len(files), data_dir)

    for fpath in files:
        if not fpath.is_file():
            continue

        ext = fpath.suffix.lower()

        try:
            if ext == ".xlsx":
                log.info("── Excel: %s", fpath.name)
                records = extract_excel(fpath)
                all_records.extend(records)
                stats["excel"] += 1

            elif ext == ".pdf":
                log.info("── PDF: %s", fpath.name)
                records = extract_pdf(fpath)
                all_records.extend(records)
                stats["pdf"] += 1
                # Rate limiting for API calls
                time.sleep(1)

            elif ext in (".jpeg", ".jpg", ".png", ".webp"):
                log.info("── Image: %s", fpath.name)
                records = extract_image(fpath)
                all_records.extend(records)
                stats["image"] += 1
                # Rate limiting for API calls
                time.sleep(0.5)

            elif ext == ".docx":
                log.info("── Skipping .docx (cahier de charge): %s", fpath.name)
                stats["skipped"] += 1
            else:
                log.debug("Skipping unsupported file: %s", fpath.name)
                stats["skipped"] += 1

        except Exception as e:
            err_msg = f"Error processing {fpath.name}: {e}"
            log.error(err_msg)
            errors.append(err_msg)

    # Build output
    output = {
        "records": all_records,
        "metadata": {
            "extraction_timestamp": datetime.now().isoformat(),
            "source_directory": str(data_dir),
            "stats": stats,
            "total_records": len(all_records),
            "errors": errors,
        },
    }

    # Write output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False, default=str)

    log.info(
        "Extraction complete: %d records total "
        "(Excel: %d files, PDF: %d files, Image: %d files, Skipped: %d)",
        len(all_records), stats["excel"], stats["pdf"], stats["image"], stats["skipped"],
    )
    if errors:
        log.warning("Errors encountered: %d", len(errors))
        for err in errors:
            log.warning("  - %s", err)

    return output


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Phase A — Extract energy data from Excel, PDF, and image files"
    )
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("DATA_SOURCE_DIR", "/data/source"),
        help="Root directory containing energy data files (searched recursively)",
    )
    parser.add_argument(
        "--output",
        default=os.environ.get("EXTRACTION_OUTPUT", "/data/gemini_extraction_output.json"),
        help="Output JSON file path",
    )
    parser.add_argument(
        "--excel-only",
        action="store_true",
        help="Only process Excel files (skip PDF/image extraction)",
    )
    args = parser.parse_args()

    if args.excel_only:
        # Override Claude key to empty to skip API calls
        CLAUDE_API_KEY = ""
        log.info("Excel-only mode — skipping PDF/image extraction")

    result = process_data_directory(args.data_dir, args.output)
    total = len(result.get("records", []))
    if total > 0:
        print(f"\n[OK] {total} records extracted -> {args.output}")
    else:
        print(f"\n[WARNING] No records extracted. Check logs above.")
        sys.exit(1)
