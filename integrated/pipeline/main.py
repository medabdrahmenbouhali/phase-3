"""
Pipeline main — Track A + Track B integration.

Usage:
    python main.py [--input path/to/track_a.jsonl] [--output /data/normalized.csv]

If no Track A input is supplied, realistic mock data is generated automatically
via mock_data.py.

Integration notes:
  - Unit normalization uses Track B's units.py (full traceability, quality support)
  - CO2 estimation uses Track B's emissions.py (carrier+supplier model)
  - When loading Track A data that uses 'energy_type' (legacy column), an adapter
    automatically maps to 'energy_carrier' + 'supplier' for Track B.
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# Track B modules (single source of truth for normalization and emissions)
from units import normalize_dataframe
from emissions import add_co2_column
from mock_data import make_mock_dataframe, ENERGY_TYPE_TO_TRACKB
from phase_a_adapter import adapt_phase_a_output

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

OUTPUT_PATH = os.environ.get("PIPELINE_OUTPUT", "/data/normalized.csv")
KPI_PATH    = os.environ.get("PIPELINE_KPI_OUTPUT", "/data/kpis.json")


# ---------------------------------------------------------------------------
# Adapter: legacy energy_type -> energy_carrier + supplier (Track B schema)
# ---------------------------------------------------------------------------

def adapt_track_a(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure the DataFrame has Track B compatible columns.

    Handles two cases:
    1. Track A output that already has 'energy_carrier' + 'supplier' columns.
    2. Legacy data that has 'energy_type' but not 'energy_carrier'/'supplier'.
    3. Absent 'quality' column -> defaults to 'ok'.

    Returns a DataFrame guaranteed to have:
        energy_carrier, supplier, quality, value, unit
    """
    df = df.copy()

    # --- quality ---
    if "quality" not in df.columns:
        df["quality"] = "ok"

    # --- energy_carrier / supplier ---
    if "energy_carrier" not in df.columns or "supplier" not in df.columns:
        if "energy_type" in df.columns:
            log.info("Mapping 'energy_type' -> 'energy_carrier' + 'supplier' (Track B adapter)")
            carrier_col = []
            supplier_col = []
            for etype in df["energy_type"].fillna(""):
                c, s = ENERGY_TYPE_TO_TRACKB.get(
                    str(etype).strip().lower(),
                    ("electricity", None)
                )
                carrier_col.append(c)
                supplier_col.append(s)
            df["energy_carrier"] = carrier_col
            df["supplier"] = supplier_col
        else:
            log.warning(
                "Neither 'energy_carrier' nor 'energy_type' found. "
                "Defaulting energy_carrier='electricity', supplier=None."
            )
            df["energy_carrier"] = "electricity"
            df["supplier"] = None

    # Keep energy_type for dashboard backward compat (derive it if absent)
    if "energy_type" not in df.columns:
        # Reverse map (best-effort): carrier+supplier -> energy_type label
        REVERSE_MAP = {v: k for k, v in ENERGY_TYPE_TO_TRACKB.items()}
        df["energy_type"] = df.apply(
            lambda r: REVERSE_MAP.get(
                (str(r.get("energy_carrier","")).lower(),
                 str(r.get("supplier","")).lower() if r.get("supplier") else None),
                r.get("energy_carrier", "unknown")
            ),
            axis=1,
        )

    return df


# ---------------------------------------------------------------------------
# Load Track A
# ---------------------------------------------------------------------------

def load_track_a(path: str) -> pd.DataFrame:
    rows = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    log.info("Loaded %d rows from Track A: %s", len(df), path)
    return df


# ---------------------------------------------------------------------------
# Anomaly detection
# ---------------------------------------------------------------------------

def detect_anomalies(df: pd.DataFrame, col: str = "energy_kwh", window: int = 24) -> pd.DataFrame:
    """Z-score anomaly detection on rolling window. Preserves all columns."""
    df = df.copy().sort_values("timestamp").reset_index(drop=True)
    group_cols = [c for c in ["zone", "energy_type"] if c in df.columns]

    anomaly_score = pd.Series(0.0, index=df.index)
    is_anomaly    = pd.Series(False, index=df.index)

    if group_cols:
        for _, grp in df.groupby(group_cols):
            idx = grp.index
            rm = grp[col].rolling(window, min_periods=3, center=True).mean()
            rs = grp[col].rolling(window, min_periods=3, center=True).std()
            z = (grp[col] - rm) / (rs + 1e-9)
            anomaly_score.loc[idx] = z.abs().round(3)
            is_anomaly.loc[idx]    = z.abs() > 3.0
    else:
        rm = df[col].rolling(window, min_periods=3, center=True).mean()
        rs = df[col].rolling(window, min_periods=3, center=True).std()
        z = (df[col] - rm) / (rs + 1e-9)
        anomaly_score = z.abs().round(3)
        is_anomaly    = z.abs() > 3.0

    df["anomaly_score"] = anomaly_score
    df["is_anomaly"]    = is_anomaly
    return df


# ---------------------------------------------------------------------------
# Forecast
# ---------------------------------------------------------------------------

