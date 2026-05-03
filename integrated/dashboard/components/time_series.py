"""Time-series visualization with anomaly highlights."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st


def render_time_series(df: pd.DataFrame):
    st.markdown("## 📈 Energy & CO₂ Over Time")

    # Controls
    col1, col2, col3 = st.columns([2, 2, 1])
    with col1:
        energy_types = ["All"] + sorted(df["energy_type"].unique().tolist())
        selected_type = st.selectbox("Energy carrier", energy_types, key="ts_etype")
    with col2:
        zones = ["All"] + sorted(df["zone"].unique().tolist()) if "zone" in df.columns else ["All"]
        selected_zone = st.selectbox("Zone", zones, key="ts_zone")
    with col3:
        resample = st.selectbox("Granularity", ["1h", "6h", "1D", "1W"], index=2, key="ts_resample")

    # Filter
    plot_df = df[~df.get("is_forecast", pd.Series(False, index=df.index))].copy()
    if selected_type != "All":
        plot_df = plot_df[plot_df["energy_type"] == selected_type]
    if selected_zone != "All" and "zone" in plot_df.columns:
        plot_df = plot_df[plot_df["zone"] == selected_zone]

    # Resample
    plot_df = plot_df.set_index("timestamp").sort_index()
    agg = plot_df[["energy_kwh", "co2_kg"]].resample(resample).sum().reset_index()

    # Anomalies on original granularity
    anomalies = plot_df[plot_df.get("is_anomaly", pd.Series(False, index=plot_df.index))].reset_index()

    # Build figure
    fig = go.Figure()

    # Energy
    fig.add_trace(go.Scatter(
        x=agg["timestamp"], y=agg["energy_kwh"],
        name="Energy (kWh)", line=dict(color="#3b82f6", width=2),
        hovertemplate="%{x}<br>%{y:,.0f} kWh<extra></extra>",
    ))

    # CO2 on secondary axis
    fig.add_trace(go.Scatter(
        x=agg["timestamp"], y=agg["co2_kg"],
        name="CO₂ (kg)", line=dict(color="#10b981", width=2, dash="dot"),
        yaxis="y2",
        hovertemplate="%{x}<br>%{y:,.0f} kg CO₂<extra></extra>",
    ))

    # Anomaly markers
    if not anomalies.empty:
        fig.add_trace(go.Scatter(
            x=anomalies["timestamp"], y=anomalies["energy_kwh"],
            mode="markers", name="Anomaly",
            marker=dict(color="#ef4444", size=8, symbol="x"),
            hovertemplate="%{x}<br>%{y:,.0f} kWh — ANOMALY<extra></extra>",
        ))

    # Forecast band
    forecast_df = df[df.get("is_forecast", pd.Series(False, index=df.index))].copy()
    if not forecast_df.empty and (selected_type == "All" or True):
        fcast_agg = (
            forecast_df.set_index("timestamp")[["energy_kwh"]]
            .resample(resample).sum()
            .reset_index()
        )
        fig.add_trace(go.Scatter(
            x=fcast_agg["timestamp"], y=fcast_agg["energy_kwh"],
            name="Forecast (24h)", line=dict(color="#f59e0b", width=2, dash="dash"),
            hovertemplate="%{x}<br>%{y:,.0f} kWh (forecast)<extra></extra>",
        ))

    fig.update_layout(
        template="plotly_dark",
        height=420,
        margin=dict(l=10, r=10, t=10, b=10),
        legend=dict(orientation="h", y=1.08),
        yaxis=dict(title="Energy (kWh)"),
        yaxis2=dict(title="CO₂ (kg)", overlaying="y", side="right", showgrid=False),
        hovermode="x unified",
    )

    st.plotly_chart(fig, use_container_width=True)
    st.markdown("---")
