"""What the Health page shows, computed from a Snapshot. Pure, so it is tested without Streamlit."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from pipedash.app.data import Snapshot
from pipedash.app.theme import CAUSE_LABEL, CRED_LABEL, QUOTA_LABEL, SEVERITY, STATUS_COLOR, age
from pipedash.causes import Cause, fix_text
from pipedash.model import JobRun
from pipedash.status import HEARTBEAT_LIMITS, apply_acks, incidents, job_state, missed_runs

SECTION_LABEL = {"cloud:dbx": "Databricks", "cloud:gh": "GitHub Actions", "cloud:hf": "Hugging Face",
                 "cloud:mlflow": "MLflow", "pc:runs": "job logs"}


@dataclass(frozen=True)
class Card:
    cause: str
    label: str
    jobs: list[str]
    days_open: int
    fix: str


@dataclass(frozen=True)
class Row:
    job_id: str
    name: str
    pipeline: str
    status: str
    color: str
    last_run: str
    duration: str
    next_run: str


@dataclass(frozen=True)
class HealthView:
    cards: list[Card]
    strip: list[str]
    pc_line: str
    cloud_line: str
    pc_stale: bool
    cloud_stale: bool
    rows: list[Row]


def effective_runs(snap: Snapshot) -> list[JobRun]:
    """Runs after acknowledgements, plus synthesized missed runs."""
    by_id = {j.id: j for j in snap.jobs}
    out = []
    for r in snap.runs:
        job = by_id.get(r.job_id)
        out.append(apply_acks(r, job.acks) if job else r)
    for job in snap.jobs:
        mine = [r for r in out if r.job_id == job.id]
        out += missed_runs(job, mine, snap.heartbeats, snap.now, snap.gaps)
    return sorted(out, key=lambda r: r.started_at)


def job_names(snap: Snapshot) -> dict[str, str]:
    names = {j.id: j.name for j in snap.jobs}
    for r in snap.runs:
        if ":" in r.job_id and r.job_id not in names:
            parent, sub = r.job_id.split(":", 1)
            names[r.job_id] = f"{names.get(parent, parent)}: {sub.replace('_', ' ')}"
    return names


def _steps_label(job_id: str, runs: list[JobRun]) -> str | None:
    """'Some steps failing (latest run: 7 of 103)' when the job's latest run finished with some steps failed."""
    mine = [r for r in runs if r.job_id == job_id]
    last = mine[-1] if mine else None
    if last is None or last.status != "partial" or not last.n_fail or last.n_pass is None:
        return None
    return f"Some steps failing (latest run: {last.n_fail} of {last.n_pass + last.n_fail})"


def _cards(snap: Snapshot, runs: list[JobRun], now: datetime) -> list[Card]:
    """One card per cause across jobs; a job whose steps partly fail gets its own card with the count."""
    names = job_names(snap)
    groups: dict[tuple[str, str], list] = {}
    labels: dict[tuple[str, str], str] = {}
    for inc in (i for i in incidents(runs) if i.closed_at is None):
        steps = _steps_label(inc.job_id, runs) if inc.cause == Cause.OTHER else None
        key = (inc.cause.value, inc.job_id if steps else "")
        groups.setdefault(key, []).append(inc)
        labels[key] = steps or CAUSE_LABEL[inc.cause.value]
    cards = []
    for key, mine in groups.items():
        jobs = list(dict.fromkeys(names.get(i.job_id, i.job_id) for i in sorted(mine, key=lambda i: i.opened_at)))
        days = max((now - i.opened_at).days for i in mine)
        cards.append(Card(key[0], labels[key], jobs, days, fix_text(Cause(key[0]))))
    return sorted(cards, key=lambda c: -c.days_open)


