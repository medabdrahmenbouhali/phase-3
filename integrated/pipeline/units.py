"""
Track B — Unit normalization (integrated).

Adapted from Track B Norm/units.py:
  - Relative imports (.constants) changed to direct (constants)
    so this file works both as a standalone script and as a module.

Public API:
  to_kwh(value, unit, energy_carrier, pci_nm3_kwh) -> float
  normalize_dataframe(df) -> pd.DataFrame
"""

from __future__ import annotations

import logging
from typing import Final

import pandas as pd

from constants import (
    GAS_COMBUSTION_KG_PER_KWH,  # noqa: F401
    KWH_PER_BTU,
    KWH_PER_GCAL,
    KWH_PER_GJ,
    KWH_PER_KCAL,
    KWH_PER_KWH,
    KWH_PER_MMBTU,
    KWH_PER_MJ,
    KWH_PER_MWH,
    KWH_PER_NM3_GAS_DEFAULT,
    KWH_PER_TH,
    KWH_PER_TOE,
    PCI_NM3_TH,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------

class TrackBError(Exception):
    """Base exception for Track B."""

class UnitConversionError(TrackBError):
    """Raised for unknown or unsupported units."""

class EmissionsError(TrackBError):
    """Raised for invalid emissions inputs (e.g. negative energy)."""

# ---------------------------------------------------------------------------
# Conversion table  (unit -> (factor, source_label))
# All unit strings are normalised to lowercase before lookup.
# ---------------------------------------------------------------------------

_CONVERSION_TABLE: Final[dict[str, tuple[float, str]]] = {
    "kwh":   (KWH_PER_KWH,   "identity"),
    "mwh":   (KWH_PER_MWH,   "exact_SI_1MWh=1000kWh"),
    "gwh":   (1_000_000.0,   "exact_SI_1GWh=1000000kWh"),
    "gj":    (KWH_PER_GJ,    "SI_1J=1div3.6e6kWh_IEA"),
    "mj":    (KWH_PER_MJ,    "SI_derived_from_GJ"),
    "gcal":  (KWH_PER_GCAL,  "IEA_1kcal=4.184J_IAPWS"),
    "kcal":  (KWH_PER_KCAL,  "IEA_derived_from_Gcal"),
    "th":    (KWH_PER_TH,    "IEA_EnergyStatisticsManual_1th=1000kcal"),
    "toe":   (KWH_PER_TOE,   "IEA_2024_toe_definition_11630kWh"),
    "btu":   (KWH_PER_BTU,   "NIST_SP330_2019"),
    "mmbtu": (KWH_PER_MMBTU, "NIST_SP330_2019_derived"),
    "nm3":   (KWH_PER_NM3_GAS_DEFAULT, "audit_PCI_9.082_th_per_Nm3"),
    "m3":    (KWH_PER_NM3_GAS_DEFAULT, "audit_PCI_9.082_th_per_Nm3_alias_m3"),
    # ppm is a concentration unit, not supported
}


def to_kwh(
    value: float,
    unit: str,
    energy_carrier: str = "electricity",
    pci_nm3_kwh: float = KWH_PER_NM3_GAS_DEFAULT,
) -> float:
    """Convert any supported unit to kWh.

    Raises UnitConversionError for unknown units, EmissionsError for negative values.
    """
    if value < 0:
        raise EmissionsError(
            f"Negative energy value {value!r} for unit={unit!r}. "
            "Energy readings must be >= 0."
        )

    unit_key = unit.strip().lower().replace(" ", "")

    if unit_key == "ppm":
        raise UnitConversionError(
            "'ppm' is a concentration unit, not an energy unit. "
            "Cannot convert to kWh. Check source data."
        )

    if unit_key in ("nm3", "m3"):
        if pci_nm3_kwh != KWH_PER_NM3_GAS_DEFAULT:
            logger.warning(
                "PCI override: %.4f kWh/Nm3 (default %.4f kWh/Nm3)",
                pci_nm3_kwh, KWH_PER_NM3_GAS_DEFAULT,
            )
        return value * pci_nm3_kwh

    if unit_key not in _CONVERSION_TABLE:
        raise UnitConversionError(
            f"Unknown unit {unit!r}. Supported: "
            + ", ".join(sorted(_CONVERSION_TABLE.keys()))
        )

    factor, _ = _CONVERSION_TABLE[unit_key]
    return value * factor


def _conversion_source(unit: str, pci_nm3_kwh: float) -> str:
    unit_key = unit.strip().lower().replace(" ", "")
    if unit_key in ("nm3", "m3"):
        pci_th = pci_nm3_kwh / KWH_PER_TH
        return f"audit_PCI_{pci_th:.3f}_th_per_Nm3"
    if unit_key in _CONVERSION_TABLE:
        return _CONVERSION_TABLE[unit_key][1]
    return "unknown"


def normalize_dataframe(
    df: pd.DataFrame,
    pci_nm3_kwh: float = KWH_PER_NM3_GAS_DEFAULT,
) -> pd.DataFrame:
    """Add columns: energy_kwh, conversion_factor, conversion_source.

    Preserves original 'value' and 'unit' columns for traceability.
    Rows with quality='missing' get energy_kwh=NaN with a warning.

    Parameters
    ----------
    df:
        Input DataFrame with at least 'value' and 'unit' columns.
        If 'quality' column is absent, defaults to 'ok' for all rows.
    pci_nm3_kwh:
        Override PCI for natural gas (kWh/Nm3). Defaults to audit value
        (10.5624 kWh/Nm3 from 9.082 th/Nm3 x 1.163 kWh/th).

    Returns
    -------
    pd.DataFrame with three additional columns appended.
    """
    required = {"value", "unit"}
    missing_cols = required - set(df.columns)
    if missing_cols:
        raise ValueError(f"Input DataFrame missing required columns: {missing_cols}")

    out = df.copy()

    # Backward compatibility: add quality column if absent
    if "quality" not in out.columns:
        out["quality"] = "ok"

    energy_kwh = []
    conv_factor = []
    conv_source = []

    for idx, row in out.iterrows():
        quality = str(row.get("quality", "ok")).strip().lower()
        unit = str(row.get("unit", "")).strip()
        value = row.get("value")

        if quality == "missing":
            logger.warning("Row %s: quality='missing', skipping conversion.", idx)
            energy_kwh.append(float("nan"))
            conv_factor.append(float("nan"))
            conv_source.append("skipped_quality_missing")
            continue

        if value is None or (isinstance(value, float) and value != value):
            logger.warning("Row %s: value is NaN/None, skipping conversion.", idx)
            energy_kwh.append(float("nan"))
            conv_factor.append(float("nan"))
            conv_source.append("skipped_null_value")
            continue

        try:
            kwh = to_kwh(float(value), unit, pci_nm3_kwh=pci_nm3_kwh)
            unit_key = unit.strip().lower().replace(" ", "")
            factor = (
                pci_nm3_kwh
                if unit_key in ("nm3", "m3")
                else _CONVERSION_TABLE.get(unit_key, (float("nan"),))[0]
            )
            energy_kwh.append(kwh)
            conv_factor.append(factor)
            conv_source.append(_conversion_source(unit, pci_nm3_kwh))
        except UnitConversionError as exc:
            logger.error("Row %s: %s", idx, exc)
            energy_kwh.append(float("nan"))
            conv_factor.append(float("nan"))
            conv_source.append(f"error_unknown_unit_{unit}")
        except EmissionsError as exc:
            logger.error("Row %s: %s", idx, exc)
            energy_kwh.append(float("nan"))
            conv_factor.append(float("nan"))
            conv_source.append("error_negative_value")

    out["energy_kwh"] = energy_kwh
    out["conversion_factor"] = conv_factor
    out["conversion_source"] = conv_source
    return out
