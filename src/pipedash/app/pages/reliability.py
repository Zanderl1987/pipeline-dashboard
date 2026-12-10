"""Reliability: how often each job succeeds, and how long problems stayed open."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from pipedash.app.data import Snapshot
from pipedash.app.theme import HEAT_OK, STATUS_COLOR
from pipedash.app.views import reliability_view

SCALE = [[0.0, STATUS_COLOR["failed"]], [0.5, STATUS_COLOR["partial"]], [1.0, HEAT_OK]]


def render(snap: Snapshot, now: datetime) -> None:
    v = reliability_view(snap, now)
    st.title("Reliability")
    st.subheader("Share of runs that finished OK, by week")
    if v.weekly.empty:
        st.info("No runs yet.")
    else:
        w = v.weekly
        fig = go.Figure(go.Heatmap(
            z=w.values, x=[str(c) for c in w.columns], y=list(w.index), zmin=0, zmax=1, colorscale=SCALE,
            text=[[("" if pd.isna(x) else f"{x:.0%}") for x in row] for row in w.values], texttemplate="%{text}",
            hovertemplate="%{y}<br>week of %{x}: %{text}<extra></extra>", colorbar={"tickformat": ".0%"}))
        fig.update_layout(height=40 + 26 * len(w.index), margin={"l": 10, "r": 10, "t": 10, "b": 10})
        st.plotly_chart(fig, use_container_width=True)
    st.subheader("Downtime per month (job-hours with an open problem)")
    if v.downtime_hours:
        bar = go.Figure(go.Bar(x=list(v.downtime_hours), y=list(v.downtime_hours.values()),
                               marker_color=STATUS_COLOR["ok"]))
        bar.update_layout(height=260, margin={"l": 10, "r": 10, "t": 10, "b": 10}, yaxis_title="hours")
        st.plotly_chart(bar, use_container_width=True)
    st.subheader("Problems")
    st.dataframe(pd.DataFrame([{"Job": i.job, "Cause": i.cause, "Opened (UTC)": i.opened, "Closed (UTC)": i.closed,
                                "Hours": i.hours} for i in v.incidents]), hide_index=True, use_container_width=True)
