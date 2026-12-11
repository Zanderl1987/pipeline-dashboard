import json
from datetime import UTC, datetime
from pathlib import Path

from fakes import FakeStore

from pipedash.causes import Cause
from pipedash.collect import cloud
from pipedash.collect.cloud import (
    collect_cloud,
    dbx_runs_to_jobruns,
    fetch_dbx_runs,
    gh_runs_to_jobruns,
    mlflow_metrics,
)
from pipedash.registry import load_jobs

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures"
JOBS = load_jobs(ROOT / "config" / "jobs.yaml")
JOB_IDS = {j.source["job_id"]: j.id for j in JOBS if j.runs_on == "databricks"}
NOW = datetime(2026, 12, 8, 18, tzinfo=UTC)


class Resp:
    def __init__(self, data, code=200):
        self.data, self.status_code = data, code

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        for key, fn in self.routes.items():
            if key in url:
                return Resp(fn(url, params or {}))
        return Resp({}, 404)

    def post(self, url, json=None, headers=None, timeout=None):
        return self.get(url, params=json)


def test_dbx_success_and_failed():
    runs = dbx_runs_to_jobruns(json.loads((FX / "dbx_runs.json").read_text()), JOB_IDS)
    got = {r.job_id: (r.status, r.cause) for r in runs}
    assert got == {"dbx_consumer_goods": ("ok", None), "dbx_ctgov": ("failed", Cause.OTHER),
                   "dbx_shipping": ("failed", Cause.TIMEOUT)}
    ok = next(r for r in runs if r.job_id == "dbx_consumer_goods")
    assert (ok.finished_at - ok.started_at).total_seconds() == 540
    assert all(r.source == "dbx" for r in runs)


def test_dbx_single_list_call_not_per_job():
    pages = [{"runs": [{"job_id": 1}], "has_more": True, "next_page_token": "p2"}, {"runs": [{"job_id": 2}]}]
    s = FakeSession({"/jobs/runs/list": lambda u, p: pages[1] if p.get("page_token") else pages[0]})
    out = fetch_dbx_runs(s, "https://h", 123)
    assert [r["job_id"] for r in out["runs"]] == [1, 2]
    assert len(s.calls) == 2 and all("job_id" not in (p or {}) for _, p in s.calls)
    assert s.calls[0][1]["start_time_from"] == 123


def _mlflow_session():
    data = json.loads((FX / "mlflow_runs.json").read_text())
    names = {f"e{i}": n for i, n in enumerate(data)}

    def get_exp(u, p):
        name = p["experiment_name"].replace("me@example.com", "{me}")
        return {"experiment": {"experiment_id": next(k for k, v in names.items() if v == name)}}

    def search(u, p):
        return {"runs": data[names[p["experiment_ids"][0]]]}

    return FakeSession({"experiments/get-by-name": get_exp, "runs/search": search})


def test_mlflow_scorecard_rows():
    cfg = __import__("yaml").safe_load((ROOT / "config" / "models.yaml").read_text())["models"]
    rows = mlflow_metrics(_mlflow_session(), "https://h", cfg, "me@example.com")
    by = {(r["model"], r["metric"]): r for r in rows}
    assert (by[("shipping_weekly_forecast", "test_model_mae_all")]["value"],
            by[("shipping_weekly_forecast", "test_model_mae_all")]["baseline"]) == (0.109, 0.1)
    assert by[("shipping_chokepoint_flag", "real_drops_flagged/real_drops")]["value"] == 0.75
    assert by[("shipping_chokepoint_flag", "false_flag_rate")]["value"] == 0.0296
    assert (by[("ctgov_trial_stopping", "test_average_precision")]["baseline"]) == 0.166
    fdp = by[("fdp_spy_vol", "oos_rmse")]
    assert (fdp["value"], fdp["baseline"], fdp["run_id"]) == (8.44, 9.617, "f3")
    assert by[("consumer_goods_passthrough", "area_R30:r2")]["value"] == 0.743
    assert ("consumer_goods_passthrough", "area_R30:ect_1") not in by
    assert all("me@example.com" not in json.dumps(r) for r in rows)


def _gh_jobs(run):
    sync = "success" if run["id"] == 12 else "skipped"
    return [{"steps": [{"name": "Collect data", "conclusion": "failure"},
                       {"name": "Sync to HuggingFace", "conclusion": sync}]}]


def test_shipping_partial_when_sync_step_succeeded():
    runs = json.loads((FX / "gh_runs.json").read_text())["workflow_runs"]
    got = {r.started_at.day: (r.status, r.cause) for r in gh_runs_to_jobruns(runs, _gh_jobs, "shipping_collect")}
    assert got == {7: ("ok", None), 6: ("partial", Cause.OTHER), 5: ("failed", Cause.OTHER),
                   4: ("failed", Cause.TIMEOUT)}


def test_warning_workflow_failure_is_failed_without_step_lookup():
    runs = json.loads((FX / "gh_runs.json").read_text())["workflow_runs"]
    called = []
    out = gh_runs_to_jobruns(runs, lambda r: called.append(r) or [], "shipping_warning")
    assert {r.started_at.day: r.status for r in out}[6] == "failed" and called == []


