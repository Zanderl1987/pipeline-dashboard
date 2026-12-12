from app_fixtures import NOW, ROOT, rows, snap
from streamlit.testing.v1 import AppTest

from pipedash.app.data import build_snapshot
from pipedash.app.views import data_overview, estimates_view, limits_view, models_view, reliability_view, table_view
from pipedash.registry import load_jobs

JOBS = load_jobs(ROOT / "config" / "jobs.yaml")


def table(path, last_changed, gap, changes=6, dataset="freight-rail-data-pipeline", stored="on schedule", **kw):
    return {"dataset": dataset, "table_path": path, "scanned_at": "2026-12-08T17:00:00+00:00", "rows": 1000,
            "data_through": None, "last_changed": last_changed, "schema_hash": "h", "size_mb": 2.0,
            "status": stored, "changes": changes, "median_gap_days": gap, "rows_lo": kw.get("lo"),
            "rows_hi": kw.get("hi"), "rows_n": kw.get("n"), "schema_changed": kw.get("schema_changed")}


def with_rows(**extra):
    r = rows()
    for k, v in extra.items():
        r[k] = r.get(k, []) + v
    return build_snapshot(r, JOBS, NOW)


def metric(model, metric_name, value, baseline=None, run_at="2026-12-07T17:04:00+00:00", run_id="r1"):
    return {"model": model, "run_id": run_id, "run_at": run_at, "metric": metric_name, "value": value,
            "baseline": baseline}


def test_data_page_freight_rail_red_when_stale():
    s = with_rows(table_snapshots=[
        table("weekly/a.parquet", "2026-08-26T00:00:00+00:00", 7.0),     # 104 days vs weekly -> stale
        table("monthly/b.parquet", "2026-08-26T00:00:00+00:00", 30.0),   # 104 <= 4*30+3 -> late
        table("odd/c.parquet", "2026-08-26T00:00:00+00:00", 30.0, changes=2),
    ])
    rail = next(d for d in data_overview(s, NOW) if d.dataset == "freight-rail-data-pipeline")
    assert (rail.tables, rail.counts["stale"], rail.counts["late"], rail.color) == (3, 1, 1, "#ff6b5e")
    t = table_view(s, "freight-rail-data-pipeline", NOW)
    assert [x.status for x in t] == ["stale", "late", "rarely changes"]  # worst first
    assert t[0].color == "#ff6b5e" and t[0].since == "104 days ago (usually every 7 days)"
    assert t[0].rows_range == "learning"  # fewer than 10 snapshots


def test_data_rows_range_shown_once_learned():
    s = with_rows(table_snapshots=[table("a.parquet", "2026-12-08T00:00:00+00:00", 1.0, lo=900, hi=1100, n=12,
                                         schema_changed=True)])
    [t] = table_view(s, "freight-rail-data-pipeline", NOW)
    assert t.rows_range == "900–1,100" and t.schema_changed


def test_models_shipping_forecast_marked_worse_than_baseline():
    s = with_rows(model_metrics=[metric("shipping_weekly_forecast", "test_model_mae_all", 0.109, 0.100)])
    m = next(x for x in models_view(s) if x.id == "shipping_weekly_forecast")
    assert m.verdict == "▼ worse than baseline (same as last week)"
    assert m.score == "0.109" and m.baseline == "0.100"


def test_models_change_since_previous_run_and_better():
    s = with_rows(model_metrics=[
        metric("fdp_spy_vol", "oos_rmse", 8.44, 9.62, run_at="2026-12-01T00:00:00+00:00", run_id="a"),
        metric("fdp_spy_vol", "oos_rmse", 7.66, 9.62, run_at="2026-12-07T00:00:00+00:00", run_id="b")])
    m = next(x for x in models_view(s) if x.id == "fdp_spy_vol")
    assert m.verdict == "▲ better than baseline (last month's level)"
    assert m.change == "-0.780 (better)" and m.history == [8.44, 7.66]


def test_models_includes_passthrough_estimates():
    s = with_rows(model_metrics=[
        metric("consumer_goods_passthrough", f"area_R30:{f}", v) for f, v in
        (("r2", 0.41), ("n", 120), ("alpha", 0.2), ("phi", 0.8))] + [
        metric("consumer_goods_passthrough", "area_R30:r2", 0.38, run_at="2026-11-30T00:00:00+00:00", run_id="o")])
    [e] = estimates_view(s)
    assert (e.area, e.r2, e.n, e.alpha, e.phi) == ("area_R30", 0.41, 120, 0.2, 0.8)
    assert e.r2_change == "+0.030"
    assert all(x.id != "consumer_goods_passthrough" for x in models_view(s))


def test_reliability_downtime_bars_match_incidents():
    v = reliability_view(snap(), NOW)
    uni = next(i for i in v.incidents if i.job == "Schwab universe prices")
    assert (uni.closed, uni.hours) == ("open", 66.0)  # 12-06 00:00 to now (12-08 18:00)
    assert v.downtime_hours["2026-12"] == sum(i.hours for i in v.incidents)


def test_reliability_weekly_success_share():
    v = reliability_view(snap(), NOW)
    row = v.weekly.loc["Earnings transcript pull"]
    assert row.dropna().iloc[-1] == 1.0
    assert v.weekly.loc["Schwab universe prices"].dropna().iloc[-1] == 0.0


def test_limits_schwab_expired_shows_days_ago():
    v = limits_view(snap(), NOW)
    assert v.credentials == [("Schwab token", "expired 10 days ago", "#ff6b5e")]
    assert v.quotas == [("Alpha Vantage", 20, 20, "2026-12-08")]


