"""
Utility — load normalized CSV produced by the pipeline.
Falls back to generating mock data inline if the file isn't present yet.

Uses Track B's units.py and emissions.py (single source of truth).
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DATA_PATH = os.environ.get("NORMALIZED_DATA_PATH", "/data/normalized.csv")
KPI_PATH  = os.environ.get("KPI_PATH", "/data/kpis.json")
UPLOADED_NORMALIZED_PATH = os.environ.get("UPLOADED_NORMALIZED_PATH", "/data/uploaded_normalized.csv")

# Allow local dev (dashboard/ run outside docker)
_LOCAL_DATA = Path(__file__).parent.parent.parent / "data" / "normalized.csv"
_LOCAL_KPI  = Path(__file__).parent.parent.parent / "data" / "kpis.json"
_LOCAL_UPLOADED_NORMALIZED = Path(__file__).parent.parent.parent / "data" / "uploaded_normalized.csv"

# Ensure pipeline modules are importable (needed when dashboard runs standalone)
_PIPELINE_DIR = Path(__file__).parent.parent.parent / "pipeline"
if str(_PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_DIR))


def _mock_df(days: int = 60) -> pd.DataFrame:
    """Inline mock so the dashboard works without the pipeline running first.

    Uses Track B's normalize_dataframe() and add_co2_column() — the same
    modules the pipeline uses. No duplicate normalization logic.
    """
    try:
        from mock_data import make_mock_dataframe, ENERGY_TYPE_TO_TRACKB
        from units import normalize_dataframe
        from emissions import add_co2_column
        from main import adapt_track_a

        df = make_mock_dataframe(days=days)
        df = adapt_track_a(df)          # ensure energy_carrier, supplier, quality
        df = normalize_dataframe(df)    # Track B: adds energy_kwh + traceability
        df = add_co2_column(df)         # Track B: adds co2_kg + trigen_flag

        # Anomaly + forecast stubs (kept lightweight for dashboard inline mode)
        df["anomaly_score"] = 0.0
        df["is_anomaly"]    = False
        df["is_forecast"]   = False

        rng = np.random.default_rng(99)
        mask = rng.random(len(df)) < 0.02
        df.loc[mask, "is_anomaly"]    = True
        df.loc[mask, "anomaly_score"] = rng.uniform(3.1, 6.0, mask.sum())
        return df

    except Exception as e:
        raise RuntimeError(f"Mock data generation failed: {e}") from e


def _uploaded_paths() -> list[Path]:
    paths = []
    for path in [UPLOADED_NORMALIZED_PATH, str(_LOCAL_UPLOADED_NORMALIZED)]:
        p = Path(path)
        if p not in paths:
            paths.append(p)
    return paths


def _load_uploaded_rows() -> pd.DataFrame:
    frames = []
    for path in _uploaded_paths():
        if path.exists() and path.stat().st_size > 0:
            frames.append(pd.read_csv(path, parse_dates=["timestamp"]))
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _has_uploaded_rows() -> bool:
    return any(path.exists() and path.stat().st_size > 0 for path in _uploaded_paths())


def _merge_uploaded_rows(df: pd.DataFrame) -> pd.DataFrame:
    uploaded = _load_uploaded_rows()
    if uploaded.empty:
        return df

    merged = df.copy()
    for col in uploaded.columns:
        if col not in merged.columns:
            merged[col] = pd.NA
    for col in merged.columns:
        if col not in uploaded.columns:
            uploaded[col] = pd.NA

    merged = pd.concat([merged, uploaded[merged.columns]], ignore_index=True)
    dedupe_cols = [
        c for c in ["timestamp", "source", "document_name", "value", "unit", "energy_type"]
        if c in merged.columns
    ]
    if dedupe_cols:
        merged = merged.drop_duplicates(subset=dedupe_cols, keep="last")
    return merged


def load_data() -> pd.DataFrame:
    """Load normalized data. Try /data/normalized.csv -> local dev path -> mock."""
    for path in [DATA_PATH, str(_LOCAL_DATA)]:
        p = Path(path)
        if p.exists() and p.stat().st_size > 0:
            df = pd.read_csv(p, parse_dates=["timestamp"])
            return _merge_uploaded_rows(df)
    return _merge_uploaded_rows(_mock_df())


def load_kpis() -> dict:
    """Load pre-computed KPIs from JSON or compute them inline from data."""
    if not _has_uploaded_rows():
        for path in [KPI_PATH, str(_LOCAL_KPI)]:
            p = Path(path)
            if p.exists():
                with open(p) as f:
                    return json.load(f)

    # Compute from data (mirrors compute_kpis in main.py)
    df = load_data()
    actual    = df[~df.get("is_forecast", pd.Series(False, index=df.index))]
    total_kwh = actual["energy_kwh"].sum()
    total_co2 = actual["co2_kg"].sum()

    et = actual.get("energy_type", pd.Series("", index=actual.index))
    grid_kwh   = actual[et == "electricity_steg"]["energy_kwh"].sum()
    trigen_kwh = actual[et == "electricity_trigen"]["energy_kwh"].sum()
    gas_kwh    = actual[et.isin(["natural_gas", "gas"])]["energy_kwh"].sum()

    # Use trigen_flag if available (Track B)
    if "trigen_flag" in actual.columns:
        trigen_kwh = float(actual.loc[actual["trigen_flag"] == True, "energy_kwh"].sum())

    self_ratio = trigen_kwh / total_kwh if total_kwh > 0 else 0.0

    return {
        "total_energy_kwh": round(total_kwh, 2),
        "total_co2_kg":     round(total_co2, 2),
        "grid_kwh":         round(grid_kwh, 2),
        "trigen_kwh":       round(trigen_kwh, 2),
        "gas_kwh":          round(gas_kwh, 2),
        "grid_pct":         round(grid_kwh   / total_kwh * 100, 1) if total_kwh else 0,
        "trigen_pct":       round(trigen_kwh / total_kwh * 100, 1) if total_kwh else 0,
        "gas_pct":          round(gas_kwh    / total_kwh * 100, 1) if total_kwh else 0,
        "self_consumption_ratio": round(self_ratio, 4),
        "anomaly_count":    int(actual.get("is_anomaly", pd.Series(False)).sum()),
        "record_count":     len(actual),
    }
