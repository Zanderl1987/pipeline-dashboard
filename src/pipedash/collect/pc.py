"""PC collector: Task Scheduler + local run logs + credentials + quotas + disk -> Supabase.

Runs every 5 minutes on the PC. It re-reads whole logs each time and upserts, so it is idempotent and
also backfills history. Only counts, statuses and cause categories leave the machine.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import traceback
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from croniter import croniter

from pipedash.causes import Cause, classify
from pipedash.collect.parsers import parse_av_budget, parse_pull_log, parse_summary_log
from pipedash.collect.windows_tasks import OK_RESULTS, TaskInfo, TaskSource
from pipedash.model import JobRun
from pipedash.registry import Job

QR = "storage/quality_reports"
# Task results that mean Windows ended the job because the PC shut down or restarted mid-run
# (0x40010004, DBG_TERMINATE_PROCESS: seen 2026-12-07 and 2026-12-15 on the nightly run).
SHUTDOWN_RESULTS = {0x40010004}
# log key -> (local.yaml root key, path under that root, parser kind)
LOG_FILES: dict[str, tuple[str, str, str]] = {
    "daily_pipelines": ("fdp_root", f"{QR}/daily_pipelines_summary_log.txt", "summary"),
    "accumulators": ("fdp_root", f"{QR}/accumulators_summary_log.txt", "summary"),
    "universe_prices": ("fdp_root", f"{QR}/universe_prices_summary_log.txt", "summary"),
    "av_earnings_pacing": ("fdp_root", f"{QR}/av_earnings_pacing_summary_log.txt", "summary"),
    "fundamentals_hf": ("fdp_root", f"{QR}/fundamentals_hf_summary_log.txt", "summary"),
    "validate": ("fdp_root", f"{QR}/summary_log.txt", "summary"),
    "coverage_audit": ("fdp_root", f"{QR}/coverage_audit_summary_log.txt", "summary"),
    "depth_audit": ("fdp_root", f"{QR}/depth_audit_summary_log.txt", "summary"),
    "transcript_pull": ("transcript_root", "storage/pull_log.txt", "pull"),
}
PARSERS: dict[str, Callable[[str, str, ZoneInfo], list[JobRun]]] = {
    "summary": parse_summary_log,
    "pull": parse_pull_log,
}
STORAGE_PARTS = ("raw", "iceberg", "curated")
DEFAULT_TZ = ZoneInfo("America/New_York")
WORKFLOW_URL = "https://api.github.com/repos/Zanderl1987/pipeline-dashboard/actions/workflows/collect.yml/enable"


def _iso(d: datetime | None) -> str | None:
    return d.astimezone(UTC).isoformat() if d else None


def run_row(r: JobRun) -> dict:
    return {
        "job_id": r.job_id,
        "started_at": _iso(r.started_at),
        "finished_at": _iso(r.finished_at),
        "status": r.status,
        "n_pass": r.n_pass,
        "n_fail": r.n_fail,
        "n_skip": r.n_skip,
        "n_warn": r.n_warn,
        "n_no_data": r.n_no_data,
        "cause": r.cause.value if r.cause else None,
        "source": r.source,
    }


def _parse_ts(s: str) -> datetime:
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _align(job: Job, r: JobRun, tz: ZoneInfo, now: datetime) -> JobRun:
    """Move a date-only run (local midnight) to its scheduled time: the latest occurrence no later than
    the end of that local day, when it finished, or now. A log is dated by the day the run finished, so a
    late start (after the PC woke) can belong to the previous evening's schedule."""
    if not job.schedule:
        return r
    day = r.started_at.astimezone(tz).date()
    lo = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
    hi = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz).astimezone(UTC)
    cap = min(hi, now, r.finished_at or hi)
    prev = croniter(job.schedule, cap, day_or=False).get_prev(datetime)
    return replace(r, started_at=prev) if prev >= lo - timedelta(hours=12) else r


