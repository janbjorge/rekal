"""Tests for CLI entry point."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner, Result

from rekal.__main__ import (
    EXIT_NOT_FOUND,
    EXIT_USAGE,
    MAX_MEMORY_CHARS,
    app,
    main,
    run_export,
    run_health,
    run_prune,
    run_recall,
)
from rekal.adapters.sqlite_adapter import SqliteDatabase
from rekal.models import MemoryResult

from .conftest import deterministic_embed

# recall/open_db build their own FastEmbedder (lazily imported from
# rekal.embeddings); swap it for the deterministic test embedder so the query
# path never loads (or downloads) the real ONNX model.
patch_embedder = patch("rekal.embeddings.FastEmbedder", lambda: deterministic_embed)


async def test_run_health(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.store("Test memory")
        await db.close()

        await run_health(db_path)
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert data["total_memories"] == 1


async def test_run_health_no_db() -> None:
    with pytest.raises(SystemExit):
        await run_health("/nonexistent/path/db.sqlite")


async def test_run_export(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.store("Export me")
        await db.close()

        await run_export(db_path)
        captured = capsys.readouterr()
        data = json.loads(captured.out)
        assert len(data) == 1
        assert data[0]["content"] == "Export me"


async def test_run_export_no_db() -> None:
    with pytest.raises(SystemExit):
        await run_export("/nonexistent/path/db.sqlite")


async def test_run_recall_timeline_json(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.store("First fact")
        await db.store("Second fact")
        await db.close()

        await run_recall(db_path, project=None, query=None, limit=10, fmt="json")
        data = json.loads(capsys.readouterr().out)
        contents = {m["content"] for m in data}
        assert contents == {"First fact", "Second fact"}


async def test_run_recall_timeline_text(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.store("A durable fact")
        await db.close()

        await run_recall(db_path, project=None, query=None, limit=10, fmt="text")
        out = capsys.readouterr().out
        assert out.startswith("## rekal memory\n")
        assert "A durable fact" in out
        assert "(id " in out  # write-mode render keeps ids for replaces=
        assert "### [memory] (as of " in out


async def test_run_recall_query(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.store("Ruff over Black for formatting")
        await db.close()

        with patch_embedder:
            await run_recall(
                db_path, project=None, query="Ruff over Black for formatting", limit=5, fmt="json"
            )
        data = json.loads(capsys.readouterr().out)
        assert isinstance(data, list)
        assert any(m["content"] == "Ruff over Black for formatting" for m in data)
        assert all(m["relevance"] is not None for m in data)


async def test_run_recall_project_scope(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.store("Scoped fact", project="acme")
        await db.store("Other fact", project="other")
        await db.close()

        await run_recall(db_path, project="acme", query=None, limit=10, fmt="text")
        out = capsys.readouterr().out
        assert out.startswith("## rekal memory (project: acme)\n")
        assert "Scoped fact" in out
        assert "Other fact" not in out


async def test_run_recall_empty_db_text(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.close()

        await run_recall(db_path, project=None, query=None, limit=10, fmt="text")
        assert capsys.readouterr().out == ""


async def test_run_recall_empty_db_json(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.close()

        await run_recall(db_path, project=None, query=None, limit=10, fmt="json")
        assert json.loads(capsys.readouterr().out) == []


async def test_run_recall_missing_db_text(capsys: pytest.CaptureFixture[str]) -> None:
    # Missing DB must NOT raise (unlike health/export) — recall degrades silently.
    await run_recall("/nonexistent/db.sqlite", project=None, query=None, limit=10, fmt="text")
    assert capsys.readouterr().out == ""


async def test_run_recall_missing_db_json(capsys: pytest.CaptureFixture[str]) -> None:
    await run_recall("/nonexistent/db.sqlite", project=None, query=None, limit=10, fmt="json")
    assert json.loads(capsys.readouterr().out) == []


def test_main_recall(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def setup() -> None:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            await db.store("Env-scoped fact", project="fromenv")
            await db.close()

        asyncio.run(setup())

        # No --project flag → falls back to $REKAL_PROJECT.
        monkeypatch.setenv("REKAL_PROJECT", "fromenv")
        with (
            patch_embedder,
            patch("sys.argv", ["rekal", "--db", db_path, "recall", "--query", "Env-scoped fact"]),
            pytest.raises(SystemExit) as e,
        ):
            main()
        assert e.value.code in (0, None)
        assert "Env-scoped fact" in capsys.readouterr().out


def test_main_recall_leading_dash_query() -> None:
    # `--query=-x` must parse as a value, not be mistaken for a flag.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def setup() -> None:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            await db.close()

        asyncio.run(setup())

        with (
            patch_embedder,
            patch("sys.argv", ["rekal", "--db", db_path, "recall", "--query=-dashy"]),
            pytest.raises(SystemExit) as e,
        ):
            main()
        assert e.value.code in (0, None)


def test_main_health() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def setup() -> None:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            await db.close()

        asyncio.run(setup())

        with (
            patch("sys.argv", ["rekal", "--db", db_path, "health"]),
            pytest.raises(SystemExit) as e,
        ):
            main()
        assert e.value.code in (0, None)


async def test_run_prune_no_db() -> None:
    with pytest.raises(SystemExit):
        await run_prune(
            "/nonexistent/path/db.sqlite",
            project="x",
            older_than_days=None,
            before=None,
            yes=True,
        )


async def test_run_prune_requires_filter(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.close()

        with pytest.raises(SystemExit):
            await run_prune(
                db_path,
                project=None,
                older_than_days=None,
                before=None,
                yes=False,
            )
        captured = capsys.readouterr()
        assert "Refusing to prune" in captured.out


async def test_run_prune_dry_run(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        mid = await db.store("Drop", project="trash")
        await db.close()

        await run_prune(
            db_path,
            project="trash",
            older_than_days=None,
            before=None,
            yes=False,
        )
        captured = capsys.readouterr()
        assert "Matched 1" in captured.out
        assert "Dry run only" in captured.out

        # Memory still present
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        try:
            assert await db.get(mid) is not None
        finally:
            await db.close()


async def test_run_prune_executes(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        mid = await db.store("Drop", project="trash")
        await db.close()

        await run_prune(
            db_path,
            project="trash",
            older_than_days=7,
            before=None,
            yes=True,
        )
        captured = capsys.readouterr()
        assert "Matched" in captured.out

        db = await SqliteDatabase.create(db_path, deterministic_embed)
        try:
            # 7-day cutoff means just-stored memory is NOT older than 7 days,
            # so combined filter (project=trash AND before=now-7d) should not match.
            assert await db.get(mid) is not None
        finally:
            await db.close()


async def test_run_prune_executes_with_only_project(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        mid = await db.store("Drop", project="trash")
        await db.close()

        await run_prune(
            db_path,
            project="trash",
            older_than_days=None,
            before=None,
            yes=True,
        )
        captured = capsys.readouterr()
        assert "Deleted 1" in captured.out

        db = await SqliteDatabase.create(db_path, deterministic_embed)
        try:
            assert await db.get(mid) is None
        finally:
            await db.close()


async def test_run_prune_no_matches(capsys: pytest.CaptureFixture[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.close()

        await run_prune(
            db_path,
            project="ghost",
            older_than_days=None,
            before=None,
            yes=True,
        )
        captured = capsys.readouterr()
        assert "Matched 0" in captured.out


async def test_run_prune_before_rejects_garbage() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        mid = await db.store("Keep", project="p")
        await db.close()

        with pytest.raises(SystemExit) as exc:
            await run_prune(
                db_path, project=None, older_than_days=None, before="yesterday", yes=True
            )
        assert exc.value.code == 2

        db = await SqliteDatabase.create(db_path, deterministic_embed)
        try:
            assert await db.get(mid) is not None
        finally:
            await db.close()


async def test_run_prune_before_iso_t_separator_is_normalized() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        mid = await db.store("Keep", project="p")
        await db.db.execute(
            "UPDATE memories SET created_at = ? WHERE id = ?", ("2026-12-01 10:00:00", mid)
        )
        await db.db.commit()
        await db.close()

        await run_prune(
            db_path,
            project=None,
            older_than_days=None,
            before="2026-12-01T00:00:00",
            yes=True,
        )

        db = await SqliteDatabase.create(db_path, deterministic_embed)
        try:
            assert await db.get(mid) is not None
        finally:
            await db.close()


async def test_run_prune_before_converts_offset_to_utc(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        await db.close()

        await run_prune(
            db_path,
            project=None,
            older_than_days=None,
            before="2026-12-01T02:00:00+02:00",
            yes=False,
        )
        assert "before=2026-12-01 00:00:00" in capsys.readouterr().out


def test_main_prune() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def setup() -> None:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            await db.store("Drop", project="trash")
            await db.close()

        asyncio.run(setup())

        with (
            patch("sys.argv", ["rekal", "--db", db_path, "prune", "--project", "trash", "--yes"]),
            pytest.raises(SystemExit) as e,
        ):
            main()
        assert e.value.code in (0, None)


def test_main_export() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def setup() -> None:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            await db.close()

        asyncio.run(setup())

        with (
            patch("sys.argv", ["rekal", "--db", db_path, "export"]),
            pytest.raises(SystemExit) as e,
        ):
            main()
        assert e.value.code in (0, None)


async def test_run_prune_rejects_before_with_older_than_days() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db = await SqliteDatabase.create(db_path, deterministic_embed)
        mid = await db.store("Keep", project="p")
        await db.db.execute(
            "UPDATE memories SET created_at = ? WHERE id = ?", ("2026-06-01 00:00:00", mid)
        )
        await db.db.commit()
        await db.close()

        with pytest.raises(SystemExit) as exc:
            await run_prune(
                db_path, project=None, older_than_days=30, before="2026-01-01", yes=True
            )
        assert exc.value.code == 2

        db = await SqliteDatabase.create(db_path, deterministic_embed)
        try:
            assert await db.get(mid) is not None
        finally:
            await db.close()


def test_main_prune_rejects_negative_older_than_days() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def setup() -> None:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            await db.store("Keep", project="p")
            await db.close()

        async def count() -> int:
            db = await SqliteDatabase.create(db_path, deterministic_embed)
            cur = await db.db.execute("SELECT count(*) FROM memories")
            row = await cur.fetchone()
            await db.close()
            assert row is not None
            return int(row[0])

        asyncio.run(setup())
        argv = ["rekal", "--db", db_path, "prune", "--older-than-days", "-1", "--yes"]
        with patch("sys.argv", argv), pytest.raises(SystemExit) as e:
            main()
        assert e.value.code == 2
        assert asyncio.run(count()) == 1


# --- store / delete ---------------------------------------------------------

cli = CliRunner()


async def read_all(db_path: str) -> list[MemoryResult]:
    async with SqliteDatabase.session(db_path, deterministic_embed) as db:
        return await db.memory_timeline(limit=100)


def invoke(db_path: str, *args: str, stdin: str | None = None) -> Result:
    with patch_embedder:
        return cli.invoke(app, ["--db", db_path, *args], input=stdin)


def test_store_creates_db_and_prints_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REKAL_PROJECT", raising=False)
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "nested" / "memory.db")
        result = invoke(db_path, "store", "Ruff over Black", "--tag", "style", "--tag", "ruff")
        assert result.exit_code == 0
        memory_id = result.stdout.split()[2]
        [memory] = asyncio.run(read_all(db_path))
        assert result.stdout.strip() == f"Stored memory {memory.id}"
        assert memory_id == memory.id
        assert memory.content == "Ruff over Black"
        assert memory.tags == ["style", "ruff"]
        assert memory.project is None


def test_store_reads_stdin_and_uses_env_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REKAL_PROJECT", "env-proj")
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        brief = "Auth brief — keywords: jwt\nMechanism line.\nDeviations: none found\n"
        assert invoke(db_path, "store", stdin=brief).exit_code == 0
        assert invoke(db_path, "store", "-", stdin="Second via dash").exit_code == 0
        memories = asyncio.run(read_all(db_path))
        assert {m.content for m in memories} == {brief.strip(), "Second via dash"}
        assert {m.project for m in memories} == {"env-proj"}


def test_store_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        result = invoke(db_path, "store", "A fact", "--format", "json")
        assert result.exit_code == 0
        [memory] = asyncio.run(read_all(db_path))
        assert json.loads(result.stdout) == {"id": memory.id, "replaces": None}


def test_store_replaces_keeps_old_project_and_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REKAL_PROJECT", "frontend")
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        invoke(db_path, "store", "Old backend fact", "--project", "backend", "--tag", "deploy")
        [old] = asyncio.run(read_all(db_path))
        result = invoke(db_path, "store", "New backend fact", "--replaces", old.id)
        assert result.exit_code == 0
        [new] = asyncio.run(read_all(db_path))
        assert result.stdout.strip() == f"Stored memory {new.id} (replaces {old.id})"
        assert (new.content, new.project, new.tags) == ("New backend fact", "backend", ["deploy"])


def test_store_replaces_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        invoke(db_path, "store", "Old fact")
        [old] = asyncio.run(read_all(db_path))
        result = invoke(db_path, "store", "New fact", "--replaces", old.id, "--format", "json")
        [new] = asyncio.run(read_all(db_path))
        assert json.loads(result.stdout) == {"id": new.id, "replaces": old.id}


def test_store_replaces_missing_id_exits_not_found() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        result = invoke(db_path, "store", "Replacement", "--replaces", "nonexistent")
        assert result.exit_code == EXIT_NOT_FOUND
        assert "not found" in result.stderr
        assert asyncio.run(read_all(db_path)) == []


@pytest.mark.parametrize(
    ("args", "stdin", "message"),
    [
        (["store"], "   \n", "Nothing to store"),
        (["store", "x" * (MAX_MEMORY_CHARS + 1)], None, "limit is"),
    ],
)
def test_store_rejects_bad_content(args: list[str], stdin: str | None, message: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        result = invoke(db_path, *args, stdin=stdin)
        assert result.exit_code == EXIT_USAGE
        assert message in result.stderr
        assert not Path(db_path).exists()


def test_store_accepts_content_at_the_limit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        assert invoke(db_path, "store", "x" * MAX_MEMORY_CHARS).exit_code == 0


@pytest.mark.parametrize(
    ("fmt", "expected"), [("text", "Deleted memory {id}\n"), ("json", '{{"deleted": "{id}"}}\n')]
)
def test_delete(fmt: str, expected: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        invoke(db_path, "store", "To delete")
        [memory] = asyncio.run(read_all(db_path))
        result = invoke(db_path, "delete", memory.id, "--format", fmt)
        assert result.exit_code == 0
        assert result.stdout == expected.format(id=memory.id)
        assert asyncio.run(read_all(db_path)) == []


def test_delete_missing_id_exits_not_found() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        invoke(db_path, "store", "Keep me")
        result = invoke(db_path, "delete", "nonexistent")
        assert result.exit_code == EXIT_NOT_FOUND
        assert "not found" in result.stderr


def test_recall_finds_what_store_wrote() -> None:
    # The round trip an agent runs: store, then recall by topic, with the id
    # it would pass to --replaces.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "memory.db")
        invoke(db_path, "store", "Deploys run through the blue-green pipeline")
        [memory] = asyncio.run(read_all(db_path))
        result = invoke(
            db_path, "recall", "--query", "Deploys run through the blue-green pipeline"
        )
        assert result.exit_code == 0
        assert f"(id {memory.id})" in result.stdout
