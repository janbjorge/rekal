"""Tests for the rekal Claude Code hook commands (``rekal hook <event>``).

The plugin's hooks.json invokes these as ``uv run ... rekal hook <event>``, so
they are exercised through the typer CLI the same way Claude Code runs them:
recall runs in-process against the --db, and a payload is printed to stdout.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner, Result

from rekal.__main__ import app
from rekal.adapters.sqlite_adapter import SqliteDatabase

from .conftest import deterministic_embed

runner = CliRunner()

# The query recall path embeds; swap FastEmbedder for the deterministic test
# embedder so it never loads the real ONNX model.
patch_embedder = patch("rekal.embeddings.FastEmbedder", lambda: deterministic_embed)


async def make_db(path: str, *stores: tuple[str, str | None]) -> None:
    db = await SqliteDatabase.create(path, deterministic_embed)
    try:
        for content, project in stores:
            await db.store(content, project=project)
    finally:
        await db.close()


def injected_context(result: Result, event: str) -> str:
    assert result.exit_code == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == event
    return out["additionalContext"]


def tool_call(file_path: str) -> str:
    return json.dumps({"tool_input": {"file_path": file_path}})


# --- context-injection commands -------------------------------------------


def test_session_start_directive_when_no_memory() -> None:
    # Missing DB → recall degrades to empty, but the directive is still injected.
    result = runner.invoke(app, ["--db", "/nonexistent/db.sqlite", "hook", "session-start"])
    ctx = injected_context(result, "SessionStart")
    assert "rekal" in ctx
    assert "only" in ctx.lower()


def test_session_start_injects_directive_only() -> None:
    # SessionStart deliberately injects NO memories: query-less recency recall
    # is mostly the wrong topic in a multi-subsystem DB. Directive only.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(make_db(db_path, ("Uses Postgres", None)))

        result = runner.invoke(app, ["--db", db_path, "hook", "session-start"])
        ctx = injected_context(result, "SessionStart")
        assert "Uses Postgres" not in ctx
        assert "rekal" in ctx


def test_session_start_readonly_directive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REKAL_READONLY", "1")
    result = runner.invoke(app, ["--db", "/nonexistent/db.sqlite", "hook", "session-start"])
    ctx = injected_context(result, "SessionStart")
    assert "read-only" in ctx
    assert "--replaces" not in ctx


def test_session_start_puts_this_rekal_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    # Plugin hooks run rekal from uvx's cache, off PATH; the env file is how
    # the agent's own `rekal store` reaches the same version. Appended, so
    # another hook's lines survive.
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / "claude.env"
        env_file.write_text("export OTHER=1\n")
        monkeypatch.setenv("CLAUDE_ENV_FILE", str(env_file))
        runner.invoke(app, ["--db", "/nonexistent/db.sqlite", "hook", "session-start"])
        lines = env_file.read_text().splitlines()
        assert lines[0] == "export OTHER=1"
        assert lines[1] == f'export PATH={Path(sys.executable).parent}:"$PATH"'


def test_user_prompt_readonly_with_match(monkeypatch: pytest.MonkeyPatch) -> None:
    # Readonly + matching memory: block injected with trust header, no ids,
    # no store nudge (readonly per-turn directive is empty).
    monkeypatch.setenv("REKAL_READONLY", "1")
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(make_db(db_path, ("Ruff over Black for formatting", None)))

        with patch_embedder:
            result = runner.invoke(
                app,
                ["--db", db_path, "hook", "user-prompt-submit"],
                input=json.dumps({"prompt": "Ruff over Black for formatting"}),
            )
        ctx = injected_context(result, "UserPromptSubmit")
        assert "Ruff over Black" in ctx
        assert "(id " not in ctx
        assert "rekal store" not in ctx
        assert "cite anchors" in ctx  # trust header does the framing


def test_user_prompt_readonly_no_match_injects_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Readonly + nothing recalled = empty payload = zero bytes injected;
    # warm-empty must cost the same as cold.
    monkeypatch.setenv("REKAL_READONLY", "1")
    result = runner.invoke(
        app,
        ["--db", "/nonexistent/db.sqlite", "hook", "user-prompt-submit"],
        input=json.dumps({"prompt": "anything"}),
    )
    assert result.exit_code == 0
    assert result.stdout.strip() == ""


def test_session_start_directive_when_recall_fails() -> None:
    # A file that exists but is not a valid SQLite DB → recall raises internally
    # and degrades to directive-only; the hook must not crash.
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "not.db"
        bad.write_text("this is not a sqlite database")
        result = runner.invoke(app, ["--db", str(bad), "hook", "session-start"])
        ctx = injected_context(result, "SessionStart")
        assert "rekal" in ctx


def test_user_prompt_directive_when_recall_fails() -> None:
    # Corrupt DB → recall_text swallows the exception and the turn still gets
    # the write-mode directive alone.
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "not.db"
        bad.write_text("this is not a sqlite database")
        result = runner.invoke(
            app,
            ["--db", str(bad), "hook", "user-prompt-submit"],
            input=json.dumps({"prompt": "anything"}),
        )
        ctx = injected_context(result, "UserPromptSubmit")
        assert "rekal" in ctx


def test_user_prompt_injects_query_memory() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(make_db(db_path, ("Ruff over Black for formatting", None)))

        with patch_embedder:
            result = runner.invoke(
                app,
                ["--db", db_path, "hook", "user-prompt-submit"],
                input=json.dumps({"prompt": "Ruff over Black for formatting"}),
            )
        ctx = injected_context(result, "UserPromptSubmit")
        assert "Ruff over Black" in ctx
        assert "rekal" in ctx


def test_user_prompt_filler_injects_no_memory_block() -> None:
    # "do" and "that" occur in a minority of rows, where BM25 rates them as
    # rare terms; a filler prompt must still get the directive alone.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(
            make_db(
                db_path,
                ("Always do the schema migration before deploying", None),
                ("Note that the cache is disabled in tests", None),
                ("Ruff replaces flake8 and isort", None),
                ("Postgres runs in docker compose", None),
                ("Frontend bundles with vite", None),
            )
        )
        with patch_embedder:
            result = runner.invoke(
                app,
                ["--db", db_path, "hook", "user-prompt-submit"],
                input=json.dumps({"prompt": "yes do that"}),
            )
        ctx = injected_context(result, "UserPromptSubmit")
        assert "## rekal memory" not in ctx
        assert "rekal" in ctx


@pytest.mark.parametrize("stdin", ["", "{}", '{"prompt": ""}', "[]", "not json"])
def test_user_prompt_directive_when_no_prompt(stdin: str) -> None:
    # No usable prompt → recall skipped, directive-only. A stored memory would
    # appear if recall ran; assert it did not.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(make_db(db_path, ("SHOULD-NOT-APPEAR", None)))

        result = runner.invoke(app, ["--db", db_path, "hook", "user-prompt-submit"], input=stdin)
        ctx = injected_context(result, "UserPromptSubmit")
        assert "SHOULD-NOT-APPEAR" not in ctx
        assert "rekal" in ctx


# --- SessionEnd headless-save command --------------------------------------


def make_claude_stub(tmp: Path) -> tuple[Path, Path, Path]:
    """A fake `claude` binary recording its argv and guard env to files.

    The hook spawns it detached, so tests observe the spawn through these
    files rather than the process — no mocking of subprocess needed.
    """
    args_file = tmp / "record.args"
    env_file = tmp / "record.env"
    stub = tmp / "claude"
    stub.write_text(
        "#!/bin/sh\n"
        f'printf \'%s\\n\' "$@" > "{args_file}"\n'
        f'printf \'%s\' "$PATH" > "{tmp / "record.path"}"\n'
        f'printf \'%s\' "$REKAL_SESSION_END_SAVE" > "{env_file}"\n'
    )
    stub.chmod(0o755)
    return stub, args_file, env_file


def wait_for(path: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.01)
    raise AssertionError(f"{path} never appeared")


def session_end_payload(transcript: Path) -> str:
    return json.dumps({"transcript_path": str(transcript)})


def test_session_end_spawns_headless_save() -> None:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        stub, args_file, env_file = make_claude_stub(tmp)
        transcript = tmp / "transcript.jsonl"
        transcript.write_text("{}")

        result = runner.invoke(
            app,
            ["hook", "session-end", "--claude-bin", str(stub)],
            input=session_end_payload(transcript),
        )
        assert result.exit_code == 0
        assert result.stdout.strip() == ""  # nothing injected, nothing printed

        wait_for(args_file)
        wait_for(env_file)
        argv = args_file.read_text().splitlines()
        assert argv[0] == "-p"
        assert str(transcript) in argv[1]  # prompt names the transcript
        assert "rekal-save" in argv[1]
        assert "--allowedTools" in argv
        allowed = argv[argv.index("--allowedTools") + 1].split(",")
        assert allowed == ["Bash(rekal recall:*)", "Bash(rekal store:*)"]
        assert "--restricted" in argv
        assert argv[argv.index("--tools") + 1] == "Read,Bash"
        assert argv[argv.index("--add-dir") + 1] == str(transcript.parent)
        assert env_file.read_text() == "1"  # child carries the recursion guard
        # The bare `rekal` in the prompt resolves to this rekal first.
        child_path = (tmp / "record.path").read_text().split(os.pathsep)
        assert child_path[0] == str(Path(sys.executable).parent)


def test_session_end_recursion_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # The headless save's own SessionEnd must not spawn another save.
    monkeypatch.setenv("REKAL_SESSION_END_SAVE", "1")
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        stub, args_file, _ = make_claude_stub(tmp)
        transcript = tmp / "transcript.jsonl"
        transcript.write_text("{}")

        result = runner.invoke(
            app,
            ["hook", "session-end", "--claude-bin", str(stub)],
            input=session_end_payload(transcript),
        )
        assert result.exit_code == 0
        time.sleep(0.2)
        assert not args_file.exists()


@pytest.mark.parametrize(
    "stdin",
    ["", "{}", "[]", "not json", '{"transcript_path": ""}', '{"transcript_path": 7}'],
)
def test_session_end_no_usable_transcript(stdin: str) -> None:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        stub, args_file, _ = make_claude_stub(tmp)

        result = runner.invoke(
            app, ["hook", "session-end", "--claude-bin", str(stub)], input=stdin
        )
        assert result.exit_code == 0
        time.sleep(0.2)
        assert not args_file.exists()


def test_session_end_missing_transcript_file() -> None:
    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        stub, args_file, _ = make_claude_stub(tmp)

        result = runner.invoke(
            app,
            ["hook", "session-end", "--claude-bin", str(stub)],
            input=session_end_payload(tmp / "gone.jsonl"),
        )
        assert result.exit_code == 0
        time.sleep(0.2)
        assert not args_file.exists()


def test_session_end_claude_binary_not_found() -> None:
    # No claude on PATH → exit 0 silently; session exit must never break.
    with tempfile.TemporaryDirectory() as tmp_str:
        transcript = Path(tmp_str) / "transcript.jsonl"
        transcript.write_text("{}")
        result = runner.invoke(
            app,
            ["hook", "session-end", "--claude-bin", "rekal-test-no-such-binary"],
            input=session_end_payload(transcript),
        )
        assert result.exit_code == 0
        assert result.stdout.strip() == ""


# --- PreToolUse memory-file redirect commands -----------------------------


@pytest.mark.parametrize("command", ["block-memory-writes", "redirect-memory-reads"])
@pytest.mark.parametrize(
    "path",
    [
        "/proj/MEMORY.md",
        "/proj/MEMORIES.md",
        "MEMORY.TXT",
        r"C:\proj\MEMORY.md",
    ],
)
def test_memory_paths_are_denied(command: str, path: str) -> None:
    result = runner.invoke(app, ["hook", command], input=tool_call(path))
    assert result.exit_code == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    assert out["permissionDecision"] == "deny"
    assert "memory" in out["permissionDecisionReason"].lower()


@pytest.mark.parametrize("command", ["block-memory-writes", "redirect-memory-reads"])
@pytest.mark.parametrize(
    "path",
    [
        "/proj/src/main.py",
        "/proj/CLAUDE.md",
        "/proj/notes.md",
        "/proj/README.md",
        "/proj/memory.md",
        "/proj/docs/memory.md",
        "/proj/memories.txt",
        "",
    ],
)
def test_non_memory_paths_pass_through(command: str, path: str) -> None:
    result = runner.invoke(app, ["hook", command], input=tool_call(path) if path else "{}")
    assert result.exit_code == 0
    assert result.stdout.strip() == ""


def test_user_prompt_min_relevance_gate_injects_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A matching memory exists, but the relevance floor gates it out: the
    # readonly payload must be EMPTY (degrade to cold), not a weak-match block.
    monkeypatch.setenv("REKAL_READONLY", "1")
    monkeypatch.setenv("REKAL_MIN_RELEVANCE", "1.0")
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(make_db(db_path, ("Ruff over Black for formatting", None)))

        with patch_embedder:
            result = runner.invoke(
                app,
                ["--db", db_path, "hook", "user-prompt-submit"],
                input=json.dumps({"prompt": "formatting"}),
            )
        assert result.exit_code == 0
        assert result.stdout.strip() == ""


def moderate_cosine_embed(text: str) -> bytes:
    # Unit vectors: the query is e0, every other text sits at cosine 0.8 to it.
    # L2 = sqrt(2 - 2*0.8) ~ 0.632, vec = 1 - L2 ~ 0.368, relevance ~ 0.184.
    cos = 1.0 if text == "alphaquery" else 0.8
    vec = [0.0] * 384
    vec[0] = cos
    vec[1] = math.sqrt(1.0 - cos * cos)
    return struct.pack("384f", *vec)


def test_user_prompt_injects_old_moderate_match() -> None:
    # A decades-old moderate semantic match: age must not gate the hook.
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")

        async def seed() -> None:
            db = await SqliteDatabase.create(db_path, moderate_cosine_embed)
            try:
                await db.store("zzzmemory")
                await db.db.execute("UPDATE memories SET created_at = '2000-01-01 00:00:00'")
                await db.db.commit()
            finally:
                await db.close()

        asyncio.run(seed())
        with patch("rekal.embeddings.FastEmbedder", lambda: moderate_cosine_embed):
            result = runner.invoke(
                app,
                ["--db", db_path, "hook", "user-prompt-submit"],
                input=json.dumps({"prompt": "alphaquery"}),
            )
        assert "zzzmemory" in injected_context(result, "UserPromptSubmit")


def test_user_prompt_scopes_recall_to_env_project(monkeypatch: pytest.MonkeyPatch) -> None:
    # Memories stored under $REKAL_PROJECT must be recalled under it; a hook
    # that dropped the scope would search project=None and inject nothing.
    monkeypatch.setenv("REKAL_PROJECT", "proj")
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        asyncio.run(make_db(db_path, ("Ruff over Black for formatting", "proj")))

        with patch_embedder:
            result = runner.invoke(
                app,
                ["--db", db_path, "hook", "user-prompt-submit"],
                input=json.dumps({"prompt": "Ruff over Black for formatting"}),
            )
        ctx = injected_context(result, "UserPromptSubmit")
        assert "Ruff over Black" in ctx
        assert "(project: proj)" in ctx


@pytest.mark.parametrize("command", ["block-memory-writes", "redirect-memory-reads"])
@pytest.mark.parametrize(
    "stdin",
    ["", "not json", "[]", '{"tool_input": "x"}', '{"tool_input": {"file_path": 7}}'],
)
def test_pretooluse_hooks_ignore_unusable_stdin(command: str, stdin: str) -> None:
    result = runner.invoke(app, ["hook", command], input=stdin)
    assert result.exit_code == 0
    assert result.stdout == ""


def test_cli_import_stays_light() -> None:
    code = (
        "import sys, rekal.__main__; "
        "print([m for m in ('rekal.config', 'pydantic', 'yaml') if m in sys.modules])"
    )
    out = subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)
    assert out.stdout.strip() == "[]"
