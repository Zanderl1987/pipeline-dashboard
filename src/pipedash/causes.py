"""Turn raw failure text into a cause category. Only the category is ever stored or shown."""

from __future__ import annotations

import re
from enum import StrEnum
from functools import cache
from pathlib import Path

import yaml


class Cause(StrEnum):
    SCHWAB_AUTH = "SCHWAB_AUTH"
    QUOTA = "QUOTA"
    NETWORK = "NETWORK"
    TIMEOUT = "TIMEOUT"
    PC_OFF = "PC_OFF"  # set by the status rules or a shutdown exit code, never from text
    OTHER = "OTHER"
    # Worked out on the page from stored counts and schedules, never stored (sql/schema.sql's check list
    # leaves them out on purpose).
    NOT_STARTED = "NOT_STARTED"  # a scheduled run that never began
    WARNINGS = "WARNINGS"  # no failed step, but more validation warnings than accepted


# First match wins, in this order.
_PATTERNS: list[tuple[Cause, re.Pattern[str]]] = [
    (Cause.SCHWAB_AUTH, re.compile(r"schwab re-?auth|refresh token (has )?expired|refresh token is invalid", re.I)),
    (Cause.QUOTA, re.compile(r"quota|rate limit|\b429\b|budget", re.I)),
    (Cause.NETWORK, re.compile(r"getaddrinfo|connection ?(aborted|reset|error)|\bdns\b", re.I)),
    (Cause.TIMEOUT, re.compile(r"timed? ?out|0x41306|terminated", re.I)),
]
_FAILURE = re.compile(r"fail|error|stall|exception|crash|traceback|gap|missed|abort", re.I)

FIXES_PATH = Path(__file__).resolve().parents[2] / "config" / "fixes.yaml"


def classify(text: str) -> Cause | None:
    """Return the cause for failure text, or None when the text reads as success."""
    for cause, pat in _PATTERNS:
        if pat.search(text or ""):
            return cause
    if _FAILURE.search(text or ""):
        return Cause.OTHER
    return None


@cache
def _fixes() -> dict[str, str]:
    return yaml.safe_load(FIXES_PATH.read_text(encoding="utf-8"))


def fix_text(cause: Cause) -> str:
    return _fixes()[cause.value]
