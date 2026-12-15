"""Status rules (spec #13): run colors, job state, incidents and downtime. Pure functions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from croniter import croniter

from pipedash.causes import Cause
from pipedash.model import Incident, JobRun, JobState
from pipedash.registry import SETTINGS, Ack, Job

HEARTBEAT_LIMITS: dict[str, int] = SETTINGS["heartbeat_minutes"]  # minutes
MISSED_GRACE = timedelta(minutes=SETTINGS["missed_grace_minutes"])
EARLY = timedelta(minutes=60)  # a run may start this long before its slot
LOOKBACK = timedelta(days=14)
COLLECTOR_FOR = {"windows": "pc", "databricks": "cloud", "github": "cloud", "manual": "cloud"}
# Each collector also writes a heartbeat per source it reads, only when that read succeeded.
SECTION_FOR = {"windows": "pc:runs", "databricks": "cloud:dbx", "github": "cloud:gh", "manual": "cloud:hf"}
_ACK_FIELD = {"no_data": "n_no_data", "warnings": "n_warn", "fail": "n_fail", "skip": "n_skip"}

Gap = tuple[datetime, datetime]


def apply_acks(run: JobRun, acks: Sequence[Ack]) -> JobRun:
    """Escalate a run whose acknowledged count went over its limit; clear one that is only partial
    because of acknowledged counts."""
    over = [a for a in acks if (v := getattr(run, _ACK_FIELD[a.metric])) is not None and v > a.max_value]
    if any(a.metric != "warnings" for a in over):
        return replace(run, status="failed")
    if over:
        if run.status in ("failed", "missed"):
            return run
        # Extra warnings with no failed step are their own problem, not a continuation of failing steps.
        cause = Cause.WARNINGS if not run.n_fail and run.cause in (None, Cause.OTHER) else run.cause
        return replace(run, status="partial", cause=cause)
    if run.status == "partial" and acks and not run.n_fail and run.cause in (None, Cause.OTHER):
        return replace(run, status="ok")
    return run


def _cron(job: Job, start: datetime) -> croniter:
    return croniter(job.schedule, start, day_or=False)


def _in_gaps(t: datetime, gaps: Iterable[Gap]) -> bool:
    return any(a <= t <= b for a, b in gaps)


def looked_at(job: Job, heartbeats: dict[str, datetime]) -> datetime | None:
    """When the job's source was last read: its own source's heartbeat, else its collector's."""
    sec = heartbeats.get(SECTION_FOR[job.runs_on])
    return sec if sec is not None else heartbeats.get(COLLECTOR_FOR[job.runs_on])


def missed_runs(
    job: Job,
    runs: Sequence[JobRun],
    heartbeats: dict[str, datetime],
    now: datetime,
    gaps: Sequence[Gap] = (),
) -> list[JobRun]:
    """Scheduled times since the job's first known run with no run near them. Only times the collector has
    looked past count: while a source is not being read, its jobs are unknown, not missed. The exception is
    the PC being off, which is itself the cause (PC_OFF)."""
    if not job.schedule or not runs:
        return []
    mine = sorted(r.started_at for r in runs if r.job_id == job.id)
    if not mine:
        return []
    window = timedelta(minutes=job.expected_minutes or 0) + MISSED_GRACE
    collector = COLLECTOR_FOR[job.runs_on]
    all_gaps = list(gaps)
    hb = heartbeats.get(collector)
    pc_off_now = job.runs_on == "windows" and hb is not None and now - hb > timedelta(minutes=HEARTBEAT_LIMITS["pc"])
    if pc_off_now:
        all_gaps.append((hb, now))
    seen = looked_at(job, heartbeats)
    cutoff = now if pc_off_now or seen is None else min(now, seen)
    start = max(mine[0], now - LOOKBACK)
    it = _cron(job, start)
    slots = [it.get_next(datetime)]
    while slots[-1] <= cutoff:
        slots.append(it.get_next(datetime))
    out = []
    for s, nxt in zip(slots, slots[1:], strict=False):
        # A run belongs to one slot: for a job that runs more often than the window, the next slot's run
        # must not cover a missed one (an hourly job's 11:00 run is not its 10:00 run, late).
        period = nxt - s
        if period > window:
            if s + window > cutoff:
                break
            matched = any(s - EARLY <= r <= s + window for r in mine)
        else:
            if nxt > cutoff:
                break
            matched = any(s - period / 2 <= r < nxt for r in mine)
        if matched:
            continue
        pc_off = job.runs_on == "windows" and _in_gaps(s, all_gaps)
        out.append(
            JobRun(job.id, s, None, "missed", cause=Cause.PC_OFF if pc_off else Cause.NOT_STARTED,
                   source="derived")
        )
    return out


