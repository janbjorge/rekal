# rekal token-savings benchmark

Measures whether [rekal](../), persistent cross-session memory, cuts the
tokens an agent burns answering technical questions about a large codebase,
by recalling what a prior session already learned instead of re-exploring.

See [DESIGN.md](DESIGN.md) for the experiment rationale (theses, arms,
question design, confounds). This file is how to run it.

## Two tiers, by cost

A full agent A/B matrix is expensive: every cell is a live Claude Code
session, and the full run is ~1,440 paid runs plus grading (~$120-140/repo).
So the benchmark is split by cost, and you almost always want Tier 1.

| tier | command | cost | proves |
|------|---------|------|--------|
| 1    | `eval`  | $0   | frozen memory recalls the RIGHT subsystem (hit@1/MRR) |
| 2    | `smoke` | ~$   | one live-agent slice really gets cheaper (spot-check) |
| 2    | `pipeline` | $$$ | full matrix headline: does rekal save money at parity |

Tier 1 needs only a frozen seed DB and runs offline; make it your default
gate (it exits nonzero on regression, so CI can run it). Tier 2 needs auth
and spends money — reach for `smoke` to spot-check and `pipeline` only for
the rare headline number.

## TL;DR

```bash
cd benchmarks

# 1. clone pinned repos + build the config dir
uv run bench.py setup

# 2. build a repo's frozen seed DB (the one pass that WRITES memory; paid)
uv run bench.py learn tinygrad

# --- Tier 1: free, run this constantly -------------------------------------
# score whether recall surfaces the right subsystem (hit@1 / MRR); $0
uv run bench.py eval tinygrad

# --- Tier 2: paid, run rarely ----------------------------------------------
# authenticate the isolated config dir ONCE (see "Auth" below)
CLAUDE_CONFIG_DIR="$PWD/config/warm" claude   # then /login, then quit

# cheap spot-check: 1 pair, seed role, cold vs warm-seed, N=1
uv run bench.py smoke tinygrad

# full headline matrix (run -> judge -> aggregate), expensive
uv run bench.py pipeline tinygrad
```

