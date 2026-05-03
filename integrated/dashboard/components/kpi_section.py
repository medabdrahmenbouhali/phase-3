"""KPI top-bar component."""

import streamlit as st


def render_kpi_section(kpis: dict):
    st.markdown("## 📊 Key Performance Indicators")

    col1, col2, col3, col4, col5 = st.columns(5)

    total_kwh = kpis.get("total_energy_kwh", 0)
    total_co2 = kpis.get("total_co2_kg", 0)
    anomaly_count = kpis.get("anomaly_count", 0)
    grid_pct = kpis.get("grid_pct", 0)
    trigen_pct = kpis.get("trigen_pct", 0)

    with col1:
        st.metric(
            label="⚡ Total Energy",
            value=f"{total_kwh / 1_000:,.1f} MWh",
            help="Normalized total energy across all carriers",
        )
    with col2:
        st.metric(
            label="🌿 Total CO₂",
            value=f"{total_co2 / 1_000:,.1f} tCO₂",
            help="Estimated CO₂ using IEA/IPCC emission factors",
        )
    with col3:
        st.metric(
            label="🏭 STEG Grid",
            value=f"{grid_pct:.1f}%",
            help="% of total energy from STEG electricity grid",
        )
    with col4:
        st.metric(
            label="🔥 Tri-generation",
            value=f"{trigen_pct:.1f}%",
            help="% of total energy from on-site tri-gen engine",
        )
    with col5:
        color = "🔴" if anomaly_count > 0 else "🟢"
        st.metric(
            label=f"{color} Anomalies",
            value=str(anomaly_count),
            help="Readings flagged as anomalous (Z-score > 3σ)",
        )

    # Energy mix bar
    gas_pct = kpis.get("gas_pct", 0)
    st.markdown("#### Energy Mix")
    bar_html = f"""
    <div style="background:#1e293b;border-radius:8px;overflow:hidden;height:28px;display:flex;">
      <div style="background:#3b82f6;width:{grid_pct}%;display:flex;align-items:center;
                  justify-content:center;font-size:11px;color:white;font-weight:600;">
        STEG {grid_pct:.0f}%
      </div>
      <div style="background:#f59e0b;width:{trigen_pct}%;display:flex;align-items:center;
                  justify-content:center;font-size:11px;color:white;font-weight:600;">
        TriGen {trigen_pct:.0f}%
      </div>
      <div style="background:#10b981;width:{gas_pct}%;display:flex;align-items:center;
                  justify-content:center;font-size:11px;color:white;font-weight:600;">
        Gas {gas_pct:.0f}%
      </div>
    </div>
    """
    st.markdown(bar_html, unsafe_allow_html=True)
    st.markdown("---")
