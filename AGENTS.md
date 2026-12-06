# rekal: Agent Instructions

## What this project is

rekal is a command-line tool that gives coding agents persistent long-term memory.
It uses hybrid search (FTS5 + vector + recency) in a single SQLite file.
Python 3.11+, installed via `pip install rekal`. Agents run it from the shell; there is no MCP server.

## Architecture

- `SqliteDatabase` (`rekal/adapters/sqlite_adapter.py`) is a `@dataclass` holding the `aiosqlite.Connection` and ALL query methods. Every SQL statement lives here. No SQL in CLI code.
- `rekal/__main__.py` is the typer CLI. The agent surface is three commands: `recall`, `store`, `delete`. Admin commands (`health`, `export`, `prune`) and the `hook` subcommands live there too. Agent-facing commands take `--format json` and use distinct exit codes (`EXIT_NOT_FOUND`, `EXIT_USAGE`, `EXIT_READONLY`); errors go to stderr.
- `resolve_readonly` (`rekal/config.py`) picks read-only mode: `REKAL_READONLY=1`, or a DB file that exists but is not writable. `store` and `delete` exit 3 there, and the hook directives stop nudging the agent to store.
- Keep the agent surface minimal. A new agent-facing command or flag needs the evidence below; admin operations go in admin commands.
- **No dynamic SQL.** SQL strings must be static literals. No f-strings, no string concatenation, no `%` formatting to build queries. Use subqueries and parameterized `?` placeholders instead.

### Re-expansion bar

Do not restore conversations, memory links or conflict graphs, scratch/TTL,
memory types, access counters, an MCP server, extra agent commands, or weight
flags because they sound useful. Earlier versions carried all of that;
benchmarks showed the structure cost tokens (fatter payloads, fatter
instructions) without earning them back. Prefer improving injection quality,
bench coverage, and write hygiene (skills/CLI) first.

Required evidence before any re-add:

1. A measured arm loses (or is quality-suspect) for a reason attributable to
   the missing structure — not a recall/ranking bug.
2. A written hypothesis naming the one minimal piece to restore.
3. Before/after `aggregate` on the same question matrix showing a net win
   (cost and quality) from that piece alone.

### Claude Code plugin

The repo root is also the Claude Code plugin: `.claude-plugin/`, `hooks/hooks.json`, and `skills/*/SKILL.md`. `hooks/hooks.json` maps each event to a `rekal hook <event>` subcommand in `rekal/__main__.py`; `PreCompact` is an agent hook with its prompt inline. `docs/setup/claude-code.md` describes each hook and skill.

Agent-facing text lives in four places: the hook directives and reasons in `rekal/hooks.py` (`SESSION_START_DIRECTIVE` is where an agent learns the CLI), the command help in `rekal/__main__.py`, `skills/*/SKILL.md` plus the `PreCompact` prompt in `hooks/hooks.json`, and the instructions block in `docs/setup/index.md` that non-Claude agents paste. When you change a rule in one, `rg` the others for it. `tests/test_skills.py` guards against MCP tool names coming back.

The `SessionStart` hook writes `export PATH=<rekal bin dir>:"$PATH"` to `$CLAUDE_ENV_FILE`, so the agent's own `rekal` commands run the same uvx-pinned version as the hooks.

### Docs

User docs are the Markdown files in `docs/`, built with Zensical (`zensical.toml`) and deployed to GitHub Pages by `.github/workflows/docs.yml`. `docs/index.md` is a symlink to `README.md`, so the README is the home page and its links to other pages must be absolute. Keep pages plain Markdown: the workflow also serves each one raw for LLMs, indexed by `docs/llms.txt`. When you add a page, add it to `nav` in `zensical.toml` and to `docs/llms.txt`. Preview with `uv run --only-group docs zensical serve`.

## Python style: modern, strict, no shortcuts

### Never use `Any`

Zero tolerance. Every value has a real type. If you reach for `Any`, find the actual type.
Use `TYPE_CHECKING` imports, union types, `Protocol`, or type aliases (like `SqlParam` in `rekal/adapters/sqlite_adapter.py`) instead.

### No `getattr` or `setattr`

Never use `getattr()` or `setattr()`. Access attributes directly by name.
These hide attribute access from type checkers and make code harder to follow.

### No underscore prefixes on attributes or methods

Public by default. No `self._db`, no `_helper()`, no `_CONSTANT`.
Use plain names: `self.db`, `helper()`, `SCHEMA`.

### No mutable globals

No module-level mutable state. Constants like `SCHEMA` (a frozen SQL string) and type aliases like `SqlParam` are fine.
For values that might look like globals, use functions (like `default_db_path()` in `rekal/config.py`) or dataclass fields instead.

### Use dataclasses everywhere possible

Prefer `@dataclass` over hand-written `__init__`. Pydantic `BaseModel` only where serialization is needed (models.py).

### Use `Annotated` with help text on all CLI parameters

Every command parameter (except `ctx`) carries `help=` in its `typer.Option` or `typer.Argument`: `--help` is how an agent learns a command. See `store` in `rekal/__main__.py`.

### Type annotations on everything

Every function parameter, return type, and non-obvious variable. Use `from __future__ import annotations` in every file.

## Testing

### 100% coverage, no exceptions

Every line tested. Close coverage gaps with tests. Use `# pragma: no cover` only for code that cannot run under test (e.g., a defensive except for an impossible condition), and give the reason in the comment.

### No mocking, no monkey patching

Use real implementations:
- Real in-memory SQLite via `:memory:` (sub-millisecond, tests real SQL)
- Deterministic hash-based embeddings from `conftest.py` (fast, deterministic, correct shape)
- Real CLI commands run through `typer.testing.CliRunner`

## Checks (before every commit and push)

CI (`.github/workflows/ci.yml`) runs the same four checks and rejects the change if any fails. Do not push until all pass.

```bash
uv run ruff check rekal/ tests/
uv run ruff format rekal/ tests/
uv run ty check rekal/ tests/
uv run pytest --cov=rekal --cov-report=term-missing --cov-fail-under=100 tests/
```

- Run `ruff format` without `--check` locally so it fixes formatting before you stage. CI runs it with `--check`.
- If `ty check` reports new errors, fix the types. Do not silence them with `# type: ignore` unless the error is a known tool limitation.
- After each meaningful edit, run ruff, ty, and the test files that cover the change, so format and lint errors never need a fixup commit.
