"""Z-score anomaly detection — used by the dashboard if pipeline hasn't run."""

import numpy as np
import pandas as pd


def detect_anomalies_zscore(
    df: pd.DataFrame,
    col: str = "energy_kwh",
    window: int = 24,
    threshold: float = 3.0,
) -> pd.DataFrame:
    df = df.copy().sort_values("timestamp")

    def _flag(g):
        rm = g[col].rolling(window, min_periods=3, center=True).mean()
        rs = g[col].rolling(window, min_periods=3, center=True).std()
        z = (g[col] - rm) / (rs + 1e-9)
        g["anomaly_score"] = z.abs().round(3)
        g["is_anomaly"] = z.abs() > threshold
        return g

    grp = [c for c in ["zone", "energy_type"] if c in df.columns]
    if grp:
        return df.groupby(grp, group_keys=False).apply(_flag)
    return _flag(df)
