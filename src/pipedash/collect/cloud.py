"""Cloud collector (GitHub Actions, every 30 min): Databricks runs, MLflow scores, GitHub Actions runs,
Hugging Face table scans and hand-run pipelines' publishes -> Supabase.

Databricks is used only through its REST API (control plane), so this never spends Databricks compute.
GitHub Actions logs are public: failures print the exception type only, never its message.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pipedash.causes import Cause, classify
from pipedash.collect.pc import run_row
from pipedash.model import JobRun
from pipedash.registry import Job

BACKFILL = timedelta(days=90)
OVERLAP = timedelta(days=1)
SKIP_STATES = {"PENDING", "QUEUED", "RUNNING", "TERMINATING", "BLOCKED", "WAITING_FOR_RETRY"}
GH_API = "https://api.github.com"


@dataclass
class Ctx:
    session: Any  # requests.Session with the Databricks token
    host: str  # https://<workspace>
    me: str  # Databricks user name, for MLflow experiment paths
    gh_session: Any = None
    hf_api: Any = None
    hf_fs: Any = None
    datasets: dict[str, str] = field(default_factory=dict)  # label -> repo


def _ms(ms: int | None) -> datetime | None:
    return datetime.fromtimestamp(ms / 1000, UTC) if ms else None


def _ts(s: str | None) -> datetime | None:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None


# ---------------------------------------------------------------- Databricks jobs

def fetch_dbx_runs(session, host: str, since_ms: int) -> dict:
    """All job runs since `since_ms`, across every job, in one paged list (not one call per job)."""
    params: dict[str, Any] = {"start_time_from": since_ms, "limit": 25}
    runs: list[dict] = []
    while True:
        r = session.get(f"{host}/api/2.1/jobs/runs/list", params=dict(params), timeout=60)
        r.raise_for_status()
        data = r.json()
        runs += data.get("runs", [])
        if not (data.get("has_more") and data.get("next_page_token")):
            return {"runs": runs}
        params["page_token"] = data["next_page_token"]


def dbx_runs_to_jobruns(payload: dict, job_ids: dict[int, str]) -> list[JobRun]:
    out = []
    for run in payload.get("runs", []):
        job_id = job_ids.get(run.get("job_id"))
        st = run.get("state", {})
        if job_id is None or st.get("life_cycle_state") in SKIP_STATES or not run.get("end_time"):
            continue
        result = st.get("result_state")
        if result == "SUCCESS":
            status, cause = "ok", None
        else:
            status = "failed"
            cause = Cause.TIMEOUT if result == "TIMEDOUT" else (classify(st.get("state_message", "")) or Cause.OTHER)
        out.append(JobRun(job_id, _ms(run["start_time"]), _ms(run.get("end_time")), status, cause=cause,
                          source="dbx"))
    return out


# ---------------------------------------------------------------- MLflow

def _metrics(run: dict) -> dict[str, float]:
    return {m["key"]: m["value"] for m in run.get("data", {}).get("metrics", [])}


def _search(session, host: str, name: str) -> list[dict]:
    r = session.get(f"{host}/api/2.0/mlflow/experiments/get-by-name", params={"experiment_name": name}, timeout=60)
    r.raise_for_status()
    exp_id = r.json()["experiment"]["experiment_id"]
    r = session.post(f"{host}/api/2.0/mlflow/runs/search", json={
        "experiment_ids": [exp_id], "max_results": 200, "order_by": ["attributes.start_time DESC"]}, timeout=60)
    r.raise_for_status()
    return r.json().get("runs", [])


def _row(model: str, run: dict, metric: str, value: float | None, baseline: float | None) -> dict:
    return {"model": model, "run_id": run["info"]["run_id"], "run_at": _ms(run["info"]["start_time"]).isoformat(),
            "metric": metric, "value": value, "baseline": baseline}


def _batches(runs: list[dict], gap_ms: int = 10 * 60 * 1000) -> list[list[dict]]:
    """Group runs logged by one notebook execution (start times within 10 minutes)."""
    out: list[list[dict]] = []
    for r in sorted(runs, key=lambda x: x["info"]["start_time"]):
        if out and r["info"]["start_time"] - out[-1][-1]["info"]["start_time"] <= gap_ms:
            out[-1].append(r)
        else:
            out.append([r])
    return out


def mlflow_metrics(session, host: str, models_cfg: list[dict], me: str) -> list[dict]:
    cache: dict[str, list[dict]] = {}
    rows: list[dict] = []
    for m in models_cfg:
        name = m["experiment"].replace("{me}", me)
        if name not in cache:
            cache[name] = _search(session, host, name)
        runs = cache[name]
        if m.get("run_name"):
            runs = [r for r in runs if r["info"].get("run_name") == m["run_name"]]
        if m["kind"] == "estimates":
            for r in runs:
                mt = _metrics(r)
                rows += [_row(m["id"], r, f"{r['info']['run_name']}:{f}", mt[f], None) for f in m["fields"] if f in mt]
        elif m.get("ratio"):
            num, den = m["ratio"]
            for r in runs:
                mt = _metrics(r)
                if num in mt and mt.get(den):
                    rows.append(_row(m["id"], r, f"{num}/{den}", mt[num] / mt[den], None))
                if m.get("second_metric") in mt:
                    rows.append(_row(m["id"], r, m["second_metric"], mt[m["second_metric"]], None))
        elif m.get("baseline_run"):
            pick = min if m["better"] == "lower" else max
            for batch in _batches(runs):
                base = [r for r in batch if r["info"].get("run_name") == m["baseline_run"]]
                rest = [r for r in batch if r not in base and m["metric"] in _metrics(r)]
                if base and rest:
                    best = pick(rest, key=lambda r: _metrics(r)[m["metric"]])
                    rows.append(_row(m["id"], best, m["metric"], _metrics(best)[m["metric"]],
                                     _metrics(base[0]).get(m["metric"])))
        else:
            for r in runs:
                mt = _metrics(r)
                if m["metric"] in mt:
                    rows.append(_row(m["id"], r, m["metric"], mt[m["metric"]], mt.get(m.get("baseline"))))
    return rows


# ---------------------------------------------------------------- GitHub Actions

# Workflows with a `gate` job that lets only the first run of a UTC day collect (they are also
# started by workflow_dispatch because GitHub runs their schedules hours late).
GATED_WORKFLOWS = frozenset({"shipping_collect", "fdp_cloud_collect", "universe_prices"})


def gh_runs_to_jobruns(runs: list[dict], jobs_for_run: Callable[[dict], list[dict]], job_id: str) -> list[JobRun]:
    out = []
    for run in runs:
        if run.get("status") != "completed":
            continue
        c = run.get("conclusion")
        if c == "success" and job_id in GATED_WORKFLOWS:
            jobs = jobs_for_run(run)
            if any(j.get("name") == "gate" for j in jobs) and all(
                    j.get("conclusion") == "skipped" for j in jobs if j.get("name") != "gate"):
                continue  # stopped at the daily gate: another run already collected today
            status, cause = "ok", None
        elif c == "success":
            status, cause = "ok", None
        elif c == "timed_out":
            status, cause = "failed", Cause.TIMEOUT
        elif c == "failure" and job_id == "shipping_collect":
            # collect.yml still publishes when only some collectors failed: that run is partial.
            steps = [s for j in jobs_for_run(run) for s in j.get("steps", [])]
            synced = any(s["name"] == "Sync to HuggingFace" and s.get("conclusion") == "success" for s in steps)
            status, cause = ("partial" if synced else "failed"), Cause.OTHER
        else:
            status, cause = "failed", Cause.OTHER
        out.append(JobRun(job_id, _ts(run["run_started_at"]), _ts(run.get("updated_at")), status, cause=cause,
                          source="gh"))
    return out


def fetch_gh_runs(session, repo: str, workflow: str, since: datetime) -> list[dict]:
    runs, page = [], 1
    while True:
        r = session.get(f"{GH_API}/repos/{repo}/actions/workflows/{workflow}/runs",
                        params={"created": f">={since:%Y-%m-%d}", "per_page": 100, "page": page}, timeout=60)
        r.raise_for_status()
        batch = r.json().get("workflow_runs", [])
        runs += batch
        if len(batch) < 100:
            return runs
        page += 1


# ---------------------------------------------------------------- sections

def _since(store, section: str, now: datetime) -> datetime:
    """From a day before this source was last read successfully (so an outage is filled in), at most 90 days."""
    rows = store.select("heartbeats", ["last_seen"], where={"collector": section})
    if not rows:
        return now - BACKFILL
    return max(now - BACKFILL, _ts(rows[0]["last_seen"]) - OVERLAP)


def _collect_dbx(store, jobs: list[Job], now: datetime, ctx: Ctx) -> None:
    ids = {int(j.source["job_id"]): j.id for j in jobs if j.runs_on == "databricks"}
    since = _since(store, "cloud:dbx", now)
    runs = dbx_runs_to_jobruns(fetch_dbx_runs(ctx.session, ctx.host, int(since.timestamp() * 1000)), ids)
    store.upsert("job_runs", [run_row(r) for r in runs])


def _collect_gh(store, jobs: list[Job], now: datetime, ctx: Ctx) -> None:
    since = _since(store, "cloud:gh", now)

    def jobs_for_run(run: dict) -> list[dict]:
        r = ctx.gh_session.get(run["jobs_url"], timeout=60)
        r.raise_for_status()
        return r.json().get("jobs", [])

    rows = []
    for j in (j for j in jobs if j.runs_on == "github"):
        runs = fetch_gh_runs(ctx.gh_session, j.source["repo"], j.source["workflow"], since)
        rows += [run_row(r) for r in gh_runs_to_jobruns(runs, jobs_for_run, j.id)]
    store.upsert("job_runs", rows)


def _collect_hf(store, jobs: list[Job], now: datetime, ctx: Ctx) -> None:
    from pipedash.hfscan import changed_datasets

    state = {r["dataset"]: r["last_commit"] for r in store.select("scan_state", ["dataset", "last_commit"])}
    repo_of = ctx.datasets
    changed = changed_datasets(ctx.hf_api, list(repo_of.values()),
                               {repo_of[d]: c for d, c in state.items() if d in repo_of})
    label_of = {v: k for k, v in repo_of.items()}
    scanned_at = {r["dataset"]: r["scanned_at"] for r in store.select("scan_state", ["dataset", "scanned_at"])}
    failed: list[Exception] = []
    for repo, sha in changed.items():
        try:  # one unreadable dataset must not hold back the others
            _scan_one(store, jobs, now, ctx, repo, label_of[repo], sha, scanned_at.get(label_of[repo]))
        except Exception as exc:  # noqa: BLE001
            failed.append(exc)
    if failed:
        raise failed[0]  # the section still fails, so the cloud:hf heartbeat shows it


def _scan_one(store, jobs: list[Job], now: datetime, ctx: Ctx, repo: str, label: str, sha: str,
              last_scan: str | None) -> None:
    from pipedash.hfscan import backfill_changes, scan_dataset, with_history

    if last_scan is None:
        store.upsert("table_changes", backfill_changes(ctx.hf_api, repo, label, now))
    hist: dict[str, list[datetime]] = {}
    for r in store.select("table_changes", ["table_path", "changed_at"], where={"dataset": label}):
        hist.setdefault(r["table_path"], []).append(_ts(r["changed_at"]))
    previous = [] if last_scan is None else store.select(
        "table_snapshots", ["table_path", "rows", "rows_lo", "rows_hi", "rows_n", "schema_hash"],
        where={"dataset": label, "scanned_at": last_scan})
    rows = scan_dataset(ctx.hf_api, ctx.hf_fs, repo, label, sha, now, hist)
    store.upsert("table_snapshots", with_history(rows, previous))
    store.upsert("table_changes", [{"dataset": label, "table_path": r["table_path"], "changed_at": r["last_changed"]}
                                   for r in rows if r.get("last_changed")])
    store.upsert("scan_state", [{"dataset": label, "last_commit": sha, "scanned_at": now.isoformat()}])
    for j in (j for j in jobs if j.runs_on == "manual" and j.source.get("hf_dataset") == repo):
        commits = ctx.hf_api.list_repo_commits(repo, repo_type="dataset")
        store.upsert("job_runs", [run_row(r) for r in manual_runs(j.id, commits, now)])


def manual_runs(job_id: str, commits: list, now: datetime) -> list[JobRun]:
    """A hand-run pipeline's publishes as ok runs: the last 90 days, and always the newest one."""
    ordered = sorted(commits, key=lambda c: c.created_at, reverse=True)
    keep = [c for i, c in enumerate(ordered) if i == 0 or c.created_at >= now - BACKFILL]
    return [JobRun(job_id, c.created_at.astimezone(UTC), None, "ok", source="hf") for c in keep]


