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
    assert store.rows("heartbeats")[0]["collector"] == "cloud"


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