def add_simple_forecast(df: pd.DataFrame, horizon_h: int = 24) -> pd.DataFrame:
    """Naive seasonal forecast: repeat the last 24 h pattern with ±5% noise."""
    df = df.copy()
    df["is_forecast"] = False

    last_ts  = df["timestamp"].max()
    last_24h = df[df["timestamp"] > last_ts - pd.Timedelta(hours=24)].copy()
    if last_24h.empty:
        return df

    rng = np.random.default_rng(7)
    forecast_rows = []
    for offset in range(1, horizon_h + 1):
        chunk = last_24h.copy()
        chunk["timestamp"]   = chunk["timestamp"] + pd.Timedelta(hours=offset)
        chunk["is_forecast"] = True
        chunk["energy_kwh"]  = chunk["energy_kwh"] * rng.uniform(0.95, 1.05, len(chunk))
        chunk["co2_kg"]      = chunk["co2_kg"]     * rng.uniform(0.95, 1.05, len(chunk))
        chunk["anomaly_score"] = 0.0
        chunk["is_anomaly"]  = False
        forecast_rows.append(chunk)

    if forecast_rows:
        df = pd.concat([df] + forecast_rows, ignore_index=True)
    return df


# ---------------------------------------------------------------------------
# KPI computation
# ---------------------------------------------------------------------------

def compute_kpis(df: pd.DataFrame) -> dict:
    """Compute KPIs from the enriched DataFrame.

    Uses Track B columns (energy_kwh, co2_kg, trigen_flag) as primary source.
    Falls back gracefully to energy_type-based lookups for dashboard compat.
    """
    actual     = df[~df.get("is_forecast", pd.Series(False, index=df.index))]
    total_kwh  = actual["energy_kwh"].sum()
    total_co2  = actual["co2_kg"].sum()

    # Energy mix breakdown
    et = actual.get("energy_type", pd.Series("", index=actual.index))
    grid_kwh   = actual[et == "electricity_steg"]["energy_kwh"].sum()
    trigen_kwh = actual[et == "electricity_trigen"]["energy_kwh"].sum()
    gas_kwh    = actual[et.isin(["natural_gas", "gas"])]["energy_kwh"].sum()

    # Use Track B trigen_flag for self-consumption ratio
    if "trigen_flag" in actual.columns:
        trigen_kwh_b = float(actual.loc[actual["trigen_flag"] == True, "energy_kwh"].sum())
        self_ratio   = trigen_kwh_b / total_kwh if total_kwh > 0 else 0.0
    else:
        self_ratio   = trigen_kwh / total_kwh if total_kwh > 0 else 0.0

    grid_pct   = (grid_kwh   / total_kwh * 100) if total_kwh else 0
    trigen_pct = (trigen_kwh / total_kwh * 100) if total_kwh else 0
    gas_pct    = (gas_kwh    / total_kwh * 100) if total_kwh else 0

    anomaly_count = int(actual.get("is_anomaly", pd.Series(False, index=actual.index)).sum())

    return {
        "total_energy_kwh":      round(total_kwh, 2),
        "total_co2_kg":          round(total_co2, 2),
        "grid_kwh":              round(grid_kwh, 2),
        "trigen_kwh":            round(trigen_kwh, 2),
        "gas_kwh":               round(gas_kwh, 2),
        "grid_pct":              round(grid_pct, 1),
        "trigen_pct":            round(trigen_pct, 1),
        "gas_pct":               round(gas_pct, 1),
        "self_consumption_ratio": round(self_ratio, 4),
        "anomaly_count":         anomaly_count,
        "record_count":          len(actual),
    }


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run(input_path=None, phase_a_json=None, output_path=OUTPUT_PATH):
    # 1. Load data
    # Priority: phase_a_json (raw extraction) → input_path (JSONL) → mock
    if phase_a_json and Path(phase_a_json).exists():
        log.info("Converting Phase A extraction JSON → JSONL via adapter…")
        jsonl_path = str(Path(output_path).parent / "track_a_output.jsonl")
        adapt_phase_a_output(phase_a_json, jsonl_path)
        df = load_track_a(jsonl_path)
    elif input_path and Path(input_path).exists():
        df = load_track_a(input_path)
    else:
        log.warning("No Track A input found — generating mock data.")
        df = make_mock_dataframe(days=60)

    # 2. Adapter: ensure Track B columns exist (energy_carrier, supplier, quality)
    df = adapt_track_a(df)

    # 3. Unit normalization (Track B)
    df = normalize_dataframe(df)
    log.info("Unit normalization done. energy_kwh stats:\n%s", df["energy_kwh"].describe())

    # 4. CO2 estimation (Track B)
    df = add_co2_column(df)
    log.info("CO2 estimation done. co2_kg total: %.2f", df["co2_kg"].sum())

    # 5. Anomaly detection
    df = detect_anomalies(df)
    log.info("Anomaly detection: %d anomalies flagged.", df["is_anomaly"].sum())

    # 6. 24h forecast
    df = add_simple_forecast(df, horizon_h=24)

    # 7. Write outputs
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output_path, index=False)
    log.info("Normalized data written to %s (%d rows)", output_path, len(df))

    kpis = compute_kpis(df)
    with open(KPI_PATH, "w") as f:
        json.dump(kpis, f, indent=2)
    log.info("KPIs written: %s", kpis)
    return df, kpis


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ReTechFusion pipeline — Track B integrated")
    parser.add_argument("--input",  default=None, help="Path to Track A JSONL output")
    parser.add_argument("--phase-a-json", default=None,
                        help="Path to raw Phase A extraction JSON (gemini_extraction_output.json)")
    parser.add_argument("--output", default=OUTPUT_PATH, help="CSV output path")
    args = parser.parse_args()
    run(input_path=args.input, phase_a_json=args.phase_a_json, output_path=args.output)
