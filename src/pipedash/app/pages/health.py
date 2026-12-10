"""Health (home): open problems first, then what is about to break, then every job."""

from __future__ import annotations

from datetime import datetime
from html import escape

import streamlit as st

from pipedash.app.data import Snapshot
from pipedash.app.health_model import health_view
from pipedash.app.theme import INK, LINE, MUTED, PANEL, STATUS_COLOR, chip

CSS = f"""<style>
.pd-card {{border-left:4px solid {STATUS_COLOR['failed']};padding:.5rem .9rem;margin:.4rem 0;background:{PANEL}}}
.pd-card b {{color:{INK}}} .pd-mut {{color:{MUTED};font-size:.9em}}
table.pd {{border-collapse:collapse;width:100%;font-size:.92em}}
table.pd td, table.pd th {{padding:.3rem .6rem;border-bottom:1px solid {LINE};text-align:left}}
table.pd td {{overflow-wrap:anywhere}}
table.pd th {{color:{MUTED};font-weight:500}}
</style>"""


def render(snap: Snapshot, now: datetime) -> None:
    v = health_view(snap, now)
    st.markdown(CSS, unsafe_allow_html=True)
    st.title("Pipeline health")
    if v.cards:
        for c in v.cards:
            jobs = ", ".join(escape(j) for j in c.jobs)
            st.markdown(
                f'<div class="pd-card"><b>{escape(c.label)}</b> &middot; {len(c.jobs)} job(s): {jobs}'
                f' &middot; open {c.days_open} day(s)<br><span class="pd-mut">Fix: {escape(c.fix)}</span></div>',
                unsafe_allow_html=True)
    else:
        st.markdown('<span class="pd-mut">No open problems.</span>', unsafe_allow_html=True)
    if v.strip:
        st.markdown(" &nbsp;|&nbsp; ".join(f'<span style="color:{STATUS_COLOR["partial"]}">&#9650;</span> '
                                           f"{escape(s)}" for s in v.strip), unsafe_allow_html=True)
    beats = []
    for line, stale in ((v.pc_line, v.pc_stale), (v.cloud_line, v.cloud_stale)):
        color = STATUS_COLOR["unknown"] if stale else MUTED
        beats.append(f'<span style="color:{color}">{escape(line)}</span>')
    st.markdown(" &nbsp;&middot;&nbsp; ".join(beats), unsafe_allow_html=True)
    body = "".join(
        f"<tr><td>{escape(r.name)}<br><span class='pd-mut'>{escape(r.pipeline)}</span></td><td>{chip(r.status)}</td>"
        f"<td>{escape(r.last_run)}</td><td>{escape(r.duration)}</td><td>{escape(r.next_run)}</td></tr>"
        for r in v.rows)
    st.markdown("<table class='pd'><tr><th>Job</th><th>Status</th><th>Last run</th><th>Duration</th>"
                f"<th>Next run</th></tr>{body}</table>", unsafe_allow_html=True)
