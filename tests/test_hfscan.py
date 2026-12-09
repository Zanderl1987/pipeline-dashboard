from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pyarrow as pa
import pyarrow.parquet as pq

from pipedash.hfscan import (
    backfill_changes,
    changed_datasets,
    footer_stats,
    judge,
    rhythm,
    schema_changes,
    schema_hash,
)

NOW = datetime(2026, 12, 8, 18, tzinfo=UTC)


class FakeApi:
    def __init__(self, shas=None, commits=None, trees=None):
        self.shas, self.commits, self.trees, self.calls = shas or {}, commits or [], trees or {}, []

    def dataset_info(self, repo):
        self.calls.append(("info", repo))
        return NS(sha=self.shas[repo])

    def list_repo_commits(self, repo, repo_type="dataset"):
        self.calls.append(("commits", repo))
        return self.commits

    def list_repo_tree(self, repo, repo_type="dataset", recursive=True, revision=None):
        self.calls.append(("tree", revision))
        return [NS(path=p, size=1, blob_id=oid, lfs=None) for p, oid in self.trees[revision].items()]


def test_unchanged_dataset_not_rescanned():
    api = FakeApi(shas={"u/a": "s1", "u/b": "s2"})
    assert changed_datasets(api, ["u/a", "u/b"], {"u/a": "s1", "u/b": "old"}) == {"u/b": "s2"}
    assert api.calls == [("info", "u/a"), ("info", "u/b")]


def test_judge_matches_notebook_thresholds():
    assert judge(5, 1.0, 3.0) == "on schedule"
    assert judge(5, 1.0, 7.0) == "late"
    assert judge(5, 1.0, 8.0) == "stale"
    assert judge(2, 1.0, 0.5) == "rarely changes"
    assert judge(5, float("nan"), 1.0) == "rarely changes"
    assert judge(5, 1.0, float("inf")) == "stale"


def test_rhythm_median_gap():
    d = [NOW - timedelta(days=x) for x in (30, 20, 10, 0)]
    assert rhythm(d) == (4, 10.0)
    assert rhythm([NOW])[0] == 1


def test_schema_hash_changes_on_type_change():
    a = pa.schema([("date", pa.date32()), ("v", pa.int64())])
    b = pa.schema([("date", pa.date32()), ("v", pa.float64())])
    assert schema_hash(a) != schema_hash(b)
    assert schema_hash(a) == schema_hash(pa.schema([("date", pa.date32()), ("v", pa.int64())]))


def test_schema_changes_lists_changed_tables():
    assert schema_changes({"t1": "x", "t2": "y"}, {"t1": "x", "t2": "z", "t3": "w"}) == ["t2"]


def test_footer_reads_data_through_from_local_parquet(tmp_path):
    t = pa.table({
        "date": pa.array([datetime(2026, 11, 1).date(), datetime(2026, 12, 1).date()]),
        "ingested_at": pa.array([datetime(2026, 12, 2, tzinfo=UTC), datetime(2026, 12, 3, tzinfo=UTC)]),
        "v": [1, 2],
    })
    p = tmp_path / "x.parquet"
    pq.write_table(t, p)
    with open(p, "rb") as f:
        st = footer_stats(f, NOW)
    assert st["rows"] == 2
    assert st["data_through"] == datetime(2026, 12, 1, tzinfo=UTC)
    assert len(st["schema_hash"]) == 40


def test_backfill_emits_one_row_per_change():
    c = [NS(commit_id=f"c{i}", created_at=NOW - timedelta(days=d)) for i, d in enumerate((1, 5, 9))]
    trees = {"c2": {"a.parquet": "1", "b.parquet": "1"}, "c1": {"a.parquet": "2", "b.parquet": "1"},
             "c0": {"a.parquet": "3", "b.parquet": "1"}}
    rows = backfill_changes(FakeApi(commits=c, trees=trees), "u/ds", "ds", NOW)
    got = sorted((r["table_path"], r["changed_at"][:10]) for r in rows)
    assert got == [("a.parquet", "2026-11-29"), ("a.parquet", "2026-12-03"), ("a.parquet", "2026-12-07"),
                   ("b.parquet", "2026-11-29")]
    assert all(set(r) == {"dataset", "table_path", "changed_at"} and r["dataset"] == "ds" for r in rows)


def test_backfill_uses_last_20_commits_when_quiet():
    c = [NS(commit_id=f"c{i}", created_at=NOW - timedelta(days=100 + i)) for i in range(30)]
    api = FakeApi(commits=c, trees={f"c{i}": {"a.parquet": str(i)} for i in range(30)})
    rows = backfill_changes(api, "u/ds", "ds", NOW)
    assert len(rows) == 20