def _collect_models(store, models_cfg: list[dict], now: datetime, ctx: Ctx) -> None:
    """Fetch MLflow only when a Databricks run finished since the last fetch."""
    polled = [_ts(r["measured_at"]) for r in store.select("resources", ["measured_at"],
                                                          where={"name": "mlflow_polled"})]
    last_poll = max(polled) if polled else None
    # A run that finished after the last poll started at most a day before it (these jobs take minutes).
    since = last_poll - OVERLAP if last_poll else None
    finished = [_ts(r["finished_at"]) for r in store.select("job_runs", ["finished_at"], since=since,
                                                            where={"source": "dbx"}) if r.get("finished_at")]
    if last_poll is not None and not any(f > last_poll for f in finished):
        return
    store.upsert("model_metrics", mlflow_metrics(ctx.session, ctx.host, models_cfg, ctx.me))
    store.upsert("resources", [{"name": "mlflow_polled", "measured_at": now.isoformat(), "value": 1,
                                "unit": "flag"}])


def _section(name: str, fn: Callable[[], None]) -> bool:
    try:
        fn()
        return True
    except Exception as exc:  # noqa: BLE001 - one broken source must not stop the others or the heartbeat
        print(f"[cloud collector] {name} failed: {type(exc).__name__}", file=sys.stderr)
        return False


