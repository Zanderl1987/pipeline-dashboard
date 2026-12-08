"""Models: is each model still beating the simple rule it has to beat?"""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from pipedash.app.data import Snapshot
from pipedash.app.views import estimates_view, models_view


def render(snap: Snapshot, now: datetime) -> None:
    st.title("Models")
    st.caption("Each score is compared with a simple baseline. ▲ beats it, ▼ does not.")
    rows = models_view(snap)
    st.dataframe(pd.DataFrame([{
        "Model": m.name, "Score": m.score, "Baseline": m.baseline, "Verdict": m.verdict, "Change": m.change,
        "Last run": m.last_run, "History": m.history, "Note": m.note} for m in rows]),
        hide_index=True, use_container_width=True,
        column_config={"History": st.column_config.LineChartColumn("History")})
    st.subheader("Estimates: consumer goods price pass-through")
    st.caption("Fitted per area; r2 = share of price changes explained, n = data points used.")
    est = estimates_view(snap)
    if not est:
        st.info("No estimates logged yet.")
        return
    st.dataframe(pd.DataFrame([{
        "Area": e.area, "r2": e.r2, "n": e.n, "alpha": e.alpha, "phi": e.phi, "r2 change": e.r2_change,
        "Run": e.run_at} for e in est]), hide_index=True, use_container_width=True,
        column_config={c: st.column_config.NumberColumn(format="%.3f") for c in ("r2", "alpha", "phi")})
