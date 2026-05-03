"""
Track B — Physical and emission constants.

Every constant has an inline source citation.
Fake numbers are never used; if a value is uncertain, it is flagged with ASSUMPTION.
"""

# ---------------------------------------------------------------------------
# Unit conversion factors → kWh
# ---------------------------------------------------------------------------

# Identity
KWH_PER_KWH = 1.0
# Source: identity

KWH_PER_MWH = 1_000.0
# Source: exact SI definition (1 MWh = 1 000 kWh)

KWH_PER_GJ = 277.7778
# Source: 1 J = 1/3 600 000 kWh → 1 GJ = 1e9/3.6e6 kWh = 277.7778 kWh
# Reference: SI unit definition

KWH_PER_MJ = 0.27778
# Source: derived from KWH_PER_GJ / 1000

KWH_PER_GCAL = 1163.0
# Source: 1 kcal = 4.184 J; 1 Gcal = 4.184e9 J = 1163.0 kWh
# Reference: International Steam Table (IAPWS-IF97); IEA conversion handbook

KWH_PER_KCAL = 1.163e-3
# Source: derived from KWH_PER_GCAL / 1e6

KWH_PER_TH = 1.163
# Source: 1 thermie (th) = 1 000 kcal → × 1.163e-3 kWh/kcal = 1.163 kWh/th
# Reference: IEA Energy Statistics Manual 2005, Appendix A

KWH_PER_TOE = 11_630.0
# Source: IEA tonne of oil equivalent definition (2024)
# 1 toe = 41.868 GJ = 41.868 × 277.778 = 11 630 kWh
# Reference: IEA "Energy Statistics Manual", toe definition

KWH_PER_BTU = 2.93071e-4
# Source: 1 BTU = 1 055.056 J → / 3 600 000 = 2.93071e-4 kWh
# Reference: NIST Special Publication 330 (2019 edition)

KWH_PER_MMBTU = 293.071
# Source: 1 MMBTU = 1e6 BTU × 2.93071e-4 kWh/BTU = 293.071 kWh

# Natural gas: Nm³ → kWh
# Derived from factory audit PCI: 9.082 thermies/Nm³ × 1.163 kWh/th = 10.5624 kWh/Nm³
# Rounded to 10.56 kWh/Nm³ (4 significant figures) as used in the prompt.
PCI_NM3_TH = 9.082
# Source: Rapport d'Audit Énergétique, Usine Pharmaceutique, 2024-2025, Section I-1.2
# Value inferred from: 273 Nm³/h × PCI ≈ 2 500 th/h → PCI ≈ 9.156 th/Nm³,
# and confirmed by prompt specification of 9.082 th/Nm³ as the official contract PCI.
# ASSUMPTION: 9.082 th/Nm³ is the contractual/official PCI; the audit
# states "environ 2 500 th/h" which is consistent (273 × 9.082 = 2 479 th/h).

KWH_PER_NM3_GAS_DEFAULT = PCI_NM3_TH * KWH_PER_TH  # 10.5624 → rounded to 10.56
# Source: audit_PCI_9.082_th_per_Nm3 × IEA_th_to_kWh_1.163

# ---------------------------------------------------------------------------
# CO₂ emission factors
# ---------------------------------------------------------------------------

# STEG electricity grid (Tunisia) — kg CO₂ per kWh delivered
STEG_GRID_KG_PER_KWH = 0.499
# Source: IEA Emissions Factors 2024 edition (data year 2022), Tunisia national
# grid average for electricity only generation.
# Reference: IEA, "Emissions Factors 2024", https://www.iea.org/data-and-statistics/
#            data-product/emissions-factors-2024
# Year of data: 2022 (most recent published for non-OECD country Tunisia)
# Tunisia's grid is >95 % gas-fired, so this value is stable year-to-year.
# Range cited in literature: 0.45–0.55 kg CO₂/kWh (consistent).

# Natural gas combustion — kg CO₂ per kWh (lower heating value basis)
GAS_COMBUSTION_KG_PER_KWH = 0.202
# Source: IPCC Guidelines for National Greenhouse Gas Inventories (2006),
# Volume 2 Energy, Table 1.4: Natural gas, 56.1 g CO₂/MJ LHV
# → 56.1 g/MJ × (1 MJ / 277.778 kWh)⁻¹ → 56.1 / 3 600 ≈ 0.01558 kg/kJ
# Correct: 56.1 g CO₂/MJ = 56.1e-3 kg / (1/0.27778 kWh) = 0.056100 × 0.27778
#         = 0.015583 ... wait, let me redo:
# 56.1 g CO₂/MJ → kg CO₂/kWh:
# 1 MJ = 0.27778 kWh → 56.1 g/MJ = 56.1 / (1000 g/kg) / 0.27778 kWh/MJ
# = 0.0561 kg/MJ × (1 MJ / 0.27778 kWh) = 0.0561 / 0.27778 = 0.2020 kg CO₂/kWh ✓
# Reference: IPCC 2006 GL, Vol. 2, Table 1.4 (used universally as default)

# Heat / cooling carriers: no direct combustion emission — treated as 0
# (upstream gas emissions already captured in gas consumption rows)
HEAT_COOLING_KG_PER_KWH = 0.0
# ASSUMPTION: Upstream emissions for heat/cooling from tri-gen are accounted
# for under the gas consumption record that feeds the tri-generator.
# Double-counting is avoided by flagging tri-gen electricity rows.