def _finished_at(root: Path, key: str, r: JobRun, tz: ZoneInfo) -> datetime | None:
    day = r.started_at.astimezone(tz).date()
    f = root / QR / f"{key}_{day.isoformat()}.txt"  # reports carry the same date as their log line
    if not f.exists():
        return None
    done = datetime.fromtimestamp(f.stat().st_mtime, UTC)
    return done if done >= r.started_at else None


def _log_runs(job: Job, key: str, local: dict, tz: ZoneInfo, now: datetime) -> list[JobRun]:
    root_key, rel, kind = LOG_FILES[key]
    root = Path(local[root_key])
    f = root / rel
    if not f.exists():
        return []
    job_id = job.id if key == job.source.get("log") else f"{job.id}:{key}"
    runs = PARSERS[kind](f.read_text(encoding="utf-8", errors="replace"), job_id, tz)
    if kind == "summary":
        runs = [replace(r, finished_at=_finished_at(root, key, r, tz)) for r in runs]
        taken: set[datetime] = set()
        aligned = []
        for r in sorted(runs, key=lambda x: x.started_at):
            a = _align(job, r, tz, now)
            # A rerun the morning after a failure aligns to the same slot as that failure: keep it on its own day.
            aligned.append(r if a.started_at in taken else a)
            taken.add(aligned[-1].started_at)
        runs = aligned
    return runs


def _task_run(job: Job, info: TaskInfo | None, log_runs: list[JobRun]) -> JobRun | None:
    """A run from Task Scheduler, when the logs don't already cover it."""
    if info is None or info.last_run is None or info.last_result in (267009, 267011):
        return None
    ok = info.last_result in OK_RESULTS
    if log_runs:
        if ok or any(abs(r.started_at - info.last_run) <= timedelta(hours=18) for r in log_runs):
            return None
    if ok:
        cause = None
    elif info.last_result in SHUTDOWN_RESULTS:
        cause = Cause.PC_OFF
    else:
        cause = classify(f"{info.last_result:#x} failed") or Cause.OTHER
    return JobRun(job.id, info.last_run, None, "ok" if ok else "failed", cause=cause, source="task_scheduler")


def _credentials(local: dict) -> list[dict]:
    p = local.get("schwab_token_path")
    if not p or not Path(p).exists():
        return []
    con = sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT refresh_token_issued FROM schwabdev").fetchone()
    finally:
        con.close()
    if not row or not row[0]:
        return []
    issued = _parse_ts(row[0])
    return [{"name": "schwab", "issued": _iso(issued), "expires": _iso(issued + timedelta(days=7))}]


def _folder_gb(p: Path) -> float:
    total = 0
    for dirpath, _, files in os.walk(p):
        for name in files:
            try:
                total += os.stat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total / 1e9


def _resources(store, local: dict, now: datetime) -> list[dict]:
    out = []
    storage = (local.get("disk_paths") or {}).get("fdp_storage")
    if not storage or not Path(storage).exists():
        return out
    if not store.select("resources", ["name"], since=now - timedelta(minutes=55), where={"name": "disk_free_gb"}):
        out.append({"name": "disk_free_gb", "measured_at": _iso(now),  # hourly: keeps the app's load small
                    "value": round(shutil.disk_usage(storage).free / 1e9, 2), "unit": "GB"})
    midnight = datetime.combine(now.astimezone(UTC).date(), time(0), tzinfo=UTC)
    if not store.select("resources", ["name"], since=midnight, where={"name": "fdp_storage_raw_gb"}):
        for part in STORAGE_PARTS:
            p = Path(storage) / part
            if p.exists():
                out.append({"name": f"fdp_storage_{part}_gb", "measured_at": _iso(now),
                            "value": round(_folder_gb(p), 3), "unit": "GB"})
    return out


def _record_gap(store, now: datetime, limit_minutes: int) -> None:
    rows = store.select("heartbeats", ["collector", "last_seen"], where={"collector": "pc"})
    if rows:
        last = _parse_ts(rows[0]["last_seen"])
        if now - last > timedelta(minutes=limit_minutes):
            store.upsert("collector_gaps", [{"collector": "pc", "started": _iso(last), "ended": _iso(now)}])


