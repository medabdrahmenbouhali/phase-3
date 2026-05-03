"""
Generate realistic mock data for the pharma factory when Track A output
is not yet available. Mimics the structure that Track A would produce.

Track A compatibility:
  The produced DataFrame contains ALL columns expected by Track B:
    - value, unit         (for normalize_dataframe)
    - quality             (always 'ok' unless anomaly type is 'dropout' -> 'missing')
    - energy_type         (for dashboard backward compat filters)
    - energy_carrier      (Track B canonical carrier: 'electricity', 'natural_gas', ...)
    - supplier            (Track B supplier: 'STEG', 'self_trigen', 'gas_supplier')
"""

import numpy as np
import pandas as pd
from datetime import datetime, timedelta

ZONES = ["Alpha", "Beta", "Gamma"]

# energy_type values (used by dashboard for display/filtering)
ENERGY_TYPES = ["electricity_steg", "natural_gas", "electricity_trigen"]

UNITS = {
    "electricity_steg":    "kWh",
    "natural_gas":         "Nm3",
    "electricity_trigen":  "kWh",
}

# Mapping: energy_type -> (energy_carrier, supplier)
# This is the single source of truth for the Track B integration.
ENERGY_TYPE_TO_TRACKB: dict[str, tuple[str, str]] = {
    "electricity_steg":    ("electricity",  "STEG"),
    "electricity_grid":    ("electricity",  "STEG"),
    "electricity_trigen":  ("electricity",  "self_trigen"),
    "natural_gas":         ("natural_gas",  "gas_supplier"),
    "gas":                 ("natural_gas",  "gas_supplier"),
    "heat":                ("heat",         None),
    "cooling":             ("cooling",      None),
}

# Zone consumption weights (Alpha is production, Beta utility, Gamma storage/office)
ZONE_WEIGHTS = {"Alpha": 0.55, "Beta": 0.30, "Gamma": 0.15}

# Daily production profile (hour -> multiplier)
DAILY_PROFILE = [
    0.4, 0.3, 0.3, 0.3, 0.4, 0.6,   # 00-05
    0.8, 1.0, 1.0, 1.0, 1.0, 1.0,   # 06-11
    0.9, 1.0, 1.0, 1.0, 1.0, 0.95,  # 12-17
    0.85, 0.7, 0.6, 0.55, 0.5, 0.45 # 18-23
]


def make_mock_dataframe(days: int = 60, freq_hours: int = 1, seed: int = 42) -> pd.DataFrame:
    """Return a normalized long-format DataFrame covering `days` of operation.

    Fully compatible with Track B's normalize_dataframe() and add_co2_column():
      - Includes 'quality' column ('ok' or 'missing' for dropout anomalies)
      - Includes 'energy_carrier' and 'supplier' columns (Track B schema)
      - Retains 'energy_type' for dashboard backward compatibility
    """
    rng = np.random.default_rng(seed)
    end = datetime(2026, 5, 2, 23, 0)
    start = end - timedelta(days=days)
    timestamps = pd.date_range(start, end, freq=f"{freq_hours}h")

    rows = []
    for ts in timestamps:
        hour = ts.hour
        day_factor = DAILY_PROFILE[hour]
        # Slight weekly variation (weekends lower)
        if ts.weekday() >= 5:
            day_factor *= 0.7

        for zone in ZONES:
            zone_w = ZONE_WEIGHTS[zone]
            for etype in ENERGY_TYPES:
                unit = UNITS[etype]
                # Base consumption values (realistic for ~1200 kW trigen factory)
                if etype == "electricity_steg":
                    base = 450   # kWh/h from STEG grid
                elif etype == "natural_gas":
                    base = 120   # Nm3/h gas input to engine
                else:
                    base = 700   # kWh/h trigen electrical output

                value = base * zone_w * day_factor * rng.uniform(0.85, 1.15)

                # Inject anomalies (~2% of readings)
                quality = "ok"
                is_anomaly = rng.random() < 0.02
                anomaly_type = None
                if is_anomaly:
                    atype = rng.choice(["spike", "dropout", "drift"])
                    if atype == "spike":
                        value *= rng.uniform(2.5, 4.0)
                        anomaly_type = "spike"
                    elif atype == "dropout":
                        value = 0.0
                        quality = "missing"   # Track B: mark as missing
                        anomaly_type = "dropout"
                    else:
                        value *= rng.uniform(0.1, 0.4)
                        anomaly_type = "drift"

                # Map to Track B carrier/supplier
                carrier, supplier = ENERGY_TYPE_TO_TRACKB.get(etype, ("electricity", None))

                rows.append({
                    "timestamp":      ts,
                    "site":           "UsinePharmaceutique",
                    "zone":           zone,
                    # Track B required fields
                    "energy_type":    etype,       # kept for dashboard display
                    "energy_carrier": carrier,     # Track B canonical carrier
                    "supplier":       supplier,    # Track B supplier
                    "value":          round(value, 3),
                    "unit":           unit,
                    "quality":        quality,     # Track B quality field
                    # Metadata
                    "anomaly_injected": anomaly_type,
                    "source":         "mock_data",
                })

    return pd.DataFrame(rows)


if __name__ == "__main__":
    df = make_mock_dataframe(days=60)
    print(df.head(10))
    print(f"\nShape: {df.shape}")
    print(f"\nColumns: {list(df.columns)}")
    print(f"\nQuality distribution:\n{df['quality'].value_counts()}")
    print(f"\nCarriers:\n{df['energy_carrier'].value_counts()}")