def job_state(
    job: Job,
    runs: Sequence[JobRun],
    heartbeats: dict[str, datetime],
    now: datetime,
    gaps: Sequence[Gap] = (),
    limits: dict[str, int] | None = None,
) -> JobState:
    limits = limits or HEARTBEAT_LIMITS
    mine = [apply_acks(r, job.acks) for r in runs if r.job_id == job.id]
    mine += missed_runs(job, mine, heartbeats, now, gaps)
    mine.sort(key=lambda r: r.started_at)
    last = mine[-1] if mine else None
    next_run = _cron(job, now).get_next(datetime) if job.schedule else None
    collector = COLLECTOR_FOR[job.runs_on]
    hb = heartbeats.get(collector)
    limit = timedelta(minutes=limits[collector])
    if hb is None or now - hb > limit:
        return JobState("unknown", last, hb, next_run)
    sec = heartbeats.get(SECTION_FOR[job.runs_on])
    if sec is not None and now - sec > limit:  # the collector runs, but reading this job's source fails
        return JobState("unknown", last, sec, next_run)
    if last is None:
        return JobState("unknown", None, None, next_run)
    return JobState(last.status, last, None, next_run)


def incidents(runs: Sequence[JobRun]) -> list[Incident]:
    """Open on a red run, or on the 3rd partial run in a row with the same cause; close on the next
    clean run of that job (red) or of that source (partial). A red incident takes its latest run's cause."""
    out: list[Incident] = []
    by_job: dict[str, list[JobRun]] = defaultdict(list)
    for r in runs:
        by_job[r.job_id].append(r)
    for job_id, rs in by_job.items():
        open_red: Incident | None = None
        open_src: dict[Cause, Incident] = {}
        streak: dict[Cause, int] = defaultdict(int)

        def close(inc: Incident, at: datetime) -> None:
            out[out.index(inc)] = replace(inc, closed_at=at)

        for r in sorted(rs, key=lambda x: x.started_at):
            cause = r.cause or Cause.OTHER
            if r.status in ("failed", "missed"):
                if open_red is None:
                    open_red = Incident(job_id, cause, r.started_at, None)
                    out.append(open_red)
                elif open_red.cause != cause:  # the card names what is failing now
                    updated = replace(open_red, cause=cause)
                    out[out.index(open_red)] = updated
                    open_red = updated
                continue
            if open_red is not None:
                close(open_red, r.started_at)
                open_red = None
            if r.status == "ok":
                for inc in open_src.values():
                    close(inc, r.started_at)
                open_src.clear()
                streak.clear()
                continue
            # partial
            for c in [c for c in open_src if c != cause]:
                close(open_src.pop(c), r.started_at)
            for c in [c for c in streak if c != cause]:
                del streak[c]
            streak[cause] += 1
            if streak[cause] >= 3 and cause not in open_src:
                open_src[cause] = Incident(job_id, cause, r.started_at, None)
                out.append(open_src[cause])
    return out


def downtime_by_month(incs: Sequence[Incident], now: datetime) -> dict[str, timedelta]:
    """Incident time per calendar month (UTC); open incidents run to `now`."""
    out: dict[str, timedelta] = defaultdict(timedelta)
    for inc in incs:
        a, b = inc.opened_at, inc.closed_at or now
        while a < b:
            nxt = (a.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=32)).replace(day=1)
            end = min(b, nxt)
            out[f"{a:%Y-%m}"] += end - a
            a = end
    return dict(out)


def utcnow() -> datetime:
    return datetime.now(UTC)
