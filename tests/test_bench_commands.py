"""Command-surface tests for benchmarks/bench.py.

smoke and pipeline call run / judge / aggregate as plain Python functions.
With `x: T = typer.Option(default)` every option not passed explicitly
arrived as a truthy OptionInfo, so smoke silently resumed and both crashed
inside judge(); the Annotated form keeps real Python defaults.
"""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from types import ModuleType

import pytest
import typer.core
import typer.main
from typer.models import ArgumentInfo, OptionInfo
from typer.testing import CliRunner

BENCH_PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "bench.py"

# Option names each command exposed before the Annotated conversion (c154fce),
# plus --model on run, aggregate, pipeline and smoke.
EXPECTED_OPTIONS: dict[str, set[str]] = {
    "setup": set(),
    "run": {
        "--n",
        "--arms",
        "--roles",
        "--pairs",
        "--resume",
        "--no-resume",
        "--accept-regime",
        "--no-accept-regime",
        "--model",
    },
    "learn": set(),
    "judge": {"--resume", "--no-resume", "--pairs", "--roles", "--arms", "--limit", "--out"},
    "aggregate": {"--allow-unjudged", "--no-allow-unjudged", "--model"},
    "probe": set(),
    "eval": {"--min-hit1"},
    "pipeline": {
        "--n",
        "--arms",
        "--roles",
        "--pairs",
        "--resume",
        "--no-resume",
        "--accept-regime",
        "--no-accept-regime",
        "--relearn",
        "--no-relearn",
        "--model",
    },
    "smoke": {"--pair", "--relearn", "--no-relearn", "--model"},
}


@pytest.fixture(scope="module")
def bench() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rekal_bench", BENCH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_command_defaults_are_real_values(bench: ModuleType) -> None:
    bad = [
        f"{cmd.callback.__name__}.{name}"
        for cmd in bench.app.registered_commands
        if cmd.callback is not None
        for name, param in inspect.signature(cmd.callback).parameters.items()
        if isinstance(param.default, OptionInfo | ArgumentInfo)
    ]
    assert bad == []


def test_every_command_is_covered(bench: ModuleType) -> None:
    names = {
        cmd.name or (cmd.callback.__name__ if cmd.callback else "")
        for cmd in bench.app.registered_commands
    }
    assert names == set(EXPECTED_OPTIONS)


@pytest.mark.parametrize("command", sorted(EXPECTED_OPTIONS))
def test_cli_options_unchanged(bench: ModuleType, command: str) -> None:
    result = CliRunner().invoke(
        bench.app, [command, "--help"], env={"COLUMNS": "200", "NO_COLOR": "1", "TERM": "dumb"}
    )
    assert result.exit_code == 0, result.output
    # Option names come from the click objects, not the help text, so a
    # docstring that mentions a flag cannot look like an option.
    group = typer.main.get_command(bench.app)
    assert isinstance(group, typer.core.TyperGroup)
    found = {
        opt
        for param in group.commands[command].params
        if isinstance(param, typer.core.TyperOption)
        for opt in (*param.opts, *param.secondary_opts)
    }
    assert found == EXPECTED_OPTIONS[command]
