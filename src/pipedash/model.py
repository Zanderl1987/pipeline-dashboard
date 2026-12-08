"""Plain records shared by the collectors, the status rules and the app."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pipedash.causes import Cause

RunStatus = Literal["ok", "partial", "failed", "missed"]
JobStatus = Literal["ok", "partial", "failed", "missed", "unknown"]


@dataclass(frozen=True)
class JobRun:
    job_id: str
    started_at: datetime  # UTC
    finished_at: datetime | None
    status: RunStatus
    n_pass: int | None = None
    n_fail: int | None = None
    n_skip: int | None = None
    n_warn: int | None = None
    n_no_data: int | None = None
    cause: Cause | None = None
    source: str = "summary_log"  # summary_log | task_scheduler | gh | dbx | hf | derived


@dataclass(frozen=True)
class JobState:
    status: JobStatus
    last_run: JobRun | None
    unknown_since: datetime | None
    next_run: datetime | None


@dataclass(frozen=True)
class Incident:
    job_id: str
    cause: Cause
    opened_at: datetime
    closed_at: datetime | None
