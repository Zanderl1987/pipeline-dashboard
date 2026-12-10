from datetime import timedelta

from app_fixtures import NOW, snap
from streamlit.testing.v1 import AppTest

from pipedash.app.health_model import health_view

SCRIPT = """
import sys
sys.path.insert(0, "tests")
from app_fixtures import snap, NOW
from pipedash.app.pages.health import render
render(snap({kw}), NOW)
"""


def run_page(kw=""):
    at = AppTest.from_string(SCRIPT.format(kw=kw), default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    return at


def page_html(at) -> str:
    parts = [m.value for m in at.markdown] + [getattr(h, "value", "") for h in at.get("html")]
    return "\n".join(str(p) for p in parts)


def test_health_shows_one_card_for_schwab_across_three_jobs():
    v = health_view(snap(), NOW)
    schwab = [c for c in v.cards if c.cause == "SCHWAB_AUTH"]
    assert len(schwab) == 1
    assert set(schwab[0].jobs) == {"Schwab universe prices", "Daily accumulators", "Nightly pipelines (all stages)"}
    assert "schwab_reauth.py" in schwab[0].fix
    html = page_html(run_page())
    assert html.count('class="pd-card"') == 1 and "Schwab login expired" in html


def test_ok_rows_are_gray():
    v = health_view(snap(), NOW)
    ok = [r for r in v.rows if r.status == "ok"]
    assert ok and all(r.color == "#8a96ab" for r in ok)
    bad = next(r for r in v.rows if r.job_id == "universe_prices")
    assert bad.color == "#ff6b5e"


def test_expired_credential_and_full_quota_in_strip():
    v = health_view(snap(), NOW)
    assert any("Schwab" in s and "expired" in s for s in v.strip)
    assert not any("Alpha Vantage" in s for s in v.strip)  # the pacing job spends its budget by design


def test_quota_in_strip_only_when_it_stopped_a_run():
    from app_fixtures import NOW, ROOT, rows

    from pipedash.app.data import build_snapshot
    from pipedash.registry import load_jobs

    r = rows()
    r["job_runs"].append({"job_id": "av_earnings_pacing", "started_at": NOW.replace(hour=15).isoformat(),
                          "finished_at": None, "status": "partial", "cause": "QUOTA", "source": "summary_log"})
    s = build_snapshot(r, load_jobs(ROOT / "config" / "jobs.yaml"), NOW)
    v = health_view(s, NOW)
    assert any("Alpha Vantage" in x and "20/20" in x for x in v.strip)


def test_stale_pc_heartbeat_shown_and_rows_unknown():
    v = health_view(snap(pc_seen=NOW - timedelta(hours=5)), NOW)
    assert v.pc_stale and "5 h" in v.pc_line
    assert next(r for r in v.rows if r.job_id == "transcript_pull").status == "unknown"


def test_store_error_renders_banner():
    at = AppTest.from_string(
        "from pipedash.app.main import run\n"
        "def bad():\n    raise RuntimeError('secret-ish detail xyz')\n"
        "run(load=bad)\n", default_timeout=30)
    at.run()
    text = "\n".join(e.value for e in at.error)
    assert "Data store unreachable" in text
    assert "xyz" not in text and "Traceback" not in text
    assert not at.exception


def test_no_exception_text_in_page():
    html = page_html(run_page())
    for bad in ("Traceback", "Exception", "Error:"):
        assert bad not in html


def test_chronic_partial_card_says_some_steps_failing():
    from datetime import UTC, datetime

    from app_fixtures import ROOT, rows

    from pipedash.app.data import build_snapshot
    from pipedash.registry import load_jobs

    r = rows()
    r["job_runs"] = [x for x in r["job_runs"] if x["job_id"] != "daily_pipelines"]
    for d in (5, 6, 7, 8):
        at = datetime(2026, 12, d, 7, tzinfo=UTC).isoformat()
        r["job_runs"].append({"job_id": "daily_pipelines", "started_at": at,
                              "finished_at": None, "status": "partial", "cause": "OTHER", "source": "summary_log",
                              "n_pass": 96, "n_fail": 7, "n_skip": 3, "n_warn": 22, "n_no_data": None})
    v = health_view(build_snapshot(r, load_jobs(ROOT / "config" / "jobs.yaml"), NOW), NOW)
    card = next(c for c in v.cards if "Nightly pipelines (all stages)" in c.jobs)
    assert card.label == "Some steps failing (latest run: 7 of 103)"


def test_heartbeat_line_names_a_source_that_stopped_updating():
    from app_fixtures import ROOT, rows

    from pipedash.app.data import build_snapshot
    from pipedash.registry import load_jobs

    r = rows()
    r["heartbeats"] += [{"collector": "cloud:dbx", "last_seen": (NOW - timedelta(days=2)).isoformat()},
                        {"collector": "cloud:gh", "last_seen": (NOW - timedelta(minutes=20)).isoformat()}]
    v = health_view(build_snapshot(r, load_jobs(ROOT / "config" / "jobs.yaml"), NOW), NOW)
    assert v.cloud_stale and "Databricks" in v.cloud_line and "GitHub" not in v.cloud_line


def test_live_github_run_already_stored_counts_once():
    from app_fixtures import ROOT, _run, rows

    from pipedash.app.data import build_snapshot
    from pipedash.registry import load_jobs

    r = rows()
    stored = _run("shipping_collect", NOW.replace(hour=6), "ok", source="gh")
    r["job_runs"] += [stored, dict(stored, started_at=NOW.replace(hour=6).isoformat().replace("+00:00", "Z"))]
    s = build_snapshot(r, load_jobs(ROOT / "config" / "jobs.yaml"), NOW)
    assert len([x for x in s.runs if x.job_id == "shipping_collect"]) == 1


def test_catch_up_run_after_pc_was_off_shows_no_inflated_duration():
    from datetime import UTC, datetime

    from app_fixtures import ROOT, rows

    from pipedash.app.data import build_snapshot
    from pipedash.registry import load_jobs

    r = rows()
    r["job_runs"] = [x for x in r["job_runs"] if x["job_id"] != "daily_pipelines"]
    for d in (5, 6, 7):
        at = datetime(2026, 12, d, 7, tzinfo=UTC)
        r["job_runs"].append({"job_id": "daily_pipelines", "started_at": at.isoformat(),
                              "finished_at": at.replace(hour=8).isoformat(), "status": "ok", "cause": None,
                              "source": "summary_log"})
    # 12-08: the PC was off at the 07:00 slot; the run started on wake and finished at 16:00.
    at = datetime(2026, 12, 8, 7, tzinfo=UTC)
    r["job_runs"].append({"job_id": "daily_pipelines", "started_at": at.isoformat(),
                          "finished_at": at.replace(hour=16).isoformat(), "status": "ok", "cause": None,
                          "source": "summary_log"})
    r["collector_gaps"] = [{"collector": "pc", "started": at.replace(hour=2).isoformat(),
                            "ended": at.replace(hour=15).isoformat()}]
    v = health_view(build_snapshot(r, load_jobs(ROOT / "config" / "jobs.yaml"), NOW), NOW)
    row = next(x for x in v.rows if x.job_id == "daily_pipelines")
    assert row.duration == "started late (usual 1h 00m)"


def test_page_clock_is_the_render_time_not_the_cache_time():
    at = AppTest.from_string(
        "import sys\nsys.path.insert(0, 'tests')\n"
        "from datetime import timedelta\n"
        "from app_fixtures import snap, NOW\n"
        "from pipedash.app import main\n"
        "main._clock = lambda: NOW + timedelta(minutes=10)\n"
        "main.run(load=lambda: snap())\n", default_timeout=30)
    at.run()
    assert not at.exception, at.exception
    html = page_html(at)
    assert "last reported 13 min ago" in html and "last reported 3 min ago" not in html


def test_refresh_interval_comes_from_settings_yaml():
    from pipedash.app import main
    from pipedash.registry import SETTINGS

    assert main.REFRESH_SECONDS == SETTINGS["refresh_seconds"]
