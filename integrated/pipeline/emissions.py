"""
Track B — CO2 emission estimation (integrated).

Adapted from Track B Norm/emissions.py:
  - Relative imports (.constants, .units) changed to direct (constants, units)
    so this file works both as a standalone script and as a module.

Public API:
  co2_kg(energy_kwh, energy_carrier, supplier, grid_factor_override) -> float
  add_co2_column(df) -> pd.DataFrame
"""

from __future__ import annotations

import logging

import pandas as pd

from constants import (
    GAS_COMBUSTION_KG_PER_KWH,
    HEAT_COOLING_KG_PER_KWH,
    STEG_GRID_KG_PER_KWH,
)
from units import EmissionsError, TrackBError

logger = logging.getLogger(__name__)

# Carriers that represent combustion of natural gas
_GAS_CARRIERS = frozenset({"natural_gas", "gas"})

# Carriers for which STEG grid factor applies
_ELEC_CARRIERS = frozenset({"electricity"})

# Thermal carriers produced internally — no direct combustion emission
_THERMAL_CARRIERS = frozenset({"heat", "cooling"})


def co2_kg(
    energy_kwh: float,
    energy_carrier: str,
    supplier: str | None = None,
    grid_factor_override: float | None = None,
) -> float:
    """Return kg CO2 for the given energy reading.

    Rules:
    - electricity from STEG            -> 0.499 kg CO2/kWh (IEA 2024, Tunisia)
    - electricity from self_trigen     -> 0 kg CO2
      (emissions already in gas consumption row; avoids double-counting)
    - natural_gas / gas (any supplier) -> 0.202 kg CO2/kWh (IPCC 2006)
    - heat / cooling                   -> 0 kg CO2 (upstream in gas input row)
    - Unknown carrier                  -> 0 kg CO2 + warning

    Parameters
    ----------
    energy_kwh:       Energy in kWh. Must be >= 0.
    energy_carrier:   'electricity', 'natural_gas', 'gas', 'heat', 'cooling'.
    supplier:         'STEG', 'self_trigen', 'gas_supplier', or None.
    grid_factor_override:
        Overrides the STEG grid emission factor (kg CO2/kWh).
        Useful for scenario analysis / what-if.

    Returns
    -------
    float: kg CO2
    """
    if energy_kwh < 0:
        raise EmissionsError(f"Negative energy_kwh={energy_kwh!r}. Must be >= 0.")
    if energy_kwh == 0:
        return 0.0

    carrier = str(energy_carrier).strip().lower()
    sup = str(supplier).strip().lower() if supplier is not None else None

    if carrier in _ELEC_CARRIERS:
        # Self tri-gen electricity: gas emissions already counted under natural_gas rows
        if sup == "self_trigen":
            return 0.0
        # STEG grid (or unknown supplier -> default to STEG with warning)
        if sup not in (None, "steg"):
            logger.warning(
                "Unknown electricity supplier %r; defaulting to STEG grid factor "
                "(%.3f kg CO2/kWh, IEA_2024_Tunisia).",
                supplier,
                STEG_GRID_KG_PER_KWH,
            )
        factor = grid_factor_override if grid_factor_override is not None else STEG_GRID_KG_PER_KWH
        return energy_kwh * factor

    if carrier in _GAS_CARRIERS:
        return energy_kwh * GAS_COMBUSTION_KG_PER_KWH

    if carrier in _THERMAL_CARRIERS:
        return energy_kwh * HEAT_COOLING_KG_PER_KWH

    logger.warning(
        "Unknown energy_carrier %r (supplier=%r). Returning 0 kg CO2. "
        "Review source data.",
        energy_carrier, supplier,
    )
    return 0.0


def _emission_factor_source(energy_carrier: str, supplier: str | None) -> str:
    """Return a traceability label for the emission factor used."""
    carrier = str(energy_carrier).strip().lower()
    sup = str(supplier).strip().lower() if supplier is not None else None

    if carrier in _ELEC_CARRIERS:
        if sup == "self_trigen":
            return "no_emission_trigen_gas_already_counted"
        return "IEA_EmissionsFactors2024_Tunisia_2022_0.499kgCO2perKWh"

    if carrier in _GAS_CARRIERS:
        return "IPCC_2006_GL_Vol2_Table1.4_56.1gCO2perMJ_NatGas"

    if carrier in _THERMAL_CARRIERS:
        return "no_direct_emission_upstream_in_gas_row"

    return "unknown_carrier_zero_assigned"


def add_co2_column(df: pd.DataFrame) -> pd.DataFrame:
    """Add 'co2_kg', 'emission_factor_source', and 'trigen_flag' columns.

    Requires columns: energy_kwh, energy_carrier, supplier (optional).
    'trigen_flag' = True when supplier='self_trigen' & carrier='electricity'
    (surfaces anti-double-count logic for reporting).
    """
    if "energy_kwh" not in df.columns:
        raise TrackBError(
            "'energy_kwh' column not found. Run normalize_dataframe() first."
        )

    out = df.copy()
    co2_values = []
    ef_sources = []
    trigen_flags = []

    for _, row in out.iterrows():
        ekwh = row.get("energy_kwh")
        carrier = str(row.get("energy_carrier", "electricity")).strip().lower()
        supplier = row.get("supplier", None)
        if isinstance(supplier, float) and supplier != supplier:
            supplier = None  # NaN -> None

        # Skip rows with NaN energy_kwh
        if ekwh is None or (isinstance(ekwh, float) and ekwh != ekwh):
            co2_values.append(float("nan"))
            ef_sources.append("skipped_no_energy_kwh")
            trigen_flags.append(False)
            continue

        sup_str = str(supplier).strip().lower() if supplier is not None else None
        is_trigen = carrier == "electricity" and sup_str == "self_trigen"
        trigen_flags.append(is_trigen)

        try:
            kg = co2_kg(float(ekwh), carrier, supplier)
            co2_values.append(kg)
            ef_sources.append(_emission_factor_source(carrier, supplier))
        except EmissionsError as exc:
            logger.error("co2 calc failed: %s", exc)
            co2_values.append(float("nan"))
            ef_sources.append("error")

    out["co2_kg"] = co2_values
    out["emission_factor_source"] = ef_sources
    out["trigen_flag"] = trigen_flags
    return out
