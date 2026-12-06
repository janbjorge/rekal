# rekal scoring

How recall (`memory_build_context`) ranks results. Keep this file in sync with
`rekal/scoring.py` (signals, weights, `resolve_weights`) and the `search`
method in `rekal/adapters/sqlite_adapter.py`.

> **Why this exists.** "Hybrid search" is three independent signals
> squashed onto a common `[0, 1]` scale and summed with weights. Each
> piece is simple; the subtlety is in what happens when a signal is
> *missing*, how candidates are fetched before scoring, and which config
> layer wins. This doc is that detail.

---

## The formula

```
score = w_fts     × normalize_fts(bm25)
      + w_vec     × normalize_vec(l2_distance)
      + w_recency × normalize_recency(age_days, half_life)
```

Defaults: `w_fts = 0.4`, `w_vec = 0.4`, `w_recency = 0.2`,
`half_life = 30.0` days (`ScoringWeights` in `scoring.py`).

Weights are not re-normalized. With the defaults they sum to 1.0, so
a perfect hit on every signal scores 1.0, but nothing stops you setting
`w_fts = 0.8, w_vec = 0.8`; the max score just becomes higher. Weights
are relative knobs, not probabilities.

---

## The three signals

| Signal | Catches | Misses | Default weight |
|---|---|---|---|
| **FTS (BM25)** | exact keywords, identifiers, rare tokens | synonyms, paraphrase | 0.4 |
| **Vector (L2)** | semantic similarity, paraphrase | exact identifiers, typos | 0.4 |
| **Recency** | "what did we just decide" | nothing; it's a tiebreaker, not a matcher | 0.2 |

Keywords and vectors cover each other's blind spots; recency breaks ties
toward fresh knowledge without burying old facts (at 0.2 it can't
outvote a strong content match).

---

## Normalization

Each signal is squashed to `[0, 1]`, higher = better. Functions live in
`scoring.py`.

### `normalize_fts(score)`: BM25 → [0, 1]

```python
if score >= 0:
    return 0.0
return 1.0 - math.exp(score)
```

FTS5 returns BM25 as a **negative** number where *more negative = better
match*. `1 - e^score` maps that to `(0, 1)`: a very negative score → ~1.0, a
score near 0 → ~0.0, and
any non-negative score (no real signal) is floored to 0.0.

### `normalize_vec(distance)`: L2 distance → similarity

```python
return max(0.0, 1.0 - distance)
```

`memory_vec` is a vec0 table with the default L2 metric, so sqlite-vec
returns the L2 **distance** between unit vectors (0 = identical, range 0..2).
Similarity is `1 - distance`, clamped at 0 so a distance > 1 can't go negative.
Good real-model matches land around 0.12-0.28.

### `normalize_recency(days, half_life)`: exponential decay

```python
return math.exp(-0.693 * days / half_life)
```

`0.693 ≈ ln 2`, so a memory exactly `half_life` days old scores 0.5,
`2 × half_life` old scores 0.25, and a brand-new one scores ~1.0. Age is
days since `created_at`.

### `combine_scores(raw, weights)`

```python
fts = normalize_fts(raw.fts_score)
vec = normalize_vec(raw.vec_score)
recency = normalize_recency(raw.recency_days, w.half_life)
return w.w_fts * fts + w.w_vec * vec + w.w_recency * recency
```

---

## Retrieval → merge → score

`db.search` runs two lookups in parallel, unions the candidates, then
scores every survivor in Python.

1. **Vector lookup**: scan the project's rows (`m.project IS ?`), compute
   `vec_distance_l2`, order by distance, `LIMIT limit × 3`. Yields
   `{id: distance}` plus the row.
2. **FTS lookup**: `quote_fts(query)` (stop words dropped), then `memories_fts MATCH ?`
   filtered by `m.project IS ?`, ordered by `bm25(memories_fts, 1.0, 1.0, 0.0)`
   (project has weight 0: a prompt naming the project adds no keyword score),
   `LIMIT limit × 3`. Yields `{id: bm25}` plus the row. A second
   lookup joins the same tokens with implicit AND and yields the ids of
   rows holding every token (for the gate in step 5). Both are skipped
   entirely if the query has no usable tokens.
