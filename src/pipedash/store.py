"""Supabase access. Writers use the service key; the app uses the anon key (SELECT only, via RLS)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

PRIMARY_KEYS: dict[str, tuple[str, ...]] = {
    "job_runs": ("job_id", "started_at", "source"),
    "heartbeats": ("collector",),
    "collector_gaps": ("collector", "started"),
    "credentials": ("name",),
    "quotas": ("name", "day"),
    "table_snapshots": ("dataset", "table_path", "scanned_at"),
    "table_changes": ("dataset", "table_path", "changed_at"),
    "scan_state": ("dataset",),
    "model_metrics": ("model", "run_id", "metric"),
    "resources": ("name", "measured_at"),
}
TIME_COLUMN: dict[str, str] = {
    "job_runs": "started_at",
    "heartbeats": "last_seen",
    "collector_gaps": "started",
    "credentials": "issued",
    "quotas": "day",
    "table_snapshots": "scanned_at",
    "table_changes": "changed_at",
    "scan_state": "scanned_at",
    "model_metrics": "run_at",
    "resources": "measured_at",
}
PAGE = 1000


class Store:
    def __init__(self, url: str, key: str, client: Any = None):
        if client is None:
            from supabase import create_client

            client = create_client(url, key)
        self.client = client

    def upsert(self, table: str, rows: list[dict]) -> None:
        """Insert or update. A key repeated in one batch would make Postgres reject the batch: the last wins."""
        conflict = ",".join(PRIMARY_KEYS[table])
        rows = list({tuple(r[k] for k in PRIMARY_KEYS[table]): r for r in rows}.values())
        for i in range(0, len(rows), 500):
            self.client.table(table).upsert(rows[i : i + 500], on_conflict=conflict).execute()

    def select(
        self, table: str, columns: list[str], since: datetime | None = None, where: dict | None = None
    ) -> list[dict]:
        if not columns or "*" in columns:
            raise ValueError("select needs an explicit column list")
        out: list[dict] = []
        start = 0
        while True:
            q = self.client.table(table).select(",".join(columns))
            if since is not None:
                q = q.gte(TIME_COLUMN[table], since.isoformat())
            for k, v in (where or {}).items():
                q = q.eq(k, v)
            q = q.order(TIME_COLUMN[table])
            for k in (k for k in PRIMARY_KEYS[table] if k != TIME_COLUMN[table]):
                q = q.order(k)  # ties on time must not shift rows between pages
            page = q.range(start, start + PAGE - 1).execute().data
            out += page
            if len(page) < PAGE:
                return out
            start += PAGE

    def heartbeat(self, collector: str, now: datetime) -> None:
        self.upsert("heartbeats", [{"collector": collector, "last_seen": now.isoformat()}])
