# rekal data model

rekal keeps everything in one SQLite file (`~/.rekal/memory.db`) with three tables. Keep this file in sync with `SCHEMA` in `rekal/adapters/sqlite_adapter.py`.

Earlier versions carried conversations, a memory link graph, a scratch tier with TTLs, memory types, access counters, and a per-project config table. Benchmarks showed that none of it earned its cost: the structure mostly had to be maintained, and the instructions that explained it cost tokens in every session. The current model is the minimum that hybrid recall needs, and structure comes back only when evidence calls for it.

## Tables

| Table | Holds |
|---|---|
| `memories` | one memory per row: content, scope, tags, and timestamps |
| `memories_fts` | the FTS5 keyword index, kept in sync with `memories` by triggers |
| `memory_vec` | one 384-dimension sqlite-vec embedding per memory, kept in sync in Python without a trigger |

### `memories`

```sql
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    project TEXT,
    tags TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
```

| Column | Type | Default | Notes |
|---|---|---|---|
| `id` | TEXT | none | 16 hex characters from `uuid4().hex[:16]` |
| `content` | TEXT | none | One distilled fact in 1-2 sentences, caveman-compressed. |
| `project` | TEXT | NULL | Free-form scope. NULL means a global memory. |
| `tags` | TEXT | NULL | A JSON-encoded `list[str]`, decoded by `parse_tags`. NULL means no tags. |
| `created_at` | TEXT | `datetime('now')` | ISO-8601 UTC as `YYYY-MM-DD HH:MM:SS`. Recency scoring reads it. |
| `updated_at` | TEXT | `datetime('now')` | Set on insert and kept for provenance. |

### `memories_fts`

An external-content FTS5 table over `content`, `tags`, and `project`, kept in sync by three triggers (`memories_ai`, `memories_ad`, and `memories_au`). Search ranks with `bm25(memories_fts, 1.0, 1.0, 0.0)`, which gives `project` weight 0.

### `memory_vec`

A vec0 virtual table, `(id TEXT PRIMARY KEY, embedding float[384])`. Virtual tables do not support triggers, so every write path (`store`, `replace`, `delete`, `prune`) maintains it in code.

## Write semantics

- `store(content, project?, tags?)` inserts the row and its embedding.
- `replace(old_id, content, ...)` stores the new memory and deletes the old one, so one topic has one memory and there is no link graph. Project and tags carry over from the old row unless overridden. This backs `rekal store --replaces`.
- `delete(id)` and `prune(project?/before?)` remove rows and their vector rows.

## Invariants

| Invariant | Enforced by |
|---|---|
| Tags are JSON-encoded `list[str]` | `db.store` JSON-encodes; `parse_tags` decodes. Bad JSON falls back to `[]`. |
| Vector dim matches `memory_vec` declaration | `float[384]` is fixed in `SCHEMA` and matches bge-small-en-v1.5. On a mismatch, vec0 raises at insert. |
| Timestamps are `'YYYY-MM-DD HH:MM:SS'` UTC strings | `now_utc()`. Compared lexicographically, which works because the format is fixed-width. |
| `memory_vec` stays 1:1 with `memories` | Hand-written cascade in every write path (no triggers on virtual tables). |

## Migration from the old schema

`migrate_to_minimal` (`sqlite_adapter.py`) runs on every open and detects the pre-minimal shape by column (`memory_type` still present). It rebuilds `memories` with the minimal columns, then lets `SCHEMA` recreate FTS and rebuild its index in full. The migration is one-way and idempotent.

It carries over:

- durable, non-superseded rows (id, content, project, tags, timestamps)
- their embeddings in `memory_vec`, without re-embedding anything

It drops the rest on purpose:

- superseded rows: their exclusion lived in `memory_links`, which no longer exists, so carrying them over would bring stale knowledge back into search
- scratch-tier rows, which were ephemeral by contract
- the `conversations`, `conversation_links`, `memory_links`, and `project_config` tables, and the bookkeeping columns (`memory_type`, `tier`, `conversation_id`, `expires_at`, `access_count`, `last_accessed_at`)

The migration copies rows first and excludes afterwards. Each legacy feature sits behind its own conditional, so pre-tier DBs (no `tier` column) and DBs without a `memory_links` table migrate too. An interrupted run leaves the old data intact, and the migration runs again on the next open.

## Query lifecycle (recall)

1. Embed the query and run the vector lookup, which scans the project's vectors with `LIMIT limit × 3`.
2. Run `quote_fts(query)`, which drops stop words, then the FTS lookup, also filtered by project with `LIMIT limit × 3`, plus an AND lookup for rows that hold every token. Both are skipped when the query has no usable tokens.
3. Union the candidates. The rows come from the lookups (`? IS NULL OR m.project = ?` in SQL, so no project means every project).
4. Score with `combine_scores`, drop rows below `min_relevance` (a partial FTS hit counts only its vector part toward it), sort, and take `limit`.

[Scoring](scoring.md) covers the scoring internals.
