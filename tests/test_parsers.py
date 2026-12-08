from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pipedash.causes import Cause
from pipedash.collect.parsers import parse_av_budget, parse_pull_log, parse_summary_log, parse_watchdog_log

FX = Path(__file__).parent / "fixtures"
TZ = ZoneInfo("America/New_York")


def read(name):
    return (FX / name).read_text(encoding="utf-8")


def by_date(runs):
    return {r.started_at.astimezone(TZ).date(): r for r in runs}


def test_accumulators_partial():
    r = by_date(parse_summary_log(read("accumulators_summary_log.txt"), "daily_accumulators", TZ))[date(2026, 12, 8)]
    assert (r.status, r.cause, r.n_pass, r.n_fail, r.n_skip, r.n_warn) == ("partial", Cause.SCHWAB_AUTH, 4, 4, 0, 2)


def test_daily_pipelines_partial_without_parenthetical_is_other():
    r = by_date(parse_summary_log(read("daily_pipelines_summary_log.txt"), "daily_pipelines", TZ))[date(2026, 12, 8)]
    assert (r.status, r.cause, r.n_pass, r.n_fail, r.n_warn) == ("partial", Cause.OTHER, 96, 7, 22)


def test_universe_fail_no_counts():
    r = by_date(parse_summary_log(read("universe_prices_summary_log.txt"), "universe_prices", TZ))[date(2026, 12, 8)]
    assert (r.status, r.cause, r.n_pass) == ("failed", Cause.SCHWAB_AUTH, None)


def test_validate_no_data_count():
    r = by_date(parse_summary_log(read("validate_summary_log.txt"), "pipeline_quality", TZ))[date(2026, 12, 7)]
    assert (r.status, r.n_pass, r.n_fail, r.n_no_data, r.cause) == ("ok", 243, 0, 37, None)


def test_gap_is_partial():
    r = by_date(parse_summary_log(read("depth_audit_summary_log.txt"), "pipeline_quality:depth_audit", TZ))
    assert r[date(2026, 12, 7)].status == "partial"


def test_quota_is_partial_quota():
    runs = parse_summary_log("2026-10-09 | QUOTA | done. (20 request(s) used/20 budgeted)\n", "av", TZ)
    assert [(r.status, r.cause) for r in runs] == [("partial", Cause.QUOTA)]


def test_ok_with_note_has_no_cause():
    line = (
        "2026-07-31 | OK (manual rerun after DNS outage) |   3 PASS  |  0 FAIL  |  0 SKIP  |"
        "  3 validation warning(s)\n"
    )
    [r] = parse_summary_log(line, "acc", TZ)
    assert (r.status, r.cause, r.n_pass) == ("ok", None, 3)


def test_duplicate_date_last_wins():
    text = "2026-12-01 | FAIL | SCHWAB RE-AUTH REQUIRED\n2026-12-01 | OK | rerun fine\n"
    [r] = parse_summary_log(text, "u", TZ)
    assert r.status == "ok"


def test_garbled_line_skipped():
    text = "garbage\n\n2026-13-45 | OK | x\n2026-12-01 | ???\n2026-12-02 | OK | fine\n"
    runs = parse_summary_log(text, "u", TZ)
    assert [r.started_at.astimezone(TZ).date() for r in runs] == [date(2026, 12, 2)]


def test_started_at_is_local_midnight_in_utc():
    [r] = parse_summary_log("2026-12-02 | OK | fine\n", "u", TZ)
    assert r.started_at == datetime(2026, 12, 2, 5, tzinfo=UTC)


def test_pull_complete_ok():
    runs = parse_pull_log(read("pull_log.txt"), "transcript_pull", TZ)
    r = next(x for x in runs if x.started_at == datetime(2026, 12, 8, 14, 30, tzinfo=UTC))
    assert (r.status, r.cause) == ("ok", None)


def test_pull_stalled_failed_and_growth_ok():
    runs = {r.started_at.astimezone(TZ).date(): r for r in parse_pull_log(read("pull_log.txt"), "t", TZ)}
    assert runs[date(2026, 10, 26)].status == "failed"
    assert runs[date(2026, 10, 27)].status == "ok"


def test_pull_log_ignores_non_date_lines():
    runs = parse_pull_log("ADP: 25/25\n2026-12-08 09:30 | before=725 | COMPLETE - dataset full\n", "t", TZ)
    assert len(runs) == 1


def test_watchdog_every_line_is_an_ok_run():
    runs = parse_watchdog_log(read("task_watchdog_log.txt"), "task_watchdog", TZ)
    assert runs and all(r.status == "ok" and r.cause is None for r in runs)
    assert runs[-1].started_at == datetime(2026, 12, 8, 17, 20, tzinfo=UTC)


def test_av_budget_20_of_20():
    assert parse_av_budget(read("av_earnings_pacing_summary_log.txt")) == (date(2026, 12, 8), 20, 20)
