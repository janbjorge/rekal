"""Pydantic models for memories and the health report."""

from __future__ import annotations

from pydantic import BaseModel, Field


class MemoryResult(BaseModel):
    id: str
    content: str
    project: str | None = None
    tags: list[str] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    score: float | None = None
    relevance: float | None = None


class HealthReport(BaseModel):
    total_memories: int
    oldest_memory: str | None = None
    newest_memory: str | None = None
    memories_by_project: dict[str, int] = Field(default_factory=dict)
