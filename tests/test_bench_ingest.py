"""Unit tests for the ingest-cost / break-even helpers in benchmarks/bench.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

BENCH_PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "bench.py"


@pytest.fixture(scope="module")
def bench() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rekal_bench", BENCH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row(pair: str, role: str, arm: str, cost: float) -> dict[str, object]:
    return {
        "pair": pair,
        "role": role,
        "arm": arm,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read": 0,
        "cache_creation": 0,
        "cost_usd": cost,
    }


def test_break_even_positive_saving(bench: ModuleType) -> None:
    assert bench.break_even(1.0, 0.25) == 4
    # Non-integer ratio rounds up: 3 queries repay 0.9 of 1.0, the 4th repays it.
    assert bench.break_even(1.0, 0.3) == 4


def test_break_even_never_without_saving(bench: ModuleType) -> None:
    assert bench.break_even(1.0, 0.0) is None
    assert bench.break_even(1.0, -0.5) is None


def test_break_even_zero_cost(bench: ModuleType) -> None:
    assert bench.break_even(0.0, 0.5) == 0


def test_write_learn_rows_round_trips_and_truncates(bench: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "repo.learn.jsonl"
    path.write_text('{"stale": true}\n{"stale": true}\n{"stale": true}\n')
    rows = [
        bench.RunResult(repo="repo", arm="learn", pair="a", role="seed", run=0, cost_usd=1.5),
        bench.RunResult(repo="repo", arm="learn", pair="b", role="seed", run=0, cost_usd=0.5),
    ]
    bench.write_learn_rows(path, rows)
    loaded = bench.load_jsonl(path)
    assert loaded == [rr.__dict__ for rr in rows]
    assert [bench.RunResult(**r) for r in loaded] == rows


def test_ingest_lines_missing_file(bench: ModuleType) -> None:
    lines = bench.ingest_lines("pydantic", None, bench.Pools())
    assert len(lines) == 1
    assert "cost not recorded" in lines[0]
    assert "`learn pydantic`" in lines[0]


def test_ingest_lines_file_present(bench: ModuleType) -> None:
    pools = bench.Pools()
    for r in (
        row("a", "seed", "cold", 1.0),
        row("a", "seed", "warm-seed", 0.7),
        row("a", "heldout", "cold", 1.0),
        row("a", "heldout", "warm-seed", 1.2),
    ):
        pools.add(r)
    learn_rows = [row("a", "seed", "learn", 2.0), row("b", "seed", "learn", 1.0)]
    lines = bench.ingest_lines("pydantic", learn_rows, pools)
    assert lines == [
        "\ningest: learn cost $3.00 over 2 seed questions",
        "  cold answers the same 2 seed questions for about $2.00; "
        "marginal cost of writing memory $1.00",
        "  [seed] break-even after 10 warm queries (net $+0.30/query)",
        "  [heldout] break-even never (net $-0.20/query)",
    ]


def test_ingest_lines_skips_role_without_cold_runs(bench: ModuleType) -> None:
    pools = bench.Pools()
    pools.add(row("a", "seed", "cold", 1.0))
    pools.add(row("a", "seed", "warm-seed", 0.5))
    lines = bench.ingest_lines("pydantic", [row("a", "seed", "learn", 1.0)], pools)
    assert lines[2:] == ["  [seed] break-even after 2 warm queries (net $+0.50/query)"]


def test_ingest_lines_omits_marginal_without_cold_seed_runs(bench: ModuleType) -> None:
    pools = bench.Pools()
    pools.add(row("a", "heldout", "cold", 1.0))
    pools.add(row("a", "heldout", "warm-seed", 0.5))
    lines = bench.ingest_lines("pydantic", [row("a", "seed", "learn", 1.0)], pools)
    assert lines == [
        "\ningest: learn cost $1.00 over 1 seed questions",
        "  [heldout] break-even after 2 warm queries (net $+0.50/query)",
    ]


def test_ingest_lines_negative_marginal(bench: ModuleType) -> None:
    pools = bench.Pools()
    pools.add(row("a", "seed", "cold", 1.0))
    pools.add(row("a", "seed", "warm-seed", 0.5))
    learn_rows = [row("a", "seed", "learn", 0.4), row("b", "seed", "learn", 0.4)]
    lines = bench.ingest_lines("pydantic", learn_rows, pools)
    assert lines[1] == (
        "  cold answers the same 2 seed questions for about $2.00; "
        "marginal cost of writing memory $-1.20"
    )
