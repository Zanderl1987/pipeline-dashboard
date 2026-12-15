import shutil
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fakes import FakeStore, FakeTasks

from pipedash.collect.pc import collect_pc
from pipedash.collect.windows_tasks import TaskInfo
from pipedash.registry import load_jobs

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures"
TZ = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 8, 18, 0, tzinfo=UTC)
# universe_prices moved from a PC task to GitHub Actions on 2026-12-14. Its old PC definition, an
# evening task whose runs cross midnight UTC, is the case several tests here cover, so they keep it.
JOBS = [
    replace(j, runs_on="windows", schedule="0 0 * * *", expected_minutes=270,
            source={"task": "SchwabUniverseIncrementalPrices", "log": "universe_prices"})
    if j.id == "universe_prices" else j
    for j in load_jobs(ROOT / "config" / "jobs.yaml")
]


def make_local(tmp_path, issued="2026-11-20T21:19:00+00:00"):
    q = tmp_path / "fdp" / "storage" / "quality_reports"
    q.mkdir(parents=True)
    for f in FX.glob("*_summary_log.txt"):
        name = "summary_log.txt" if f.name == "validate_summary_log.txt" else f.name
        shutil.copy(f, q / name)
    shutil.copy(FX / "task_watchdog_log.txt", q / "task_watchdog_log.txt")
    (q / "daily_pipelines_2026-12-08.txt").write_text("report", encoding="utf-8")
    t = tmp_path / "est" / "storage"
    t.mkdir(parents=True)
    shutil.copy(FX / "pull_log.txt", t / "pull_log.txt")
    for sub in ("raw", "iceberg", "curated"):
        (tmp_path / "fdp" / "storage" / sub).mkdir()
        (tmp_path / "fdp" / "storage" / sub / "x.bin").write_bytes(b"0" * 1000)
    tok = tmp_path / "tokens.db"
    con = sqlite3.connect(tok)
    con.execute("CREATE TABLE schwabdev (refresh_token_issued TEXT)")
    con.execute("INSERT INTO schwabdev VALUES (?)", (issued,))
    con.commit()
    con.close()
    return {
        "fdp_root": str(tmp_path / "fdp"),
        "transcript_root": str(tmp_path / "est"),
        "schwab_token_path": str(tok),
        "disk_paths": {"fdp_storage": str(tmp_path / "fdp" / "storage")},
    }


def tasks(**results):
    base = {"ClaudeAuto-DailyPipelines": (datetime(2026, 12, 8, 7, 0, tzinfo=UTC), 0)}
    infos = [TaskInfo(n, at, rc, None) for n, (at, rc) in base.items()]
    infos += [TaskInfo(n, at, rc, None) for n, (at, rc) in results.items()]
    return FakeTasks(infos)


def test_collect_pc_with_fake_store_and_fake_tasks(tmp_path):
    store = FakeStore()
    collect_pc(store, JOBS, make_local(tmp_path), tasks(), NOW, local_tz=TZ)
    runs = store.rows("job_runs")
    assert len(runs) > 50
    by = {(r["job_id"], r["started_at"]): r for r in runs}
    dp = by[("daily_pipelines", "2026-12-08T07:00:00+00:00")]  # aligned to the 07:00 UTC schedule
    assert (dp["status"], dp["n_fail"], dp["cause"]) == ("partial", 7, "OTHER")
    assert dp["finished_at"] is not None  # from the report file's modified time
    # dated 12-08 by the day it finished; scheduled 19:00 local 12-07 = 00:00 UTC 12-08, never in the future
    uni = by[("universe_prices", "2026-12-08T00:00:00+00:00")]
    assert (uni["status"], uni["cause"]) == ("failed", "SCHWAB_AUTH")
    assert any(r["job_id"] == "pipeline_quality:depth_audit" for r in runs)
    assert any(r["job_id"] == "transcript_pull" for r in runs)
    assert "pc" in {r["collector"] for r in store.rows("heartbeats")}


