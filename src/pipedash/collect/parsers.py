"""Parsers for the PC's plain-text run logs. They keep counts and a cause category, never the text."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from pipedash.causes import classify
from pipedash.model import JobRun

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*\|\s*([A-Z]+)([^|]*)\|(.*)$")
_COUNT = re.compile(r"(\d+)\s+(PASS|FAIL|SKIP|NO DATA|validation warning)", re.I)
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s*\|(.*)$")
_BUDGET = re.compile(r"\((\d+) request\(s\) used/(\d+) budgeted\)")
_FIELD = {"pass": "n_pass", "fail": "n_fail", "skip": "n_skip", "no data": "n_no_data", "validation warning": "n_warn"}


def _local_midnight_utc(d: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, time(0), tzinfo=tz).astimezone(UTC)


def _stamp_utc(s: str, tz: ZoneInfo) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=tz).astimezone(UTC)


def _date(s: str) -> date | None:
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def parse_summary_log(text: str, job_id: str, local_tz: ZoneInfo) -> list[JobRun]:
    """One run per date (the last line for a date wins). started_at is that local date's midnight in UTC;
    the PC collector aligns it to the scheduled time."""
    by_date: dict[date, JobRun] = {}
    for line in text.splitlines():
        m = _LINE.match(line.strip())
        if not m or (d := _date(m.group(1))) is None:
            continue
        word, note, rest = m.group(2), m.group(3), m.group(4)
        counts = {_FIELD[k.lower()]: int(v) for v, k in _COUNT.findall(rest)}
        if word == "OK":
            status, cause = "ok", None
        elif word in ("GAP", "QUOTA"):
            status = "partial"
            cause = classify(word) or classify(f"{note} {rest} FAIL")
        elif word == "FAIL":
            status = "partial" if counts.get("n_pass", 0) > 0 else "failed"
            cause = classify(f"{note} {rest}") or classify("FAIL")
        else:
            continue
        by_date[d] = JobRun(job_id, _local_midnight_utc(d, local_tz), None, status, cause=cause, **counts)
    return [by_date[d] for d in sorted(by_date)]


def parse_pull_log(text: str, job_id: str, local_tz: ZoneInfo) -> list[JobRun]:
    """earnings_sentiment_tool pull_log.txt: COMPLETE and OK (+N) are ok; STALLED is failed."""
    runs = []
    for line in text.splitlines():
        m = _STAMP.match(line.strip())
        if not m:
            continue
        try:
            at = _stamp_utc(m.group(1), local_tz)
        except ValueError:
            continue
        rest = m.group(2)
        if "STALLED" in rest:
            runs.append(JobRun(job_id, at, None, "failed", cause=classify(rest) or classify("FAIL")))
        elif "COMPLETE" in rest or re.search(r"\bOK\b", rest):
            runs.append(JobRun(job_id, at, None, "ok"))
    return runs


def parse_watchdog_log(text: str, job_id: str, local_tz: ZoneInfo) -> list[JobRun]:
    """Each line is one watchdog run. Its OK/FAIL describes OTHER jobs, so the watchdog's own run is ok."""
    runs = []
    for line in text.splitlines():
        m = _STAMP.match(line.strip())
        if not m:
            continue
        try:
            runs.append(JobRun(job_id, _stamp_utc(m.group(1), local_tz), None, "ok"))
        except ValueError:
            continue
    return runs


def parse_av_budget(text: str) -> tuple[date, int, int] | None:
    """The latest (date, used, budgeted) from the Alpha Vantage pacing summary log."""
    best = None
    for line in text.splitlines():
        m, b = _LINE.match(line.strip()), _BUDGET.search(line)
        if m and b and (d := _date(m.group(1))):
            best = (d, int(b.group(1)), int(b.group(2)))
    return best
