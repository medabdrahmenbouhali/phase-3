"""
ReTechFusion — Industrial Energy Dashboard
Track C — Streamlit Application
"""

import sys
from pathlib import Path

# Make sure pipeline modules are importable
sys.path.insert(0, str(Path(__file__).parent.parent / "pipeline"))

import streamlit as st

st.set_page_config(
    page_title="ReTechFusion · Energy Dashboard",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Imports ───────────────────────────────────────────────────────────────────
from utils.data_loader import load_data, load_kpis
from components.kpi_section import render_kpi_section
from components.time_series import render_time_series
from components.zone_breakdown import render_zone_breakdown
from components.data_table import render_data_table
from components.doc_upload import render_doc_upload
from components.whatif import render_whatif

# ── Global CSS ─────────────────────────────────────────────────────────────
st.markdown("""
<style>
  /* dark card feel */
  [data-testid="stMetric"] {
    background: #1e293b;
    border-radius: 10px;
    padding: 14px 18px;
    border: 1px solid #334155;
  }
  [data-testid="stMetricLabel"] { font-size: 0.82rem; color: #94a3b8; }
  [data-testid="stMetricValue"] { font-size: 1.5rem; font-weight: 700; }
  section[data-testid="stSidebar"] { background: #0f172a; }
  .block-container { padding-top: 1.5rem; }
  h2 { color: #f1f5f9; font-size: 1.15rem; margin-bottom: 0.5rem; }
</style>
""", unsafe_allow_html=True)


# ── Header ─────────────────────────────────────────────────────────────────
st.markdown("""
<div style="background:linear-gradient(135deg,#1e3a5f,#0f172a);
     border-radius:12px;padding:18px 24px;margin-bottom:16px;
     border:1px solid #334155;">
  <h1 style="color:#f1f5f9;margin:0;font-size:1.6rem;">
    ⚡ Re·Tech Fusion — Industrial Energy Intelligence
  </h1>
  <p style="color:#94a3b8;margin:4px 0 0 0;font-size:0.9rem;">
    Usine Pharmaceutique · Tri-génération 1 200 kW · Zones Alpha / Beta / Gamma
  </p>
</div>
""", unsafe_allow_html=True)

# ── Tab navigation ──────────────────────────────────────────────────────────
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "📊 Overview",
    "📈 Time Series",
    "🏭 Zone Breakdown",
    "📋 Data Table",
    "📄 Document Upload",
])

# ── Load data (cached) ───────────────────────────────────────────────────────
@st.cache_data(ttl=60, show_spinner="Loading pipeline data…")
def _load():
    df = load_data()
    kpis = load_kpis()
    return df, kpis

df, kpis = _load()

# ── Tab 1: Overview ──────────────────────────────────────────────────────────
with tab1:
    render_kpi_section(kpis)

    col_left, col_right = st.columns([3, 2])
    with col_left:
        # Mini time-series preview
        st.markdown("#### Hourly Energy (last 7 days)")
        import plotly.graph_objects as go
        import pandas as pd
        recent = df[~df.get("is_forecast", pd.Series(False, index=df.index))].copy()
        recent = recent[recent["timestamp"] >= recent["timestamp"].max() - pd.Timedelta(days=7)]
        daily = recent.groupby(pd.Grouper(key="timestamp", freq="6h"))["energy_kwh"].sum().reset_index()
        fig_mini = go.Figure(go.Scatter(
            x=daily["timestamp"], y=daily["energy_kwh"],
            fill="tozeroy", line=dict(color="#3b82f6", width=2),
        ))
        fig_mini.update_layout(
            template="plotly_dark", height=200,
            margin=dict(l=0, r=0, t=0, b=0),
            showlegend=False, xaxis_title="", yaxis_title="kWh",
        )
        st.plotly_chart(fig_mini, use_container_width=True)

    with col_right:
        # Anomaly summary
        st.markdown("#### Recent Anomalies")
        anom = df[df.get("is_anomaly", pd.Series(False, index=df.index))].copy()
        if not anom.empty:
            anom = anom[["timestamp", "zone", "energy_type", "energy_kwh", "anomaly_score"]].sort_values(
                "timestamp", ascending=False
            ).head(8)
            anom.columns = ["Time", "Zone", "Carrier", "kWh", "Score"]
            anom["kWh"] = anom["kWh"].round(1)
            anom["Score"] = anom["Score"].round(2)
            st.dataframe(anom, use_container_width=True, hide_index=True, height=210)
        else:
            st.success("No anomalies detected.")

    render_whatif(kpis.get("total_energy_kwh", 1_000_000))

# ── Tab 2: Time Series ───────────────────────────────────────────────────────
with tab2:
    render_time_series(df)

# ── Tab 3: Zone Breakdown ────────────────────────────────────────────────────
with tab3:
    render_zone_breakdown(df)

# ── Tab 4: Data Table ────────────────────────────────────────────────────────
with tab4:
    render_data_table(df)

# ── Tab 5: Document Upload ───────────────────────────────────────────────────
with tab5:
    render_doc_upload()

# ── Sidebar refresh / info ───────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### ⚙️ Settings")
    if st.button("🔄 Refresh data"):
        st.cache_data.clear()
        st.rerun()

    st.markdown("---")
    st.markdown(f"""
**Records:** {kpis.get('record_count', '—'):,}  
**Total energy:** {kpis.get('total_energy_kwh', 0)/1e6:.2f} GWh  
**Total CO₂:** {kpis.get('total_co2_kg', 0)/1000:.1f} tCO₂  
**Anomalies:** {kpis.get('anomaly_count', 0)}  
    """)
    st.markdown("---")
    st.caption("ReTechFusion Hackathon — Track C")
    st.caption("Data: pipeline output or mock (60 days)")