3. **Union**: `candidate_ids = vec_ids ∪ fts_ids`. Empty union returns
   `[]` immediately.
4. **Rows**: both lookups already return full rows of the requested
   project (null-safe equality, so `None` means global only); no fetch.
5. **Score**: compute the hybrid score and recency-free relevance; drop rows
   below the `min_relevance` floor (see "Injection gate" below); write
   `mem.score` and `mem.relevance`.
6. **Sort + slice**: descending by score, take `limit`.

### Why `k = limit × 3`

Both lookups over-fetch 3× so the union of the two signals still has
`limit` candidates after the score floors. The project filter runs inside
the SQL, so other projects never take candidate slots.

### Missing-signal defaults: the important subtlety

A candidate found by only one lookup still gets scored on both. The
defaults for the *absent* signal are chosen to contribute zero, not
to penalize:

| Candidate found by | `fts_score` default | `vec_score` default | Effect |
|---|---|---|---|
| vector only | `0.0` → `normalize_fts` = 0.0 | actual distance | FTS term contributes 0 |
| FTS only | actual BM25 | `1.0` → `normalize_vec` = 0.0 | vector term contributes 0 |

So a one-signal hit is never pushed *below* a row that simply lacked that
signal; the missing term is neutral. Recency always applies (every row
has `created_at`).

### FTS query handling (`quote_fts`)

```python
words = query.replace('"', " ").replace("\x00", "").split()
kept = [w for w in dict.fromkeys(words) if w.strip(string.punctuation).lower() not in STOP_WORDS]
return " OR ".join(f'"{t}"' for t in kept[:FTS_MAX_TOKENS])
```

Every whitespace token is wrapped in FTS5 phrase quotes, so user input is
always literal text, never FTS5 operators (`*`, `NEAR`, column filters;
`AND` / `OR` / `NOT` are stop words and never get that far). Tokens are
joined with `OR`, so any token can produce an FTS hit and BM25 ranks
memories by how many and how rare the matching words are.

`STOP_WORDS` is a fixed list of English function words and chat filler
(`yes`, `ok`, `thanks`, `please`). A token is checked case-insensitively
with surrounding punctuation stripped, so `That?` and `thanks,` drop out.
The list is needed because BM25's IDF only zeroes a word that occurs in
most rows: in a small DB of short memories, `do` or `that` sits in a
minority of rows and scores like a rare term.

---

## Weight resolution

`resolve_weights(file_config)` (`scoring.py`) builds the `ScoringWeights`.
The MCP server calls it once at startup and holds the result for the
session; the tool surface deliberately exposes no weight parameters, since
tuning is a config concern, not an agent decision. Precedence, highest
first:

| Priority | Layer | Source | Persists? |
|---|---|---|---|
| 1 | File config | `.rekal/config.yml` in the project | Yes, version-controlled and shared |
| 2 | Hardcoded defaults | `ScoringWeights` field defaults | Always: 0.4 / 0.4 / 0.2 / 30.0 |

Pydantic validates the config values, coerces strings to floats, and
fills defaults for any key the file leaves out. Resolution is **per-key
independent**: `.rekal/config.yml` can set only `w_fts` and every other
key takes the default.

### `.rekal/config.yml`

Loaded once at server start by `load_file_config(find_config_file())`
(`mcp_adapter.py`), which looks for `.rekal/config.yml` under the current
working directory and returns `{}` on any error (missing file, bad YAML).

```yaml
# .rekal/config.yml
scoring:
  w_fts: 0.6
  w_vec: 0.3
  w_recency: 0.1
  half_life: 14.0
  min_relevance: 0.0
```

---

## Tuning guide

Start from defaults. Change one knob at a time; weights are relative, so
only their ratios matter.

