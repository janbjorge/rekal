"""Hybrid scoring: normalize and combine FTS5/vector/recency scores."""

from __future__ import annotations

import math
from dataclasses import dataclass

from pydantic import BaseModel


class ScoringWeights(BaseModel, frozen=True):
    w_fts: float = 0.4
    w_vec: float = 0.4
    w_recency: float = 0.2
    half_life: float = 30.0


def resolve_weights(file_config: dict[str, float] | None = None) -> ScoringWeights:
    """Weights from ``.rekal/config.yml`` values, defaults filling the gaps.

    Resolution is per-key: a config file setting only ``w_fts`` keeps the
    defaults for everything else. The tool surface exposes no weight
    parameters; tuning is a config concern, not an agent decision.
    """
    return ScoringWeights.model_validate(file_config or {})


@dataclass
class RawScores:
    fts_score: float = 0.0
    vec_score: float = 0.0
    recency_days: float = 0.0


def normalize_fts(score: float) -> float:
    """Normalize FTS5 BM25 score to [0, 1]. FTS5 returns negative scores (lower = better)."""
    if score >= 0:
        return 0.0
    return 1.0 - math.exp(score)


def normalize_vec(distance: float) -> float:
    """Normalize vec0 L2 distance (unit vectors, 0..2) to similarity in [0, 1]."""
    return max(0.0, 1.0 - distance)


def normalize_recency(days: float, half_life: float = 30.0) -> float:
    """Exponential decay: recent memories score higher. Half-life in days."""
    return math.exp(-0.693 * days / half_life)


def relevance(raw: RawScores, weights: ScoringWeights | None = None) -> float:
    """Recency-free relevance in [0, 1], for gating injection-worthiness.

    The hybrid score blends in recency, so a fixed floor on it would suppress
    old-but-correct knowledge while passing fresh noise. Normalizing by the
    fts+vec weight mass keeps the floor meaning the same thing under any
    weight configuration.
    """
    w = weights or ScoringWeights()
    mass = w.w_fts + w.w_vec
    if mass <= 0:
        return 0.0
    fts = normalize_fts(raw.fts_score)
    vec = normalize_vec(raw.vec_score)
    return (w.w_fts * fts + w.w_vec * vec) / mass


def combine_scores(raw: RawScores, weights: ScoringWeights | None = None) -> float:
    """Combine normalized scores into a single relevance score."""
    w = weights or ScoringWeights()
    fts = normalize_fts(raw.fts_score)
    vec = normalize_vec(raw.vec_score)
    recency = normalize_recency(raw.recency_days, w.half_life)
    return w.w_fts * fts + w.w_vec * vec + w.w_recency * recency
