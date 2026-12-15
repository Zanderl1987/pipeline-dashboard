from datetime import UTC, datetime, timedelta

from pipedash.causes import Cause
from pipedash.model import Incident, JobRun
from pipedash.registry import Ack, Job
from pipedash.status import apply_acks, downtime_by_month, incidents, job_state, missed_runs


def t(day, hour=7, minute=0, month=12):
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def run(job_id, start, status, cause=None, **counts):
    return JobRun(job_id=job_id, started_at=start, finished_at=None, status=status, cause=cause, **counts)


DAILY_WIN = Job(id="daily", name="Daily", pipeline="p", runs_on="windows", schedule="0 7 * * *", expected_minutes=60)
DBX = Job(id="dbx", name="Dbx", pipeline="p", runs_on="databricks", schedule="0 16 * * *", expected_minutes=15)
NOW = t(8, 12)


def test_partial_with_counts():
    r = run("daily", t(8), "partial", n_pass=96, n_fail=7)
    assert apply_acks(r, ()).status == "partial"


def test_ack_within_limit_is_ok():
    r = run("q", t(8), "ok", n_pass=243, n_fail=0, n_no_data=37)
    assert apply_acks(r, (Ack("no_data", 37, "accepted"),)).status == "ok"


def test_ack_exceeded_is_failed():
    r = run("q", t(8), "ok", n_pass=243, n_fail=0, n_no_data=38)
    assert apply_acks(r, (Ack("no_data", 37, "accepted"),)).status == "failed"


def test_warning_ack_exceeded_alone_is_partial():
    r = run("daily", t(8), "ok", n_pass=100, n_fail=0, n_warn=23)
    assert apply_acks(r, (Ack("warnings", 22, "accepted"),)).status == "partial"


def test_warning_ack_exceeded_alone_is_named_warnings():
    r = run("daily", t(8), "ok", n_pass=100, n_fail=0, n_warn=24)
    assert apply_acks(r, (Ack("warnings", 22, "accepted"),)).cause is Cause.WARNINGS


def test_warnings_night_ends_a_failing_steps_streak():
    # 2026-12-15: three nights with failed steps opened an incident in August; a night with no failed step,
    # only extra warnings, must close it instead of keeping it open for 117 days.
    ack = (Ack("warnings", 22, "accepted"),)
    runs = [apply_acks(run("daily", t(d), "partial", Cause.OTHER, n_pass=96, n_fail=7, n_warn=22), ack)
            for d in (3, 4, 5)]
    runs.append(apply_acks(run("daily", t(6), "ok", n_pass=103, n_fail=0, n_warn=24), ack))
    assert incidents(runs) == [Incident("daily", Cause.OTHER, t(5), t(6))]


def test_partial_only_from_acked_counts_is_ok():
    r = run("daily", t(8), "partial", n_pass=100, n_fail=0, n_warn=22)
    assert apply_acks(r, (Ack("warnings", 22, "accepted"),)).status == "ok"


def test_red_opens_incident_and_next_ok_closes_it():
    runs = [run("daily", t(5), "ok"), run("daily", t(6), "failed", Cause.NETWORK), run("daily", t(7), "ok")]
    inc = incidents(runs)
    assert inc == [Incident("daily", Cause.NETWORK, t(6), t(7))]


def test_three_partials_same_cause_open_incident_at_third():
    runs = [run("acc", t(d), "partial", Cause.SCHWAB_AUTH) for d in (5, 6, 7)]
    assert incidents(runs) == [Incident("acc", Cause.SCHWAB_AUTH, t(7), None)]


def test_two_partials_no_incident():
    runs = [run("acc", t(d), "partial", Cause.SCHWAB_AUTH) for d in (5, 6)] + [run("acc", t(7), "ok")]
    assert incidents(runs) == []


def test_partial_with_other_cause_closes_source_incident():
    runs = [run("acc", t(d), "partial", Cause.SCHWAB_AUTH) for d in (3, 4, 5)]
    runs.append(run("acc", t(6), "partial", Cause.QUOTA))
    assert incidents(runs) == [Incident("acc", Cause.SCHWAB_AUTH, t(5), t(6))]


