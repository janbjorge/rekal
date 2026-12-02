"""The MCP tool surface: recall (build_context), store, delete."""

from __future__ import annotations

from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from rekal.adapters.app_context import AppContext
from rekal.models import CompactContext


def resolve_project(ctx: Context[AppContext, object], project: str | None) -> str | None:
    """Return explicit project if given, otherwise fall back to session default."""
    if project is not None:
        return project
    return ctx.request_context.lifespan_context.default_project


async def memory_build_context(
    ctx: Context[AppContext, object],
    query: Annotated[str, Field(description="Query to recall memories for")],
    project: Annotated[str | None, Field(description="Filter to this project")] = None,
    limit: Annotated[int, Field(ge=1, le=50, description="Max memories to include")] = 10,
    min_score: Annotated[
        float | None,
        Field(
            description=(
                "Drop results below this relevance floor (0.0-1.0). The floor "
                "ignores age: an old memory is kept if it matches the query. "
                "Omit to use the configured floor (default 0.0625)."
            )
        ),
    ] = None,
) -> CompactContext:
    """Recall memories relevant to a query via hybrid FTS + vector + recency search."""
    app = ctx.request_context.lifespan_context
    db = app.db
    if db is None:
        return CompactContext(query=query, memories=[])
    resolved_project = resolve_project(ctx, project)
    memories = await db.search(
        query,
        project=resolved_project,
        limit=limit,
        weights=app.weights,
        min_relevance=app.min_relevance if min_score is None else min_score,
    )
    return CompactContext(query=query, memories=[m.compact() for m in memories])


async def memory_store(
    ctx: Context[AppContext, object],
    content: Annotated[
        str,
        Field(
            # One memory must fit the 4800-char recall budget with its header.
            max_length=4000,
            description=(
                "Distilled, self-contained knowledge: a 1-2 sentence fact, or a "
                "350-500 word subsystem brief (headline + keywords, mechanism, "
                "'Deviations:' section; max 4000 characters). Code claims must embed inline "
                "(relative/path.py:LINE symbol) anchors verified this session."
            ),
        ),
    ],
    project: Annotated[str | None, Field(description="Project scope for this memory")] = None,
    tags: Annotated[
        list[str] | None,
        Field(description='Tags for categorization, as a JSON array e.g. ["auth", "jwt"]'),
    ] = None,
    replaces: Annotated[
        str | None,
        Field(description="ID of an existing memory this supersedes (updates in place)"),
    ] = None,
) -> str:
    """Store a durable memory. Pass ``replaces`` to update an existing one."""
    db = ctx.request_context.lifespan_context.db
    if db is None:
        return "Memory database unavailable; nothing stored."
    resolved_project = resolve_project(ctx, project)
    if replaces is not None:
        new_id = await db.replace(replaces, content, project=project, tags=tags)
        return f"Stored memory {new_id} (replaces {replaces})"
    memory_id = await db.store(content, project=resolved_project, tags=tags)
    return f"Stored memory {memory_id}"


async def memory_delete(
    ctx: Context[AppContext, object],
    memory_id: Annotated[str, Field(description="ID of the memory to delete")],
) -> str:
    """Delete a memory by ID."""
    db = ctx.request_context.lifespan_context.db
    if db is None:
        return "Memory database unavailable; nothing deleted."
    deleted = await db.delete(memory_id)
    if deleted:
        return f"Deleted memory {memory_id}"
    return f"Memory {memory_id} not found"


def register(mcp: MCPServer[AppContext], *, readonly: bool) -> None:
    """Attach the tool surface to a server; readonly exposes recall only."""
    mcp.tool()(memory_build_context)
    if readonly:
        return
    mcp.tool()(memory_store)
    mcp.tool()(memory_delete)
