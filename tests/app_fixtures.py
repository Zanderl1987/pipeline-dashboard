"""A small, realistic Snapshot for app tests: the 12-08 Schwab outage across three jobs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from pipedash.app.data import build_snapshot
from pipedash.registry import load_jobs

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 8, 18, 0, tzinfo=UTC)


def _run(job_id, at, status, cause=None, finished=None, source="summary_log", **counts):
    return {"job_id": job_id, "started_at": at.isoformat(),
            "finished_at": finished.isoformat() if finished else None, "status": status, "cause": cause,
            "source": source, **{k: counts.get(k) for k in ("n_pass", "n_fail", "n_skip", "n_warn", "n_no_data")}}


def rows(pc_seen=NOW - timedelta(minutes=3), cloud_seen=NOW - timedelta(minutes=20)):
    runs = []
    for d in (6, 7, 8):
        day = datetime(2026, 12, d, tzinfo=UTC)
        runs.append(_run("universe_prices", day, "failed", "SCHWAB_AUTH"))
        runs.append(_run("daily_accumulators", day.replace(hour=13), "partial", "SCHWAB_AUTH", n_pass=4, n_fail=4))
        runs.append(_run("daily_pipelines", day.replace(hour=7), "partial", "SCHWAB_AUTH", n_pass=96, n_fail=7,
                         finished=day.replace(hour=12)))
        runs.append(_run("transcript_pull", day.replace(hour=14, minute=30), "ok"))
    runs.append(_run("av_earnings_pacing", NOW.replace(hour=14, minute=45), "ok",
                     finished=NOW.replace(hour=14, minute=49)))
    return {
        "job_runs": runs,
        "heartbeats": [{"collector": "pc", "last_seen": pc_seen.isoformat()},
                       {"collector": "cloud", "last_seen": cloud_seen.isoformat()}],
        "collector_gaps": [],
        "credentials": [{"name": "schwab", "issued": "2026-11-20T21:19:00+00:00",
                         "expires": "2026-11-27T21:19:00+00:00"}],
        "quotas": [{"name": "alpha_vantage", "day": "2026-12-08", "used": 20, "budget": 20}],
        "table_snapshots": [],
        "model_metrics": [],
        "resources": [],
    }


def snap(**kw):
    return build_snapshot(rows(**kw), load_jobs(ROOT / "config" / "jobs.yaml"), NOW)
