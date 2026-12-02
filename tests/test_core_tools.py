"""Tests for the MCP tool surface: build_context, store, delete."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import cast

import pytest
from mcp.server.mcpserver import Context

from rekal.adapters.app_context import AppContext
from rekal.adapters.sqlite_adapter import SqliteDatabase
from rekal.adapters.tools.core import memory_build_context, memory_delete, memory_store
from rekal.config import DEFAULT_MIN_RELEVANCE
from rekal.models import CompactMemory
from rekal.scoring import ScoringWeights


@dataclass
class FakeRequestContext:
    lifespan_context: AppContext


@dataclass
class FakeContext:
    request_context: FakeRequestContext


def _ctx(
    db: SqliteDatabase,
    weights: ScoringWeights | None = None,
    default_project: str | None = None,
    min_relevance: float = DEFAULT_MIN_RELEVANCE,
) -> Context[AppContext, object]:
    # Structurally what the tools read from a real Context; cast keeps the
    # tool signatures honest (MCPServer injects Context by annotation).
    return cast(
        "Context[AppContext, object]",
        FakeContext(
            request_context=FakeRequestContext(
                lifespan_context=AppContext(
                    db=db,
                    default_project=default_project,
                    weights=weights or ScoringWeights(),
                    min_relevance=min_relevance,
                )
            )
        ),
    )


async def test_build_context_default_uses_configured_floor(db: SqliteDatabase) -> None:
    await memory_store(_ctx(db), "floor probe memory")
    ctx = _ctx(db, min_relevance=2.0)
    assert (await memory_build_context(ctx, "floor probe memory")).memories == []
    explicit = await memory_build_context(ctx, "floor probe memory", min_score=0.0)
    assert len(explicit.memories) == 1


async def test_memory_store_tool(db: SqliteDatabase) -> None:
    result = await memory_store(_ctx(db), "Test memory", project="proj")
    assert "Stored memory" in result


async def test_memory_store_tool_with_tags(db: SqliteDatabase) -> None:
    result = await memory_store(_ctx(db), "Tagged memory about auth", tags=["auth", "jwt"])
    assert "Stored memory" in result
    context = await memory_build_context(_ctx(db), "Tagged memory about auth")
    assert context.memories[0].tags == ["auth", "jwt"]


async def test_memory_store_tool_uses_default_project(db: SqliteDatabase) -> None:
    ctx = _ctx(db, default_project="session-proj")
    await memory_store(ctx, "Memory with session default project")
    context = await memory_build_context(ctx, "Memory with session default project")
    assert context.memories[0].project == "session-proj"


async def test_memory_store_tool_replaces(db: SqliteDatabase) -> None:
    old = await db.store("Old fact about the deploy pipeline")
    result = await memory_store(_ctx(db), "New fact about the deploy pipeline", replaces=old)
    assert f"(replaces {old})" in result

    context = await memory_build_context(_ctx(db), "New fact about the deploy pipeline")
    contents = [m.content for m in context.memories]
    assert "New fact about the deploy pipeline" in contents
    # The replaced memory is gone entirely.
    assert "Old fact about the deploy pipeline" not in contents
    assert await db.get(old) is None


async def test_memory_store_tool_replaces_missing_id(db: SqliteDatabase) -> None:
    with pytest.raises(ValueError, match="not found"):
        await memory_store(_ctx(db), "Replacement", replaces="nonexistent")


async def test_memory_store_tool_replaces_keeps_old_project(db: SqliteDatabase) -> None:
    old = await db.store("Old backend fact", project="backend")
    ctx = _ctx(db, default_project="frontend")
    result = await memory_store(ctx, "New backend fact", replaces=old)
    new_id = result.split()[2]
    memory = await db.get(new_id)
    assert memory is not None
    assert memory.project == "backend"


async def test_memory_delete_tool(db: SqliteDatabase) -> None:
    mid = await db.store("To delete")
    result = await memory_delete(_ctx(db), mid)
    assert "Deleted" in result


async def test_memory_delete_tool_not_found(db: SqliteDatabase) -> None:
    result = await memory_delete(_ctx(db), "nonexistent")
    assert "not found" in result


async def test_memory_build_context_tool(db: SqliteDatabase) -> None:
    await db.store("Context about Python")
    result = await memory_build_context(_ctx(db), "Context about Python")
    assert result.query == "Context about Python"
    assert len(result.memories) == 1


async def test_memory_build_context_tool_compact_shape(db: SqliteDatabase) -> None:
    await db.store("Compact context about Zig", project="proj", tags=["zig"])
    result = await memory_build_context(_ctx(db), "Compact context about Zig", project="proj")
    mem = result.memories[0]
    assert mem.project == "proj"
    assert mem.tags == ["zig"]
    assert isinstance(mem.score, float)
    # Bookkeeping fields are dropped from the compact projection entirely.
    for absent in ("access_count", "last_accessed_at", "updated_at", "tier", "expires_at"):
        assert absent not in CompactMemory.model_fields


async def test_memory_build_context_tool_compact_none_when_unset(db: SqliteDatabase) -> None:
    await db.store("Global untagged note about Nim")
    result = await memory_build_context(_ctx(db), "Global untagged note about Nim")
    mem = result.memories[0]
    assert mem.project is None
    assert mem.tags is None


async def test_memory_build_context_tool_min_score_filters(db: SqliteDatabase) -> None:
    await db.store("Score floor content about Haskell")
    everything = await memory_build_context(_ctx(db), "Haskell", min_score=0.0)
    nothing = await memory_build_context(_ctx(db), "Haskell", min_score=1.0)
    assert len(everything.memories) > 0
    assert nothing.memories == []


async def test_memory_build_context_tool_uses_session_weights(db: SqliteDatabase) -> None:
    await db.store("File config weighted note about linkers")
    default = await memory_build_context(_ctx(db), "linkers", min_score=0.0)
    weighted = await memory_build_context(
        _ctx(db, weights=ScoringWeights(w_fts=0.8, w_vec=0.1, w_recency=0.1)),
        "linkers",
        min_score=0.0,
    )
    assert default.memories[0].score != weighted.memories[0].score


def moderate_cosine_embed(text: str) -> bytes:
    # Unit vectors: the query is e0, every other text sits at cosine 0.8 to it.
    # L2 = sqrt(2 - 2*0.8) ~ 0.632, vec = 1 - L2 ~ 0.368, relevance ~ 0.184.
    cos = 1.0 if text == "alphaquery" else 0.8
    vec = [0.0] * 384
    vec[0] = cos
    vec[1] = math.sqrt(1.0 - cos * cos)
    return struct.pack("384f", *vec)


async def test_memory_build_context_default_floor_ignores_age() -> None:
    # Moderate semantic match, no keyword overlap, decades old: freshness is ~0,
    # so the hybrid score is ~0.15. The default floor must judge relevance only.
    db = await SqliteDatabase.create(":memory:", moderate_cosine_embed)
    try:
        await db.store("zzzmemory")
        await db.db.execute("UPDATE memories SET created_at = '2000-01-01 00:00:00'")
        await db.db.commit()
        result = await memory_build_context(_ctx(db), "alphaquery")
        assert [m.content for m in result.memories] == ["zzzmemory"]
    finally:
        await db.close()


async def test_memory_build_context_floor_reads_relevance_not_hybrid() -> None:
    # Same old moderate match: relevance (~0.184) clears 0.15, while the
    # hybrid score, dragged down by age, does not.
    db = await SqliteDatabase.create(":memory:", moderate_cosine_embed)
    try:
        await db.store("zzzmemory")
        await db.db.execute("UPDATE memories SET created_at = '2000-01-01 00:00:00'")
        await db.db.commit()
        result = await memory_build_context(_ctx(db), "alphaquery", min_score=0.15)
        assert [m.content for m in result.memories] == ["zzzmemory"]
    finally:
        await db.close()
