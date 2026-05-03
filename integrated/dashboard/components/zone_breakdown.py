"""Zone / site breakdown charts."""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st


def render_zone_breakdown(df: pd.DataFrame):
    st.markdown("## 🏭 Zone Breakdown — Alpha / Beta / Gamma")

    actual = df[~df.get("is_forecast", pd.Series(False, index=df.index))]

    if "zone" not in actual.columns:
        st.info("Zone column not found in data.")
        return

    zone_agg = (
        actual.groupby("zone")[["energy_kwh", "co2_kg"]]
        .sum()
        .reset_index()
        .sort_values("energy_kwh", ascending=False)
    )
    zone_agg["co2_tonne"] = zone_agg["co2_kg"] / 1_000

    col1, col2 = st.columns(2)

    with col1:
        fig_bar = go.Figure()
        fig_bar.add_trace(go.Bar(
            x=zone_agg["zone"], y=zone_agg["energy_kwh"] / 1_000,
            name="Energy (MWh)",
            marker_color=["#3b82f6", "#f59e0b", "#10b981"],
            text=(zone_agg["energy_kwh"] / 1_000).round(1),
            textposition="auto",
        ))
        fig_bar.update_layout(
            template="plotly_dark", height=320,
            title="Energy per Zone (MWh)",
            margin=dict(l=10, r=10, t=40, b=10),
            showlegend=False,
        )
        st.plotly_chart(fig_bar, use_container_width=True)

    with col2:
        fig_pie = px.pie(
            zone_agg, values="co2_tonne", names="zone",
            title="CO₂ by Zone (tCO₂)",
            color_discrete_sequence=["#3b82f6", "#f59e0b", "#10b981"],
            hole=0.4,
        )
        fig_pie.update_layout(
            template="plotly_dark", height=320,
            margin=dict(l=10, r=10, t=40, b=10),
        )
        st.plotly_chart(fig_pie, use_container_width=True)

    # By energy type per zone
    st.markdown("#### Energy Carrier Mix per Zone")
    etype_zone = (
        actual.groupby(["zone", "energy_type"])["energy_kwh"]
        .sum()
        .reset_index()
    )
    fig_stack = px.bar(
        etype_zone, x="zone", y="energy_kwh", color="energy_type",
        barmode="stack",
        labels={"energy_kwh": "Energy (kWh)", "energy_type": "Carrier"},
        color_discrete_map={
            "electricity_steg": "#3b82f6",
            "electricity_trigen": "#f59e0b",
            "natural_gas": "#10b981",
        },
    )
    fig_stack.update_layout(
        template="plotly_dark", height=300,
        margin=dict(l=10, r=10, t=10, b=10),
    )
    st.plotly_chart(fig_stack, use_container_width=True)
    st.markdown("---")
