"""Readonly open, crash-proof lifespan, and injection-render tests.

The benchmark freezes its seed DB (chmod 0444) and measured runs set
REKAL_READONLY=1; both must open without a single write, old-schema files
must degrade instead of crash, and the injected block must stay within
budget with trust framing and no store-only noise.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
from pathlib import Path
from typing import cast

import aiosqlite
import pytest
from mcp.server.mcpserver import Context
from typer.testing import CliRunner

from rekal.__main__ import (
    EXIT_READONLY,
    RECALL_BUDGET_CHARS,
    RECALL_POINTER_CHARS,
    app,
    render_recall,
    run_recall,
)
from rekal.adapters.app_context import AppContext
from rekal.adapters.mcp_adapter import RECALL_INSTRUCTIONS, create_server, lifespan
from rekal.adapters.sqlite_adapter import SqliteDatabase
from rekal.adapters.tools.core import memory_build_context, memory_delete, memory_store
from rekal.config import resolve_readonly
from rekal.models import MemoryResult
from rekal.scoring import ScoringWeights

from .conftest import deterministic_embed
from .test_core_tools import FakeContext, FakeRequestContext


def none_ctx() -> Context[AppContext, object]:
    return cast(
        "Context[AppContext, object]",
        FakeContext(
            request_context=FakeRequestContext(
                lifespan_context=AppContext(db=None, weights=ScoringWeights())
            )
        ),
    )


async def make_frozen_db(tmp: str, *, legacy: bool = False) -> Path:
    """A frozen (0444) seed-style DB; legacy=True adds the old-schema marker
    column so the open path sees a pre-minimal shape."""
    path = Path(tmp) / "seed.db"
    db = await SqliteDatabase.create(str(path), deterministic_embed)
    await db.store("Ruff over Black for formatting", project="proj")
    await db.store("Postgres for relational data", project="proj")
    if legacy:
        # The migration detector keys on the memory_type column.
        await db.db.execute("ALTER TABLE memories ADD COLUMN memory_type TEXT DEFAULT 'fact'")
        await db.db.execute("ALTER TABLE memories ADD COLUMN tier TEXT DEFAULT 'durable'")
        await db.db.commit()
    await db.close()
    path.chmod(0o444)
    return path


# --- resolve_readonly -------------------------------------------------------


def test_resolve_readonly_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REKAL_READONLY", "1")
    assert resolve_readonly("/nonexistent/anything.db") is True


def test_resolve_readonly_unwritable_file() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "frozen.db"
        path.write_bytes(b"")
        path.chmod(0o444)
        assert resolve_readonly(str(path)) is True


def test_resolve_readonly_writable_and_missing() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "open.db"
        path.write_bytes(b"")
        assert resolve_readonly(str(path)) is False
        assert resolve_readonly(str(Path(tmp) / "missing.db")) is False


# --- readonly SQLite open ---------------------------------------------------


async def test_readonly_open_searches_without_writing() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        async with SqliteDatabase.session(str(path), deterministic_embed, readonly=True) as db:
            hits = await db.search("formatting", project="proj", limit=5, weights=ScoringWeights())
            assert any("Ruff" in m.content for m in hits)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before


async def test_readonly_open_legacy_schema_degraded() -> None:
    # Old-schema frozen DBs must still recall (degraded mode) — the exact file
    # shape that used to crash the server lifespan and silently blind recall.
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp, legacy=True)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        async with SqliteDatabase.session(str(path), deterministic_embed, readonly=True) as db:
            hits = await db.search(
                "relational data", project="proj", limit=5, weights=ScoringWeights()
            )
            assert any("Postgres" in m.content for m in hits)
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before


async def test_writable_open_migrates_legacy() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp, legacy=True)
        path.chmod(0o644)
        async with SqliteDatabase.session(str(path), deterministic_embed) as db:
            async with db.db.execute("PRAGMA table_info(memories)") as cursor:
                cols = {row[1] async for row in cursor}
            assert "memory_type" not in cols


async def test_readonly_memory_rejected() -> None:
    with pytest.raises(ValueError, match="memory"):
        await SqliteDatabase.create(":memory:", deterministic_embed, readonly=True)


async def test_readonly_missing_file_raises() -> None:
    with pytest.raises(aiosqlite.OperationalError):
        await SqliteDatabase.create("/nonexistent/nope.db", deterministic_embed, readonly=True)


async def test_health_works_on_frozen_db(capsys: pytest.CaptureFixture[str]) -> None:
    # `rekal health` (and export) must open frozen seed DBs read-only — the
    # benchmark's seed_status guard depends on it.
    from rekal.__main__ import run_health

    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp, legacy=True)
        await run_health(str(path))
        report = json.loads(capsys.readouterr().out)
        assert report["total_memories"] == 2


async def test_readonly_store_fails() -> None:
    # PRAGMA query_only backs up mode=ro: writes are refused at the connection.
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp)
        async with SqliteDatabase.session(str(path), deterministic_embed, readonly=True) as db:
            with pytest.raises(aiosqlite.OperationalError):
                await db.store("should never land")


# --- CLI writes on a read-only DB -------------------------------------------


@pytest.mark.parametrize("args", [["store", "should never land"], ["delete", "someid"]])
def test_cli_writes_refused_on_frozen_db(args: list[str]) -> None:
    # A frozen seed must stay byte-identical, and the refusal must carry its
    # own exit code so an agent can tell "read-only" from "not found".
    with tempfile.TemporaryDirectory() as tmp:
        path = asyncio.run(make_frozen_db(tmp))
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        result = CliRunner().invoke(app, ["--db", str(path), *args])
        assert result.exit_code == EXIT_READONLY
        assert "read-only" in result.stderr
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before


# --- crash-proof lifespan + tool degradation --------------------------------


async def test_lifespan_degrades_on_garbage_db(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "not.db"
        bad.write_text("this is not a sqlite database")
        monkeypatch.setenv("REKAL_DB_PATH", str(bad))
        async with lifespan(create_server()) as ctx:
            assert ctx.db is None
        assert "cannot open" in capsys.readouterr().err


async def test_lifespan_readonly_skips_mkdir(monkeypatch: pytest.MonkeyPatch) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp)
        monkeypatch.setenv("REKAL_DB_PATH", str(path))
        monkeypatch.setenv("REKAL_READONLY", "1")
        async with lifespan(create_server()) as ctx:
            assert ctx.db is not None
            hits = await ctx.db.search(
                "formatting", project="proj", limit=5, weights=ScoringWeights()
            )
            assert hits


async def test_tools_degrade_when_db_unavailable() -> None:
    ctx = none_ctx()
    context = await memory_build_context(ctx, "anything")
    assert context.memories == []
    assert "unavailable" in await memory_store(ctx, "fact")
    assert "unavailable" in await memory_delete(ctx, "someid")


# --- injection render -------------------------------------------------------


def mem(
    content: str, *, tags: list[str] | None = None, created_at: str = "2026-07-24"
) -> MemoryResult:
    return MemoryResult(
        id="abcd1234abcd1234",
        content=content,
        tags=tags or [],
        created_at=created_at,
    )


def test_render_readonly_drops_ids_and_dates_label() -> None:
    out = render_recall(
        [mem("Anchored fact (rekal/config.py:16 default_db_path)", tags=["gotcha"])],
        project="proj",
        fmt="text",
        readonly=True,
    )
    assert out.startswith("## rekal memory (project: proj)\n")
    assert "cite anchors" in out  # trust header
    assert "### [gotcha] (as of 2026-07-24)\n" in out
    assert "(id " not in out


def test_render_write_mode_keeps_ids() -> None:
    out = render_recall([mem("A fact")], project=None, fmt="text", readonly=False)
    assert "### [memory] (as of 2026-07-24) (id abcd1234abcd1234)" in out


def test_render_no_created_at_omits_as_of() -> None:
    out = render_recall([mem("A fact", created_at="")], project=None, fmt="text", readonly=True)
    assert "(as of" not in out


def test_render_budget_drops_overflow_but_keeps_top_hit() -> None:
    big = mem("x" * (RECALL_BUDGET_CHARS + 100), tags=["brief"])
    small = mem("small fact", tags=["gotcha"])
    out = render_recall([big, small], project=None, fmt="text", readonly=True)
    # Top hit always ships even over budget; once it alone exceeds the
    # budget nothing follows it, not even a memory that would fit by itself.
    assert "x" * 50 in out
    assert "### [gotcha]" not in out


def test_render_budget_skips_oversize_and_fills_with_later_memories() -> None:
    # An oversize memory mid-list is skipped, not a stop: smaller memories
    # ranked after it still fill the remaining budget, in rank order.
    first = mem("first small fact", tags=["gotcha"])
    big = mem("x" * RECALL_BUDGET_CHARS, tags=["brief"])
    last = mem("last small fact", tags=["config"])
    out = render_recall([first, big, last], project=None, fmt="text", readonly=True)
    assert "x" * (RECALL_POINTER_CHARS + 1) not in out
    assert out.index("first small fact") < out.index("last small fact")
    assert len(out.split("\n\nAlso matched")[0]) <= RECALL_BUDGET_CHARS


def test_render_budget_fill_never_exceeds_budget() -> None:
    # Filling past a skipped memory still respects the budget: each later
    # memory ships only if it fits in what is left, so D (fits alone, not
    # after A and C) is skipped while the smaller E still ships.
    contents = {
        k: k + k.lower() * size
        for k, size in [("A", 1000), ("B", 4000), ("C", 2000), ("D", 2000), ("E", 500)]
    }
    memories = [mem(c, tags=["fact"]) for c in contents.values()]
    out = render_recall(memories, project=None, fmt="text", readonly=True)
    assert [k for k, c in contents.items() if c in out] == ["A", "C", "E"]
    assert len(out.split("\n\nAlso matched")[0]) <= RECALL_BUDGET_CHARS


def test_render_budget_counts_separators() -> None:
    # A second memory sized to fit only if the "\n\n" separators are
    # ignored must be skipped: the rendered text is what the budget caps.
    header = render_recall([mem("a")], project=None, fmt="text", readonly=True)
    second = mem(
        "z" * (RECALL_BUDGET_CHARS - len(header) - len("### [memory] (as of 2026-07-24)\n"))
    )
    out = render_recall([mem("a"), second], project=None, fmt="text", readonly=True)
    assert "z" * (RECALL_POINTER_CHARS + 1) not in out
    assert len(out.split("\n\nAlso matched")[0]) <= RECALL_BUDGET_CHARS


def oversize(title: str, *, tags: list[str] | None = None) -> MemoryResult:
    """A memory that never fits after a top hit: title line + budget-sized body."""
    return mem(f"{title}\n" + "x" * RECALL_BUDGET_CHARS, tags=tags or ["brief"])


def pointer_section(out: str) -> list[str]:
    """The lines of the not-shown section (sub-header first), or [] if absent."""
    start = out.find("\n\nAlso matched, not shown")
    return out[start + 2 :].split("\n") if start >= 0 else []


def test_render_pointers_list_not_shown_in_rank_order() -> None:
    memories = [
        mem("top fact", tags=["gotcha"]),
        oversize("Validators brief: field and model validators", tags=["validators"]),
        mem("small fact that fits", tags=["config"]),
        oversize("Serialization brief: dump modes", tags=["serialization"]),
    ]
    out = render_recall(memories, project=None, fmt="text", readonly=True)
    assert "small fact that fits" in out
    assert pointer_section(out)[1:] == [
        "- [validators] Validators brief: field and model validators",
        "- [serialization] Serialization brief: dump modes",
    ]
    assert out.endswith("- [serialization] Serialization brief: dump modes")


def test_render_pointer_sub_header_per_mode() -> None:
    memories = [mem("top fact"), oversize("Hidden brief")]
    ro = render_recall(memories, project=None, fmt="text", readonly=True)
    rw = render_recall(memories, project=None, fmt="text", readonly=False)
    assert pointer_section(ro)[0] == (
        "Also matched, not shown (titles only). Recall one with "
        "`rekal recall --query '<its title words>'`:"
    )
    assert pointer_section(rw)[0] == (
        "Also matched, not shown (titles only). Recall one with "
        "memory_build_context(query=<its title words>):"
    )
    # No id or date on pointer lines, in either mode.
    assert pointer_section(rw)[1:] == ["- [brief] Hidden brief"]


def test_render_pointer_truncates_long_titles_only() -> None:
    long_title = "L" * (RECALL_POINTER_CHARS + 1)
    exact_title = "E" * RECALL_POINTER_CHARS
    memories = [mem("top fact"), oversize(long_title), oversize(exact_title)]
    out = render_recall(memories, project=None, fmt="text", readonly=True)
    assert pointer_section(out)[1:] == [
        "- [brief] " + "L" * RECALL_POINTER_CHARS + "\N{HORIZONTAL ELLIPSIS}",
        "- [brief] " + exact_title,
    ]


def test_render_pointer_uses_first_non_empty_line_and_label_fallback() -> None:
    hidden = mem("\n  \n  Title on line three  \n" + "x" * RECALL_BUDGET_CHARS)
    out = render_recall([mem("top fact"), hidden], project=None, fmt="text", readonly=True)
    assert pointer_section(out)[1:] == ["- [memory] Title on line three"]


def test_render_no_pointer_section_when_all_shown() -> None:
    out = render_recall([mem("one"), mem("two")], project=None, fmt="text", readonly=True)
    assert "Also matched" not in out
    # Over-budget top hit alone: nothing was cut, so no section either.
    alone = render_recall([oversize("Only")], project=None, fmt="text", readonly=True)
    assert "Also matched" not in alone
    assert render_recall([], project=None, fmt="text", readonly=True) == ""


def test_render_json_has_no_pointers() -> None:
    memories = [mem("top fact"), oversize("Hidden brief")]
    out = render_recall(memories, project=None, fmt="json", readonly=True)
    assert out == json.dumps([m.model_dump() for m in memories], indent=2)


def test_render_golden_payload() -> None:
    # Golden file for the exact injected shape: a format regression here
    # silently changes what every warm run sees.
    out = render_recall(
        [mem("Dep cache key is (models.py:63 cache_key).", tags=["dependency-injection"])],
        project="fastapi",
        fmt="text",
        readonly=True,
    )
    expected = (
        "## rekal memory (project: fastapi)\n"
        "Facts below were verified against this codebase when learned; file:line "
        "anchors mark where. Build on them directly — cite anchors instead of "
        "re-opening files to re-check what a memory already states. Read code "
        "only for what these do not cover. "
        "If you need stored knowledge on a topic this block does not cover, run "
        "`rekal recall --query '<topic terms>'` in the shell before re-deriving "
        "it from source.\n"
        "\n"
        "### [dependency-injection] (as of 2026-07-24)\n"
        "Dep cache key is (models.py:63 cache_key)."
    )
    assert out == expected


def test_render_escalation_hint_readonly_only() -> None:
    # The CLI escalation hint targets sessions with no rekal tools mounted;
    # write-mode sessions are pointed at memory_build_context by their
    # directive instead.
    ro = render_recall([mem("A fact")], project=None, fmt="text", readonly=True)
    rw = render_recall([mem("A fact")], project=None, fmt="text", readonly=False)
    assert "rekal recall --query" in ro
    assert "rekal recall --query" not in rw


async def test_run_recall_readonly_env_suppresses_ids(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp)
        monkeypatch.setenv("REKAL_READONLY", "1")
        await run_recall(str(path), project="proj", query=None, limit=10, fmt="text")
        out = capsys.readouterr().out
        assert "Ruff over Black" in out
        assert "(id " not in out


async def test_create_server_readonly_when_db_file_unwritable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = await make_frozen_db(tmp)
        monkeypatch.setenv("REKAL_DB_PATH", str(path))
        monkeypatch.delenv("REKAL_READONLY", raising=False)
        server = create_server()
        names = {t.name for t in await server.list_tools()}
        assert names == {"memory_build_context"}
        assert server.instructions == RECALL_INSTRUCTIONS
