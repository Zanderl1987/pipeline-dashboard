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
