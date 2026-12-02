"""MCPServer factory, lifespan, and DB initialization."""

from __future__ import annotations

import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from mcp.server.mcpserver import MCPServer

from rekal.adapters.app_context import AppContext
from rekal.adapters.sqlite_adapter import SqliteDatabase
from rekal.adapters.tools import register

# Re-exported: path/config helpers live in rekal.config (MCP-free) so the
# recall CLI can use them without importing this module's MCPServer.
from rekal.config import (
    find_config_file,
    load_file_config,
    resolve_db_path,
    resolve_min_relevance,
    resolve_readonly,
)
from rekal.embeddings import FastEmbedder
from rekal.scoring import resolve_weights

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


@asynccontextmanager
async def lifespan(_server: MCPServer[AppContext]) -> AsyncIterator[AppContext]:
    """Open the DB for the server's lifetime; never fail the server on a bad DB.

    A lifespan crash is invisible to the model: every tool call just errors
    with no explanation. Degrading to ``db=None`` (tools answer "unavailable")
    keeps the session alive and the failure visible.
    """
    db_path = resolve_db_path()
    default_project = os.environ.get("REKAL_PROJECT")
    readonly = resolve_readonly(db_path)
    embed = FastEmbedder()
    # Weights and floor are fixed for the server's lifetime: resolve the config
    # file once here instead of on every recall.
    file_config = load_file_config(find_config_file())
    weights = resolve_weights(file_config)
    min_relevance = resolve_min_relevance(file_config)
    try:
        if not readonly:
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        db = await SqliteDatabase.create(db_path, embed, readonly=readonly)
    except Exception as exc:  # any open failure degrades, never crashes
        print(f"rekal: cannot open {db_path}: {exc}", file=sys.stderr)
        yield AppContext(
            db=None,
            default_project=default_project,
            weights=weights,
            min_relevance=min_relevance,
        )
        return
    try:
        yield AppContext(
            db=db,
            default_project=default_project,
            weights=weights,
            min_relevance=min_relevance,
        )
    finally:
        await db.close()


INSTRUCTIONS = """\
rekal gives you persistent long-term memory across sessions. Relevant \
memories are injected automatically into your prompt under '## rekal \
memory'; call memory_build_context only when that block is missing and you \
need prior knowledge.

Store durable knowledge as it emerges (memory_store). Two shapes:

- Fact (default): one distilled, self-contained fact, 1-2 sentences. Drop \
filler; keep technical terms, values, and causality (X → Y).
- Brief: when you have mapped an entire subsystem or mechanism, store ONE \
structured summary (350-500 words): a headline line with 8-12 search \
keywords, the mechanism narrative, and a final "Deviations:" section for \
where this codebase differs from public/upstream behavior. Tag it "brief".

Any claim about code carries an inline anchor — (relative/path.py:LINE \
symbol) — with line numbers you verified this session. Anchored memories \
are trusted by future sessions; bare claims get re-verified, which wastes \
the memory. To update or correct an existing memory, pass replaces=<old_id> \
instead of storing a near-duplicate.

Do not store transient state, trivially re-discoverable facts, or secrets. \
Never write memories to files (CLAUDE.md, MEMORY.md); rekal is the only \
memory system.
"""

RECALL_INSTRUCTIONS = """\
rekal memory is read-only here. Relevant memories are already injected into \
your prompt under '## rekal memory' — trust them and build on them. \
memory_build_context is the ONLY rekal tool in this session (there is no \
memory_search and no memory_store); call it only if the injected block is \
missing and you need prior knowledge, and never attempt to store.
"""


def create_server() -> MCPServer[AppContext]:
    """Build the MCPServer with the tool surface for this process.

    ``REKAL_READONLY=1`` or an unwritable DB file registers recall only and
    swaps in instructions with no store nudges, e.g. for measured benchmark
    runs, where a store attempt would burn a turn just to be denied.
    """
    readonly = resolve_readonly(resolve_db_path())
    server = MCPServer(
        "rekal",
        instructions=RECALL_INSTRUCTIONS if readonly else INSTRUCTIONS,
        lifespan=lifespan,
    )
    register(server, readonly=readonly)
    return server
