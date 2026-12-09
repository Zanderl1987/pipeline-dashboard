"""Load what the app shows. Reads Supabase with the anon key (SELECT only) through an explicit column list."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from pipedash.causes import Cause
from pipedash.model import JobRun
from pipedash.registry import Job

COLUMNS: dict[str, list[str]] = {
    "job_runs": ["job_id", "started_at", "finished_at", "status", "n_pass", "n_fail", "n_skip", "n_warn",
                 "n_no_data", "cause", "source"],
    "heartbeats": ["collector", "last_seen"],
    "collector_gaps": ["collector", "started", "ended"],
    "credentials": ["name", "issued", "expires"],
    "quotas": ["name", "day", "used", "budget"],
    "scan_state": ["dataset", "last_commit", "scanned_at"],
    "table_snapshots": ["dataset", "table_path", "scanned_at", "rows", "data_through", "last_changed",
                        "schema_hash", "size_mb", "status", "changes", "median_gap_days", "rows_lo", "rows_hi",
                        "rows_n", "schema_changed"],
    "model_metrics": ["model", "run_id", "run_at", "metric", "value", "baseline"],
    "resources": ["name", "measured_at", "value", "unit"],
}
HISTORY = timedelta(days=120)


def ts(s) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Snapshot:
    now: datetime
    jobs: list[Job]
    runs: list[JobRun]
    heartbeats: dict[str, datetime]
    gaps: list[tuple[datetime, datetime]]
    credentials: list[dict] = field(default_factory=list)
    quotas: list[dict] = field(default_factory=list)
    tables: list[dict] = field(default_factory=list)
    models: list[dict] = field(default_factory=list)
    resources: list[dict] = field(default_factory=list)


def to_run(r: dict) -> JobRun:
    return JobRun(r["job_id"], ts(r["started_at"]), ts(r.get("finished_at")), r["status"],
                  n_pass=r.get("n_pass"), n_fail=r.get("n_fail"), n_skip=r.get("n_skip"), n_warn=r.get("n_warn"),
                  n_no_data=r.get("n_no_data"), cause=Cause(r["cause"]) if r.get("cause") else None,
                  source=r.get("source", ""))


def build_snapshot(rows: dict[str, list[dict]], jobs: list[Job], now: datetime) -> Snapshot:
    """Typed snapshot from raw rows. When two sources report the same run, keep both; the newest wins on display.
    The same run from the same source (a stored GitHub run fetched again live) counts once: the later row wins."""
    runs = {(r.job_id, r.started_at, r.source): r for r in map(to_run, rows.get("job_runs", []))}
    return Snapshot(
        now=now,
        jobs=jobs,
        runs=sorted(runs.values(), key=lambda r: r.started_at),
        heartbeats={r["collector"]: ts(r["last_seen"]) for r in rows.get("heartbeats", [])},
        gaps=[(ts(r["started"]), ts(r["ended"])) for r in rows.get("collector_gaps", [])],
        credentials=[{**r, "issued": ts(r["issued"]), "expires": ts(r["expires"])}
                     for r in rows.get("credentials", [])],
        quotas=rows.get("quotas", []),
        tables=rows.get("table_snapshots", []),
        models=rows.get("model_metrics", []),
        resources=rows.get("resources", []),
    )


def load_rows(store, now: datetime) -> dict[str, list[dict]]:
    """Everything the pages need, with bounded history. Table snapshots: only each dataset's latest scan."""
    since = now - HISTORY
    out = {t: store.select(t, COLUMNS[t], since=since) for t in ("job_runs", "collector_gaps", "quotas",
                                                                  "model_metrics", "resources")}
    for t in ("heartbeats", "credentials", "scan_state"):
        out[t] = store.select(t, COLUMNS[t])
    out["table_snapshots"] = []
    for s in out["scan_state"]:
        out["table_snapshots"] += store.select("table_snapshots", COLUMNS["table_snapshots"],
                                               where={"dataset": s["dataset"], "scanned_at": s["scanned_at"]})
    return out


def live_github_runs(token: str | None, jobs: list[Job]) -> list[dict]:
    """The latest runs of the GitHub-hosted jobs, straight from GitHub (fresher than the 30-min collector)."""
    import requests

    from pipedash.collect.cloud import gh_runs_to_jobruns
    from pipedash.collect.pc import run_row

    s = requests.Session()
    s.headers["Accept"] = "application/vnd.github+json"
    if token:
        s.headers["Authorization"] = f"Bearer {token}"

    def jobs_for_run(run: dict) -> list[dict]:
        return s.get(run["jobs_url"], timeout=20).json().get("jobs", [])

    out = []
    for j in (j for j in jobs if j.runs_on == "github"):
        r = s.get(f"https://api.github.com/repos/{j.source['repo']}/actions/workflows/{j.source['workflow']}/runs",
                  params={"per_page": 5}, timeout=20)
        if r.status_code == 200:
            out += [run_row(x) for x in gh_runs_to_jobruns(r.json().get("workflow_runs", []), jobs_for_run, j.id)]
    return out