PAGE = """
import sys
sys.path.insert(0, "tests")
from app_fixtures import snap, NOW
from pipedash.app.pages.{name} import render
render(snap(), NOW)
"""


def test_every_page_renders_without_error():
    for name in ("data", "models", "reliability", "limits"):
        at = AppTest.from_string(PAGE.format(name=name), default_timeout=30)
        at.run()
        assert not at.exception, (name, at.exception)


def test_tiny_change_reads_no_change():
    s = with_rows(model_metrics=[
        metric("consumer_goods_passthrough", "area_R10:r2", 0.7780001, run_at="2026-12-08T00:00:00+00:00", run_id="b"),
        metric("consumer_goods_passthrough", "area_R10:r2", 0.7780004, run_at="2026-12-01T00:00:00+00:00", run_id="a")])
    assert estimates_view(s)[0].r2_change == "no change"


def test_partial_incident_reads_some_steps_failing():
    v = reliability_view(snap(), NOW)
    acc = next(i for i in v.incidents if i.job == "Daily accumulators")
    uni = next(i for i in v.incidents if i.job == "Schwab universe prices")
    assert acc.cause == "Some steps failing (Schwab login expired)"
    assert uni.cause == "Schwab login expired"


def test_limits_resources_have_friendly_names():
    s = with_rows(resources=[{"name": "disk_free_gb", "measured_at": "2026-12-08T17:00:00+00:00", "value": 74.7,
                              "unit": "GB"},
                             {"name": "fdp_storage_raw_gb", "measured_at": "2026-12-08T17:00:00+00:00", "value": 67.8,
                              "unit": "GB"}])
    v = limits_view(s, NOW)
    assert v.latest == {"Disk free": 74.7, "storage/raw": 67.8}
    assert set(v.resources["name"]) == {"Disk free", "storage/raw"}


RETIRED = {("financial-data-pipeline", "options_chain/options_chain.parquet"):
           {"since": "2026-11-29", "reason": "duplicated by schwab_options"}}


def test_retired_table_shown_as_retired_not_stale():
    s = with_rows(table_snapshots=[
        table("options_chain/options_chain.parquet", "2026-11-25T00:00:00+00:00", 1.0,
              dataset="financial-data-pipeline"),
        table("prices/prices.parquet", "2026-12-08T00:00:00+00:00", 1.0, dataset="financial-data-pipeline"),
    ])
    [d] = [d for d in data_overview(s, NOW, RETIRED) if d.dataset == "financial-data-pipeline"]
    assert (d.counts["stale"], d.counts["retired"], d.color) == (0, 1, "#8a96ab")
    t = table_view(s, "financial-data-pipeline", NOW, RETIRED)
    assert [x.status for x in t] == ["on schedule", "retired"]
    assert t[1].since == "13 days ago (retired 2026-11-29: duplicated by schwab_options)"


def test_retired_table_that_changes_again_is_judged_normally():
    s = with_rows(table_snapshots=[table("options_chain/options_chain.parquet", "2026-12-01T00:00:00+00:00",
                                         1.0, dataset="financial-data-pipeline")])
    [t] = table_view(s, "financial-data-pipeline", NOW, RETIRED)
    assert t.status == "stale"  # changed after its retirement date, so the label no longer applies


def test_retired_config_parses():
    from pipedash.app.views import retired_tables
    r = retired_tables()
    assert r and all(v["reason"] and v["since"] for v in r.values())


CADENCE = {("freight-rail-data-pipeline", "waybill_shipments.parquet"):
           {"every_days": 365, "reason": "STB releases one sample a year"}}


def test_yearly_table_judged_on_its_release_schedule_not_its_backfill_burst():
    # Learned "every day" from a backfill that republished it daily; the source is yearly.
    s = with_rows(table_snapshots=[table("waybill_shipments.parquet", "2026-08-16T00:00:00+00:00", 1.0)])
    [d] = [d for d in data_overview(s, NOW, {}, CADENCE) if d.dataset == "freight-rail-data-pipeline"]
    assert (d.counts["stale"], d.counts["on schedule"], d.color) == (0, 1, "#8a96ab")
    [t] = table_view(s, "freight-rail-data-pipeline", NOW, {}, CADENCE)
    assert t.status == "on schedule"
    assert t.since == "114 days ago (released yearly: STB releases one sample a year)"


def test_yearly_table_still_turns_late_then_stale_when_a_release_is_missed():
    late = with_rows(table_snapshots=[table("waybill_shipments.parquet", "2024-08-01T00:00:00+00:00", 1.0)])
    stale = with_rows(table_snapshots=[table("waybill_shipments.parquet", "2022-08-01T00:00:00+00:00", 1.0)])
    assert [t.status for t in table_view(late, "freight-rail-data-pipeline", NOW, {}, CADENCE)] == ["late"]
    assert [t.status for t in table_view(stale, "freight-rail-data-pipeline", NOW, {}, CADENCE)] == ["stale"]


def test_undeclared_table_keeps_its_learned_rhythm():
    s = with_rows(table_snapshots=[table("transborder_freight.parquet", "2026-08-16T00:00:00+00:00", 1.0)])
    [t] = table_view(s, "freight-rail-data-pipeline", NOW, {}, CADENCE)
    assert t.status == "stale" and t.since == "114 days ago (usually every day)"


def test_cadence_config_parses():
    from pipedash.app.views import declared_cadence
    c = declared_cadence()
    assert c and all(v["reason"] and v["every_days"] > 0 for v in c.values())
