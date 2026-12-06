# rekal scoring

How recall (`memory_build_context`) ranks results. Keep this file in sync with `rekal/scoring.py` (signals, weights, `resolve_weights`) and the `search` method in `rekal/adapters/sqlite_adapter.py`.

Recall scores each memory on three independent signals, maps each one to a `[0, 1]` scale, and sums them with weights. Each signal is simple on its own. The rest of this page covers what happens when a signal is missing, how candidates are fetched before scoring, and which config layer wins.

## The formula

```
score = w_fts     × normalize_fts(bm25)
      + w_vec     × normalize_vec(l2_distance)
      + w_recency × normalize_recency(age_days, half_life)
```

The defaults are `w_fts = 0.4`, `w_vec = 0.4`, `w_recency = 0.2`, and `half_life = 30.0` days (`ScoringWeights` in `scoring.py`).

rekal does not re-normalize the weights. The defaults sum to 1.0, so a perfect hit on every signal scores 1.0. If you set `w_fts = 0.8, w_vec = 0.8`, the maximum score becomes higher. The weights only set how much each signal counts against the others, and they need not sum to 1.

## The three signals

| Signal | Catches | Misses | Default weight |
|---|---|---|---|
| FTS (BM25) | exact keywords, identifiers, rare tokens | synonyms, paraphrase | 0.4 |
| Vector (L2) | semantic similarity, paraphrase | exact identifiers, typos | 0.4 |
| Recency | "what did we just decide" | nothing: it only breaks ties | 0.2 |

Keywords and vectors cover each other's blind spots. Recency breaks ties toward newer memories, and at 0.2 it cannot outvote a strong content match, so old facts still rank.

## Normalization

Each signal is mapped to `[0, 1]`, where higher is better. The functions live in `scoring.py`.

### `normalize_fts(score)`: BM25 to [0, 1]

```python
if score >= 0:
    return 0.0
return 1.0 - math.exp(score)
```

FTS5 returns BM25 as a negative number, and a more negative number is a better match. `1 - e^score` maps that to `(0, 1)`: a very negative score comes out near 1.0, and a score near 0 comes out near 0.0. A non-negative score carries no real signal and becomes 0.0.

### `normalize_vec(distance)`: L2 distance to similarity

```python
return max(0.0, 1.0 - distance)
```

`memory_vec` is a vec0 table with the default L2 metric, so sqlite-vec returns the L2 distance between unit vectors, from 0 for identical vectors up to 2. Similarity is `1 - distance`, clamped at 0 so that a distance above 1 cannot go negative. Good matches with the real model land around 0.12 to 0.28.

### `normalize_recency(days, half_life)`: exponential decay

```python
return math.exp(-0.693 * days / half_life)
```

`0.693 ≈ ln 2`, so a memory exactly `half_life` days old scores 0.5, one `2 × half_life` days old scores 0.25, and a brand-new one scores about 1.0. Age is the number of days since `created_at`.

### `combine_scores(raw, weights)`

```python
fts = normalize_fts(raw.fts_score)
vec = normalize_vec(raw.vec_score)
recency = normalize_recency(raw.recency_days, w.half_life)
return w.w_fts * fts + w.w_vec * vec + w.w_recency * recency
```

## Retrieval, merge, and score

`db.search` runs two lookups in parallel, unions the candidates, then scores every survivor in Python.

