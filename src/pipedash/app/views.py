"""What the Data, Models, Reliability and Limits pages show, computed from a Snapshot (pure; tested without
Streamlit). Table freshness is judged here, at view time, so a table that stopped changing turns late/stale
even when no new scan happened."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path

import pandas as pd
import yaml

from pipedash.app.data import Snapshot, ts
from pipedash.app.health_model import effective_runs, job_names
from pipedash.app.theme import CAUSE_LABEL, CRED_LABEL, QUOTA_LABEL, STATUS_COLOR, age
from pipedash.causes import Cause
from pipedash.hfscan import judge
from pipedash.status import downtime_by_month, incidents

ROOT = Path(__file__).resolve().parents[3]
TABLE_COLOR = {"stale": STATUS_COLOR["failed"], "late": STATUS_COLOR["partial"], "on schedule": STATUS_COLOR["ok"],
               "rarely changes": STATUS_COLOR["ok"], "retired": STATUS_COLOR["ok"]}
TABLE_ORDER = {"stale": 0, "late": 1, "rarely changes": 2, "on schedule": 3, "retired": 4}
STATUSES = ("on schedule", "late", "stale", "rarely changes", "retired")
VALIDATION_JOBS = ("pipeline_quality", "pipeline_quality:coverage_audit", "pipeline_quality:depth_audit")
LEARN_SNAPSHOTS = 10
RESOURCE_LABEL = {"disk_free_gb": "Disk free", "fdp_storage_raw_gb": "storage/raw",
                  "fdp_storage_iceberg_gb": "storage/iceberg", "fdp_storage_curated_gb": "storage/curated"}


# ---------------------------------------------------------------- Data

@dataclass(frozen=True)
class DatasetRow:
    dataset: str
    tables: int
    rows: int
    last_publish: str
    counts: dict[str, int]
    color: str


@dataclass(frozen=True)
class TableRow:
    path: str
    status: str
    color: str
    since: str
    rows: int | None
    rows_range: str
    schema_changed: bool
    size_mb: float | None


def _num(x) -> float:
    return float(x) if x is not None else math.nan


Retired = dict[tuple[str, str], dict]
Cadence = dict[tuple[str, str], dict]


@cache
def retired_tables(path: Path = ROOT / "config" / "retired.yaml") -> Retired:
    """{(dataset, table_path): {"since": "YYYY-MM-DD", "reason": str}} from config/retired.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {(r["dataset"], r["table"]): {"since": str(r["since"]), "reason": r["reason"]}
            for r in raw.get("retired", [])}


def _retirement(t: dict, retired: Retired) -> dict | None:
    """The table's retirement entry, if it has not changed since that date."""
    r = retired.get((t["dataset"], t["table_path"]))
    if r is None:
        return None
    changed = ts(t.get("last_changed"))
    return r if changed is None or f"{changed:%Y-%m-%d}" <= r["since"] else None