def test_schwab_case():
    runs = [run("universe", t(30, 0, month=11), "failed", Cause.SCHWAB_AUTH)]
    runs += [run("universe", t(d, 0), "failed", Cause.SCHWAB_AUTH) for d in range(1, 9)]
    assert incidents(runs) == [Incident("universe", Cause.SCHWAB_AUTH, t(30, 0, month=11), None)]


def test_missed_counts_as_red():
    runs = [run("daily", t(6), "missed", Cause.PC_OFF), run("daily", t(7), "ok")]
    assert incidents(runs) == [Incident("daily", Cause.PC_OFF, t(6), t(7))]


def test_downtime_counts_incident_hours_only():
    inc = [Incident("a", Cause.OTHER, t(1, 0), t(1, 10)), Incident("b", Cause.OTHER, t(30, 20, month=11), t(1, 2))]
    d = downtime_by_month(inc, NOW)
    assert d["2026-12"] == timedelta(hours=12)
    assert d["2026-11"] == timedelta(hours=4)


def test_downtime_open_incident_runs_to_now():
    d = downtime_by_month([Incident("a", Cause.OTHER, t(8, 2), None)], NOW)
    assert d == {"2026-12": timedelta(hours=10)}


def test_job_state_uses_latest_run_and_next_run():
    runs = [run("daily", t(7), "failed", Cause.OTHER), run("daily", t(8), "partial", Cause.OTHER)]
    s = job_state(DAILY_WIN, runs, {"pc": NOW - timedelta(minutes=3)}, NOW)
    assert s.status == "partial"
    assert s.last_run.started_at == t(8)
    assert s.next_run == t(9)
    assert s.unknown_since is None


def test_stale_heartbeat_makes_windows_jobs_unknown():
    hb = NOW - timedelta(minutes=16)
    s = job_state(DAILY_WIN, [run("daily", t(8), "ok")], {"pc": hb}, NOW)
    assert s.status == "unknown"
    assert s.unknown_since == hb
    assert s.last_run.status == "ok"


def test_stale_cloud_heartbeat_makes_databricks_jobs_unknown():
    s = job_state(DBX, [run("dbx", t(7, 16), "ok")], {"cloud": NOW - timedelta(minutes=76)}, NOW)
    assert s.status == "unknown"
    fresh = job_state(DBX, [run("dbx", t(7, 16), "ok")], {"cloud": NOW - timedelta(minutes=30)}, NOW)
    assert fresh.status == "ok"


def test_missing_heartbeat_is_unknown():
    assert job_state(DAILY_WIN, [run("daily", t(8), "ok")], {}, NOW).status == "unknown"


def test_missed_run_during_pc_gap_is_pc_off():
    runs = [run("daily", t(5), "ok"), run("daily", t(7), "ok"), run("daily", t(8), "ok")]
    gaps = [(t(5, 20), t(6, 9))]
    m = missed_runs(DAILY_WIN, runs, {"pc": NOW}, NOW, gaps)
    assert [(x.started_at, x.status, x.cause) for x in m] == [(t(6), "missed", Cause.PC_OFF)]


def test_missed_run_with_pc_on_has_no_pc_off_cause():
    runs = [run("daily", t(5), "ok"), run("daily", t(7), "ok"), run("daily", t(8), "ok")]
    m = missed_runs(DAILY_WIN, runs, {"pc": NOW}, NOW, [])
    assert [(x.started_at, x.cause) for x in m] == [(t(6), Cause.NOT_STARTED)]


def test_missed_cloud_run_did_not_start():
    # The Shipping notebook's Monday 17:00 run never started on 2026-12-14; that is not an unrecognized failure.
    runs = [run("dbx", t(6, 16), "ok"), run("dbx", t(8, 16), "ok")]
    m = missed_runs(DBX, runs, {"cloud": NOW + timedelta(hours=6), "cloud:dbx": NOW + timedelta(hours=6)},
                    NOW + timedelta(hours=6))
    assert [(x.started_at, x.status, x.cause) for x in m] == [(t(7, 16), "missed", Cause.NOT_STARTED)]


