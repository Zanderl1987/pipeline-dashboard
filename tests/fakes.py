"""In-memory stand-ins for the Supabase store and Task Scheduler, for tests."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from pipedash.store import PRIMARY_KEYS, TIME_COLUMN

_SQL = (Path(__file__).resolve().parents[1] / "sql" / "schema.sql").read_text(encoding="utf-8")


def schema_columns() -> dict[str, set[str]]:
    """Columns per table, read from sql/schema.sql, so fakes reject what Postgres would reject."""
    out = {}
    for name, body in re.findall(r"create table if not exists (\w+)\s*\((.*?)\);", _SQL, re.S | re.I):
        out[name] = {ln.split()[0] for ln in body.strip().splitlines()
                     if ln.strip() and not ln.strip().lower().startswith("primary key")}
    return out


SCHEMA = schema_columns()


def _check(table: str, cols) -> None:
    unknown = set(cols) - SCHEMA[table]
    if unknown:
        raise ValueError(f"column(s) {sorted(unknown)} do not exist in {table}")


class FakeStore:
    def __init__(self):
        self.tables: dict[str, dict[tuple, dict]] = {}

    def upsert(self, table: str, rows: list[dict]) -> None:
        t = self.tables.setdefault(table, {})
        for r in rows:
            _check(table, r)
            t[tuple(r[k] for k in PRIMARY_KEYS[table])] = dict(r)

    def select(self, table, columns, since=None, where=None):
        if columns == ["*"] or "*" in columns:
            raise ValueError("explicit columns only")
        _check(table, columns)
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
