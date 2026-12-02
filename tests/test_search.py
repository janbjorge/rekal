"""Tests for hybrid search scoring, ranking correctness."""

from __future__ import annotations

import math
import struct

from rekal.adapters.sqlite_adapter import SqliteDatabase
from rekal.scoring import ScoringWeights


async def test_search_basic(db: SqliteDatabase) -> None:
    await db.store("Python is a programming language", project="test")
    await db.store("Rust is a systems language", project="test")
    await db.store("Cooking pasta is easy", project="test")

    results = await db.search("programming language", project="test", weights=ScoringWeights())
    assert len(results) > 0
    # FTS should rank programming language matches higher
    assert any("programming" in r.content.lower() for r in results)


async def test_search_with_project_filter(db: SqliteDatabase) -> None:
    await db.store("Project A memory", project="alpha")
    await db.store("Project B memory", project="beta")

    results = await db.search("memory", project="alpha", weights=ScoringWeights())
    assert all(r.project == "alpha" for r in results)


async def test_search_limit(db: SqliteDatabase) -> None:
    for i in range(20):
        await db.store(f"Memory number {i} about testing")

    results = await db.search("testing", limit=5, weights=ScoringWeights())
    assert len(results) <= 5


async def test_search_no_results(db: SqliteDatabase) -> None:
    results = await db.search("xyzzy nonexistent query", weights=ScoringWeights())
    assert results == []


async def test_search_scores_present(db: SqliteDatabase) -> None:
    await db.store("Scoring test memory content")
    results = await db.search("scoring test", weights=ScoringWeights())
    for r in results:
        assert r.score is not None
        assert r.score > 0


async def test_search_custom_weights(db: SqliteDatabase) -> None:
    await db.store("Custom weight test memory")
    r1 = await db.search(
        "custom weight test", weights=ScoringWeights(w_fts=0.8, w_vec=0.1, w_recency=0.1)
    )
    r2 = await db.search(
        "custom weight test", weights=ScoringWeights(w_fts=0.1, w_vec=0.8, w_recency=0.1)
    )
    assert len(r1) > 0
    assert len(r2) > 0
    # Different weights should produce different scores
    assert r1[0].score != r2[0].score


async def test_search_custom_half_life(db: SqliteDatabase) -> None:
    await db.store("Half life test memory")
    r_short = await db.search("half life test", weights=ScoringWeights(half_life=1.0))
    r_long = await db.search("half life test", weights=ScoringWeights(half_life=365.0))
    assert len(r_short) > 0
    assert len(r_long) > 0
    # Longer half-life = higher recency component = higher total score
    assert r_long[0].score is not None
    assert r_short[0].score is not None
    assert r_long[0].score >= r_short[0].score


async def test_search_min_score_excludes_low_scores(db: SqliteDatabase) -> None:
    await db.store("Relevance floor memory about compilers")
    # Every component normalizes to [0,1] and fts sigmoid stays below 1, so a
    # floor of 1.0 excludes everything while 0.0 keeps all candidates.
    all_hits = await db.search("compilers", weights=ScoringWeights(), min_score=0.0)
    no_hits = await db.search("compilers", weights=ScoringWeights(), min_score=1.0)
    assert len(all_hits) > 0
    assert no_hits == []


async def test_search_min_score_boundary_inclusive(db: SqliteDatabase) -> None:
    await db.store("Boundary floor memory about linkers")
    hits = await db.search("linkers", weights=ScoringWeights(), min_score=0.0)
    assert len(hits) > 0
    score = hits[0].score
    assert score is not None
    # A result scoring exactly min_score survives (strict < comparison).
    again = await db.search("linkers", weights=ScoringWeights(), min_score=score)
    assert [r.id for r in again] == [r.id for r in hits]


async def test_search_min_relevance_excludes_weak_matches(db: SqliteDatabase) -> None:
    await db.store("Relevance gate memory about interpreters")
    # relevance is capped below 1.0 for any non-identical text (vec distance
    # is nonzero and the fts sigmoid never reaches 1), so a floor of 1.0
    # suppresses everything while 0.0 keeps all candidates.
    all_hits = await db.search("interpreters", weights=ScoringWeights(), min_relevance=0.0)
    no_hits = await db.search("interpreters", weights=ScoringWeights(), min_relevance=1.0)
    assert len(all_hits) > 0
    assert all_hits[0].relevance is not None
    assert 0.0 < all_hits[0].relevance < 1.0
    assert no_hits == []


async def test_search_min_relevance_ignores_recency_weight(db: SqliteDatabase) -> None:
    # A recency-heavy weight config cannot push a weak match past the gate:
    # the floor reads only the fts+vec components, freshness buys nothing.
    await db.store("Recency-proof gate memory about assemblers")
    recency_heavy = ScoringWeights(w_fts=0.05, w_vec=0.05, w_recency=0.9)
    hits = await db.search("assemblers", weights=recency_heavy, min_relevance=0.0)
    assert len(hits) > 0
    gated = await db.search("assemblers", weights=recency_heavy, min_relevance=1.0)
    assert gated == []


def angle_embed(text: str) -> bytes:
    """Unit vector at an angle from axis 0: query 0 deg, 'mine' 30 deg, rest 10 deg."""
    degrees = 0.0 if text == "query" else 30.0 if text.startswith("mine") else 10.0
    radians = math.radians(degrees)
    floats = [math.cos(radians), math.sin(radians)] + [0.0] * 382
    return struct.pack("384f", *floats)


async def test_search_project_not_crowded_out_by_other_projects() -> None:
    db = await SqliteDatabase.create(":memory:", angle_embed)
    try:
        for i in range(40):
            await db.store(f"other{i}", project="other")
        mine = await db.store("mine", project="mine")
        results = await db.search("query", project="mine", limit=10, weights=ScoringWeights())
        assert [r.id for r in results] == [mine]
    finally:
        await db.close()


async def test_search_natural_language_prompt_hits_keyword(db: SqliteDatabase) -> None:
    # Whole-prompt queries must still get an FTS hit on the one distinctive word.
    target = await db.store(
        "OOM from unbounded LRU cache in parser (parser/cache.py:40 ParseCache)"
    )
    for topic in [
        "Deploy pipeline uses blue green rollout",
        "Database migrations run before the app starts",
        "Logging goes to stdout in JSON",
        "Pytest fixtures live in conftest",
        "Frontend bundles with vite",
        "Secrets are loaded from the vault",
        "Retry policy is exponential backoff",
        "Docs are built with mkdocs",
        "Release tags follow semver",
    ]:
        await db.store(topic)
    results = await db.search("why does ParseCache blow up memory?", weights=ScoringWeights())
    assert results[0].id == target
    assert (results[0].relevance or 0.0) > 0.3
