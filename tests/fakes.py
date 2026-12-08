"""In-memory stand-ins for the Supabase store and Task Scheduler, for tests."""

from __future__ import annotations

from datetime import datetime

from pipedash.store import PRIMARY_KEYS, TIME_COLUMN


class FakeStore:
    def __init__(self):
        self.tables: dict[str, dict[tuple, dict]] = {}

    def upsert(self, table: str, rows: list[dict]) -> None:
        t = self.tables.setdefault(table, {})
        for r in rows:
            t[tuple(r[k] for k in PRIMARY_KEYS[table])] = dict(r)

    def select(self, table, columns, since=None, where=None):
        if columns == ["*"] or "*" in columns:
            raise ValueError("explicit columns only")
        out = []
        for r in self.tables.get(table, {}).values():
            if where and any(r.get(k) != v for k, v in where.items()):
                continue
            if since is not None and str(r[TIME_COLUMN[table]]) < since.isoformat():
                continue
            out.append({c: r.get(c) for c in columns})
        return out

    def heartbeat(self, collector: str, now: datetime) -> None:
        self.upsert("heartbeats", [{"collector": collector, "last_seen": now.isoformat()}])

    def rows(self, table):
        return list(self.tables.get(table, {}).values())


class FakeTasks:
    def __init__(self, infos):
        self.infos = infos

    def read(self, names=None):
        return [i for i in self.infos if names is None or i.name in names]