def test_one_source_failure_does_not_stop_heartbeat(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(cloud, "_collect_dbx", boom)
    monkeypatch.setattr(cloud, "_collect_gh", lambda *a, **k: None)
    monkeypatch.setattr(cloud, "_collect_hf", lambda *a, **k: None)
    monkeypatch.setattr(cloud, "_collect_models", lambda *a, **k: None)
    store = FakeStore()
    collect_cloud(store, JOBS, [], NOW, ctx=None)
    assert "cloud" in {r["collector"] for r in store.rows("heartbeats")}


def test_mlflow_skipped_when_no_new_run(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud, "mlflow_metrics", lambda *a, **k: calls.append(1) or [])
    store = FakeStore()
    store.upsert("resources", [{"name": "mlflow_polled", "measured_at": "2026-12-08T17:00:00+00:00",
                                "value": 1, "unit": "flag"}])
    store.upsert("job_runs", [{"job_id": "dbx_monitor", "started_at": "2026-12-08T16:00:00+00:00",
                               "finished_at": "2026-12-08T16:06:00+00:00", "status": "ok", "source": "dbx"}])
    cloud._collect_models(store, [], NOW, ctx=cloud.Ctx(session=None, host="h", me="m"))
    assert calls == []
    store.upsert("job_runs", [{"job_id": "dbx_monitor", "started_at": "2026-12-08T17:10:00+00:00",
                               "finished_at": "2026-12-08T17:16:00+00:00", "status": "ok", "source": "dbx"}])
    cloud._collect_models(store, [], NOW, ctx=cloud.Ctx(session=None, host="h", me="m"))
    assert calls == [1]


def test_manual_job_keeps_newest_publish_even_when_old():
    from types import SimpleNamespace as NS

    from pipedash.collect.cloud import manual_runs

    old = [NS(created_at=datetime(2026, 8, 26, tzinfo=UTC)), NS(created_at=datetime(2026, 8, 15, tzinfo=UTC))]
    runs = manual_runs("freight_rail_manual", old, NOW)
    assert [r.started_at for r in runs] == [datetime(2026, 8, 26, tzinfo=UTC)]
    recent = [NS(created_at=datetime(2026, 12, 5, tzinfo=UTC)), NS(created_at=datetime(2026, 11, 1, tzinfo=UTC))]
    assert len(manual_runs("x", recent, NOW)) == 2
    assert all(r.source == "hf" and r.status == "ok" for r in manual_runs("x", recent, NOW))


def _snap_row(at, rows, schema, path="t.parquet"):
    return {"dataset": "fdp", "table_path": path, "scanned_at": at.isoformat(), "rows": rows,
            "data_through": None, "last_changed": at.isoformat(), "schema_hash": schema, "size_mb": 1.0,
            "status": "on schedule", "changes": 3, "median_gap_days": 1.0}


def test_hf_rescan_records_row_range_and_schema_change(monkeypatch):
    from datetime import timedelta

    from pipedash import hfscan

    store = FakeStore()
    prev = NOW - timedelta(days=1)
    store.upsert("scan_state", [{"dataset": "fdp", "last_commit": "old", "scanned_at": prev.isoformat()}])
    # Earlier scans are summed up in the previous scan's range; an older scan row must not be needed.
    store.upsert("table_snapshots", [dict(_snap_row(prev, 920, "a"), rows_lo=940, rows_hi=1100, rows_n=9)])
    store.upsert("table_snapshots", [_snap_row(NOW - timedelta(days=5), 1, "z")])
    monkeypatch.setattr(hfscan, "changed_datasets", lambda api, repos, last: {"u/fdp": "new"})
    monkeypatch.setattr(hfscan, "scan_dataset", lambda *a, **k: [_snap_row(NOW, 1000, "b"),
                                                                 _snap_row(NOW, 5, "c", path="new.parquet")])
    cloud._collect_hf(store, [], NOW, cloud.Ctx(session=None, host="h", me="m", datasets={"fdp": "u/fdp"}))
    cur = {r["table_path"]: r for r in store.rows("table_snapshots") if r["scanned_at"] == NOW.isoformat()}
    t = cur["t.parquet"]
    assert (t["rows_lo"], t["rows_hi"], t["rows_n"], t["schema_changed"]) == (920, 1100, 10, True)
    n = cur["new.parquet"]
    assert (n["rows_lo"], n["rows_hi"], n["rows_n"], n["schema_changed"]) == (None, None, 0, False)


def test_each_source_writes_its_own_heartbeat(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(cloud, "_collect_dbx", boom)
    monkeypatch.setattr(cloud, "_collect_gh", lambda *a, **k: None)
    monkeypatch.setattr(cloud, "_collect_hf", lambda *a, **k: None)
    monkeypatch.setattr(cloud, "_collect_models", lambda *a, **k: None)
    store = FakeStore()
    collect_cloud(store, JOBS, [], NOW, ctx=None)
    assert {r["collector"] for r in store.rows("heartbeats")} == {"cloud", "cloud:gh", "cloud:hf", "cloud:mlflow"}


def test_since_reaches_back_over_a_collector_outage():
    from datetime import timedelta

    store = FakeStore()
    assert cloud._since(store, "cloud:dbx", NOW) == NOW - timedelta(days=90)  # first run: backfill
    store.heartbeat("cloud:dbx", NOW - timedelta(days=5))
    assert cloud._since(store, "cloud:dbx", NOW) == NOW - timedelta(days=6)
    store.heartbeat("cloud:dbx", NOW - timedelta(days=300))
    assert cloud._since(store, "cloud:dbx", NOW) == NOW - timedelta(days=90)


def test_unexpected_failure_prints_type_only(monkeypatch, capsys):
    import pytest

    for k in ("DATABRICKS_TOKEN", "DATABRICKS_HOST", "SUPABASE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "secret-value-xyz")
    with pytest.raises(SystemExit) as e:
        cloud.main()
    assert e.value.code == 1
    err = capsys.readouterr().err
    assert "KeyError" in err and "DATABRICKS" not in err and "Traceback" not in err and "secret" not in err


def test_one_failing_dataset_scan_does_not_skip_the_others(monkeypatch):
    import pytest

    from pipedash import hfscan

    store = FakeStore()
    monkeypatch.setattr(hfscan, "changed_datasets", lambda api, repos, last: {"u/a": "s1", "u/b": "s2"})
    monkeypatch.setattr(hfscan, "backfill_changes", lambda *a, **k: [])

    def scan(api, fs, repo, label, sha, now, hist):
        if repo == "u/a":
            raise RuntimeError("footer unreadable")
        return [dict(_snap_row(now, 10, "x"), dataset=label)]

    monkeypatch.setattr(hfscan, "scan_dataset", scan)
    ctx = cloud.Ctx(session=None, host="h", me="m", datasets={"a": "u/a", "b": "u/b"})
    with pytest.raises(RuntimeError):  # the section still fails, so the cloud:hf heartbeat stays stale
        cloud._collect_hf(store, [], NOW, ctx)
    assert {r["dataset"] for r in store.rows("scan_state")} == {"b"}


def test_mlflow_check_reads_only_recent_databricks_runs():
    from datetime import timedelta

    seen = []

    class Spy(FakeStore):
        def select(self, table, columns, since=None, where=None):
            if table == "job_runs":
                seen.append(since)
            return super().select(table, columns, since, where)

    store = Spy()
    store.upsert("resources", [{"name": "mlflow_polled", "measured_at": "2026-12-08T17:00:00+00:00",
                                "value": 1, "unit": "flag"}])
    cloud._collect_models(store, [], NOW, ctx=cloud.Ctx(session=None, host="h", me="m"))
    assert seen and seen[0] is not None and seen[0] >= datetime(2026, 12, 8, 17, tzinfo=UTC) - timedelta(days=1)


def test_hf_scan_judges_rhythm_from_the_change_log_and_extends_it(monkeypatch):
    from datetime import timedelta

    from pipedash import hfscan

    store = FakeStore()
    old = [NOW - timedelta(days=d) for d in (30, 20, 10)]
    store.upsert("table_changes", [{"dataset": "fdp", "table_path": "t.parquet", "changed_at": d.isoformat()}
                                   for d in old])
    store.upsert("scan_state", [{"dataset": "fdp", "last_commit": "old", "scanned_at": old[-1].isoformat()}])
    got = {}

    def scan(api, fs, repo, label, sha, now, hist):
        got.update(hist)
        return [dict(_snap_row(now, 10, "x"), last_changed=(now - timedelta(days=1)).isoformat())]

    monkeypatch.setattr(hfscan, "changed_datasets", lambda api, repos, last: {"u/fdp": "new"})
    monkeypatch.setattr(hfscan, "scan_dataset", scan)
    cloud._collect_hf(store, [], NOW, cloud.Ctx(session=None, host="h", me="m", datasets={"fdp": "u/fdp"}))
    assert sorted(got["t.parquet"]) == old
    assert len(store.rows("table_changes")) == 4


def test_run_stopped_at_the_daily_gate_is_not_a_run():
    """Shipping and fdp cloud collect let only the first run of a UTC day collect; a later start
    ends at the gate job with conclusion success. It collected nothing, so it must not count."""
    run = {"id": 9, "status": "completed", "conclusion": "success",
           "run_started_at": "2026-12-11T21:40:00Z", "updated_at": "2026-12-11T21:41:00Z"}
    gated = [{"name": "gate", "conclusion": "success", "steps": []},
             {"name": "collect", "conclusion": "skipped", "steps": []}]
    real = [{"name": "gate", "conclusion": "success", "steps": []},
            {"name": "collect", "conclusion": "success", "steps": []}]
    assert gh_runs_to_jobruns([run], lambda r: gated, "shipping_collect") == []
    assert [r.status for r in gh_runs_to_jobruns([run], lambda r: real, "fdp_cloud_collect")] == ["ok"]
    # A workflow with no gate (one job) still counts with no change.
    assert [r.status for r in gh_runs_to_jobruns(
        [run], lambda r: [{"name": "warn", "conclusion": "success"}], "shipping_warning")] == ["ok"]
