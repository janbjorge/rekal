"""Unit tests for the injected-hit decision behind `bench.py eval`."""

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


def mem(content: str, *tags: str) -> dict[str, object]:
    return {"content": content, "tags": list(tags)}


def block(*contents: str) -> str:
    """Mimic the text block the hook injects: header plus one section per memory."""
    sections = [f"### [pair]\n{c}" for c in contents]
    return "\n\n".join(["## rekal memory (project: repo)\nheader", *sections])


def test_right_memory_rendered(bench: ModuleType) -> None:
    memories = [mem("wrong subsystem", "other"), mem("right subsystem", "pair-a")]
    rendered = block("wrong subsystem", "right subsystem")
    assert bench.injected_rank(memories, rendered, "pair-a") == 2


def test_right_memory_recalled_but_cut_by_budget(bench: ModuleType) -> None:
    memories = [mem("wrong subsystem", "other"), mem("right subsystem", "pair-a")]
    rendered = block("wrong subsystem")
    assert bench.rank_of_pair(memories, "pair-a") == 2
    assert bench.injected_rank(memories, rendered, "pair-a") == 0


def test_right_memory_not_recalled(bench: ModuleType) -> None:
    memories = [mem("wrong subsystem", "other")]
    rendered = block("wrong subsystem")
    assert bench.injected_rank(memories, rendered, "pair-a") == 0


def test_only_later_right_memory_rendered(bench: ModuleType) -> None:
    memories = [
        mem("right but long and cut", "pair-a"),
        mem("filler", "other"),
        mem("right and short", "pair-a"),
    ]
    rendered = block("filler", "right and short")
    assert bench.injected_rank(memories, rendered, "pair-a") == 3


def test_partial_content_does_not_count(bench: ModuleType) -> None:
    memories = [mem("right subsystem with a long tail", "pair-a")]
    rendered = block("right subsystem")
    assert bench.injected_rank(memories, rendered, "pair-a") == 0


def test_empty_inputs(bench: ModuleType) -> None:
    assert bench.injected_rank([], "", "pair-a") == 0
    assert bench.injected_rank([], block("right subsystem"), "pair-a") == 0
    assert bench.injected_rank([mem("right subsystem", "pair-a")], "", "pair-a") == 0
    assert bench.injected_rank([mem("", "pair-a")], block("anything"), "pair-a") == 0