| Symptom | Try |
|---|---|
| Search misses obvious keyword/identifier matches | raise `w_fts` (e.g. 0.6) to favor exact tokens |
| Search misses paraphrases / synonyms | raise `w_vec` to favor semantics |
| Stale facts rank above current ones | raise `w_recency` and/or lower `half_life` |
| Fast-moving project (decisions churn weekly) | `half_life: 7-14` so week-old memories halve |
| Stable knowledge base (long-lived facts) | `half_life: 60-90`, keep `w_recency` low |
| Recency drowning out strong matches | lower `w_recency` (≤ 0.15); it should tiebreak, not decide |

Set team-wide defaults in `.rekal/config.yml` (committed).

---

## Gotchas

- **`project` filter is strict equality.** `project=None` matches only
  global (NULL-project) memories; `project="x"` matches only `"x"`. There
  is no "global + project" union and no fallback. This is deliberate, to
  stop cross-project bleed.
- **Recency uses `created_at` only.** `updated_at` is recorded but ignored
  by scoring. Replacing a memory (`memory_store(replaces=...)`) creates a
  new row, so replacement DOES refresh recency.
- **BM25 sign.** FTS5 ranks are negative (lower = better); any
  non-negative rank normalizes to 0.0. Don't expect raw BM25 to be a
  similarity.
- **Over-fetch is not a floor.** `limit × 3` candidates per lookup, then
  `min_relevance` can still leave fewer than `limit` results.
- **Injection gate (`min_relevance`).** `search` takes
  `min_relevance` (default 0 at the DB layer), floored against the *recency-free*
  relevance: `(w_fts × fts + w_vec × vec) / (w_fts + w_vec)`. Freshness
  cannot lift a weak match over this floor, and
  normalizing by the fts+vec weight mass keeps the value meaningful under
  any weight config. Hook injection applies it with default
  `DEFAULT_MIN_RELEVANCE = 0.0625` (config key `scoring.min_relevance`, env
  `REKAL_MIN_RELEVANCE` wins; 0 turns it off), and `memory_build_context`
  uses the same configured floor when its `min_score` is omitted: when every hit
  falls below the floor the hook injects nothing, because benchmarking
  showed an off-topic injected memory costs more than no memory at all.
  An FTS hit counts toward the floor only when the row holds every query
  token (stop words aside), which is a keyword-style match. When it holds
  only some of them, the floor reads the vector part alone: in a whole
  prompt a partial hit is often one incidental word ("run", "error",
  "good"), and `normalize_fts` saturates on a single word that is rare in
  the DB. Ranking and the reported `relevance` still use the full FTS
  score. A row outside the vector pool has no measured distance and gets
  no vector credit, so a partial FTS hit on it never passes a nonzero floor.
  0.0625 equals the old 0.25 hybrid cut for a brand-new memory, but
  old memories no longer fall out. Harmful and useful recalls overlapped in
  calibration, so the floor is deliberately low. See [`benchmarks/CALIBRATION.md`](https://github.com/janbjorge/rekal/blob/main/benchmarks/CALIBRATION.md).
  An agent can pass `min_score=0` to `memory_build_context` to see
  everything, scores included.
- **Replaced rows never appear.** `memory_store(replaces=<old_id>)`
  deletes the old row outright; there is no superseded-but-lingering
  state.
- **FTS tokens are OR-ed.** Any non-stop-word token can match and lift a
  row's rank. Matching one word of a longer prompt does not, alone, pass
  the injection gate; the row must also match every token or have vector
  support.

---

## File map

- Signal functions + weights + `resolve_weights`: `rekal/scoring.py`
- Retrieval / merge / scoring: `rekal/adapters/sqlite_adapter.py` → `search`
- File config loader: `rekal/config.py` → `load_file_config`, `find_config_file`
- FTS sanitizer: `rekal/adapters/sqlite_adapter.py` → `quote_fts`
- Schema: [docs/data-model.md](data-model.md)