def maybe_reenable_workflow(store, now: datetime, token: str | None) -> None:
    """GitHub disables scheduled workflows in public repos after 60 days without activity: re-enable weekly."""
    if not token:
        return
    if store.select("resources", ["name"], since=now - timedelta(days=7), where={"name": "workflow_reenabled"}):
        return
    import requests

    resp = requests.put(WORKFLOW_URL, headers={"Authorization": f"Bearer {token}",
                                               "Accept": "application/vnd.github+json"}, timeout=30)
    if resp.status_code in (204, 200):
        row = {"name": "workflow_reenabled", "measured_at": _iso(now), "value": 1, "unit": "flag"}
        store.upsert("resources", [row])


def _section(name: str, fn: Callable[[], None]) -> bool:
    """Run one part of the collection; a failure is reported locally (type only) and the rest goes on."""
    try:
        fn()
        return True
    except Exception as exc:  # noqa: BLE001 - one broken source must not stop the heartbeat
        print(f"[pc collector] {name} failed: {type(exc).__name__}", file=sys.stderr)
        if os.environ.get("PIPEDASH_DEBUG"):
            traceback.print_exc()
        return False


def collect_pc(
    store,
    jobs: list[Job],
    local: dict,
    tasks: TaskSource,
    now: datetime,
    local_tz: ZoneInfo = DEFAULT_TZ,
    github_token: str | None = None,
    heartbeat_limit_minutes: int = 15,
) -> None:
    _section("gap", lambda: _record_gap(store, now, heartbeat_limit_minutes))

    def runs() -> None:
        win = [j for j in jobs if j.runs_on == "windows"]
        infos = {i.name: i for i in tasks.read([j.source["task"] for j in win])}
        rows: list[dict] = []
        for job in win:
            own = _log_runs(job, job.source["log"], local, local_tz, now) if job.source.get("log") else []
            for extra in job.source.get("extra_logs", []):
                rows += [run_row(r) for r in _log_runs(job, extra, local, local_tz, now)]
            t = _task_run(job, infos.get(job.source["task"]), own)
            rows += [run_row(r) for r in own + ([t] if t else [])]
        store.upsert("job_runs", rows)

    def quota() -> None:
        f = Path(local["fdp_root"]) / LOG_FILES["av_earnings_pacing"][1]
        if f.exists() and (b := parse_av_budget(f.read_text(encoding="utf-8", errors="replace"))):
            store.upsert("quotas", [{"name": "alpha_vantage", "day": b[0].isoformat(), "used": b[1], "budget": b[2]}])

    if _section("runs", runs):
        store.heartbeat("pc:runs", now)  # its own heartbeat: a failing log read shows as unknown, not ok
    _section("credentials", lambda: store.upsert("credentials", _credentials(local)))
    _section("quota", quota)
    _section("resources", lambda: store.upsert("resources", _resources(store, local, now)))
    _section("workflow", lambda: maybe_reenable_workflow(store, now, github_token))
    store.heartbeat("pc", now)


def main() -> None:
    import yaml
    from dotenv import load_dotenv

    from pipedash.collect.windows_tasks import WindowsTaskSource
    from pipedash.registry import load_jobs, load_settings
    from pipedash.store import Store

    repo = Path(__file__).resolve().parents[3]
    load_dotenv(repo / ".env")
    settings = load_settings(repo / "config" / "settings.yaml")
    local = yaml.safe_load((repo / "local.yaml").read_text(encoding="utf-8"))
    store = Store(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    collect_pc(
        store,
        load_jobs(repo / "config" / "jobs.yaml"),
        local,
        WindowsTaskSource(),
        datetime.now(UTC),
        local_tz=ZoneInfo(settings["local_tz"]),
        github_token=os.environ.get("GITHUB_TOKEN"),
        heartbeat_limit_minutes=settings["heartbeat_minutes"]["pc"],
    )


if __name__ == "__main__":
    main()
