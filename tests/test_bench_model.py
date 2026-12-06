"""Unit tests for the model-tier axis in benchmarks/bench.py."""

from __future__ import annotations

import importlib.util
import inspect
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


def model_flag(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--model"]


@pytest.mark.parametrize("arm", ["cold", "warm-empty", "warm-seed"])
def test_build_cmd_adds_model_only_when_asked(bench: ModuleType, arm: str) -> None:
    argv, _env = bench.build_cmd(arm, "fastapi", "q?")
    assert model_flag(argv) == []
    argv, _env = bench.build_cmd(arm, "fastapi", "q?", model="sonnet")
    assert model_flag(argv) == ["sonnet"]


def test_learn_and_judge_take_no_model(bench: ModuleType) -> None:
    # The seed and the grader must stay fixed across tiers.
    assert "model" not in inspect.signature(bench.learn).parameters
    assert "model" not in inspect.signature(bench.judge).parameters
    for cmd in (bench.run, bench.smoke, bench.pipeline, bench.aggregate):
        assert "model" in inspect.signature(cmd).parameters


def test_run_result_records_requested_model(bench: ModuleType) -> None:
    rr = bench.RunResult(repo="r", arm="cold", pair="p", role="seed", run=0)
    assert rr.requested_model == ""
    old_row = {"repo": "r", "arm": "cold", "pair": "p", "role": "seed", "run": 0, "model": "m"}
    assert bench.RunResult(**old_row).requested_model == ""


def test_same_tier_resume_filter(bench: ModuleType) -> None:
    old = {"model": "claude-opus-4-8[1m]"}
    haiku = {"model": "claude-haiku-4-5", "requested_model": "haiku"}
    assert bench.same_tier(old, "")
    assert not bench.same_tier(old, "haiku")
    assert bench.same_tier(haiku, "haiku")
    assert not bench.same_tier(haiku, "")
    assert not bench.same_tier(haiku, "claude-haiku-4-5")


def test_tier_rows_matches_requested_or_reported(bench: ModuleType) -> None:
    old = {"model": "claude-opus-4-8[1m]"}
    bare = {"pair": "p"}
    haiku = {"model": "claude-haiku-4-5", "requested_model": "haiku"}
    rows = [old, bare, haiku]
    assert bench.tier_rows(rows, "haiku") == [haiku]
    assert bench.tier_rows(rows, "claude-haiku-4-5") == [haiku]
    assert bench.tier_rows(rows, "claude-opus-4-8[1m]") == [old]
    assert bench.tier_rows(rows, "sonnet") == []


def test_row_key_is_tier_aware(bench: ModuleType) -> None:
    base = {"pair": "p", "role": "seed", "arm": "cold", "run": 0}
    old = dict(base)
    opus = base | {"requested_model": "opus"}
    haiku = base | {"requested_model": "haiku"}
    assert bench.row_key(old)[-1] == ""
    assert len({bench.row_key(old), bench.row_key(opus), bench.row_key(haiku)}) == 3


def test_judged_index_keeps_both_tiers(bench: ModuleType) -> None:
    base = {"pair": "p", "role": "seed", "arm": "cold", "run": 0}
    opus = base | {"requested_model": "opus", "score": 2}
    haiku = base | {"requested_model": "haiku", "score": 0}
    done = bench.judged_index([opus, haiku])
    assert len(done) == 2
    # judge --resume looks up each results row by key: tier B must not get A's grade.
    assert done[bench.row_key(base | {"requested_model": "haiku"})] is haiku
    assert done[bench.row_key(base | {"requested_model": "opus"})] is opus
    assert bench.row_key(base) not in done


def test_no_tier_message_lists_models_present(bench: ModuleType) -> None:
    rows = [
        {"model": "claude-opus-4-8[1m]"},
        {"model": "claude-haiku-4-5", "requested_model": "haiku"},
        {"pair": "p"},
    ]
    assert bench.tier_rows(rows, "sonnet") == []
    msg = bench.no_tier_message(rows, "sonnet")
    assert "'sonnet'" in msg
    assert "Requested models present: ['haiku']" in msg
    assert "reported models present: ['claude-haiku-4-5', 'claude-opus-4-8[1m]']" in msg
    empty = bench.no_tier_message([{"pair": "p"}], "sonnet")
    assert "Requested models present: none; reported models present: none" in empty
