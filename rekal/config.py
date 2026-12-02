"""Filesystem paths and ``.rekal/config.yml`` loading, with no MCP dependencies.

Kept free of the MCPServer so lightweight entry points (notably the
``rekal recall`` CLI on the per-turn hook hot path) can resolve the DB path
and scoring config without importing or constructing the MCP server.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, ValidationError


def default_db_path() -> str:
    return str(Path.home() / ".rekal" / "memory.db")


def resolve_db_path(explicit: str | None = None) -> str:
    """--db, then $REKAL_DB_PATH, then ~/.rekal/memory.db; empty values fall through."""
    return explicit or os.environ.get("REKAL_DB_PATH") or default_db_path()


def model_cache_dir() -> str:
    return os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".rekal" / "models")


def resolve_readonly(db_path: str) -> bool:
    """Whether *db_path* must be opened read-only.

    True when ``REKAL_READONLY=1`` (measured benchmark runs) or when the file
    exists but is not writable (e.g. a frozen seed DB); in both cases a
    read-write open would fail or mutate a file that must stay fixed.
    """
    if os.environ.get("REKAL_READONLY") == "1":
        return True
    return Path(db_path).exists() and not os.access(db_path, os.W_OK)


# Recency-free relevance floor for hook injection and memory_build_context.
# 0.0625 replaces the old 0.25 floor on the hybrid score: for a brand-new
# memory 0.8 * relevance + 0.2 = 0.25 at this value, but age no longer
# matters. REKAL_MIN_RELEVANCE and config `min_relevance` override; 0 turns it
# off (benchmarks/CALIBRATION.md).
DEFAULT_MIN_RELEVANCE = 0.0625


def resolve_min_relevance(file_config: dict[str, float] | None = None) -> float:
    """Relevance floor for hook injection: env, then config file, then default.

    ``REKAL_MIN_RELEVANCE`` (env) wins so benchmark arms can sweep the floor
    without touching the config file; an unparseable value falls through
    rather than crashing the per-turn hook.
    """
    env = os.environ.get("REKAL_MIN_RELEVANCE")
    if env is not None:
        try:
            return float(env)
        except ValueError:
            pass
    return (file_config or {}).get("min_relevance", DEFAULT_MIN_RELEVANCE)


def find_config_file(start: Path | None = None) -> Path | None:
    """Look for ``.rekal/config.yml`` in *start* (default: CWD)."""
    candidate = (start or Path.cwd()).resolve() / ".rekal" / "config.yml"
    return candidate if candidate.is_file() else None


class FileScoring(BaseModel):
    w_fts: float | None = None
    w_vec: float | None = None
    w_recency: float | None = None
    half_life: float | None = Field(default=None, gt=0)
    min_relevance: float | None = None


class FileConfig(BaseModel):
    scoring: FileScoring = FileScoring()


def load_file_config(path: Path | None = None) -> dict[str, float]:
    """Load scoring weights from ``.rekal/config.yml``. Returns ``{}`` on any error."""
    if path is None:
        return {}
    try:
        raw = yaml.safe_load(path.read_text())
        parsed = FileConfig.model_validate(raw)
    except (ValidationError, yaml.YAMLError, OSError, TypeError):
        return {}
    return parsed.scoring.model_dump(exclude_unset=True, exclude_none=True)
