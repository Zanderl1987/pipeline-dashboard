import re
from pathlib import Path

import pytest

from pipedash.store import PRIMARY_KEYS, TIME_COLUMN, Store

SQL = (Path(__file__).resolve().parents[1] / "sql" / "schema.sql").read_text(encoding="utf-8")
BANNED = {"message", "error", "error_message", "detail", "details", "path", "text", "raw", "state_message"}


def _tables():
    return dict(re.findall(r"create table if not exists (\w+)\s*\((.*?)\);", SQL, re.S | re.I))


def test_schema_has_no_free_text_columns():
    for name, body in _tables().items():
        cols = {line.split()[0].lower() for line in body.strip().splitlines() if line.strip() and
                not line.strip().lower().startswith("primary key")}
        assert not (cols & BANNED), (name, cols & BANNED)


def test_every_table_has_rls_and_select_policy():
    for name in _tables():
        assert re.search(rf"alter table {name} enable row level security", SQL, re.I), name
        assert re.search(rf"create policy \w+ on {name} for select to anon using \(true\)", SQL, re.I), name
    assert not re.search(r"for (insert|update|delete|all) to anon", SQL, re.I)


def test_store_maps_cover_every_table():
    assert set(_tables()) == set(PRIMARY_KEYS) == set(TIME_COLUMN)


def test_select_rejects_star():
    s = Store("https://example.supabase.co", "a.b.c", client=object())
    with pytest.raises(ValueError):
        s.select("job_runs", ["*"])


def test_app_reads_only_columns_that_exist():
    from fakes import SCHEMA

    from pipedash.app.data import COLUMNS

    for table, cols in COLUMNS.items():
        assert set(cols) <= SCHEMA[table], (table, set(cols) - SCHEMA[table])


class _Query:
    def __init__(self, log, rows):
        self.log, self.rows = log, rows

    def __getattr__(self, name):
        def call(*a, **k):
            self.log.append((name, a, k))
            return self
        return call

    def execute(self):
        from types import SimpleNamespace
        return SimpleNamespace(data=self.rows)


class _Client:
    def __init__(self, rows=()):
        self.log, self.rows = [], list(rows)

    def table(self, name):
        return _Query(self.log, self.rows)


def test_upsert_sends_each_key_once_newest_wins():
    c = _Client()
    a = {"job_id": "j", "started_at": "2026-12-08T00:00:00+00:00", "source": "s", "status": "failed"}
    b = {**a, "status": "ok"}
    Store("u", "k", client=c).upsert("job_runs", [a, b])
    [(_, (sent,), _)] = [x for x in c.log if x[0] == "upsert"]
    assert sent == [b]


def test_select_pages_in_a_stable_order():
    c = _Client()
    Store("u", "k", client=c).select("job_runs", ["job_id"])
    orders = [a[0] for name, a, _ in c.log if name == "order"]
    assert orders == ["started_at", "job_id", "source"]
