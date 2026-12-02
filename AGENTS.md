# rekal: Agent Instructions

## What this project is

rekal is a Model Context Protocol (MCP) server that gives LLMs persistent long-term memory.
It uses hybrid search (FTS5 + vector + recency) in a single SQLite file.
Python 3.11+, installed via `pip install rekal`, runs as a stdio MCP server.

## Architecture

```
MCP Client
  │ stdio (JSON-RPC)
  │
  mcp_adapter.py          ← create_server() factory, lifespan (creates/closes DB)
  │
  └── tools/core.py       ← the 3 tools (build_context, store, delete) + register()
                            │
                    sqlite_adapter.py ← SqliteDatabase @dataclass, ALL SQL lives here
                            │
                            ├── SQLite (memories: content, project, tags, timestamps)
                            ├── FTS5 (full-text index, auto-synced via triggers)
                            └── sqlite-vec (vector index)
```

### Key rules

- `SqliteDatabase` is a `@dataclass` holding the `aiosqlite.Connection` and ALL query methods. Every SQL statement lives here. No SQL in tool files.
- `tools/core.py` holds the tool functions as plain async functions plus `register(mcp, readonly=...)`, which attaches them to a server. `REKAL_READONLY=1` registers recall only.
- `mcp_adapter.py` exposes `create_server()`: builds the MCPServer with the right instructions, manages lifespan, and calls `register`.
- The MCP surface is deliberately minimal (3 tools). Admin operations (health, export, prune, recall) belong in the CLI (`rekal/__main__.py`), not new MCP tools.
- **No dynamic SQL.** SQL strings must be static literals. No f-strings, no string concatenation, no `%` formatting to build queries. Use subqueries and parameterized `?` placeholders instead.

### Re-expansion bar

Do not restore conversations, memory links, scratch/TTL, memory types, access
counters, or extra MCP tools because they sound useful. Earlier versions
carried all of that; benchmarks showed the structure cost tokens (fatter
payloads, fatter instructions) without earning them back. Prefer improving
injection quality, bench coverage, and write hygiene (skills/CLI) first.

Required evidence before any re-add:

1. A measured arm loses (or is quality-suspect) for a reason attributable to
   the missing structure — not a recall/ranking bug.
2. A written hypothesis naming the one minimal piece to restore.
3. Before/after `aggregate` on the same question matrix showing a net win
   (cost and quality) from that piece alone.

Non-goals unless that bar is met: conversation DAGs, conflict/link graphs,
scratch tiers, typed memories, introspection tools on the MCP surface,
weight parameters on tool schemas.

### Claude Code plugin

The repo root is also the Claude Code plugin (`.claude-plugin/`, `hooks/`, `skills/`).

```
hooks/hooks.json   ← wires each event to `uvx --from rekal==<version> rekal hook <event>`
  SessionStart          → rekal hook session-start         (inject directive only)
  UserPromptSubmit      → rekal hook user-prompt-submit    (inject query recall + directive)
  PreCompact (auto)     → agent hook that persists durable facts
  SessionEnd            → rekal hook session-end           (detached headless `claude -p` save)
  PreToolUse Edit|Write → rekal hook block-memory-writes   (redirect MEMORY.md writes)
  PreToolUse Read       → rekal hook redirect-memory-reads (redirect MEMORY.md reads)
  (handler logic lives in rekal/hooks.py + rekal/__main__.py, not standalone scripts)

skills/
  rekal-init/     ← /rekal-init: bootstrap project knowledge
  rekal-save/     ← /rekal-save: end-of-session capture
  rekal-usage/    ← /rekal-usage: operational guide for tools
  rekal-hygiene/  ← /rekal-hygiene: maintenance
```

Each instruction to the agent has one source:

| What | Where | Why |
|------|-------|-----|
| "Memory lives in rekal, not files" | MCP server instructions + PreToolUse hooks (read + write) | Instructions guide, hooks enforce both directions |
| "Memories arrive by injection; recall more only if the block is missing" | SessionStart hook | Automatic, every session |
| "Keep using rekal, don't drift" | UserPromptSubmit hook | Re-asserts every turn as context grows |
| "How to recall/store/replace" | MCP server instructions | Always present next to the tools |
| "Capture session knowledge" | rekal-save skill | Explicit trigger, detailed procedure |
| "Bootstrap project" | rekal-init skill | Explicit trigger |
| "Clean up database" | rekal-hygiene skill | Explicit trigger |