def test_rows_hold_only_allowlisted_fields(tmp_path):
    store = FakeStore()
    collect_pc(store, JOBS, make_local(tmp_path), tasks(), NOW, local_tz=TZ)
    for table, rows in store.tables.items():
        for r in rows.values():
            for v in r.values():
                assert "zande" not in str(v).lower() and str(tmp_path) not in str(v), (table, v)


def test_task_crash_without_log_line_is_failed(tmp_path):
    store = FakeStore()
    crashed = {"ClaudeAuto-PipelineExplorerScan": (datetime(2026, 12, 8, 16, 30, tzinfo=UTC), 2147946720)}
    collect_pc(store, JOBS, make_local(tmp_path), tasks(**crashed), NOW, local_tz=TZ)
    r = [x for x in store.rows("job_runs") if x["job_id"] == "explorer_scan"]
    assert [(x["status"], x["source"], x["cause"]) for x in r] == [("failed", "task_scheduler", "OTHER")]


def test_task_killed_by_shutdown_is_pc_off(tmp_path):
    # 0x40010004: Windows ended the process because the PC shut down mid-run (2026-12-07, 2026-12-15).
    store = FakeStore()
    killed = {"ClaudeAuto-PipelineExplorerScan": (datetime(2026, 12, 8, 16, 30, tzinfo=UTC), 0x40010004)}
    collect_pc(store, JOBS, make_local(tmp_path), tasks(**killed), NOW, local_tz=TZ)
    r = [x for x in store.rows("job_runs") if x["job_id"] == "explorer_scan"]
    assert [(x["status"], x["source"], x["cause"]) for x in r] == [("failed", "task_scheduler", "PC_OFF")]


def test_task_ok_without_log_is_ok_run(tmp_path):
    store = FakeStore()
    ok = {"ClaudeAuto-PipelineExplorerScan": (datetime(2026, 12, 8, 16, 30, tzinfo=UTC), 0)}
    collect_pc(store, JOBS, make_local(tmp_path), tasks(**ok), NOW, local_tz=TZ)
    r = [x for x in store.rows("job_runs") if x["job_id"] == "explorer_scan"]
    assert [x["status"] for x in r] == ["ok"]


def test_token_store_read_only_and_expiry_is_issued_plus_7d(tmp_path):
    store = FakeStore()
    local = make_local(tmp_path)
    before = Path(local["schwab_token_path"]).read_bytes()
    collect_pc(store, JOBS, local, tasks(), NOW, local_tz=TZ)
    [c] = store.rows("credentials")
    assert c["name"] == "schwab"
    assert c["issued"] == "2026-11-20T21:19:00+00:00"
    assert c["expires"] == "2026-11-27T21:19:00+00:00"
    assert Path(local["schwab_token_path"]).read_bytes() == before


def test_quota_disk_and_daily_storage_sizes(tmp_path):
    store = FakeStore()
    collect_pc(store, JOBS, make_local(tmp_path), tasks(), NOW, local_tz=TZ)
    [q] = store.rows("quotas")
    assert (q["name"], q["day"], q["used"], q["budget"]) == ("alpha_vantage", "2026-12-08", 20, 20)
    names = {r["name"] for r in store.rows("resources")}
    assert {"disk_free_gb", "fdp_storage_raw_gb", "fdp_storage_iceberg_gb", "fdp_storage_curated_gb"} <= names
    n = len(store.rows("resources"))
    collect_pc(store, JOBS, make_local(tmp_path / "again"), tasks(), NOW + timedelta(minutes=5), local_tz=TZ)
    sizes = [r for r in store.rows("resources") if r["name"].startswith("fdp_storage_")]
    assert len(sizes) == 3  # once per UTC day
    assert len(store.rows("resources")) == n  # disk free is read hourly, not every 5 minutes
    collect_pc(store, JOBS, make_local(tmp_path / "later"), tasks(), NOW + timedelta(minutes=61), local_tz=TZ)
    assert len(store.rows("resources")) == n + 1


def test_gap_recorded_when_pc_was_silent(tmp_path):
    store = FakeStore()
    store.heartbeat("pc", NOW - timedelta(hours=10))
    collect_pc(store, JOBS, make_local(tmp_path), tasks(), NOW, local_tz=TZ)
    [g] = store.rows("collector_gaps")
    started = (NOW - timedelta(hours=10)).isoformat()
    assert (g["collector"], g["started"], g["ended"]) == ("pc", started, NOW.isoformat())


