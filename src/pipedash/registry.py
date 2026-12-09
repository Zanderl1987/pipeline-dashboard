"""The job registry: which jobs the dashboard watches, read from config/jobs.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal

import yaml

RunsOn = Literal["windows", "github", "databricks", "manual"]


@dataclass(frozen=True)
class Ack:
    """A known, accepted condition: up to `max_value` of `metric` is treated as normal."""

    metric: str
    max_value: int
    reason: str
    review_by: date | None = None


@dataclass(frozen=True)
class Job:
    id: str
    name: str
    pipeline: str
    runs_on: RunsOn
    schedule: str | None  # cron, UTC; None for manual jobs
    expected_minutes: int | None
    source: dict = field(default_factory=dict)
    acks: tuple[Ack, ...] = ()


def _ack(d: dict) -> Ack:
    rb = d.get("review_by")
    if isinstance(rb, str):
        rb = date.fromisoformat(rb)
    return Ack(metric=d["metric"], max_value=int(d["max_value"]), reason=d["reason"], review_by=rb)


def load_jobs(path: Path) -> list[Job]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    jobs = []
    for d in raw["jobs"]:
        jobs.append(
            Job(
                id=d["id"],
                name=d["name"],
                pipeline=d["pipeline"],
                runs_on=d["runs_on"],
                schedule=d.get("schedule"),
                expected_minutes=d.get("expected_minutes"),
                source=d.get("source", {}),
                acks=tuple(_ack(a) for a in d.get("acks", [])),
            )
        )
    return jobs


def load_settings(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
SETTINGS = load_settings(CONFIG_DIR / "settings.yaml")  # the one copy the code reads
