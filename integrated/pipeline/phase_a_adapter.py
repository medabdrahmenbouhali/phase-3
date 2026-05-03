"""
Phase A → Phase B adapter.

Converts the output of Phase A extraction JSON into the
JSONL format expected by the pipeline.

Phase A output schema:
    {
      "records": [
        {
          "document_name": str,
          "date": "YYYY-MM-DD",
          "period_start": "YYYY-MM-DD | null",
          "period_end": "YYYY-MM-DD | null",
          "supplier": "str | null",
          "site": "str | null",
          "energy_quantity": float,
          "unit": "kWh | MWh | GJ | BTU | Gcal | toe",
          "energy_type": "electricity | gas | fuel | steam | unknown",
          "confidence": float (0-1),
          "evidence_text": "str | null"
        }
      ]
    }

Pipeline JSONL schema:
    {
      "timestamp": "ISO datetime",
      "value": float,
      "unit": str,
      "energy_type": str,    # electricity | natural_gas | gas | ...
      "site": str            # Alpha | Beta | Gamma
    }

Known issues handled:
  - Phase A may label thermies (th) as BTU. The adapter detects
    "TOTAL EN TH" in evidence_text and remaps the unit.
  - Missing timestamps are synthesized from date or period_end.
  - energy_type normalization (gas -> natural_gas).
  - Low confidence records are dropped (< 0.5).
"""

import argparse
import json
import logging
import re
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

# Minimum confidence threshold — records below this are discarded
MIN_CONFIDENCE = 0.5

# Mapping from Phase A energy_type labels to pipeline-compatible labels
ENERGY_TYPE_MAP = {
    "electricity": "electricity_steg",  # Default; overridden by supplier below
    "gas": "natural_gas",
    "natural_gas": "natural_gas",
    "fuel": "natural_gas",       # Approximate — fuel oil mapped to gas pathway
    "steam": "heat",
    "heat": "heat",
    "cooling": "cooling",
    "unknown": "electricity_steg",  # Conservative fallback
}

# Known site aliases → canonical zone names
SITE_TO_ZONE = {
    "societe adwya": "Alpha",
    "adwya": "Alpha",
    "usine pharmaceutique": "Alpha",
    "usinepharmaceutique": "Alpha",
}


def _detect_unit_mismatch(record: dict) -> str:
    """Detect if the unit label is incorrect based on evidence text.

    Known case: document extraction labels thermies (th) as BTU because both
    are energy units.
    Evidence text containing 'TOTAL EN TH' confirms the unit is thermies.
    """
    unit = record.get("unit", "").strip()
    evidence = (record.get("evidence_text") or "").upper()

    if unit.upper() == "BTU" and "TOTAL EN TH" in evidence:
        log.warning(
            "Unit mismatch detected: labeled as BTU but evidence says 'TOTAL EN TH'. "
            "Remapping to 'th' (thermies). Record: %s",
            record.get("document_name", "unknown"),
        )
        return "th"

    return unit


def _normalize_energy_type(raw_type: str, supplier: str | None = None) -> str:
    """Map Phase A energy_type to pipeline-compatible label.

    Uses supplier to differentiate electricity sources:
      - supplier='self_trigen' → electricity_trigen
      - supplier='STEG' or None → electricity_steg
    """
    key = raw_type.strip().lower().replace(" ", "_").replace("-", "_")
    mapped = ENERGY_TYPE_MAP.get(key, "electricity_steg")
    if key not in ENERGY_TYPE_MAP:
        log.warning("Unknown energy_type '%s', defaulting to '%s'.", raw_type, mapped)

    # Override for electricity based on supplier
    if mapped == "electricity_steg" and supplier:
        sup_lower = str(supplier).strip().lower()
        if sup_lower == "self_trigen":
            mapped = "electricity_trigen"

    return mapped


def _resolve_site(record: dict) -> str:
    """Resolve site name to a canonical zone name."""
    site = (record.get("site") or "").strip().lower()
    for alias, zone in SITE_TO_ZONE.items():
        if alias in site:
            return zone
    # If no match, use "Alpha" as default (main production zone)
    log.warning("Unknown site '%s', defaulting to 'Alpha'.", record.get("site"))
    return "Alpha"


def _resolve_timestamp(record: dict) -> str:
    """Synthesize an ISO timestamp from the record's date fields.

    Priority: period_start (may have hour info) -> date -> period_end -> fallback.
    If timestamp already has time component (T), use it directly.
    """
    # First try period_start which may have hourly resolution from Excel extraction
    for field in ("period_start", "date", "period_end"):
        val = record.get(field)
        if val and isinstance(val, str):
            val = val.strip()
            # Full ISO datetime with time component
            if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", val):
                return val
            # Date only -> append midnight
            if re.match(r"\d{4}-\d{2}-\d{2}", val):
                return f"{val}T00:00:00"
    log.warning("No date found in record '%s'. Using fallback.", record.get("document_name"))
    return "2025-01-01T00:00:00"