def test_missing_token_store_is_skipped(tmp_path):
    store = FakeStore()
    local = make_local(tmp_path)
    Path(local["schwab_token_path"]).unlink()
    collect_pc(store, JOBS, local, tasks(), NOW, local_tz=TZ)
    assert store.rows("credentials") == []
    assert store.rows("heartbeats")


def test_runs_never_start_in_the_future(tmp_path):
    store = FakeStore()
    collect_pc(store, JOBS, make_local(tmp_path), tasks(), NOW, local_tz=TZ)
    assert max(r["started_at"] for r in store.rows("job_runs")) <= NOW.isoformat()


def test_late_run_aligned_to_schedule_before_it_finished(tmp_path):
    import os

    local = make_local(tmp_path)
    q = Path(local["fdp_root"]) / "storage" / "quality_reports"
    f = q / "universe_prices_2026-12-05.txt"
    f.write_text("report", encoding="utf-8")
    done = datetime(2026, 12, 5, 5, 10, tzinfo=UTC).timestamp()  # 00:10 local 12-05, after a late start
    os.utime(f, (done, done))
    log = "2026-12-05 | FAIL | SCHWAB RE-AUTH REQUIRED\n"
    (q / "universe_prices_summary_log.txt").write_text(log, encoding="utf-8")
    store = FakeStore()
    collect_pc(store, JOBS, local, tasks(), NOW, local_tz=TZ)
    [r] = [x for x in store.rows("job_runs") if x["job_id"] == "universe_prices"]
    assert r["started_at"] == "2026-12-05T00:00:00+00:00"


def test_watchdog_log_lines_are_not_runs(tmp_path):
    # The watchdog logs only when its problem list changes, so gaps between lines are not missed runs.
    store = FakeStore()
    hourly = {"ClaudeAuto-TaskWatchdog": (datetime(2026, 12, 8, 11, 20, tzinfo=UTC), 0)}
    collect_pc(store, JOBS, make_local(tmp_path), tasks(**hourly), NOW, local_tz=TZ)
    wd = [r for r in store.rows("job_runs") if r["job_id"] == "task_watchdog"]
    assert wd and {r["source"] for r in wd} == {"task_scheduler"}


def test_morning_rerun_after_failed_evening_keeps_both_runs(tmp_path):
    # 12-07 19:00 local run failed; a hand rerun at 12-08 ~09:00 succeeded. Both lines would align to the
    # same scheduled slot: one upsert batch with a repeated key is rejected by Postgres.
    local = make_local(tmp_path)
    q = Path(local["fdp_root"]) / "storage" / "quality_reports"
    log = "2026-12-07 | FAIL | SCHWAB RE-AUTH REQUIRED\n2026-12-08 | OK | 5 PASS\n"
    (q / "universe_prices_summary_log.txt").write_text(log, encoding="utf-8")
    store = FakeStore()
    collect_pc(store, JOBS, local, tasks(), datetime(2026, 12, 8, 15, 0, tzinfo=UTC), local_tz=TZ)
    got = sorted((r["started_at"], r["status"]) for r in store.rows("job_runs") if r["job_id"] == "universe_prices")
    assert got == [("2026-12-08T00:00:00+00:00", "failed"), ("2026-12-08T05:00:00+00:00", "ok")]


def test_failing_runs_section_has_no_fresh_section_heartbeat(tmp_path):
    store = FakeStore()
    local = make_local(tmp_path)
    collect_pc(store, JOBS, local, tasks(), NOW, local_tz=TZ)
    assert {r["collector"] for r in store.rows("heartbeats")} >= {"pc", "pc:runs"}
    store2 = FakeStore()
    collect_pc(store2, JOBS, {**local, "fdp_root": 123}, tasks(), NOW, local_tz=TZ)  # runs section crashes
    assert "pc:runs" not in {r["collector"] for r in store2.rows("heartbeats")}
