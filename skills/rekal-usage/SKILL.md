---
name: rekal-usage
description: >
  Operational guide for the rekal memory CLI. Precise rules for when/how to run
  each command, with exact flags and decision trees. Use when onboarding
  to a rekal workspace, or when user asks "how do I use rekal",
  "what rekal tools", "help with memory". Trigger: /rekal-usage.
allowed-tools: Bash(rekal:*)
---

You have persistent memory via the `rekal` CLI. Follow these rules exactly.

## The surface

| command | purpose |
|---------|---------|
| `rekal recall --query '<topic>' [--limit N]` | recall: hybrid search over stored memories |
| `rekal store '<memory>' [--tag T]... [--replaces ID]` | persist one distilled fact; `--replaces <old_id>` updates an existing one |
| `rekal delete ID` | remove a memory that is wrong or obsolete |

Admin commands: `rekal health`, `rekal export`, `rekal prune`. Add
`--format json` to `recall`, `store` or `delete` for machine-readable
output. Exit codes: 0 ok, 1 not found, 2 bad input, 3 memory is read-only.

## Recall is automatic

Relevant memories are injected automatically under '## rekal memory' on each
prompt. Run `rekal recall --query` when that block is missing or does not
cover what you need, or for a different angle mid-task.

## Recalling

Queries go through hybrid search: BM25 keywords + vector similarity + recency
decay. Results below the relevance floor (default 0.0625, ignores age) are
dropped, so an empty result means "nothing relevant", not "nothing stored".

**Do:** Use natural language with domain terms.
```
"JWT refresh token rotation policy": specific, has domain terms
"how to deploy auth service to staging": natural language, synonyms work
"user's preferred formatter and why": retrieves preferences with reasoning
```

**Do not:** Use vague, generic, or garbage queries.
```
"stuff": matches nothing useful
"code": matches everything
"the thing": no semantic content
```

- Do not pass a project; rekal scopes memories to `$REKAL_PROJECT` automatically.
- Different angle on the same task = new `rekal recall --query` run with a
  reworded query.

## Storing

### Rule: ALWAYS recall before storing

```
1. rekal recall --query '<what you want to store>'
2. Read results (each memory header ends in "(id <id>)"):
   ├── Exact duplicate found     → do nothing
   ├── Same topic, outdated info → rekal store '...' --replaces <old_id>
   └── No match                  → rekal store '...' --tag <tag>
```

Never skip step 1. Duplicates degrade search quality. Two memories about the
same topic must never coexist: `--replaces` supersedes the old memory so it
stops surfacing in recall.

### rekal store: exact flags

```bash
rekal store 'Ruff > Black. Faster + handles import sort.' \
  --tag formatting --tag ruff \
  --replaces 3f2a9c0d1b7e4a56   # id from recall results when updating a topic
```

2-4 specific tags, not "code" or "project". A brief or any text with quotes
goes on stdin instead of as an argument:

```bash
rekal store --tag brief --tag auth <<'EOF'
Auth brief — keywords: jwt, refresh, rotation, ...
EOF
```

### Content rules: distill + compress, always

**Never store raw dialogue, conversation turns, or verbose text.**

Distill to the durable fact, then apply caveman-style compression:

**Drop:** articles (a/an/the), filler (just/really/basically/actually/simply), pleasantries, hedging (might/could/maybe). Replace "in order to" → "to". Remove "you should", "make sure to", "remember to". State actions directly. Merge redundant points.

**Keep exact:** technical terms, proper nouns, version numbers, values, reasons, causality (`X → Y`).

```
BAD:  "User said yeah I think maybe we could try using Python for this"
GOOD: "Prefer Python for project"

BAD:  "So we went back and forth and eventually decided to use Postgres because
       the team already knows it and the data is relational anyway"
GOOD: "DB: Postgres. Team familiar, data relational."

BAD:  "User prefers Ruff over Black for formatting because it's faster and handles import sorting in one tool"
GOOD: "Ruff > Black. Faster + handles import sort."
```

Default memory = one Fact: one distilled, compressed, **self-contained** fact, 1-2 sentences; a fresh agent with zero context must understand it.

Exception: a **Brief** summarizes a whole subsystem in ONE memory (350-500 words: headline with 8-12 search keywords, mechanism narrative, final "Deviations:" section), tagged `brief`.

Every claim about code carries an inline anchor `(relative/path.py:LINE symbol)` with line numbers verified this session; unanchored claims get re-verified.

```
Bad:  "Use Ruff"                     (no reasoning)
Bad:  "As discussed, switch to Ruff" (references lost conversation)
Bad:  "The formatter thing"          (meaningless)
```

## Do NOT store

- Transient state: "currently editing main.py", "running tests now"
- Trivially re-discoverable: "function foo is on line 42"
- Things in CLAUDE.md or AGENTS.md: those files are already persistent
- Secrets, API keys, passwords, tokens: never
- Vague platitudes: "user likes clean code", "project uses Python"

## Do NOT use rekal for

- Looking up code you can read with file tools
- Targeted edits where you already know the file
- Running tests, commits, mechanical refactors
