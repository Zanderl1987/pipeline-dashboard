"""Hugging Face table scan: rows, latest date and schema per table, from Parquet footers.

Ported from work-notes/cross-pipeline/notebooks/pipeline_monitor.py (footer reader and the "judge each
table against its own rhythm" rule). A dataset is scanned only when its head commit changed.
"""

from __future__ import annotations

import hashlib
import math
import statistics
import time as _time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

META_DATE_COLS = {"partition_date", "ingested_at", "_ingested_at", "fetched_at", "loaded_at", "_loaded_at",
                  "collected_at", "updated_at", "run_date", "run_ts", "scraped_at", "downloaded_at", "_source_ts"}
DATE_WORDS = ("date", "period", "month", "week", "time", "day", "as_of", "timestamp")
HISTORY_DAYS = 90
MIN_HISTORY_COMMITS = 20


def hf_call(fn: Callable[[], Any], tries: int = 6) -> Any:
    """Retry an HF call on rate limits (429) and transient errors, with backoff."""
    for i in range(tries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if i == tries - 1 or not any(s in msg for s in ("429", "502", "503", "504", "timed out")):
                raise
            _time.sleep(min(60, 5 * 2**i))
    return None


def changed_datasets(api, datasets: list[str], last: dict[str, str]) -> dict[str, str]:
    """{repo: new head sha} for datasets whose head moved since the last scan. One call per dataset."""
    out = {}
    for repo in datasets:
        sha = hf_call(lambda r=repo: api.dataset_info(r).sha)
        if sha and last.get(repo) != sha:
            out[repo] = sha
    return out


def judge(changes: int, median_gap_days: float, days_since_change: float) -> str:
    if not math.isfinite(days_since_change):
        return "stale"
    if not (changes >= 3 and math.isfinite(median_gap_days)):
        return "rarely changes"
    if days_since_change <= 2 * median_gap_days + 1:
        return "on schedule"
    return "late" if days_since_change <= 4 * median_gap_days + 3 else "stale"


def rhythm(change_dates: Iterable[datetime]) -> tuple[int, float]:
    """(number of changes, median days between changes)."""
    d = sorted(set(change_dates))
    gaps = [(b - a).total_seconds() / 86400 for a, b in zip(d, d[1:], strict=False)]
    return len(d), (statistics.median(gaps) if gaps else float("nan"))


def schema_hash(schema: pa.Schema) -> str:
    text = ";".join(f"{n}:{t}" for n, t in zip(schema.names, schema.types, strict=True))
    return hashlib.sha1(text.encode()).hexdigest()


def schema_changes(prev: dict[str, str], cur: dict[str, str]) -> list[str]:
    return sorted(t for t, h in cur.items() if t in prev and prev[t] != h)


def with_history(rows: list[dict], prior: list[dict]) -> list[dict]:
    """Add each table's row-count range over earlier scans and whether its schema changed since the last one."""
    counts: dict[str, list[int]] = {}
    last_schema: dict[str, tuple[str, str]] = {}
    for p in prior:
        path = p["table_path"]
        if p.get("rows") is not None:
            counts.setdefault(path, []).append(int(p["rows"]))
        if p.get("schema_hash") and (path not in last_schema or str(p["scanned_at"]) > last_schema[path][0]):
            last_schema[path] = (str(p["scanned_at"]), p["schema_hash"])
    out = []
    for r in rows:
        c = counts.get(r["table_path"], [])
        prev = last_schema.get(r["table_path"], ("", None))[1]
        out.append({**r, "rows_lo": min(c) if c else None, "rows_hi": max(c) if c else None, "rows_n": len(c),
                    "schema_changed": bool(prev and r.get("schema_hash") and prev != r["schema_hash"])})
    return out


def _max_stat(md, i):
    best = None
    for g in range(md.num_row_groups):
        st = md.row_group(g).column(i).statistics
        if st is None or not st.has_min_max:
            continue
        best = st.max if best is None or st.max > best else best
    return best


def _to_ts(v) -> datetime | None:
    if v is None:
        return None
    t = pd.to_datetime(v, errors="coerce", utc=True)
    return None if pd.isna(t) else t.to_pydatetime()


def footer_stats(fileobj, now: datetime) -> dict:
    """Rows, the newest value of the first real date column, and a schema hash, from the footer only."""
    md = pq.ParquetFile(fileobj).metadata
    sch = md.schema.to_arrow_schema()
    out = {"rows": md.num_rows, "data_through": None, "schema_hash": schema_hash(sch)}
    for i, (name, ty) in enumerate(zip(sch.names, sch.types, strict=True)):
        t = str(ty)
        is_date = t.startswith(("date", "timestamp"))
        is_text_date = t in ("string", "large_string") and any(w in name.lower() for w in DATE_WORDS)
        if not (is_date or is_text_date) or name.lower() in META_DATE_COLS:
            continue
        v = _to_ts(_max_stat(md, i))
        if v is None or v.year < 1900 or v > now + timedelta(days=7):
            continue  # unparseable, or forward-looking (expirations, scheduled events)
        out["data_through"] = v
        break
    return out


def _oid(f) -> str:
    lfs = getattr(f, "lfs", None)
    if lfs is not None:
        return lfs.sha256 if hasattr(lfs, "sha256") else lfs["sha256"]
    return f.blob_id


def backfill_changes(api, repo: str, dataset: str, now: datetime) -> list[dict]:
    """One-time history for a dataset never scanned before: a row per Parquet file per content change,
    over the last 90 days of commits (or the last 20 commits, if that reaches further back)."""
    commits = sorted(hf_call(lambda: list(api.list_repo_commits(repo, repo_type="dataset"))),
                     key=lambda c: c.created_at)
    recent = [c for c in commits if c.created_at >= now - timedelta(days=HISTORY_DAYS)]
    window = recent if len(recent) >= MIN_HISTORY_COMMITS else commits[-MIN_HISTORY_COMMITS:]
    last: dict[str, str] = {}
    rows = []
    for c in window:
        tree = hf_call(lambda c=c: list(api.list_repo_tree(repo, repo_type="dataset", recursive=True,
                                                          revision=c.commit_id)))
        for f in tree:
            if not f.path.endswith(".parquet"):
                continue
            oid = _oid(f)
            if last.get(f.path) != oid:
                last[f.path] = oid
                at = c.created_at.astimezone(UTC).isoformat()
                rows.append({"dataset": dataset, "table_path": f.path, "scanned_at": at, "rows": None,
                             "data_through": None, "last_changed": at, "schema_hash": None,
                             "size_mb": round(f.size / 1e6, 3), "status": None, "changes": None,
                             "median_gap_days": None})
    return rows


def scan_dataset(api, fs, repo: str, dataset: str, rev: str, now: datetime,
                 history: dict[str, list[datetime]]) -> list[dict]:
    """Current state of every Parquet file at `rev`, judged against its own change rhythm."""
    tree = hf_call(lambda: list(api.list_repo_tree(repo, repo_type="dataset", recursive=True, expand=True,
                                                   revision=rev)))
    files = [f for f in tree if f.path.endswith(".parquet")]

    def one(f) -> dict:
        def read() -> dict:
            with fs.open(f"datasets/{repo}@{rev}/{f.path}", "rb", block_size=2**18) as fh:
                return footer_stats(fh, now)

        st = hf_call(read)
        changed = f.last_commit.date.astimezone(UTC) if getattr(f, "last_commit", None) else None
        n, gap = rhythm([*history.get(f.path, []), *([changed] if changed else [])])
        age = (now - changed).total_seconds() / 86400 if changed else float("inf")
        return {"dataset": dataset, "table_path": f.path, "scanned_at": now.isoformat(), "rows": st["rows"],
                "data_through": st["data_through"].isoformat() if st["data_through"] else None,
                "last_changed": changed.isoformat() if changed else None, "schema_hash": st["schema_hash"],
                "size_mb": round(f.size / 1e6, 3), "status": judge(n, gap, age), "changes": n,
                "median_gap_days": None if math.isnan(gap) else round(gap, 3)}

    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(one, files))
