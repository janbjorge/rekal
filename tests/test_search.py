"""Tests for hybrid search scoring, ranking correctness."""

from __future__ import annotations

import math
import struct

import pytest

from rekal.adapters.sqlite_adapter import SqliteDatabase
from rekal.config import DEFAULT_MIN_RELEVANCE
from rekal.scoring import ScoringWeights

VEC_ONLY = ScoringWeights(w_fts=0.0, w_vec=1.0, w_recency=0.0)
FTS_ONLY = ScoringWeights(w_fts=1.0, w_vec=0.0, w_recency=0.0)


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


async def test_search_without_project_covers_every_project(db: SqliteDatabase) -> None:
    await db.store("widgets use port 8080", project="alpha")
    await db.store("widgets use port 9090", project="beta")
    await db.store("widgets use port 7070")

    results = await db.search("widgets port", weights=ScoringWeights())
    assert {r.project for r in results} == {"alpha", "beta", None}


async def test_unscoped_search_scores_like_scoped_search(db: SqliteDatabase) -> None:
    # Vector, FTS, and all-tokens lookups each feed the score, so a lookup that
    # drops other projects when unscoped changes the score even if another
    # lookup still returns the row.
    await db.store("widgets use port 8080", project="alpha")
    await db.store("widgets use port 9090", project="beta")

    unscoped = {r.id: r for r in await db.search("widgets port", weights=ScoringWeights())}
    for project in ("alpha", "beta"):
        [scoped] = await db.search("widgets port", project=project, weights=ScoringWeights())
        assert unscoped[scoped.id].score == pytest.approx(scoped.score)
        assert unscoped[scoped.id].relevance == pytest.approx(scoped.relevance)


async def test_unscoped_vector_only_search_covers_every_project(db: SqliteDatabase) -> None:
    # No query token appears in any memory, so only the vector lookup returns rows.
    await db.store("widgets use port 8080", project="alpha")
    await db.store("widgets use port 9090", project="beta")

    results = await db.search("qqzzxx", weights=ScoringWeights())
    assert {r.project for r in results} == {"alpha", "beta"}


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


async def test_search_older_memory_scores_lower(db: SqliteDatabase) -> None:
    fresh = await db.store("same text about caching")
    old = await db.store("same text about caching")
    await db.db.execute(
        "UPDATE memories SET created_at = '2000-01-01 00:00:00' WHERE id = ?", (old,)
    )
    await db.db.commit()
    hits = await db.search("caching", weights=ScoringWeights())
    assert [m.id for m in hits] == [fresh, old]
    assert hits[0].score is not None
    assert hits[1].score is not None
    assert hits[0].score > hits[1].score
    # Age lowers the hybrid score only, never the relevance gate.
    assert hits[0].relevance == pytest.approx(hits[1].relevance)


async def test_search_min_relevance_boundary_inclusive(db: SqliteDatabase) -> None:
    await db.store("Boundary relevance memory about loaders")
    hits = await db.search("loaders", weights=ScoringWeights())
    floor = hits[0].relevance
    assert floor is not None
    # A result exactly at min_relevance survives (strict < comparison).
    again = await db.search("loaders", weights=ScoringWeights(), min_relevance=floor)
    assert [r.id for r in again] == [r.id for r in hits]


async def test_search_vec_pool_keeps_nearest(db: SqliteDatabase) -> None:
    # limit=1 leaves a 3-row vector pool out of 10 rows; it must hold the
    # nearest vectors, not the farthest.
    ids = [await db.store(f"memory number {i}") for i in range(10)]
    hits = await db.search("memory number 7", limit=1, weights=VEC_ONLY, min_relevance=0.5)
    assert [m.id for m in hits] == [ids[7]]


async def test_search_fts_pool_keeps_best_bm25(db: SqliteDatabase) -> None:
    # limit=1 leaves a 3-row FTS pool out of 7 matches; it must hold the best.
    for n in range(1, 8):
        await db.store(" ".join(["zeta"] * n) + f" filler{n}")
    hits = await db.search("zeta", limit=1, weights=FTS_ONLY)
    assert hits[0].content.count("zeta") == 7


def far_keyword_embed(text: str) -> bytes:
    """Query 'zebra' on axis 0, texts containing it opposite (never in the
    vector pool), everything else orthogonal."""
    floats = [0.0] * 384
    if text == "zebra":
        floats[0] = 1.0
    elif "zebra" in text:
        floats[0] = -1.0
    else:
        floats[1] = 1.0
    return struct.pack("384f", *floats)


async def test_search_fts_only_hit_gets_no_vector_credit() -> None:
    # A keyword hit outside the vector pool has no measured distance; it must
    # score as vector-dissimilar, not as a perfect vector match.
    db = await SqliteDatabase.create(":memory:", far_keyword_embed)
    try:
        for i in range(5):
            await db.store(f"plain memory {i}")
        await db.store("the zebra memory")
        hits = await db.search("zebra", limit=1, weights=ScoringWeights())
        assert hits[0].content == "the zebra memory"
        assert hits[0].relevance is not None
        assert hits[0].relevance < 0.5
    finally:
        await db.close()