@cache
def declared_cadence(path: Path = ROOT / "config" / "cadence.yaml") -> Cadence:
    """{(dataset, table_path): {"every_days": int, "reason": str}} from config/cadence.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {(r["dataset"], r["table"]): {"every_days": int(r["every_days"]), "reason": r["reason"]}
            for r in raw.get("cadence", [])}


def _declared(t: dict, cadence: Cadence | None) -> dict | None:
    return (cadence or {}).get((t["dataset"], t["table_path"]))


def table_status(t: dict, now: datetime, retired: Retired | None = None, cadence: Cadence | None = None) -> str:
    if _retirement(t, retired or {}) is not None:
        return "retired"
    changed = ts(t.get("last_changed"))
    days = (now - changed).total_seconds() / 86400 if changed else math.inf
    d = _declared(t, cadence)
    if d is not None:  # the source's own release schedule, in place of a rhythm learned from a backfill
        return judge(3, float(d["every_days"]), days)
    return judge(int(t.get("changes") or 0), _num(t.get("median_gap_days")), days)


def data_overview(snap: Snapshot, now: datetime, retired: Retired | None = None,
                  cadence: Cadence | None = None) -> list[DatasetRow]:
    retired = retired_tables() if retired is None else retired
    cadence = declared_cadence() if cadence is None else cadence
    by: dict[str, list[dict]] = defaultdict(list)
    for t in snap.tables:
        by[t["dataset"]].append(t)
    out = []
    for ds, ts_ in by.items():
        counts = {s: 0 for s in STATUSES}
        for t in ts_:
            counts[table_status(t, now, retired, cadence)] += 1
        last = max((ts(t["last_changed"]) for t in ts_ if t.get("last_changed")), default=None)
        worst = "stale" if counts["stale"] else "late" if counts["late"] else "on schedule"
        out.append(DatasetRow(ds, len(ts_), sum(int(t["rows"] or 0) for t in ts_),
                              f"{age(now - last)} ago" if last else "never", counts, TABLE_COLOR[worst]))
    return sorted(out, key=lambda d: (-d.counts["stale"], -d.counts["late"], d.dataset))


def _rhythm(t: dict, cadence: Cadence | None = None) -> str:
    d = _declared(t, cadence)
    if d is not None:
        every = "yearly" if d["every_days"] == 365 else f"every {d['every_days']} days"
        return f"released {every}: {d['reason']}"
    gap = t.get("median_gap_days")
    if not t.get("changes") or t["changes"] < 3 or gap is None or not math.isfinite(gap):
        return "changes rarely"
    g = round(gap)
    return "usually every day" if g <= 1 else f"usually every {g} days"


def table_view(snap: Snapshot, dataset: str, now: datetime, retired: Retired | None = None,
               cadence: Cadence | None = None) -> list[TableRow]:
    retired = retired_tables() if retired is None else retired
    cadence = declared_cadence() if cadence is None else cadence
    out = []
    for t in (t for t in snap.tables if t["dataset"] == dataset):
        st = table_status(t, now, retired, cadence)
        changed = ts(t.get("last_changed"))
        r = _retirement(t, retired)
        note = f"retired {r['since']}: {r['reason']}" if r else _rhythm(t, cadence)
        since = f"{age(now - changed)} ago ({note})" if changed else "never"
        learned = (t.get("rows_n") or 0) >= LEARN_SNAPSHOTS and t.get("rows_lo") is not None
        rng = f"{int(t['rows_lo']):,}–{int(t['rows_hi']):,}" if learned else "learning"
        out.append(TableRow(t["table_path"], st, TABLE_COLOR[st], since, t.get("rows"), rng,
                            bool(t.get("schema_changed")), t.get("size_mb")))
    return sorted(out, key=lambda r: (TABLE_ORDER[r.status], r.path))


def validation_strip(snap: Snapshot, now: datetime) -> list[tuple[str, str, str]]:
    """(name, status, when) for the weekly quality check and its two audits."""
    runs = effective_runs(snap)
    names = job_names(snap)
    out = []
    for jid in VALIDATION_JOBS:
        mine = [r for r in runs if r.job_id == jid]
        if mine:
            out.append((names.get(jid, jid), mine[-1].status, f"{age(now - mine[-1].started_at)} ago"))
    return out


# ---------------------------------------------------------------- Models

@cache
def models_config(path: Path = ROOT / "config" / "models.yaml") -> tuple[dict, ...]:
    return tuple(yaml.safe_load(path.read_text(encoding="utf-8"))["models"])


@dataclass(frozen=True)
class ModelRow:
    id: str
    name: str
    score: str
    baseline: str
    verdict: str
    change: str
    last_run: str
    history: list[float]
    note: str


def _series(snap: Snapshot, model: str, metric: str) -> list[dict]:
    rows = {r["run_id"]: r for r in snap.models if r["model"] == model and r["metric"] == metric
            and r["value"] is not None}
    return sorted(rows.values(), key=lambda r: str(r["run_at"]))


def _better(delta: float, better: str) -> str:
    if delta == 0:
        return "same"
    return "better" if (delta < 0) == (better == "lower") else "worse"


def models_view(snap: Snapshot, cfg: tuple[dict, ...] | None = None) -> list[ModelRow]:
    out = []
    for m in cfg or models_config():
        if m["kind"] == "estimates":
            continue
        metric = m.get("metric") or "/".join(m["ratio"])
        series = _series(snap, m["id"], metric)
        if not series:
            out.append(ModelRow(m["id"], m["name"], "—", "—", "no runs yet", "—", "—", [], ""))
            continue
        last = series[-1]
        v, b = float(last["value"]), last.get("baseline")
        label = m.get("baseline_label", "baseline")
        if b is None:
            verdict = "no baseline"
        else:
            word = _better(v - float(b), m["better"])
            verdict = {"better": "▲ better than", "worse": "▼ worse than", "same": "= same as"}[word]
            verdict = f"{verdict} baseline ({label})"
        change = "first run"
        if len(series) > 1:
            d = round(v - float(series[-2]["value"]), 3)
            change = "no change" if d == 0 else f"{d:+.3f} ({_better(d, m['better'])})"
        note = ""
        if m.get("second_metric"):
            sec = _series(snap, m["id"], m["second_metric"])
            if sec:
                note = f"{m['second_metric'].replace('_', ' ')}: {float(sec[-1]['value']):.3f}"
        out.append(ModelRow(m["id"], m["name"], f"{v:.3f}", "—" if b is None else f"{float(b):.3f}", verdict,
                            change, str(ts(last["run_at"]).date()), [float(r["value"]) for r in series], note))
    return out


@dataclass(frozen=True)
class EstimateRow:
    area: str
    r2: float | None
    n: float | None
    alpha: float | None
    phi: float | None
    r2_change: str
    run_at: str


def estimates_view(snap: Snapshot, model: str = "consumer_goods_passthrough") -> list[EstimateRow]:
    runs: dict[str, dict[str, dict]] = defaultdict(dict)  # area -> run_id -> {field: value, "_at": run_at}
    for r in (r for r in snap.models if r["model"] == model and ":" in r["metric"]):
        area, f = r["metric"].rsplit(":", 1)
        runs[area].setdefault(r["run_id"], {"_at": str(r["run_at"])})[f] = r["value"]
    out = []
    for area, by_run in sorted(runs.items()):
        ordered = sorted(by_run.values(), key=lambda x: x["_at"])
        last = ordered[-1]
        change = "first run"
        prev = [x for x in ordered[:-1] if x.get("r2") is not None]
        if prev and last.get("r2") is not None:
            d = round(last["r2"] - prev[-1]["r2"], 3)
            change = "no change" if d == 0 else f"{d:+.3f}"
        out.append(EstimateRow(area, last.get("r2"), last.get("n"), last.get("alpha"), last.get("phi"), change,
                               str(ts(last["_at"]).date())))
    return out


# ---------------------------------------------------------------- Reliability

@dataclass(frozen=True)
class IncidentRow:
    job: str
    cause: str
    opened: str
    closed: str
    hours: float


@dataclass(frozen=True)
class ReliabilityView:
    weekly: pd.DataFrame  # job name x week start -> share of runs that were OK
    incidents: list[IncidentRow]
    downtime_hours: dict[str, float]


def reliability_view(snap: Snapshot, now: datetime, weeks: int = 12) -> ReliabilityView:
    runs = effective_runs(snap)
    names = job_names(snap)
    start = (now - timedelta(weeks=weeks)).date()
    recs = [{"job": names.get(r.job_id, r.job_id),
             "week": r.started_at.date() - timedelta(days=r.started_at.weekday()),
             "ok": 1.0 if r.status == "ok" else 0.0} for r in runs if r.started_at.date() >= start]
    df = pd.DataFrame(recs, columns=["job", "week", "ok"])
    weekly = df.pivot_table(index="job", columns="week", values="ok", aggfunc="mean") if len(df) else pd.DataFrame()
    incs = incidents(runs)
    partial_at = {(r.job_id, r.started_at) for r in runs if r.status == "partial"}

    def label(i) -> str:
        if (i.job_id, i.opened_at) not in partial_at or i.cause == Cause.WARNINGS:
            return CAUSE_LABEL[i.cause.value]
        return "Some steps failing" + ("" if i.cause.value == "OTHER" else f" ({CAUSE_LABEL[i.cause.value]})")

    rows = [IncidentRow(names.get(i.job_id, i.job_id), label(i), f"{i.opened_at:%Y-%m-%d %H:%M}",
                        f"{i.closed_at:%Y-%m-%d %H:%M}" if i.closed_at else "open",
                        round(((i.closed_at or now) - i.opened_at).total_seconds() / 3600, 1))
            for i in sorted(incs, key=lambda i: i.opened_at, reverse=True)]
    down = {m: round(td.total_seconds() / 3600, 1) for m, td in sorted(downtime_by_month(incs, now).items())}
    return ReliabilityView(weekly, rows, down)


# ---------------------------------------------------------------- Limits

@dataclass(frozen=True)
class LimitsView:
    credentials: list[tuple[str, str, str]]  # (label, text, color)
    quotas: list[tuple[str, int, int, str]]  # (label, used, budget, day)
    resources: pd.DataFrame  # measured_at, name, value
    latest: dict[str, float]  # friendly name -> latest GB
    hf_sizes: dict[str, float]  # dataset -> MB


def limits_view(snap: Snapshot, now: datetime) -> LimitsView:
    creds = []
    for c in snap.credentials:
        left = c["expires"] - now
        label = CRED_LABEL.get(c["name"], c["name"])
        if left <= timedelta(0):
            creds.append((label, f"expired {age(-left)} ago", STATUS_COLOR["failed"]))
        else:
            creds.append((label, f"expires in {age(left)}",
                          STATUS_COLOR["partial"] if left < timedelta(days=3) else STATUS_COLOR["ok"]))
    latest: dict[str, dict] = {}
    for q in snap.quotas:
        if q["name"] not in latest or str(q["day"]) > str(latest[q["name"]]["day"]):
            latest[q["name"]] = q
    quotas = [(QUOTA_LABEL.get(q["name"], q["name"]), int(q["used"]), int(q["budget"]), str(q["day"]))
              for q in latest.values()]
    res = pd.DataFrame([{"measured_at": ts(r["measured_at"]), "name": RESOURCE_LABEL.get(r["name"], r["name"]),
                         "value": r["value"]} for r in snap.resources if r.get("unit") == "GB"],
                       columns=["measured_at", "name", "value"]).sort_values("measured_at")
    latest = {n: float(g["value"].iloc[-1]) for n, g in res.groupby("name", sort=False)}
    sizes: dict[str, float] = defaultdict(float)
    for t in snap.tables:
        sizes[t["dataset"]] += float(t.get("size_mb") or 0)
    return LimitsView(creds, quotas, res, latest, {k: round(v, 1) for k, v in sorted(sizes.items())})
