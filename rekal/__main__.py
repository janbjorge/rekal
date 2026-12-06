"""CLI entry point: rekal mcp|recall|health|export|prune, plus rekal hook <event>."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

import typer

from rekal import hooks

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from rekal.adapters.sqlite_adapter import SqliteDatabase
    from rekal.models import MemoryResult

RecallFormat = Literal["text", "json"]

APP_HELP = """\
rekal: long-term memory for coding agents, in one SQLite file.

Recall with `rekal recall --query '<topic terms>'`; store with
`rekal store '<fact>'` (`--replaces <id>` updates a memory in place).

Exit codes: 0 ok, 1 not found, 2 bad input, 3 memory is read-only."""

# Distinct exit codes let an agent branch on the outcome without parsing text.
EXIT_NOT_FOUND = 1
EXIT_USAGE = 2
EXIT_READONLY = 3

# One memory must fit the 4800-char recall budget with its header.
MAX_MEMORY_CHARS = 4000

app = typer.Typer(add_completion=False, no_args_is_help=True, help=APP_HELP)
hook_app = typer.Typer(help="Claude Code hook handlers (read hook JSON on stdin).")
app.add_typer(hook_app, name="hook", hidden=True)


def get_db_path(db: str | None) -> str:
    # Lazy import: PreToolUse hooks must never load pydantic/yaml.
    from rekal.config import resolve_db_path

    return resolve_db_path(db)


@asynccontextmanager
async def open_db(db_path: str) -> AsyncIterator[SqliteDatabase]:
    """Open the memory DB for a command, exiting 1 if the file is missing.

    The embedder/sqlite-adapter imports are deferred inside this helper so the
    hook CLI path (which never opens a DB for health/export/prune) stays light.
    """
    from rekal.adapters.sqlite_adapter import SqliteDatabase
    from rekal.config import resolve_readonly
    from rekal.embeddings import FastEmbedder

    if not Path(db_path).exists():
        print(f"Database not found: {db_path}")
        sys.exit(1)
    # Frozen DBs (benchmark seeds) must stay inspectable: health/export open
    # read-only when the file is unwritable instead of failing on migration.
    async with SqliteDatabase.session(
        db_path, FastEmbedder(), readonly=resolve_readonly(db_path)
    ) as db:
        yield db


async def run_serve() -> None:  # pragma: no cover (interactive stdio server)
    from rekal.adapters.mcp_adapter import create_server

    await create_server().run_stdio_async()


async def run_health(db_path: str) -> None:
    async with open_db(db_path) as db:
        report = await db.memory_health()
        print(json.dumps(report.model_dump(), indent=2))


async def run_export(db_path: str) -> None:
    async with open_db(db_path) as db:
        memories = await db.memory_timeline(limit=100_000)
        data = [m.model_dump() for m in memories]
        print(json.dumps(data, indent=2))


# Trust framing lives with the memories themselves: injected knowledge is only
# cheaper than reading files if the model acts on it instead of re-verifying,
# and provenance anchors + an explicit do-not-re-check instruction are what
# make that happen (bare facts get re-derived).
RECALL_HEADER = (
    "Facts below were verified against this codebase when learned; file:line "
    "anchors mark where. Build on them directly — cite anchors instead of "
    "re-opening files to re-check what a memory already states. Read code "
    "only for what these do not cover."
)

# When a long task drifts past what the prompt-matched block covers, the
# shell CLI is the escalation channel. It is priced like any other shell call
# but returns distilled, anchored briefs instead of raw file text. Write-mode
# sessions already get this pointer from their directive, so it ships only in
# the readonly header.
RECALL_ESCALATION = (
    "If you need stored knowledge on a topic this block does not cover, run "
    "`rekal recall --query '<topic terms>'` in the shell before re-deriving "
    "it from source."
)

# ~1200 tokens. Injection is paid on every turn via the cached prefix, so the
# block is budgeted; whole memories only (a truncated brief is a corrupted
# brief), highest-scored first. A memory that does not fit is skipped, not a
# stop: later, smaller memories still fill the remaining budget. The top hit
# always ships even when it alone exceeds the budget; nothing follows it then.
# Recalled memories that were not shown follow as one-line pointers, outside
# this budget: a fixed per-prompt cost bounded by construction at most
# limit - 1 lines of about RECALL_POINTER_CHARS characters plus a label.
RECALL_BUDGET_CHARS = 4800

# A memory's first non-empty line is its title; pointers cut it here.
RECALL_POINTER_CHARS = 120

# Pointers make a match that did not fit discoverable, so the agent can pull
# it through whichever recall channel its session has.
RECALL_POINTERS_HEADER = (
    "Also matched, not shown (titles only). Recall one with "
    "`rekal recall --query '<its title words>'`:"
)


def memory_block(memory: MemoryResult, *, readonly: bool) -> str:
    """One rendered memory: '### [tag] (as of date)' header + raw content.

    The id is only useful to pass back as ``replaces=`` on a store, so it is
    omitted in readonly sessions where no store tool exists.
    """
    label = memory.tags[0] if memory.tags else "memory"
    as_of = f" (as of {memory.created_at[:10]})" if memory.created_at else ""
    suffix = "" if readonly else f" (id {memory.id})"
    return f"### [{label}]{as_of}{suffix}\n{memory.content}"


def memory_pointer(memory: MemoryResult) -> str:
    """One not-shown memory: '- [tag] <title>', the title being its first
    non-empty line cut to RECALL_POINTER_CHARS with a trailing ellipsis."""
    label = memory.tags[0] if memory.tags else "memory"
    title = next((line.strip() for line in memory.content.splitlines() if line.strip()), "")
    if len(title) > RECALL_POINTER_CHARS:
        title = title[:RECALL_POINTER_CHARS] + "\u2026"
    return f"- [{label}] {title}"


def render_recall(
    memories: list[MemoryResult],
    *,
    project: str | None,
    fmt: RecallFormat,
    readonly: bool = False,
) -> str:
    """Render memories for hook injection. Empty text renders to "" (inject
    nothing); empty JSON renders to "[]"."""
    if fmt == "json":
        return json.dumps([m.model_dump() for m in memories], indent=2)
    if not memories:
        return ""
    scope = f" (project: {project})" if project else ""
    header = f"{RECALL_HEADER} {RECALL_ESCALATION}" if readonly else RECALL_HEADER
    parts = [f"## rekal memory{scope}\n{header}"]
    used = len(parts[0])
    hidden: list[MemoryResult] = []
    for i, memory in enumerate(memories):
        block = memory_block(memory, readonly=readonly)
        size = len(block) + 2  # + the "\n\n" joining it to the previous part
        if i > 0 and used + size > RECALL_BUDGET_CHARS:
            hidden.append(memory)
            continue
        parts.append(block)
        used += size
    if hidden:
        parts.append("\n".join([RECALL_POINTERS_HEADER, *map(memory_pointer, hidden)]))
    return "\n\n".join(parts)


async def recall_memories(
    db_path: str, *, project: str | None, query: str | None, limit: int, readonly: bool
) -> list[MemoryResult]:
    """Fetch memories for recall. A missing DB yields ``[]`` (health/export error instead).

    ``readonly`` is resolved ONCE by the caller and used for both the DB open
    here and the render there, so the two can never disagree."""
    if not Path(db_path).exists():
        return []

    from rekal.adapters.sqlite_adapter import SqliteDatabase
    from rekal.embeddings import FastEmbedder

    async with SqliteDatabase.session(db_path, FastEmbedder(), readonly=readonly) as db:
        if query:
            # Query path embeds the query and runs hybrid search directly.
            # min_relevance is the injection gate, floored on recency-free
            # relevance: when the best match is weak, injecting NOTHING (the
            # turn degrades to cold) beats injecting a tangential brief that
            # sends the model on extra verification work.
            from rekal.config import find_config_file, load_file_config, resolve_min_relevance
            from rekal.scoring import resolve_weights

            file_config = load_file_config(find_config_file())
            return await db.search(
                query,
                limit=limit,
                project=project,
                weights=resolve_weights(file_config),
                min_relevance=resolve_min_relevance(file_config),
            )
        # No query (CLI `recall` without --query): recency-ordered, no
        # embedding needed for ranking.
        return await db.memory_timeline(project=project, limit=limit)


async def run_recall(
    db_path: str,
    *,
    project: str | None,
    query: str | None,
    limit: int,
    fmt: RecallFormat,
) -> None:
    from rekal.config import resolve_readonly

    readonly = resolve_readonly(db_path)
    memories = await recall_memories(
        db_path, project=project, query=query, limit=limit, readonly=readonly
    )
    output = render_recall(memories, project=project, fmt=fmt, readonly=readonly)
    if output:
        print(output)


def fail(message: str, code: int) -> typer.Exit:
    """Print *message* to stderr and return the exit to raise with *code*."""
    print(message, file=sys.stderr)
    return typer.Exit(code)


def read_content(content: str | None) -> str:
    """The memory text: the argument, or stdin when it is omitted or `-`.

    Stdin takes a multi-line brief from a heredoc without shell quoting."""
    text = sys.stdin.read() if content in (None, "-") else content
    text = (text or "").strip()
    if not text:
        raise fail("Nothing to store: pass the memory as an argument or on stdin.", EXIT_USAGE)
    if len(text) > MAX_MEMORY_CHARS:
        raise fail(
            f"Memory is {len(text)} characters; the limit is {MAX_MEMORY_CHARS}. "
            "Distill it, or split it into separate memories.",
            EXIT_USAGE,
        )
    return text


def ensure_writable(db_path: str) -> None:
    from rekal.config import resolve_readonly

    if resolve_readonly(db_path):
        raise fail(f"rekal memory is read-only here ({db_path}); nothing changed.", EXIT_READONLY)


async def run_store(
    db_path: str,
    content: str,
    *,
    project: str | None,
    tags: list[str] | None,
    replaces: str | None,
    fmt: RecallFormat,
) -> None:
    """Store a memory, creating the DB on first use. `replaces` swaps an
    existing memory for this one; its project and tags carry over unless given."""
    from rekal.adapters.sqlite_adapter import SqliteDatabase
    from rekal.embeddings import FastEmbedder

    ensure_writable(db_path)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    async with SqliteDatabase.session(db_path, FastEmbedder()) as db:
        if replaces is None:
            memory_id = await db.store(content, project=project, tags=tags)
        else:
            try:
                memory_id = await db.replace(replaces, content, project=project, tags=tags)
            except ValueError:
                raise fail(
                    f"Memory {replaces} not found; nothing stored.", EXIT_NOT_FOUND
                ) from None
    if fmt == "json":
        print(json.dumps({"id": memory_id, "replaces": replaces}))
    elif replaces is None:
        print(f"Stored memory {memory_id}")
    else:
        print(f"Stored memory {memory_id} (replaces {replaces})")


async def run_delete(db_path: str, memory_id: str, *, fmt: RecallFormat) -> None:
    ensure_writable(db_path)
    async with open_db(db_path) as db:
        deleted = await db.delete(memory_id)
    if not deleted:
        raise fail(f"Memory {memory_id} not found", EXIT_NOT_FOUND)
    if fmt == "json":
        print(json.dumps({"deleted": memory_id}))
    else:
        print(f"Deleted memory {memory_id}")


async def run_prune(
    db_path: str,
    *,
    project: str | None,
    older_than_days: int | None,
    before: str | None,
    yes: bool,
) -> None:
    # Existence is checked up front so a missing DB beats the no-filter error
    # below; open_db re-checks it when we actually open.
    if not Path(db_path).exists():
        print(f"Database not found: {db_path}")
        sys.exit(1)

    if before is not None and older_than_days is not None:
        print("--before and --older-than-days cannot be combined; pass only one.")
        sys.exit(2)

    cutoff = None
    if before is not None:
        try:
            parsed = datetime.fromisoformat(before)
        except ValueError:
            print(
                f"Invalid --before value {before!r}: use YYYY-MM-DD or "
                '"YYYY-MM-DD HH:MM:SS", optionally with a UTC offset.'
            )
            sys.exit(2)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC)
        cutoff = parsed.strftime("%Y-%m-%d %H:%M:%S")
    if older_than_days is not None:
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )

    if project is None and cutoff is None:
        print("Refusing to prune without a filter. Use --project, --older-than-days, or --before.")
        sys.exit(2)

    async with open_db(db_path) as db:
        matched = await db.prune(project=project, before=cutoff, dry_run=True)
        scope_parts = []
        if project is not None:
            scope_parts.append(f"project={project}")
        if cutoff is not None:
            scope_parts.append(f"before={cutoff}")
        scope = ", ".join(scope_parts)
        print(f"Matched {len(matched)} memories ({scope}).")

        if not yes:
            if matched:
                print("Dry run only. Pass --yes to delete.")
            return
        if not matched:
            return

        deleted = await db.prune(project=project, before=cutoff, dry_run=False)
        print(f"Deleted {len(deleted)} memories.")


@app.callback()
def root(
    ctx: typer.Context,
    db: Annotated[str | None, typer.Option("--db", help="Path to SQLite database file")] = None,
) -> None:
    ctx.obj = db


@app.command(help="Run the stdio MCP server (what Claude Code connects to)")
def mcp() -> None:  # pragma: no cover (interactive stdio server)
    asyncio.run(run_serve())


@app.command(help="Show database health report")
def health(ctx: typer.Context) -> None:
    asyncio.run(run_health(get_db_path(ctx.obj)))


@app.command(help="Export all memories as JSON")
def export(ctx: typer.Context) -> None:
    asyncio.run(run_export(get_db_path(ctx.obj)))


@app.command(
    help=(
        "Recall memories: hybrid search on --query, else the most recent. Text is "
        "what the hook injects (with ids to pass to `store --replaces`)."
    )
)
def recall(
    ctx: typer.Context,
    project: Annotated[
        str | None, typer.Option(help="Scope to this project (default: $REKAL_PROJECT)")
    ] = None,
    query: Annotated[
        str | None, typer.Option(help="Hybrid-search query. Omit for recency-ordered recall.")
    ] = None,
    limit: Annotated[int, typer.Option(min=1, max=50, help="Max memories to return")] = 10,
    fmt: Annotated[RecallFormat, typer.Option("--format", help="Output format")] = "text",
) -> None:
    asyncio.run(
        run_recall(
            get_db_path(ctx.obj),
            project=project or os.environ.get("REKAL_PROJECT"),
            query=query,
            limit=limit,
            fmt=fmt,
        )
    )


@app.command(
    help=(
        "Store a durable memory: a distilled 1-2 sentence fact, or one 350-500 word "
        "subsystem brief (headline with keywords, mechanism, 'Deviations:' section). "
        "Code claims carry (relative/path.py:LINE symbol) anchors. Never store secrets."
    )
)
def store(
    ctx: typer.Context,
    content: Annotated[
        str | None,
        typer.Argument(
            help=f"The memory text, at most {MAX_MEMORY_CHARS} characters. Omit or pass - "
            "to read it from stdin.",
            show_default=False,
        ),
    ] = None,
    *,
    project: Annotated[
        str | None, typer.Option(help="Project scope (default: $REKAL_PROJECT)")
    ] = None,
    tags: Annotated[
        list[str] | None, typer.Option("--tag", help="Tag the memory; repeat for more tags")
    ] = None,
    replaces: Annotated[
        str | None,
        typer.Option(help="Id of the memory this one supersedes; that memory is deleted"),
    ] = None,
    fmt: Annotated[RecallFormat, typer.Option("--format", help="Output format")] = "text",
) -> None:
    text = read_content(content)
    asyncio.run(
        run_store(
            get_db_path(ctx.obj),
            text,
            # A replacement keeps the old memory's project unless one is given.
            project=project if replaces else project or os.environ.get("REKAL_PROJECT"),
            tags=tags or None,
            replaces=replaces,
            fmt=fmt,
        )
    )


@app.command(help="Delete one memory by id")
def delete(
    ctx: typer.Context,
    memory_id: Annotated[str, typer.Argument(help="Id of the memory to delete")],
    fmt: Annotated[RecallFormat, typer.Option("--format", help="Output format")] = "text",
) -> None:
    asyncio.run(run_delete(get_db_path(ctx.obj), memory_id, fmt=fmt))


@app.command(help="Bulk-delete memories by scope (project/age)")
def prune(
    ctx: typer.Context,
    project: Annotated[str | None, typer.Option(help="Restrict to this project")] = None,
    older_than_days: Annotated[
        int | None,
        typer.Option(min=0, help="Match memories created more than N days ago"),
    ] = None,
    before: Annotated[
        str | None,
        typer.Option(
            help=(
                "Match memories created before this time: YYYY-MM-DD or "
                '"YYYY-MM-DD HH:MM:SS", optional UTC offset (default UTC)'
            )
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option(help="Actually delete. Without this flag the command is a dry run.")
    ] = False,
) -> None:
    asyncio.run(
        run_prune(
            get_db_path(ctx.obj),
            project=project,
            older_than_days=older_than_days,
            before=before,
            yes=yes,
        )
    )


def emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload))


def recall_text(
    db_path: str, project: str | None, query: str | None, limit: int, *, readonly: bool = False
) -> str | None:
    """Recall memory for hook injection as rendered text, or None.

    Never raises: recall must not block a session or turn, so any failure
    (corrupt DB, load error) degrades to None and the caller injects the
    directive alone. A missing DB already yields [] in recall_memories.
    """
    try:
        memories = asyncio.run(
            recall_memories(db_path, project=project, query=query, limit=limit, readonly=readonly)
        )
    except Exception:  # recall must never block the session/turn
        return None
    return render_recall(memories, project=project, fmt="text", readonly=readonly) or None


def read_hook_input() -> dict[str, object]:
    """Hook JSON from stdin; {} when it is missing, malformed, or not an object."""
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_prompt() -> str | None:
    prompt = read_hook_input().get("prompt")
    return prompt if isinstance(prompt, str) and prompt else None


def deny_if_memory_file(reason: str) -> None:
    tool_input = read_hook_input().get("tool_input")
    path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    if isinstance(path, str) and path and hooks.is_memory_file(path):
        emit(hooks.deny_payload(reason))


@hook_app.command("session-start", help="SessionStart: inject the memory directive.")
def hook_session_start(ctx: typer.Context) -> None:
    # Deliberately no recall here: recency-ordered, query-less injection is
    # mostly the wrong topic in a multi-subsystem DB, a measured cost with no
    # measured benefit. Recall is query-matched, at UserPromptSubmit only.
    from rekal.config import resolve_readonly

    readonly = resolve_readonly(get_db_path(ctx.obj))
    export_rekal_path()
    emit(hooks.context_payload("SessionStart", hooks.directive("SessionStart", readonly=readonly)))


def rekal_bin_dir() -> Path:
    """The directory holding the `rekal` script that is running now.

    Under the plugin's `uvx --from rekal==X` this is uvx's cached env, which
    is not on PATH, so the agent's `rekal store` would miss or hit another
    version."""
    return Path(sys.executable).parent


def export_rekal_path() -> None:
    """Prepend this rekal's bin dir to PATH for the session's shell commands.

    Claude Code sources $CLAUDE_ENV_FILE (set for SessionStart hooks only)
    before each Bash command, so the directive's `rekal ...` commands run the
    same pinned version as the hooks. Other agents never set it."""
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    if not env_file:
        return
    line = f'export PATH={shlex.quote(str(rekal_bin_dir()))}:"$PATH"\n'
    with Path(env_file).open("a") as fh:
        fh.write(line)


@hook_app.command("user-prompt-submit", help="UserPromptSubmit: inject query recall + directive.")
def hook_user_prompt_submit(ctx: typer.Context) -> None:
    from rekal.config import resolve_readonly

    prompt = read_prompt()
    project = os.environ.get("REKAL_PROJECT")
    db_path = get_db_path(ctx.obj)
    # Resolved ONCE per hook invocation and threaded through open + render:
    # re-deriving it per layer let the DB open readonly while the render
    # claimed write-mode (or vice versa) if the file's writability raced.
    readonly = resolve_readonly(db_path)
    memory = recall_text(db_path, project, prompt, 10, readonly=readonly) if prompt else None
    payload = hooks.context_payload(
        "UserPromptSubmit", hooks.directive("UserPromptSubmit", readonly=readonly), memory
    )
    if payload:
        emit(payload)


def read_transcript_path() -> str | None:
    path = read_hook_input().get("transcript_path")
    return path if isinstance(path, str) and path else None


@hook_app.command("session-end", help="SessionEnd: persist durable memories via headless claude.")
def hook_session_end(
    claude_bin: Annotated[
        str, typer.Option(help="Claude Code binary to run the save with")
    ] = "claude",
) -> None:
    """Spawn a detached headless ``claude -p`` that runs the rekal-save
    procedure over the ended session's transcript.

    Agent-type SessionEnd hooks fail in Claude Code ("Agent stop hooks are not
    yet supported outside REPL"; the REPL is already tearing down when the
    event fires), so the save runs out-of-process instead. Fire-and-forget:
    session exit must never hang or error on this backstop, so every failure
    path (guard env, no transcript, no binary) returns silently and the child
    is never waited on.
    """
    if os.environ.get("REKAL_SESSION_END_SAVE"):
        return  # we ARE the headless save; its own SessionEnd must not recurse
    transcript = read_transcript_path()
    if transcript is None or not Path(transcript).exists():
        return
    executable = shutil.which(claude_bin)
    if executable is None:
        return
    subprocess.Popen(
        [
            executable,
            "-p",
            hooks.session_end_prompt(transcript),
            # --restricted drops shell/web tools and user settings unless --tools
            # names them; --allowedTools then approves only the two rekal commands,
            # and --add-dir lets Read reach the transcript.
            "--restricted",
            "--tools",
            "Read,Bash",
            "--add-dir",
            str(Path(transcript).parent),
            "--allowedTools",
            "Bash(rekal recall:*),Bash(rekal store:*)",
            # Extraction is a short bounded task; the cap keeps a confused
            # headless run from burning tokens unattended.
            "--max-turns",
            "25",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        # The bare `rekal` the prompt names must be this pinned version.
        env={
            **os.environ,
            "REKAL_SESSION_END_SAVE": "1",
            "PATH": f"{rekal_bin_dir()}{os.pathsep}{os.environ.get('PATH', '')}",
        },
    )


@hook_app.command("block-memory-writes", help="PreToolUse(Edit|Write): deny memory-file writes.")
def hook_block_memory_writes() -> None:
    deny_if_memory_file(hooks.BLOCK_WRITE_REASON)


@hook_app.command("redirect-memory-reads", help="PreToolUse(Read): redirect memory-file reads.")
def hook_redirect_memory_reads() -> None:
    deny_if_memory_file(hooks.REDIRECT_READ_REASON)


def main() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