def collect_cloud(store, jobs: list[Job], models_cfg: list[dict], now: datetime, ctx: Ctx | None) -> None:
    """Each source that was read successfully gets its own heartbeat ("cloud:dbx", ...), so one failing
    source shows as unknown on the page instead of hiding behind the collector's heartbeat."""
    parts: list[tuple[str, Callable[[], None]]] = [
        ("dbx", lambda: _collect_dbx(store, jobs, now, ctx)),
        ("gh", lambda: _collect_gh(store, jobs, now, ctx)),
        ("hf", lambda: _collect_hf(store, jobs, now, ctx)),
        ("mlflow", lambda: _collect_models(store, models_cfg, now, ctx)),
    ]
    for name, fn in parts:
        if _section(name, fn):
            store.heartbeat(f"cloud:{name}", now)
    store.heartbeat("cloud", now)


def main() -> None:
    """The Actions log is public: an unexpected failure prints its type only, never its message."""
    try:
        _main()
    except Exception as exc:  # noqa: BLE001
        print(f"[cloud collector] stopped: {type(exc).__name__}", file=sys.stderr)
        sys.exit(1)


def _main() -> None:
    from pathlib import Path

    import requests
    import yaml
    from huggingface_hub import HfApi, HfFileSystem

    from pipedash.registry import load_jobs, load_settings
    from pipedash.store import Store

    repo = Path(__file__).resolve().parents[3]
    settings = load_settings(repo / "config" / "settings.yaml")
    dbx = requests.Session()
    dbx.headers["Authorization"] = f"Bearer {os.environ['DATABRICKS_TOKEN']}"
    gh = requests.Session()
    gh.headers["Accept"] = "application/vnd.github+json"
    if os.environ.get("GITHUB_TOKEN"):
        gh.headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    token = os.environ.get("HF_TOKEN") or None
    host = os.environ["DATABRICKS_HOST"]
    ctx = Ctx(session=dbx, host=host if host.startswith("http") else f"https://{host}",
              me=os.environ["DATABRICKS_USER"], gh_session=gh, hf_api=HfApi(token=token),
              hf_fs=HfFileSystem(token=token), datasets=settings["hf_datasets"])
    models = yaml.safe_load((repo / "config" / "models.yaml").read_text(encoding="utf-8"))["models"]
    store = Store(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    collect_cloud(store, load_jobs(repo / "config" / "jobs.yaml"), models, datetime.now(UTC), ctx)


if __name__ == "__main__":
    main()