1. The vector lookup scans the project's rows (`m.project IS ?`), computes `vec_distance_l2`, orders by distance, and takes `LIMIT limit × 3`. It yields `{id: distance}` plus the row.
2. The FTS lookup runs `quote_fts(query)`, which drops stop words, then `memories_fts MATCH ?` filtered by `m.project IS ?` and ordered by `bm25(memories_fts, 1.0, 1.0, 0.0)`, again with `LIMIT limit × 3`. The project column has weight 0, so a prompt that names the project adds no keyword score. The lookup yields `{id: bm25}` plus the row. A second lookup joins the same tokens with implicit AND and yields the ids of the rows that hold every token, for the gate in step 5. Both are skipped if the query has no usable tokens.
3. The union is `candidate_ids = vec_ids ∪ fts_ids`. An empty union returns `[]` immediately.
4. Both lookups already return full rows of the requested project, so there is no separate fetch. The project match is null-safe equality, so `None` means global only.
5. Scoring computes the hybrid score and the recency-free relevance, drops rows below the `min_relevance` floor (see [Injection gate](#injection-gate)), and writes `mem.score` and `mem.relevance`.
6. The results are sorted by descending score and cut to `limit`.

### Why `k = limit × 3`

Both lookups fetch three times `limit`, so the union of the two signals still has `limit` candidates after the score floors. The project filter runs inside the SQL, so other projects never take candidate slots.

### Missing-signal defaults

A candidate found by only one lookup is still scored on both signals. The default for the absent signal makes its term contribute zero:

| Candidate found by | `fts_score` default | `vec_score` default | Effect |
|---|---|---|---|
| vector only | `0.0`, which `normalize_fts` maps to 0.0 | actual distance | FTS term contributes 0 |
| FTS only | actual BM25 | `1.0`, which `normalize_vec` maps to 0.0 | vector term contributes 0 |

The missing term is neutral, so a hit on one signal is never penalized for lacking the other. Recency always applies, because every row has `created_at`.

### FTS query handling (`quote_fts`)

```python
words = query.replace('"', " ").replace("\x00", "").split()
kept = [w for w in dict.fromkeys(words) if w.strip(string.punctuation).lower() not in STOP_WORDS]
return " OR ".join(f'"{t}"' for t in kept[:FTS_MAX_TOKENS])
```

Every whitespace token is wrapped in FTS5 phrase quotes, so FTS5 reads user input as literal text and never as operators such as `*`, `NEAR`, or column filters. `AND`, `OR`, and `NOT` are stop words and are dropped before that. Tokens are joined with `OR`, so any token can produce an FTS hit, and BM25 ranks memories by how many of the words match and how rare they are.

`STOP_WORDS` is a fixed list of English function words and chat filler (`yes`, `ok`, `thanks`, `please`). A token is checked case-insensitively with surrounding punctuation stripped, so `That?` and `thanks,` drop out. The list is needed because BM25's IDF only zeroes a word that occurs in most rows: in a small DB of short memories, `do` or `that` sits in a minority of rows and scores like a rare term.

## Weight resolution

`resolve_weights(file_config)` (`scoring.py`) builds the `ScoringWeights`. The MCP server calls it once at startup and holds the result for the session. The tools take no weight parameters: tuning is done in config, and the agent cannot change it per call. Precedence, highest first:

| Priority | Layer | Source | Persists? |
|---|---|---|---|
| 1 | File config | `.rekal/config.yml` in the project | Yes, version-controlled and shared |
| 2 | Hardcoded defaults | `ScoringWeights` field defaults | Always: 0.4 / 0.4 / 0.2 / 30.0 |

Pydantic validates the config values, coerces strings to floats, and fills defaults for any key the file leaves out. Each key resolves independently: `.rekal/config.yml` can set only `w_fts`, and every other key takes its default.

### `.rekal/config.yml`

`load_file_config(find_config_file())` (`mcp_adapter.py`) loads the file once at server start. It looks for `.rekal/config.yml` under the current working directory and returns `{}` on any error, such as a missing file or bad YAML.

```yaml
# .rekal/config.yml
scoring:
  w_fts: 0.6
  w_vec: 0.3
  w_recency: 0.1
  half_life: 14.0
  min_relevance: 0.0
```

## Tuning guide

Start from the defaults and change one setting at a time. The weights are relative, so only their ratios matter.

| Symptom | Try |
|---|---|
| Search misses obvious keyword/identifier matches | raise `w_fts` (e.g. 0.6) to favor exact tokens |
| Search misses paraphrases / synonyms | raise `w_vec` to favor semantics |
| Stale facts rank above current ones | raise `w_recency` and/or lower `half_life` |
| Fast-moving project (decisions churn weekly) | `half_life: 7-14` so week-old memories halve |
| Stable knowledge base (long-lived facts) | `half_life: 60-90`, keep `w_recency` low |
| Recency drowning out strong matches | lower `w_recency` (≤ 0.15) so that it only breaks ties |

To share settings with a team, commit them in `.rekal/config.yml`.

## Injection gate

`search` takes `min_relevance` (default 0 at the DB layer) and compares it with the recency-free relevance, `(w_fts × fts + w_vec × vec) / (w_fts + w_vec)`. Freshness cannot lift a weak match over this floor, and dividing by the combined FTS and vector weight keeps the value meaningful under any weight config.

Hook injection applies the floor with the default `DEFAULT_MIN_RELEVANCE = 0.0625`. The config key is `scoring.min_relevance`, the environment variable `REKAL_MIN_RELEVANCE` wins over it, and 0 turns the floor off. `memory_build_context` uses the same configured floor when its `min_score` is omitted. When every hit falls below the floor, the hook injects nothing, because benchmarking showed that an off-topic injected memory costs more than no memory at all.

An FTS hit counts toward the floor only when the row holds every query token (stop words aside), which is a keyword-style match. When the row holds only some of them, the floor reads the vector part alone. In a whole prompt, a partial hit is often one incidental word ("run", "error", "good"), and `normalize_fts` saturates on a single word that is rare in the DB. Ranking and the reported `relevance` still use the full FTS score. A row outside the vector pool has no measured distance and gets no vector credit, so a partial FTS hit on it never passes a nonzero floor.

0.0625 equals the old 0.25 hybrid cut for a brand-new memory, but old memories no longer fall out. Harmful and useful recalls overlapped in calibration, so the floor is low on purpose; see [`benchmarks/CALIBRATION.md`](https://github.com/janbjorge/rekal/blob/main/benchmarks/CALIBRATION.md). An agent can pass `min_score=0` to `memory_build_context` to see everything, scores included.

## Gotchas

### The `project` filter is strict equality

`project=None` matches only global (NULL-project) memories, and `project="x"` matches only `"x"`. There is no union of global and project memories and no fallback, which keeps memories from leaking between projects.

### Recency uses `created_at` only

`updated_at` is recorded, but scoring ignores it. Replacing a memory with `memory_store(replaces=...)` creates a new row, so a replacement does refresh recency.

### BM25 ranks are negative

FTS5 ranks are negative, and lower is better. Any non-negative rank normalizes to 0.0, so raw BM25 cannot be read as a similarity.

### Over-fetching does not guarantee `limit` results

Each lookup fetches `limit × 3` candidates, and `min_relevance` can still leave fewer than `limit` results.

### Replaced rows never appear

`memory_store(replaces=<old_id>)` deletes the old row outright, so a replaced memory never lingers in a superseded state.

### FTS tokens are OR-ed

Any token that is not a stop word can match and lift a row's rank. Matching one word of a longer prompt is not enough to pass the injection gate: the row must also match every token or have vector support.

## File map

- `rekal/scoring.py`: the signal functions, the weights, and `resolve_weights`
- `rekal/adapters/sqlite_adapter.py`: `search` (retrieval, merge, and scoring) and `quote_fts` (the FTS sanitizer)
- `rekal/config.py`: `load_file_config` and `find_config_file` (the file config loader)
- [Data model](data-model.md): the schema
