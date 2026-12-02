"""Tests for MCP adapter lifespan and server construction."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from rekal.adapters.app_context import AppContext
from rekal.adapters.mcp_adapter import (
    INSTRUCTIONS,
    RECALL_INSTRUCTIONS,
    create_server,
    lifespan,
)


async def test_lifespan() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        os.environ["REKAL_DB_PATH"] = db_path
        try:
            async with lifespan(create_server()) as ctx:
                assert isinstance(ctx, AppContext)
                assert ctx.db is not None
                # DB should be functional
                mid = await ctx.db.store("Test via lifespan")
                mem = await ctx.db.get(mid)
                assert mem is not None
        finally:
            os.environ.pop("REKAL_DB_PATH", None)


async def test_lifespan_reads_env_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REKAL_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("REKAL_PROJECT", "proj")
    async with lifespan(create_server()) as ctx:
        assert ctx.default_project == "proj"


async def test_create_server_full_surface() -> None:
    server = create_server()
    names = {t.name for t in await server.list_tools()}
    assert names == {"memory_build_context", "memory_store", "memory_delete"}
    assert server.instructions == INSTRUCTIONS


async def test_create_server_readonly() -> None:
    os.environ["REKAL_READONLY"] = "1"
    try:
        server = create_server()
    finally:
        os.environ.pop("REKAL_READONLY", None)
    names = {t.name for t in await server.list_tools()}
    assert names == {"memory_build_context"}
    assert server.instructions == RECALL_INSTRUCTIONS


async def test_build_context_limit_is_bounded() -> None:
    server = create_server()
    tool = next(t for t in await server.list_tools() if t.name == "memory_build_context")
    limit = tool.input_schema["properties"]["limit"]
    assert limit["minimum"] == 1
    assert limit["maximum"] == 50


async def test_store_content_is_capped() -> None:
    server = create_server()
    tool = next(t for t in await server.list_tools() if t.name == "memory_store")
    assert tool.input_schema["properties"]["content"]["maxLength"] == 4000


async def test_lifespan_degrades_when_db_dir_uncreatable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "afile").write_text("not a dir")
    monkeypatch.setenv("REKAL_DB_PATH", str(tmp_path / "afile" / "sub" / "memory.db"))
    async with lifespan(create_server()) as ctx:
        assert ctx.db is None


async def test_empty_db_path_env_falls_back_to_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("REKAL_DB_PATH", "")
    names = {t.name for t in await create_server().list_tools()}
    assert names == {"memory_build_context", "memory_store", "memory_delete"}


async def test_lifespan_resolves_min_relevance_from_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REKAL_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("REKAL_MIN_RELEVANCE", "0.3")
    async with lifespan(create_server()) as ctx:
        assert ctx.min_relevance == 0.3