## Python style: modern, strict, no shortcuts

### Never use `Any`

Zero tolerance. Every value has a real type. If you reach for `Any`, find the actual type.
Use `TYPE_CHECKING` imports, union types, `Protocol`, or type aliases instead.

```python
# Correct
SqlParam = str | int | float | bytes | None
params: list[SqlParam] = []

# Wrong
params: list[Any] = []
```

### No `getattr` or `setattr`

Never use `getattr()` or `setattr()`. Access attributes directly by name.
These hide attribute access from type checkers and make code harder to follow.

### No underscore prefixes on attributes or methods

Public by default. No `self._db`, no `_helper()`, no `_CONSTANT`.
Use plain names: `self.db`, `helper()`, `SCHEMA`.

```python
# Correct
@dataclass
class SqliteDatabase:
    db: aiosqlite.Connection
    embed: EmbeddingFunc

# Wrong
class SqliteDatabase:
    def __init__(self, db, embed):
        self._db = db
        self._embed = embed
```

### No mutable globals

No module-level mutable state. Constants like `SCHEMA` (a frozen SQL string) and type aliases like `SqlParam` are fine.
For values that might look like globals, use functions or dataclass fields instead.

```python
# Correct
def default_db_path() -> str:
    return str(Path.home() / ".rekal" / "memory.db")

# Wrong
_DEFAULT_DB_PATH = str(Path.home() / ".rekal" / "memory.db")
```

### Use dataclasses everywhere possible

Prefer `@dataclass` over hand-written `__init__`. Pydantic `BaseModel` only where serialization is needed (models.py).

### Use `Annotated` with `Field(description=...)` on all MCP tool parameters

Every tool parameter (except `ctx`) must have a description for the MCP schema.

```python
async def memory_store(
    ctx: Context,
    content: Annotated[str, Field(description="The text content to store")],
    limit: Annotated[int, Field(description="Maximum number of results")] = 10,
) -> str:
```

### Type annotations on everything

Every function parameter, return type, and non-obvious variable. Use `from __future__ import annotations` in every file.

### Use union syntax, not Optional

```python
# Correct
project: str | None = None

# Wrong
project: Optional[str] = None
```

## Testing

### 100% coverage, no exceptions

Every line tested. If truly untestable (e.g., defensive except for impossible conditions), add `# pragma: no cover` with explanation.

### No mocking, no monkey patching

Use real implementations:
- Real in-memory SQLite via `:memory:` (sub-millisecond, tests real SQL)
- Deterministic hash-based embeddings from `conftest.py` (fast, deterministic, correct shape)
- Real MCP tool functions called with constructed context objects

### Test structure

```
tests/
├── conftest.py                  # db fixture (in-memory), deterministic_embed
├── test_sqlite_adapter.py       # Direct DB operations
├── test_search.py               # Hybrid search scoring
├── test_introspection.py        # DB-level introspection methods
├── test_smart_write.py          # supersede, build_context (DB level)
├── test_conversations.py        # Conversation DAG operations (DB level)
├── test_scoring.py              # Score normalization math
├── test_embeddings.py           # Embedding utilities
├── test_core_tools.py           # The 3 MCP tools
├── test_mcp_adapter.py          # Lifespan + create_server toolsets
├── test_cli.py                  # CLI commands (rekal mcp/recall/health/export/prune)
└── test_hooks.py                # rekal hook <event> handlers
```

## CI checks (all must pass)

```bash
ruff check rekal/ tests/
ruff format --check rekal/ tests/
ty check rekal/ tests/
pytest --cov=rekal --cov-report=term-missing --cov-fail-under=100 tests/
```

## Tooling config

- **ruff**: lint + format, line-length 99, target py311
- **ty**: type checker, python-version 3.11
- **pytest**: asyncio_mode auto, 100% coverage required

## Dependencies

- `mcp[cli]`: MCP Python SDK (MCPServer)
- `aiosqlite`: async SQLite
- `sqlite-vec`: vector search extension
- `fastembed`: ONNX embeddings (lazy-loaded)
- `pydantic`: models and validation
