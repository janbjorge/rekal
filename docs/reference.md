# Reference

## CLI

| Command | What it does |
|---------|--------------|
| `rekal recall` | Prints memories in the form the hook injects: the best matches for `--query`, or the most recent ones without it. Each memory header ends in its id, which `store --replaces` takes. Results below the relevance floor (`min_relevance`, default 0.0625) are dropped; the floor ignores age, so an old memory that matches the query still comes back. Also takes `--project`, `--limit` (1 to 50), and `--format json`. |
| `rekal store` | Stores one memory, given as an argument or on stdin (at most 4,000 characters), and prints its id. `--tag` adds a tag and can repeat. `--replaces <old_id>` updates a memory instead of adding a near-duplicate: the old one is deleted, and its project and tags carry over unless you pass new ones. Scoped to `REKAL_PROJECT` unless you pass `--project`. Creates the database on first use. |
| `rekal delete` | Deletes one memory by id. |
| `rekal health` | Prints database stats: total memories, counts per project, and the date range. |
| `rekal export` | Dumps all memories as JSON. |
| `rekal prune` | Deletes memories in bulk by project or age. |

`rekal prune` needs at least one filter: `--project NAME`, `--older-than-days N`, or `--before "YYYY-MM-DD HH:MM:SS"` (UTC unless you give an offset). `--before` and `--older-than-days` cannot be combined. Without `--yes` it only reports how many memories match.

`recall`, `store`, and `delete` take `--format json` for machine-readable output.

The commands read `$REKAL_DB_PATH`, falling back to `~/.rekal/memory.db`. To point any command at another file, run `rekal --db PATH <command>`.

## Exit codes

| Code | Meaning |
|------|---------|
| `0` | Success. |
| `1` | Not found: the id passed to `delete` or `store --replaces` does not exist, or the database file is missing. |
| `2` | Bad input: empty or over-long memory text, or invalid options. |
| `3` | The memory is read-only: `REKAL_READONLY=1`, or the database file is not writable. `store` and `delete` change nothing. |

Errors go to stderr.

## Environment variables

| Variable | Default | Effect |
|----------|---------|--------|
| `REKAL_DB_PATH` | `~/.rekal/memory.db` | Database file. |
| `REKAL_PROJECT` | unset | Default project scope for storing and recalling memories. |
| `REKAL_READONLY` | unset | `1` makes memory read-only: `store` and `delete` exit 3, and the hooks stop asking the agent to store. |
| `REKAL_MIN_RELEVANCE` | `0.0625` | Relevance floor for hook injection and `rekal recall`; `0` turns it off. Overrides `min_relevance` in `.rekal/config.yml`. |
| `FASTEMBED_CACHE_PATH` | `~/.rekal/models` | Embedding model cache. |

Set `REKAL_PROJECT` and `REKAL_DB_PATH` where both the agent's shell and, in Claude Code, the hooks can read them: in your shell, or in the `env` block of Claude Code's `settings.json`.

## Ranking config

rekal reads `.rekal/config.yml` from the working directory, normally your project root, so you can commit ranking settings with the project. Every key is optional, and a missing key keeps its default. The defaults are:

```yaml
scoring:
  w_fts: 0.4             # keyword (BM25) weight
  w_vec: 0.4             # vector similarity weight
  w_recency: 0.2         # recency weight
  half_life: 30.0        # days until the recency signal halves; must be above 0
  min_relevance: 0.0625  # floor for hook injection and rekal recall; 0 turns it off
```

If the file does not parse or a value is invalid, rekal ignores the whole file and uses the defaults.

`min_relevance` applies only to the keyword and vector part of the score, so recency cannot lift a weak match into your context. A keyword match counts toward it only when the memory contains every word of the query (common words such as "the" or "yes" are ignored); otherwise only vector similarity counts. When the best match is below the floor, the hook injects no memories. [CALIBRATION.md](https://github.com/janbjorge/rekal/blob/main/benchmarks/CALIBRATION.md) explains how the default was chosen. [Scoring](scoring.md) is the full ranking reference, with a tuning guide.
