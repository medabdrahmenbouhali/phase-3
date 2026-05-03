"""
What-if energy mix simulator — bonus innovation feature.
Lets jury slide grid vs trigen ratio and see live CO2 + cost impact.

CO₂ emission factors are imported from Track B constants.py (single source
of truth). Hardcoded fallbacks are kept only for robustness.
"""

import plotly.graph_objects as go
import streamlit as st

# Import CO₂ factors from Track B (single source of truth — Rule 1)
try:
    from pipeline.constants import STEG_GRID_KG_PER_KWH, GAS_COMBUSTION_KG_PER_KWH
    CO2_STEG = STEG_GRID_KG_PER_KWH       # 0.499 kg CO2/kWh — IEA 2024 Tunisia
    CO2_GAS = GAS_COMBUSTION_KG_PER_KWH    # 0.202 kg CO2/kWh — IPCC 2006
except ImportError:
    # Fallback if running outside the expected project structure
    CO2_STEG = 0.499
    CO2_GAS = 0.202

STEG_COST_PER_KWH = 0.150       # TND/kWh — BP2 tariff approx
GAS_COST_PER_KWH = 0.060        # TND/kWh — gas input cost to trigen


def render_whatif(total_kwh: float):
    st.markdown("## 🔬 What-If Simulator — Energy Mix")
    st.caption(
        "Slide the mix ratio and see the projected CO₂ and energy cost impact "
        "over the same consumption period."
    )

    col1, col2 = st.columns([1, 2])

    with col1:
        grid_pct = st.slider(
            "% from STEG grid", 0, 100, 45, step=5,
            help="Rest is assumed to come from on-site tri-generation"
        )
        trigen_pct = 100 - grid_pct

        st.markdown(f"""
| Carrier | Share |
|---------|-------|
| 🔵 STEG grid | {grid_pct}% |
| 🟡 Tri-gen | {trigen_pct}% |
""")

    grid_kwh = total_kwh * grid_pct / 100
    trigen_kwh = total_kwh * trigen_pct / 100

    # CO2: grid at STEG factor, trigen at gas factor (simplified)
    co2_grid = grid_kwh * CO2_STEG
    co2_trigen = trigen_kwh * CO2_GAS  # gas input proxy
    co2_total = co2_grid + co2_trigen

    # Cost
    cost_grid = grid_kwh * STEG_COST_PER_KWH
    cost_trigen = trigen_kwh * GAS_COST_PER_KWH
    cost_total = cost_grid + cost_trigen

    with col2:
        fig = go.Figure()

        # CO2 gauge
        fig.add_trace(go.Indicator(
            mode="number+delta",
            value=co2_total / 1_000,
            delta={"reference": total_kwh * CO2_STEG / 1_000, "valueformat": ".1f"},
            title={"text": "Projected CO₂ (tCO₂)", "font": {"size": 14}},
            number={"valueformat": ".1f", "suffix": " t"},
            domain={"x": [0, 0.5], "y": [0, 1]},
        ))

        # Cost gauge
        fig.add_trace(go.Indicator(
            mode="number+delta",
            value=cost_total / 1_000,
            delta={"reference": total_kwh * STEG_COST_PER_KWH / 1_000, "valueformat": ".1f"},
            title={"text": "Projected Cost (kTND)", "font": {"size": 14}},
            number={"valueformat": ".1f", "suffix": " kTND"},
            domain={"x": [0.5, 1.0], "y": [0, 1]},
        ))

        fig.update_layout(
            template="plotly_dark", height=220,
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig, use_container_width=True)

    # Savings vs 100% grid baseline
    baseline_co2 = total_kwh * CO2_STEG / 1_000
    baseline_cost = total_kwh * STEG_COST_PER_KWH / 1_000
    co2_saved = baseline_co2 - co2_total / 1_000
    cost_saved = baseline_cost - cost_total / 1_000

    s1, s2 = st.columns(2)
    s1.metric("CO₂ vs 100% grid", f"{co2_saved:+.1f} tCO₂",
              delta_color="normal" if co2_saved >= 0 else "inverse")
    s2.metric("Cost vs 100% grid", f"{cost_saved:+.1f} kTND",
              delta_color="normal" if cost_saved >= 0 else "inverse")

    st.markdown("---")