def test_no_missed_before_first_known_run():
    m = missed_runs(DAILY_WIN, [run("daily", t(7), "ok"), run("daily", t(8), "ok")], {"pc": NOW}, NOW, [])
    assert m == []


def test_current_offline_gap_marks_missed_as_pc_off():
    runs = [run("daily", t(6), "ok")]
    hb = t(6, 9)
    m = missed_runs(DAILY_WIN, runs, {"pc": hb}, NOW, [])
    assert [(x.started_at, x.cause) for x in m] == [(t(7), Cause.PC_OFF), (t(8), Cause.PC_OFF)]


def test_first_wednesday_schedule_is_anded():
    job = Job(id="m", name="m", pipeline="p", runs_on="databricks", schedule="0 17 1-7 * 3", expected_minutes=20)
    s = job_state(job, [run("m", t(2, 17), "ok")], {"cloud": NOW}, NOW)
    assert s.next_run == datetime(2027, 1, 6, 17, tzinfo=UTC)


def test_incident_cause_follows_latest_failure():
    # Opened by an unrecognized failure, then the Schwab login expired: the card must say Schwab.
    runs = [run("daily", t(1), "failed", Cause.OTHER), run("daily", t(2), "failed", Cause.SCHWAB_AUTH),
            run("daily", t(3), "failed", Cause.SCHWAB_AUTH)]
    [inc] = incidents(runs)
    assert (inc.cause, inc.opened_at, inc.closed_at) == (Cause.SCHWAB_AUTH, t(1), None)


def test_stale_cloud_collector_does_not_invent_missed_runs():
    # The collector stopped looking on 12-05: Databricks runs since then are unknown, not missed.
    runs = [run("dbx", t(4, 16), "ok"), run("dbx", t(5, 16), "ok")]
    assert missed_runs(DBX, runs, {"cloud": t(5, 17)}, NOW) == []


def test_failing_source_makes_its_jobs_unknown_without_missed_runs():
    runs = [run("dbx", t(4, 16), "ok"), run("dbx", t(5, 16), "ok")]
    hb = {"cloud": NOW - timedelta(minutes=5), "cloud:dbx": t(5, 17)}
    assert missed_runs(DBX, runs, hb, NOW) == []
    s = job_state(DBX, runs, hb, NOW)
    assert (s.status, s.unknown_since) == ("unknown", t(5, 17))


def test_failing_pc_log_reading_is_unknown_not_missed():
    runs = [run("daily", t(5), "ok")]
    hb = {"pc": NOW - timedelta(minutes=2), "pc:runs": t(5, 9)}
    assert missed_runs(DAILY_WIN, runs, hb, NOW) == []
    assert job_state(DAILY_WIN, runs, hb, NOW).status == "unknown"


HOURLY = Job(id="wd", name="Watchdog", pipeline="p", runs_on="windows", schedule="0 * * * *", expected_minutes=5)


def test_one_missed_hour_of_an_hourly_job_is_found():
    # The 10:00 run never happened; the 11:00 run must not cover for it.
    runs = [run("wd", t(8, h), "ok") for h in (6, 7, 8, 9, 11)]
    m = missed_runs(HOURLY, runs, {"pc": NOW, "pc:runs": NOW}, NOW)
    assert [x.started_at for x in m] == [t(8, 10)]


def test_a_late_hourly_run_still_counts_for_its_own_hour():
    runs = [run("wd", t(8, 9), "ok"), run("wd", t(8, 10, 40), "ok"), run("wd", t(8, 11), "ok")]
    assert missed_runs(HOURLY, runs, {"pc": NOW, "pc:runs": NOW}, NOW) == []


def test_status_limits_come_from_settings_yaml():
    from pipedash import status
    from pipedash.registry import SETTINGS

    assert status.HEARTBEAT_LIMITS is SETTINGS["heartbeat_minutes"]
    assert status.MISSED_GRACE == timedelta(minutes=SETTINGS["missed_grace_minutes"])
