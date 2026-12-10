"""App entry: load the snapshot (cached 5 min), show a plain banner if the store is unreachable."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st

from pipedash.app.data import Snapshot
from pipedash.app.theme import GLOBAL_CSS
from pipedash.registry import SETTINGS

BANNER = "Data store unreachable since page load; showing nothing rather than old data."
REFRESH_SECONDS: int = SETTINGS["refresh_seconds"]
ROOT = Path(__file__).resolve().parents[3]


def _clock() -> datetime:
    return datetime.now(UTC)


@st.cache_data(ttl=REFRESH_SECONDS, show_spinner=False)
def _cached_snapshot() -> Snapshot:
    from pipedash.app.data import build_snapshot, live_github_runs, load_rows
    from pipedash.registry import load_jobs
    from pipedash.store import Store

    now = datetime.now(UTC)
    jobs = load_jobs(ROOT / "config" / "jobs.yaml")
    rows = load_rows(Store(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_ANON_KEY"]), now)
    try:
        rows["job_runs"] += live_github_runs(st.secrets.get("GITHUB_READ_TOKEN"), jobs)
    except Exception:  # noqa: BLE001 - live GitHub is a bonus; the stored runs still show
        pass
    return build_snapshot(rows, jobs, now)


def _pages(load: Callable[[], Snapshot]):
    from pipedash.app.pages import data, health, limits, models, reliability

    def page(render, name):
        def body():
            @st.fragment(run_every=REFRESH_SECONDS)
            def inner():
                st.html(GLOBAL_CSS)
                try:
                    snap = load()
                except Exception:  # noqa: BLE001
                    st.error(BANNER)
                    return
                render(snap, _clock())  # ages count from now, not from the cache fill

            inner()

        body.__name__ = name
        return body

    return [st.Page(page(health.render, "health"), title="Health", url_path="health", default=True),
            st.Page(page(data.render, "data"), title="Data", url_path="data"),
            st.Page(page(models.render, "models"), title="Models", url_path="models"),
            st.Page(page(reliability.render, "reliability"), title="Reliability", url_path="reliability"),
            st.Page(page(limits.render, "limits"), title="Limits", url_path="limits")]


def run(load: Callable[[], Snapshot] | None = None) -> None:
    st.set_page_config(page_title="Pipeline health", layout="wide")
    load = load or _cached_snapshot
    try:
        load()
    except Exception:  # noqa: BLE001 - never show a traceback on the public page
        st.error(BANNER)
        return
    st.navigation(_pages(load)).run()
