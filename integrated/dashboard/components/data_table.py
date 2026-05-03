"""Data table and anomaly table components."""

import pandas as pd
import streamlit as st


def render_data_table(df: pd.DataFrame):
    st.markdown("## 📋 Processed Data")

    actual = df[~df.get("is_forecast", pd.Series(False, index=df.index))].copy()

    # Display columns
    show_cols = [c for c in [
        "timestamp", "site", "zone", "energy_type",
        "value", "unit", "energy_kwh", "co2_kg",
        "source", "document_name", "confidence",
        "is_anomaly", "anomaly_score",
    ] if c in actual.columns]

    col1, col2, col3 = st.columns([2, 2, 1])
    with col1:
        zones = ["All"] + sorted(actual["zone"].unique().tolist()) if "zone" in actual.columns else ["All"]
        filt_zone = st.selectbox("Filter zone", zones, key="tbl_zone")
    with col2:
        etypes = ["All"] + sorted(actual["energy_type"].unique().tolist())
        filt_type = st.selectbox("Filter carrier", etypes, key="tbl_type")
    with col3:
        only_anomalies = st.checkbox("Anomalies only", key="tbl_anom")

    view = actual.copy()
    if filt_zone != "All" and "zone" in view.columns:
        view = view[view["zone"] == filt_zone]
    if filt_type != "All":
        view = view[view["energy_type"] == filt_type]
    if only_anomalies and "is_anomaly" in view.columns:
        view = view[view["is_anomaly"]]

    view = view[show_cols].sort_values("timestamp", ascending=False).head(500)

    # Colour anomaly rows
    def highlight_anomaly(row):
        if row.get("is_anomaly", False):
            return ["background-color: rgba(239,68,68,0.15)"] * len(row)
        return [""] * len(row)

    styled = view.style.apply(highlight_anomaly, axis=1).format({
        "energy_kwh": "{:,.2f}",
        "co2_kg": "{:,.2f}",
        "anomaly_score": "{:.2f}",
        "value": "{:.3f}",
        "confidence": "{:.2f}",
    })

    st.dataframe(styled, use_container_width=True, height=350)

    st.caption(f"Showing {len(view):,} of {len(actual):,} rows (most recent 500 after filters)")
    st.markdown("---")
