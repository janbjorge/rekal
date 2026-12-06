# Reference

## MCP tools

| Tool | What it does |
|------|--------------|
| `memory_build_context` | Searches stored memories with hybrid ranking and drops results below `min_score`; omitted, it uses the configured floor (`min_relevance`, default 0.0625). The floor ignores age, so an old memory that matches the query still comes back. |
| `memory_store` | Stores one memory with optional tags, scoped to `REKAL_PROJECT` unless the agent passes `project`. Pass `replaces=<old_id>` to update a memory instead of adding a near-duplicate. |
| `memory_delete` | Deletes a memory by ID. |

The server registers only `memory_build_context` when `REKAL_READONLY=1` is set or when the database file exists but is not writable. In that mode, the memory block the hook injects also points the agent to `rekal recall --query`, so it can recall more from the shell.

## CLI

| Command | What it does |
|---------|--------------|
| `rekal mcp` | Runs the stdio MCP server. Your agent starts it. |
| `rekal recall` | Prints memories in the form the hook injects: the best matches for `--query`, or the most recent ones without it. Also takes `--project`, `--limit`, and `--format json`. |
| `rekal health` | Prints database stats: total memories, counts per project, and the date range. |
| `rekal export` | Dumps all memories as JSON. |
| `rekal prune` | Deletes memories in bulk by project or age. |

`rekal prune` needs at least one filter: `--project NAME`, `--older-than-days N`, or `--before "YYYY-MM-DD HH:MM:SS"` (UTC unless you give an offset). `--before` and `--older-than-days` cannot be combined. Without `--yes` it only reports how many memories match.

The commands read `$REKAL_DB_PATH`, falling back to `~/.rekal/memory.db`. To point `recall`, `health`, `export`, or `prune` at another file, run `rekal --db PATH <command>`.

## Environment variables

| Variable | Default | Effect |
|----------|---------|--------|
| `REKAL_DB_PATH` | `~/.rekal/memory.db` | Database file. |
| `REKAL_PROJECT` | unset | Default project scope for storing and recalling memories. |
| `REKAL_READONLY` | unset | `1` registers only `memory_build_context`. |
| `REKAL_MIN_RELEVANCE` | `0.0625` | Relevance floor for hook injection and the default for `memory_build_context`; `0` turns it off. Overrides `min_relevance` in `.rekal/config.yml`. |
| `FASTEMBED_CACHE_PATH` | `~/.rekal/models` | Embedding model cache. |

In Claude Code, set `REKAL_PROJECT` and `REKAL_DB_PATH` in your shell or in the `env` block of Claude Code's `settings.json`. Values in the MCP server's `env` block reach only the server process. The hooks run as separate processes, so they would read a different database or project than the tools.

## Ranking config

rekal reads `.rekal/config.yml` from the working directory, normally your project root, so you can commit ranking settings with the project. Every key is optional, and a missing key keeps its default. The defaults are:

```yaml
scoring:
  w_fts: 0.4             # keyword (BM25) weight
  w_vec: 0.4             # vector similarity weight
  w_recency: 0.2         # recency weight
  half_life: 30.0        # days until the recency signal halves; must be above 0
  min_relevance: 0.0625  # floor for hook injection and memory_build_context; 0 turns it off
```

If the file does not parse or a value is invalid, rekal ignores the whole file and uses the defaults.

`min_relevance` applies only to the keyword and vector part of the score, so recency cannot lift a weak match into your context. A keyword match counts toward it only when the memory contains every word of the query (common words such as "the" or "yes" are ignored); otherwise only vector similarity counts. When the best match is below the floor, the hook injects no memories. [CALIBRATION.md](https://github.com/janbjorge/rekal/blob/main/benchmarks/CALIBRATION.md) explains how the default was chosen. [Scoring](scoring.md) is the full ranking reference, with a tuning guide.