def _strip(snap: Snapshot, now: datetime) -> list[str]:
    out = []
    for c in snap.credentials:
        left = c["expires"] - now
        label = CRED_LABEL.get(c["name"], c["name"])
        if left <= timedelta(0):
            out.append(f"{label} expired {age(-left)} ago")
        elif left < timedelta(days=3):
            out.append(f"{label} expires in {age(left)}")
    latest: dict[str, dict] = {}
    for q in snap.quotas:
        if q["name"] not in latest or str(q["day"]) > str(latest[q["name"]]["day"]):
            latest[q["name"]] = q
    hit = {r.started_at.date() for r in snap.runs if r.cause == Cause.QUOTA}
    for q in latest.values():
        day = date.fromisoformat(str(q["day"]))
        # The pacing job spends its whole budget by design: warn only when the limit stopped a run.
        if q["used"] >= q["budget"] and any(abs((d - day).days) <= 1 for d in hit):
            out.append(f"{QUOTA_LABEL.get(q['name'], q['name'])}: {q['used']}/{q['budget']} calls used on {q['day']}")
    return out


def _started_late(r: JobRun, gaps: list[tuple[datetime, datetime]]) -> bool:
    """A date-only log run is placed at its scheduled slot. If the PC was off then, it really started on wake,
    so finished minus slot is not its duration."""
    return r.source == "summary_log" and any(a <= r.started_at <= b for a, b in gaps)


def _duration(job_id: str, runs: list[JobRun], gaps: list[tuple[datetime, datetime]] = ()) -> str:
    done = [r for r in runs if r.job_id == job_id and r.finished_at and r.finished_at >= r.started_at]
    if not done:
        return "—"

    def hm(td: timedelta) -> str:
        m = int(td.total_seconds() // 60)
        return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"

    ok = [r.finished_at - r.started_at for r in done if r.status == "ok" and not _started_late(r, gaps)][-20:]
    usual = statistics.median(ok) if len(ok) >= 3 else None
    if _started_late(done[-1], gaps):
        return f"started late (usual {hm(usual)})" if usual else "started late"
    last = done[-1].finished_at - done[-1].started_at
    return f"{hm(last)} (usual {hm(usual)})" if usual else hm(last)


def _heartbeat(snap: Snapshot, who: str, label: str, now: datetime) -> tuple[str, bool]:
    seen = snap.heartbeats.get(who)
    if seen is None:
        return f"{label}: never reported", True
    limit = timedelta(minutes=HEARTBEAT_LIMITS[who])
    stale = now - seen > limit
    line = f"{label}: last reported {age(now - seen)} ago" + (" — its jobs show Unknown" if stale else "")
    failing = sorted(SECTION_LABEL.get(k, k) for k, t in snap.heartbeats.items()
                     if k.startswith(f"{who}:") and now - t > limit)
    if failing and not stale:
        line += f" — not reading {', '.join(failing)}; those jobs show Unknown"
    return line, stale or bool(failing)


def health_view(snap: Snapshot, now: datetime) -> HealthView:
    runs = effective_runs(snap)
    rows = []
    for job in snap.jobs:
        st = job_state(job, [r for r in snap.runs if r.job_id == job.id], snap.heartbeats, now, snap.gaps)
        last = st.last_run
        rows.append(Row(
            job_id=job.id, name=job.name, pipeline=job.pipeline, status=st.status, color=STATUS_COLOR[st.status],
            last_run=f"{age(now - last.started_at)} ago" if last else "never",
            duration=_duration(job.id, runs, snap.gaps),
            next_run=f"in {age(st.next_run - now)}" if st.next_run else "by hand",
        ))
    rows.sort(key=lambda r: (SEVERITY[r.status], r.name))
    pc_line, pc_stale = _heartbeat(snap, "pc", "PC", now)
    cloud_line, cloud_stale = _heartbeat(snap, "cloud", "Cloud collector", now)
    return HealthView(_cards(snap, runs, now), _strip(snap, now), pc_line, cloud_line, pc_stale, cloud_stale,
                      [replace(r) for r in rows])
