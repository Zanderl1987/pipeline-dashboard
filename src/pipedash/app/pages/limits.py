"""Limits: logins that expire, API quotas, disk and storage."""

from __future__ import annotations

from datetime import datetime
from html import escape

import plotly.express as px
import streamlit as st

from pipedash.app.data import Snapshot
from pipedash.app.theme import STATUS_COLOR
from pipedash.app.views import limits_view


def render(snap: Snapshot, now: datetime) -> None:
    v = limits_view(snap, now)
    st.title("Limits")
    st.subheader("Logins")
    for label, text, color in v.credentials:
        st.markdown(f'{escape(label)}: <span style="color:{color};font-weight:600">{escape(text)}</span>',
                    unsafe_allow_html=True)
    st.subheader("API quotas")
    for label, used, budget, day in v.quotas:
        st.progress(min(used / budget, 1.0) if budget else 0.0, text=f"{label}: {used}/{budget} calls on {day}")
    st.subheader("Disk and storage (GB)")
    if v.latest:
        for col, (name, gb) in zip(st.columns(len(v.latest)), v.latest.items(), strict=True):
            col.metric(name, f"{gb:,.1f} GB")
    if v.resources["measured_at"].nunique() >= 2:
        fig = px.line(v.resources, x="measured_at", y="value", color="name", markers=True)
        fig.update_layout(height=300, margin={"l": 10, "r": 10, "t": 10, "b": 10}, xaxis_title="", yaxis_title="GB")
        st.plotly_chart(fig, use_container_width=True)
    st.subheader("Published dataset size (MB)")
    if v.hf_sizes:
        fig = px.bar(x=list(v.hf_sizes), y=list(v.hf_sizes.values()), color_discrete_sequence=[STATUS_COLOR["ok"]])
        fig.update_layout(height=280, margin={"l": 10, "r": 10, "t": 10, "b": 10}, xaxis_title="", yaxis_title="MB")
        st.plotly_chart(fig, use_container_width=True)
