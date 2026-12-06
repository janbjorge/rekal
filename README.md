# rekal

[![PyPI](https://img.shields.io/pypi/v/rekal.svg)](https://pypi.org/project/rekal/)
[![Python versions](https://img.shields.io/pypi/pyversions/rekal.svg)](https://pypi.org/project/rekal/)
[![CI](https://github.com/janbjorge/rekal/actions/workflows/ci.yml/badge.svg)](https://github.com/janbjorge/rekal/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/janbjorge/rekal/blob/main/LICENSE)

Long-term memory for AI coding agents, stored in one SQLite file on your machine.

rekal is an [MCP](https://modelcontextprotocol.io) server. As your agent works, it stores durable facts in rekal, such as your preferences, decisions about the project, and things it took effort to find out. In later sessions, rekal recalls the facts that match the current task.

```text
Session 1    You:    I prefer Ruff over Black.
             Agent:  memory_store("User prefers Ruff over Black for linting and formatting")

Session 47   You:    Set up linting for this repo.
             rekal:  recalls "User prefers Ruff over Black for linting and formatting"
             Agent:  sets up Ruff without asking.
```

## Highlights

- rekal computes embeddings locally, so it needs no cloud service or API key. Its only network call is a one-time download of the embedding model.
- Each recall blends BM25 keyword match, vector similarity, and recency into one score, so exact identifiers and paraphrased questions both find the right memory.
- The MCP surface is three tools, which keeps tool schemas cheap in the agent's context. Admin tasks live in the CLI.
- Any MCP client works, including Claude Code, Codex CLI, OpenCode, and Cursor.
- In Claude Code, a plugin injects matching memories into every prompt and saves durable facts before compaction and at session end.

## Install

```bash
uv tool install rekal    # or: pip install rekal
```

rekal needs Python 3.11 or newer. It creates `~/.rekal/memory.db` on first run, and downloads the embedding model (about 67 MB) into `~/.rekal/models` the first time it embeds text.

## Set up Claude Code

```bash
claude mcp add --scope user rekal -- rekal mcp   # register the MCP server for all projects
claude plugin marketplace add janbjorge/rekal    # add the plugin marketplace
claude plugin install rekal-skills@rekal         # install the plugin's hooks and skills
```

Then add `"autoMemoryEnabled": false` to `~/.claude/settings.json` and restart Claude Code:

```json
{
  "autoMemoryEnabled": false
}
```

Without `--scope user`, Claude Code registers the server in local scope, which loads it only in the project where you ran the command ([MCP scopes](https://code.claude.com/docs/en/mcp#mcp-installation-scopes)).

The plugin's hooks run rekal through `uvx`, so `uv` must be on your `PATH` even if you installed rekal with pip.

[Claude Code plugin](https://janbjorge.github.io/rekal/claude-code/) explains what each hook and skill does, and why auto memory has to be off. For Codex CLI, OpenCode, or Cursor, see [Other agents](https://janbjorge.github.io/rekal/other-agents/).

## How it works

Everything lives in one SQLite file. Each memory is a row with its content, project, tags, and timestamps. rekal indexes it twice: in an FTS5 table for BM25 keyword search, and in a [sqlite-vec](https://github.com/asg017/sqlite-vec) table as a 384-dimension embedding. [fastembed](https://github.com/qdrant/fastembed) computes the embeddings locally with `BAAI/bge-small-en-v1.5` on ONNX.

A recall runs a keyword lookup and a vector lookup, merges the candidates, and scores each one:

```text
score = 0.4 × (1 - e^bm25)                keyword match (FTS5 BM25, normalized to 0..1)
      + 0.4 × (1 - L2 distance)           semantic similarity
      + 0.2 × exp(-0.693 × days / 30)     recency, halving every 30 days
```

Keywords catch exact identifiers that embeddings blur, and embeddings catch paraphrases such as "deploy" and "ship to prod". The recency weight is low enough that an old memory still ranks when it matches well.

`memory_store(replaces=<id>)` writes the new memory and deletes the old one in one step, so each topic keeps a single current version.

SQLite runs inside the rekal process, and FTS5 and sqlite-vec search within it, so there is no database server or separate vector database to run. To back up your memory, copy the file. To start over, delete it, and rekal creates a new one on the next run.

[Scoring](https://janbjorge.github.io/rekal/scoring/) is the full ranking reference, and [Data model](https://janbjorge.github.io/rekal/data-model/) describes the schema and the migration from older versions.

## Documentation

The full documentation is at [janbjorge.github.io/rekal](https://janbjorge.github.io/rekal/):

- [Claude Code plugin](https://janbjorge.github.io/rekal/claude-code/): what each hook and skill does.
- [Other agents](https://janbjorge.github.io/rekal/other-agents/): setup for Codex CLI, OpenCode, and Cursor.
- [Reference](https://janbjorge.github.io/rekal/reference/): MCP tools, CLI commands, environment variables, and ranking config.
- [Scoring](https://janbjorge.github.io/rekal/scoring/): how recall ranks memories, with a tuning guide.
- [Data model](https://janbjorge.github.io/rekal/data-model/): the schema and its migration.
- [Updating and troubleshooting](https://janbjorge.github.io/rekal/troubleshooting/): upgrades and common problems.

For LLMs, [llms.txt](https://janbjorge.github.io/rekal/llms.txt) indexes every page as plain Markdown, and [llms-full.txt](https://janbjorge.github.io/rekal/llms-full.txt) holds them all in one file.

## Contributing

[AGENTS.md](https://github.com/janbjorge/rekal/blob/main/AGENTS.md) covers the architecture, the code rules, and the checks CI runs. The token-savings benchmark lives in [benchmarks/](https://github.com/janbjorge/rekal/tree/main/benchmarks).

## License

[MIT](https://github.com/janbjorge/rekal/blob/main/LICENSE)
