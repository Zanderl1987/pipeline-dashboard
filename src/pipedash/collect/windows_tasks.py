"""Read Windows Task Scheduler state. Behind a small interface so a cron source can replace it."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

# Task Scheduler results that are not failures: success, still running, never run yet.
OK_RESULTS = (0, 267009, 267011)


@dataclass(frozen=True)
class TaskInfo:
    name: str
    last_run: datetime | None  # UTC
    last_result: int
    next_run: datetime | None  # UTC


class TaskSource(Protocol):
    def read(self, names: list[str] | None = None) -> list[TaskInfo]: ...


_PS = (
    "$n = @({names}); "
    "Get-ScheduledTask | Where-Object {{ $n -contains $_.TaskName }} | ForEach-Object {{ "
    "$i = $_ | Get-ScheduledTaskInfo; [pscustomobject]@{{ name = $_.TaskName; "
    "last = if ($i.LastRunTime.Year -gt 2000) {{ $i.LastRunTime.ToUniversalTime().ToString('o') }} else {{ $null }}; "
    "result = [int64]$i.LastTaskResult; "
    "next = if ($i.NextRunTime) {{ $i.NextRunTime.ToUniversalTime().ToString('o') }} else {{ $null }} }} }} "
    "| ConvertTo-Json -Compress"
)


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


class WindowsTaskSource:
    def read(self, names: list[str] | None = None) -> list[TaskInfo]:
        quoted = ",".join(f"'{n}'" for n in (names or []))
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _PS.format(names=quoted)],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        ).stdout.strip()
        data = json.loads(out) if out else []
        if isinstance(data, dict):
            data = [data]
        return [TaskInfo(d["name"], _ts(d["last"]), int(d["result"]), _ts(d["next"])) for d in data]