async def test_search_vec_relevance_is_l2_on_unit_vectors() -> None:
    # Pins the distance metric: 'mine' sits 30 degrees from the query.
    db = await SqliteDatabase.create(":memory:", angle_embed)
    try:
        await db.store("mine")
        hits = await db.search("query", weights=VEC_ONLY)
        expected = 1.0 - math.sqrt(2.0 - 2.0 * math.cos(math.radians(30.0)))
        assert hits[0].relevance == pytest.approx(expected, abs=1e-6)
    finally:
        await db.close()


def rate_limit_embed(text: str) -> bytes:
    """Texts about rate limiting share axis 0; everything else is orthogonal."""
    floats = [0.0] * 384
    floats[0 if "rate limiting" in text else 1] = 1.0
    return struct.pack("384f", *floats)


async def test_search_project_name_in_prompt_does_not_match_every_memory() -> None:
    topics = [
        "database migrations",
        "css layout",
        "deploy pipeline",
        "unit tests",
        "logging setup",
    ]
    # The target matches only some prompt words, so it passes the floor on
    # vector support: the embedder must see the prompt and target as related.
    db = await SqliteDatabase.create(":memory:", rate_limit_embed)
    try:
        for proj in ["api", "web", "infra", "mobile", "docs"]:
            for i in range(20):
                await db.store(f"note {i} about {topics[i % 5]} zz{proj}{i}", project=proj)
        target = await db.store("rate limiting uses a token bucket", project="api")
        hits = await db.search(
            "please add rate limiting to the api",
            project="api",
            weights=ScoringWeights(),
            min_relevance=DEFAULT_MIN_RELEVANCE,
        )
        assert [m.id for m in hits] == [target]
    finally:
        await db.close()


async def test_search_project_name_alone_does_not_pass_floor(db: SqliteDatabase) -> None:
    # "api" matches every row of project api only through the project column,
    # a full match, so the FTS score counts toward the floor. bm25 weight 0 on
    # that column keeps it at 0; any other weight would pass every row.
    # Five projects keep "api" in a minority of rows, so its IDF is positive.
    for proj in ["api", "web", "infra", "mobile", "docs"]:
        for i in range(10):
            await db.store(f"note {i} about deploy pipeline zz{proj}{i}", project=proj)
    hits = await db.search(
        "api", project="api", weights=ScoringWeights(), min_relevance=DEFAULT_MIN_RELEVANCE
    )
    assert hits == []


SMALL_DB = [
    "Always do the schema migration before deploying",
    "Note that the cache is disabled in tests",
    "Ruff replaces flake8 and isort",
    "Postgres runs in docker compose",
    "Frontend bundles with vite",
    "Secrets come from the vault",
    "OOM from unbounded LRU cache in parser (parser/cache.py:40 ParseCache)",
]


async def test_search_stop_word_prompt_fails_floor(db: SqliteDatabase) -> None:
    # "do" and "that" sit in a minority of rows, so BM25 gives them a high IDF;
    # only the stop-word list keeps the filler prompt from clearing the floor.
    for content in SMALL_DB:
        await db.store(content)
    hits = await db.search(
        "yes do that", weights=ScoringWeights(), min_relevance=DEFAULT_MIN_RELEVANCE
    )
    assert hits == []


async def test_search_incidental_word_without_vector_support_fails_floor(
    db: SqliteDatabase,
) -> None:
    # "docker" matches one row, "restart" none, and the embedder sees no
    # relation: a partial keyword hit alone must not pass the floor.
    for content in SMALL_DB:
        await db.store(content)
    ungated = await db.search("restart docker", weights=ScoringWeights())
    assert ungated[0].content == "Postgres runs in docker compose"
    # Ranking and reported relevance are unchanged; only the gate differs.
    assert (ungated[0].relevance or 0.0) > DEFAULT_MIN_RELEVANCE
    gated = await db.search(
        "restart docker", weights=ScoringWeights(), min_relevance=DEFAULT_MIN_RELEVANCE
    )
    assert gated == []


async def test_search_bare_identifier_passes_floor_without_vector_support(
    db: SqliteDatabase,
) -> None:
    # Keyword-style recall: every query token matches, so the FTS hit counts
    # toward the floor even though the embedder gives no support.
    for content in SMALL_DB:
        await db.store(content)
    hits = await db.search(
        "ParseCache", weights=ScoringWeights(), min_relevance=DEFAULT_MIN_RELEVANCE
    )
    assert [m.content for m in hits] == [SMALL_DB[-1]]
    pair = await db.search(
        "the LRU ParseCache?", weights=ScoringWeights(), min_relevance=DEFAULT_MIN_RELEVANCE
    )
    assert [m.content for m in pair] == [SMALL_DB[-1]]