Bare `uv run bench.py` prints help. The script is a standalone
[PEP 723](https://peps.python.org/pep-0723/) `uv` script: `uv` fetches its
deps (typer) on first run, so there's no venv to manage.

## The three arms

Each measured question runs under three configs so the net effect
decomposes into cost vs benefit (tokens):

| arm          | what it is                                   |
|--------------|----------------------------------------------|
| `cold`       | no rekal at all: the baseline                |
| `warm-empty` | rekal loaded, empty DB: pure fixed overhead  |
| `warm-seed`  | rekal loaded, frozen seed DB: the payoff     |

- **fixed overhead** = warm-empty - cold (cost of adopting rekal)
- **content benefit** = warm-empty - warm-seed (what memory buys)
- **net effect** = cold - warm-seed (headline: does it save tokens?)

All three share ONE authenticated config dir and the same hookless
`settings.json`, so the *only* difference between arms is rekal itself.
`cold` adds nothing (`--strict-mcp-config`, no MCP, no hooks); the warm
arms layer on the UserPromptSubmit recall hook, read-only
(`REKAL_READONLY=1`, so the hook never nudges the agent to store), with
cold's exact tool allowlist.
`--bare` is not used because it disables auth. Details in DESIGN.md.

## Questions

`questions/<repo>.json` holds 10 subsystem-aligned **pairs** per repo:

- `seed`: asked during `learn` (agent explores, answers, stores memory).
- `heldout`: never asked during learn; same subsystem. Warm benefit here
  is *transfer* (learning generalized), not verbatim recall.

`run` executes both roles across all arms; `--roles seed` or
`--roles heldout` narrows it.

## Commands

| command             | tier | does                                                        |
|---------------------|------|-------------------------------------------------------------|
| `setup`             | -    | clone all pinned repos, make dirs, write config/warm        |
| `learn REPO`        | $    | fresh seed DB -> answer seed Qs store-on -> freeze read-only; rewrites `results/REPO.learn.jsonl` |
| `probe REPO`        | $0   | how many memories recall returns per question (raw count)   |
| `eval REPO`         | $0   | right-subsystem recall: hit@1 / MRR / blind / injected, PASS/FAIL |
| `smoke REPO`        | $    | tiny paid slice: 1 pair, seed role, cold vs warm-seed, N=1  |
| `run REPO`          | $$$  | run every question x arm x N, append `results/REPO.jsonl`   |
| `judge REPO`        | $$   | grade each answer 0-2 vs source -> `results/REPO.judged.jsonl` |
|                     |      | filters (`--pairs/--roles/--arms/--limit`) require `--out`     |
| `aggregate REPO`    | $0   | median tables + overhead/benefit/net + quality parity + ingest break-even |
| `pipeline REPO`     | $$$  | learn if needed -> run -> judge -> aggregate (full matrix)     |

`eval REPO` is the default gate: it recalls each question against the frozen
seed and scores a hit when a returned memory carries the question's own pair
tag (`learn` tags every memory with its pair). It prints per-question rank /
hit@1 / MRR plus pooled numbers, and exits nonzero when mean hit@1 drops
below `--min-hit1` (default 0.5) — a $0 retrieval-regression guard. The
`inj` column (pooled as `injected=X/Y`) is 1 when a right-subsystem memory
survives the recall budget into the block the hook actually injects
(`recall --format text`); a hit ranked below the cut scores rank credit but
`inj` 0. It does not affect PASS/FAIL.

`smoke REPO` is the cheapest paid check: it builds the seed if missing, then
runs the smallest slice that still exercises run -> judge -> aggregate end to
end (`--pair` picks which pair; default is the first). The aggregate verdict
is its exit code.

`run` options: `--n 3` (runs per question/arm), `--arms cold,warm-empty,warm-seed`,
`--roles seed,heldout`, `--model NAME` (passed as `claude --model` to the
measured arms and recorded per row as `requested_model`; `smoke` and
`pipeline` take it too, pass it to their run step and report that tier in
their aggregate step, never to `learn` or `judge`). `run --resume` and
`judge --resume` match rows by tier, so one results file can hold several.
Compare tiers with `aggregate --model NAME`, which keeps rows whose
requested or reported model equals NAME and exits nonzero, listing the
models present, when none match. Unknown arm/role values are rejected up front.

`setup`, `learn`, and `run` self-heal a deleted `repos/` by re-cloning the
pinned SHA, so the gitignored clones can be wiped and rebuilt any time.

## Auth (read this, it's the #1 failure)

Headless `claude -p` needs a logged-in config dir, and the benchmark runs
under an **isolated** one (`config/warm`) so global CLAUDE.md / plugins
can't confound the measurement. Your normal `~/.claude` login does NOT
carry over. Authenticate the isolated dir once:

```bash
CLAUDE_CONFIG_DIR="$PWD/config/warm" claude   # /login, then quit
# verify:
CLAUDE_CONFIG_DIR="$PWD/config/warm" claude -p "say pong"
```

Do **not** run under `--bare` to "get a clean baseline". `--bare`
disables subscription auth and every run comes back "Not logged in". If a
run isn't authenticated the runner hard-exits (`claude run failed ... is it
logged in?`) rather than silently record a zero-token run that would
poison the medians.

## What `learn` reports

Per seed question it prints `learned: <pair> (+N memories)`. `N > 0` means
the agent actually ran `rekal store`, so the warm arm now has something
to recall. `+0` with a WARNING means it answered without storing (the seed
DB stays empty and `warm-seed` would just equal `warm-empty`). The final
line reports the frozen total; `run` refuses `warm-seed` if the seed DB is
empty. Each seed question's cost and tokens go to `results/REPO.learn.jsonl`
(arm `learn`, same row shape as `run`), rewritten from scratch on every
`learn` because the seed DB is too.

## Reading `aggregate`

- Per-pair table: median total tokens for cold / warm-empty / warm-seed,
  `net%` = `(cold - warm-seed) / cold`, plus median cost columns
  (`$cold` / `$ws` / `$net%`). Cost is the honest axis: cache reads are
  ~10% of input price, so token totals overstate the warm arms.
- Per-role summary: the overhead/benefit/net decomposition in tokens, a
  **cost** line in USD, plus a **quality** line (`cold=... warm-seed=...`).
  If warm scored materially worse it's flagged `WARM WORSE, savings
  suspect`, since a cheap wrong answer is not a win. Run `judge` first or
  `aggregate` warns that quality is unverified.
- Ingest: the total learn cost from `results/REPO.learn.jsonl`, and per
  role the break-even: how many warm queries repay it at that role's median
  net saving per query (`never` when the saving is zero or negative). If
  the file is missing it says ingest cost was not recorded and `learn` must
  be re-run. The HEADLINE and exit code ignore ingest. Break-even uses the
  full learn cost, which includes answering the seed questions, so it is an
  upper bound. When cold seed runs exist, one more line gives the lower
  reading: what cold pays for the same seed questions (median cold seed
  cost x seed questions) and the marginal cost of writing memory (learn
  cost minus that).

## Notes

- Everything generated (`repos/ dbs/ results/ config/ *.jsonl`) is
  gitignored; only the runner, questions, and docs are committed.
- Runs are long: each question is a full agent exploration (minutes).
  `run` streams a live tool pulse (`- read routing.py`, memory calls
  flagged `*`), a compact per-run line (`= 191k tok | $0.35 | 11 turns | N
  tools`), and (the useful part) a **per-pair verdict** the moment a
  pair's arms finish: median tokens per arm, warm deltas vs cold, and a
  `rekal SAVED` / `rekal COST MORE` net line. Results flush per run, so an
  interrupted matrix keeps what it finished.
