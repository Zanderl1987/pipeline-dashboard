from datetime import date
from pathlib import Path

from pipedash.registry import load_jobs, load_settings

ROOT = Path(__file__).resolve().parents[1]
JOBS = ROOT / "config" / "jobs.yaml"


def test_load_jobs_has_20_jobs_with_unique_ids():
    jobs = load_jobs(JOBS)
    ids = [j.id for j in jobs]
    assert len(jobs) == 20
    assert len(set(ids)) == 20
    by = {}
    for j in jobs:
        by.setdefault(j.runs_on, 0)
        by[j.runs_on] += 1
    assert by == {"windows": 9, "github": 2, "databricks": 6, "manual": 2}


def test_every_windows_job_names_a_task_and_a_known_log():
    from pipedash.collect.pc import LOG_FILES

    for j in load_jobs(JOBS):
        if j.runs_on == "windows":
            assert j.source.get("task"), j.id
            for key in [j.source.get("log"), *j.source.get("extra_logs", [])]:
                assert key is None or key in LOG_FILES, (j.id, key)
    assert next(j for j in load_jobs(JOBS) if j.id == "explorer_scan").source.get("log") is None


def test_ack_parses_review_date():
    q = next(j for j in load_jobs(JOBS) if j.id == "pipeline_quality")
    ack = next(a for a in q.acks if a.metric == "no_data")
    assert ack.max_value == 37
    assert ack.review_by == date(2027, 3, 1)
    assert ack.reason


def test_extra_logs_become_their_own_ids():
    q = next(j for j in load_jobs(JOBS) if j.id == "pipeline_quality")
    assert q.source["extra_logs"] == ["coverage_audit", "depth_audit"]


def test_settings_has_local_tz_and_heartbeat_limits():
    s = load_settings(ROOT / "config" / "settings.yaml")
    assert s["local_tz"] == "America/New_York"
    assert s["heartbeat_minutes"] == {"pc": 15, "cloud": 75}


def test_no_local_paths_in_committed_config():
    for p in (ROOT / "config").glob("*"):
        text = p.read_text(encoding="utf-8")
        assert "C:\\" not in text and "C:/" not in text, p.name
        assert r"users\zande" not in text.lower() and "users/zande" not in text.lower(), p.name
