"""Data: is each published table still arriving on its usual rhythm?"""

from __future__ import annotations

from datetime import datetime
from html import escape

import streamlit as st

from pipedash.app.data import Snapshot
from pipedash.app.pages.health import CSS
from pipedash.app.theme import chip
from pipedash.app.views import data_overview, table_view, validation_strip


def _dot(color: str, text: str) -> str:
    return f'<span style="color:{color}">&#9679; {escape(text)}</span>'


def render(snap: Snapshot, now: datetime) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.title("Data")
    st.caption("Each table is judged against its own rhythm: late after 2x its usual gap, stale after 4x. "
               "Retired tables were stopped on purpose and stay published as frozen history.")
    strip = validation_strip(snap, now)
    if strip:
        st.markdown(" &nbsp;&middot;&nbsp; ".join(f"{escape(n)}: {chip(s)} {escape(w)}" for n, s, w in strip),
                    unsafe_allow_html=True)
    overview = data_overview(snap, now)
    if not overview:
        st.info("No dataset scans yet.")
        return
    body = "".join(
        f"<tr><td>{_dot(d.color, d.dataset)}</td><td>{d.tables}</td><td>{d.rows:,}</td><td>{escape(d.last_publish)}"
        f"</td><td>{d.counts['on schedule']}</td><td>{d.counts['late']}</td><td>{d.counts['stale']}</td>"
        f"<td>{d.counts['rarely changes']}</td><td>{d.counts['retired']}</td></tr>" for d in overview)
    st.markdown("<table class='pd'><tr><th>Dataset</th><th>Tables</th><th>Rows</th><th>Last publish</th>"
                "<th>On schedule</th><th>Late</th><th>Stale</th><th>Rarely changes</th><th>Retired</th></tr>"
                f"{body}</table>", unsafe_allow_html=True)
    ds = st.selectbox("Tables in", [d.dataset for d in overview])
    rows = table_view(snap, ds, now)
    body = "".join(
        f"<tr><td>{escape(r.path)}</td><td>{_dot(r.color, r.status)}</td><td>{escape(r.since)}</td>"
        f"<td>{'' if r.rows is None else f'{r.rows:,}'}</td><td>{escape(r.rows_range)}</td>"
        f"<td>{'changed' if r.schema_changed else ''}</td></tr>" for r in rows)
    st.markdown("<table class='pd'><tr><th>Table</th><th>Status</th><th>Last changed</th><th>Rows</th>"
                f"<th>Normal rows</th><th>Columns</th></tr>{body}</table>", unsafe_allow_html=True)