def adapt_phase_a_output(
    input_path: str,
    output_path: str | None = None,
    min_confidence: float = MIN_CONFIDENCE,
) -> list[dict]:
    """Convert Phase A extraction JSON to pipeline JSONL format.

    Parameters
    ----------
    input_path : str
        Path to Phase A extraction JSON (gemini_extraction_output.json).
    output_path : str | None
        Path to write JSONL output. If None, returns list only.
    min_confidence : float
        Records with confidence below this are discarded.

    Returns
    -------
    list[dict] : Converted records in pipeline format.
    """
    path = Path(input_path)
    if not path.exists():
        raise FileNotFoundError(f"Phase A output not found: {input_path}")

    with open(path) as f:
        data = json.load(f)

    records = data.get("records", [])
    if not records:
        log.warning("No records found in Phase A output: %s", input_path)
        return []

    log.info("Phase A: loaded %d records from %s", len(records), input_path)

    converted = []
    dropped = 0

    # Known energy units the pipeline can handle
    VALID_UNITS = {"kwh", "mwh", "gwh", "gj", "mj", "gcal", "kcal",
                   "th", "toe", "btu", "mmbtu", "nm3", "m3"}

    for i, rec in enumerate(records):
        # Skip low-confidence records
        confidence = rec.get("confidence", 0.0)
        if confidence < min_confidence:
            log.info(
                "Dropping record %d (%s): confidence %.2f < %.2f",
                i, rec.get("document_name", "?"), confidence, min_confidence,
            )
            dropped += 1
            continue

        # Detect and fix unit mismatches
        unit = _detect_unit_mismatch(rec)

        # Filter out non-energy units (e.g., TND = currency, unknown, etc.)
        unit_key = unit.strip().lower().replace(" ", "")
        if unit_key not in VALID_UNITS:
            log.debug("Record %d: non-energy unit '%s'. Skipping.", i, unit)
            dropped += 1
            continue

        # Extract and validate value
        value = rec.get("energy_quantity")
        if value is None or not isinstance(value, (int, float)):
            log.warning("Record %d: invalid energy_quantity %r. Skipping.", i, value)
            dropped += 1
            continue
        if value <= 0:
            log.warning("Record %d: non-positive energy_quantity %r. Skipping.", i, value)
            dropped += 1
            continue

        # Sanity check: Claude sometimes extracts cumulative meter readings
        # (e.g., 47,147,079 kWh) from STEG invoices instead of period consumption.
        # For a 1200 kW factory, max realistic monthly consumption is ~2M kWh.
        # Excel-sourced records already compute deltas, so this only affects PDF/image.
        is_from_excel = (rec.get("document_name", "").endswith(".xlsx"))
        if not is_from_excel and unit_key in ("kwh", "mwh", "gwh"):
            # Convert to kWh for comparison
            kwh_val = value
            if unit_key == "mwh":
                kwh_val = value * 1000
            elif unit_key == "gwh":
                kwh_val = value * 1_000_000
            if kwh_val > 2_000_000:  # > 2 GWh in a single reading = likely cumulative
                log.debug("Record %d: %.0f kWh too large (likely cumulative meter). Skipping.", i, kwh_val)
                dropped += 1
                continue

        # Build pipeline record
        raw_supplier = rec.get("supplier")
        resolved_site = _resolve_site(rec)
        pipeline_rec = {
            "timestamp": _resolve_timestamp(rec),
            "value": float(value),
            "unit": unit,
            "energy_type": _normalize_energy_type(
                rec.get("energy_type", "unknown"), supplier=raw_supplier
            ),
            "site": resolved_site,
            "zone": resolved_site,  # Alias for pipeline groupby compatibility
            # Metadata (preserved for traceability)
            "source": "phase_a_extraction",
            "document_name": rec.get("document_name"),
            "confidence": confidence,
            "period_start": rec.get("period_start"),
            "period_end": rec.get("period_end"),
        }
        converted.append(pipeline_rec)

    log.info(
        "Phase A adapter: %d records converted, %d dropped (low confidence or invalid).",
        len(converted), dropped,
    )

    # Write JSONL if output path provided
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w") as f:
            for rec in converted:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        log.info("JSONL written to: %s", output_path)

    return converted


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Phase A → Phase B adapter: convert extraction JSON to pipeline JSONL"
    )
    parser.add_argument(
        "--input", required=True,
        help="Path to Phase A extraction JSON (gemini_extraction_output.json)",
    )
    parser.add_argument(
        "--output", default=None,
        help="Output JSONL path (default: same dir as input, track_a_output.jsonl)",
    )
    parser.add_argument(
        "--min-confidence", type=float, default=MIN_CONFIDENCE,
        help=f"Minimum confidence threshold (default: {MIN_CONFIDENCE})",
    )
    args = parser.parse_args()

    if args.output is None:
        args.output = str(Path(args.input).parent / "track_a_output.jsonl")

    result = adapt_phase_a_output(args.input, args.output, args.min_confidence)
    if not result:
        log.error("No records produced. Check Phase A output format.")
        sys.exit(1)
    print(f"[OK] {len(result)} records written to {args.output}")
