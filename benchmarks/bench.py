#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = ["typer"]
# ///
"""rekal cost-savings benchmark runner.

Runs a fixed question set through headless Claude Code under three arms
(cold / warm-empty / warm-seed) and records cost, token usage, tool-call
counts, and turns per run. Measured warm arms are INJECTION-ONLY: zero MCP
servers, recall delivered exclusively by the UserPromptSubmit hook. See
../DESIGN.md for the experiment.

Must run where `claude` is authenticated (headless `claude -p` returns
"Not logged in" otherwise, and all token counts come back 0).

Two tiers by cost:
    Tier 1 ($0, default gate): `eval` scores retrieval quality offline.
    Tier 2 ($, opt-in): `smoke` is a tiny paid slice; `pipeline` is the full,
    expensive matrix run rarely for the headline cost verdict.

Subcommands:
    setup                 clone pinned repos + build warm-arm config dirs
    learn REPO            run seed questions store-on, freeze + verify seed DB
    probe REPO            offline: memories recalled per question ($0)
    eval REPO             offline: score right-subsystem recall, hit@1/MRR ($0)
    smoke REPO            tiny paid spot-check: 1 pair, seed, cold vs warm-seed
    run REPO              run all questions across arms, N times each
    judge REPO            grade each answer 0-2 vs source (quality parity)
    aggregate REPO        cost-first medians + overhead/benefit decomposition
    pipeline REPO         run -> judge -> aggregate in one enforced order

Everything is written under benchmarks/ (dbs/, config/, results/), all
gitignored.
"""

import hashlib
import json
import math
import re
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from itertools import product
from os import environ
from pathlib import Path
from shutil import which
from typing import Annotated, TypeVar

import typer

app = typer.Typer(add_completion=False, no_args_is_help=True, help=__doc__)

BENCH = Path(__file__).resolve().parent
REPOS = BENCH / "repos"
QUESTIONS = BENCH / "questions"
DBS = BENCH / "dbs"
CONFIG = BENCH / "config"
RESULTS = BENCH / "results"
WARM_CFG = CONFIG / "warm"

# Pinned targets: exact commit matters for reproducibility, so it is fetched
# by SHA (GitHub allows this) rather than trusting whatever HEAD happens to be.
#
# Selection rule learned the expensive way (with pytorch, since removed):
# fame beats size. Cold answers world-famous internals from training data in
# 1 turn / 0 reads, so there is nothing for memory to displace. Repos here
# are popular but chosen so parametric knowledge is STALE (fast churn:
# tinygrad, langgraph), SHALLOW (internals nobody blogs about: textual,
# sqlmodel), THIN (recent/rising: litestar, marimo), or WRONG (modified
# checkout: fastapi).
REPO_SPECS = {
    "tinygrad": (
        "git@github.com:tinygrad/tinygrad.git",
        "9267fca91a0133b620c4068829fff7baf3fe00dd",
    ),
    "fastapi": ("git@github.com:fastapi/fastapi.git", "704fbe1439341994100622853f515a8af7ccc2eb"),
    "pydantic": (
        "git@github.com:pydantic/pydantic.git",
        "a2a6577d4c329dd574a45dbb01a8feaa16b1ad3d",
    ),
    "sqlmodel": (
        "git@github.com:fastapi/sqlmodel.git",
        "967abf31bb324fdd18f0d24058ae43c8edff59c4",
    ),
    "textual": (
        "git@github.com:Textualize/textual.git",
        "06dbeef4bb70fb718236aa418ed658ef4667a126",
    ),
    "langgraph": (
        "git@github.com:langchain-ai/langgraph.git",
        "1e1ca88dad9c7e708263257fa9fc27a3fbdfff68",
    ),
    "litestar": (
        "git@github.com:litestar-org/litestar.git",
        "5427d26f8fbfe08b68a7648c5966e4ba04c47b07",
    ),
    "marimo": (
        "git@github.com:marimo-team/marimo.git",
        "f514eddcf62a5d48b1bc6fab8d32d8418c60fff3",
    ),
}


class Arm(StrEnum):
    COLD = "cold"
    WARM_EMPTY = "warm-empty"
    WARM_SEED = "warm-seed"
    # Comparison arm, off by default: today's tool-recall shape (readonly MCP
    # server mounted alongside the hook). One pilot slice quantifies what a
    # model-initiated recall turn costs vs pure injection.
    WARM_TOOL = "warm-tool"
    # Comparison arm, off by default: injection plus the shell escalation
    # channel (`rekal recall` via Bash). No MCP, no schemas — prices the
    # header's mid-task CLI hint against pure injection.
    WARM_CLI = "warm-cli"


# The arms a normal `run` measures. WARM_TOOL/WARM_CLI are opt-in via --arms.
DEFAULT_ARMS = (Arm.COLD, Arm.WARM_EMPTY, Arm.WARM_SEED)


class Role(StrEnum):
    SEED = "seed"
    HELDOUT = "heldout"


Key = tuple[str, str, str]  # (pair, role, arm)

# Read-only tool allowlist so exploration never hits a permission prompt.
COLD_TOOLS = "Read,Grep,Glob,Bash(rg:*),Bash(fd:*),Bash(cat:*),Bash(head:*),Bash(wc:*)"
# Measured warm arms mount NO MCP server at all: recall arrives by hook
# injection, so their tool surface is byte-identical to cold and a rekal tool
# call is structurally impossible. Only `learn` (writes) and the opt-in
# warm-tool comparison arm mount the server.
RECALL_TOOLS = "mcp__rekal__memory_build_context"
LEARN_TOOLS = (
    COLD_TOOLS + "," + RECALL_TOOLS + ",mcp__rekal__memory_store,mcp__rekal__memory_delete"
)
# Flags every headless invocation shares, regardless of arm.
# --disallowedTools is load-bearing: --allowedTools only PRE-APPROVES, and
# `dontAsk` auto-approves everything else — a cold pytorch run spawned an
# Agent subagent (12 hidden tool calls, $0.95) through exactly that gap.
# Subagents break arm comparability (their exploration hides from tool
# counts) and web tools would let answers bypass the checkout entirely.
HEADLESS = [
    "--no-session-persistence",
    "--permission-mode",
    "dontAsk",
    "--disallowedTools",
    "Agent,Task,WebSearch,WebFetch",
]

# No warm-side prompt guidance: every arm gets the bare question. The trust
# framing ("cite anchors, don't re-verify") ships INSIDE the injected memory
# block's header (rekal render_recall), so cold and warm prompts are identical
# and overhead = warm-empty - cold measures pure hook payload.


@cache
def rekal_bin() -> str:
    """Absolute path to the rekal CLI, baked into hook/MCP commands.

    Prefers this repo's .venv so the benchmark measures the checked-out code,
    not a globally installed release. Falls back to PATH. Resolved once
    (cached) because the warm settings.json and --mcp-config embed the
    literal command and an isolated CLAUDE_CONFIG_DIR won't inherit a
    shell alias.
    """
    local = BENCH.parent / ".venv" / "bin" / "rekal"
    if local.is_file():
        return str(local)
    if path := which("rekal"):
        return path
    sys.exit("rekal not on PATH; `uv sync` in the repo or `uv tool install rekal`")


def ensure_repo(repo: str) -> Path:
    """Return the checkout path, cloning the pinned commit if it's missing.

    Called before every run so a deleted (gitignored) repos/ heals itself
    instead of crashing mid-matrix. Shallow-fetches just the pinned SHA.
    """
    if repo not in REPO_SPECS:
        sys.exit(f"unknown repo {repo!r}; known: {', '.join(REPO_SPECS)}")
    dest = REPOS / repo
    if (dest / ".git").exists():
        return dest
    url, sha = REPO_SPECS[repo]
    dest.mkdir(parents=True, exist_ok=True)
    git = ["git", "-C", str(dest)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "remote", "add", "origin", url], check=False)
    print(f"cloning {repo} @ {sha[:8]} (shallow) ...")
    subprocess.run([*git, "fetch", "-q", "--depth", "1", "origin", sha], check=True)
    subprocess.run([*git, "checkout", "-q", sha], check=True)
    return dest


def seed_db(repo: str) -> Path:
    """Per-repo frozen seed DB — knowledge learned from one repo must not leak
    into another repo's warm arm, so each gets its own file."""
    return DBS / f"seed-{repo}.db"


def seed_status(db: Path) -> tuple[str, int]:
    """Four-state seed DB check: (state, memory_count).

    States: 'missing' (no file), 'ok' (opens, has memories), 'empty' (opens,
    zero memories), 'unopenable' (health crashed or emitted garbage). The last
    state is the one that invalidated a whole benchmark run when it was
    silently reported as 0/empty — an unopenable DB with memories inside must
    be a loud, distinct error, not a shrug.
    """
    if not db.exists():
        return "missing", 0
    proc = subprocess.run(
        [rekal_bin(), "--db", str(db), "health"],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        count = int(json.loads(proc.stdout).get("total_memories", 0))
    except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
        tail = (proc.stderr or proc.stdout).strip().splitlines()
        detail = tail[-1][:160] if tail else "(no output)"
        print(f"  seed DB unopenable: {db.name} -- health exit {proc.returncode}: {detail}")
        return "unopenable", -1
    return ("ok", count) if count else ("empty", 0)


def mem_count(db: Path) -> int:
    """Memory count for `learn` progress lines; unopenable/missing read as 0."""
    state, count = seed_status(db)
    return count if state == "ok" else 0


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


@cache
def provenance() -> dict[str, str]:
    """Identity of the measuring stack, stamped into every result row.

    The invalid first run mixed an old rekal, an old bench.py, and a stale
    config without any of it being visible in the data. These fields make a
    cross-regime mix detectable (and let --resume refuse it).
    """
    git = subprocess.run(
        ["git", "-C", str(BENCH.parent), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    dirty = subprocess.run(
        ["git", "-C", str(BENCH.parent), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    sha = git.stdout.strip()[:12] or "unknown"
    if dirty.stdout.strip():
        sha += "-dirty"
    claude_version = subprocess.run(
        ["claude", "--version"], capture_output=True, text=True, check=False
    ).stdout.strip()
    return {
        "rekal_sha": sha,
        "bench_sha": file_sha(Path(__file__)),
        "claude_version": claude_version,
    }


def base_settings() -> dict:
    """settings.json for the shared config dir — the base every arm inherits.

    Deliberately HOOKLESS: rekal's recall hooks live in a separate file passed
    via --settings for warm arms only, so the cold arm (same config dir, for
    auth) is never touched by them. autoMemory off so Claude's built-in memory
    can't confound the measurement.
    """
    return {"autoMemoryEnabled": False}


def hook_settings() -> dict:
    """Recall-hook settings, layered on top of base via --settings for warm
    arms. Wires UserPromptSubmit ONLY to `rekal hook`, which reads
    REKAL_DB_PATH from the env the run sets — so one file works for every repo
    without baking a DB path in.

    SessionStart recall is deliberately absent: it injects the N most
    *recent* memories with no query, which in a multi-subsystem seed DB is
    mostly the wrong subsystem — measured cost, no measured benefit. The
    UserPromptSubmit hook injects query-matched memories, which is the one
    recall channel that costs zero extra turns."""
    rekal = rekal_bin()
    return {
        "hooks": {
            "UserPromptSubmit": [
                {"hooks": [{"type": "command", "command": f"{rekal} hook user-prompt-submit"}]}
            ],
        },
    }


def mcp_config() -> str:
    """Inline --mcp-config JSON exposing rekal's tools; the server reads
    REKAL_DB_PATH from the inherited env. Paired with --strict-mcp-config so
    the run sees exactly this server, not the user's global MCP servers."""
    rekal = rekal_bin()
    return json.dumps({"mcpServers": {"rekal": {"command": rekal, "args": ["mcp"]}}})


def write_warm_config() -> str:
    """(Re)write the shared config dir; return a short hash of its contents.

    Called by `setup`, `learn`, AND `run` — the invalid first run happened
    because `run` trusted whatever stale hooks.json was on disk. The hash goes
    into every result row so a config change mid-series is visible in the data.
    """
    WARM_CFG.mkdir(parents=True, exist_ok=True)
    settings = json.dumps(base_settings(), indent=2)
    hooks_json = json.dumps(hook_settings(), indent=2)
    (WARM_CFG / "settings.json").write_text(settings)
    (WARM_CFG / "hooks.json").write_text(hooks_json)
    return hashlib.sha256((settings + hooks_json).encode()).hexdigest()[:12]


@app.command()
def setup() -> None:
    """Clone the pinned target repos and build the warm-arm config dir."""
    for repo in REPO_SPECS:
        ensure_repo(repo)
    for d in (DBS, CONFIG, RESULTS):
        d.mkdir(parents=True, exist_ok=True)
    write_warm_config()
    print(f"setup complete under {BENCH}")
    print(
        "\nNEXT: authenticate the isolated config dir (every arm runs under it):\n"
        f"  CLAUDE_CONFIG_DIR={WARM_CFG} claude   # then /login, then quit\n"
        "Verify:  CLAUDE_CONFIG_DIR=... claude -p 'say pong'"
    )


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
@dataclass
class RunResult:
    repo: str
    arm: str
    pair: str
    role: str  # seed | heldout
    run: int
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_creation: int = 0
    num_turns: int = 0
    cost_usd: float = 0.0
    tool_calls: dict[str, int] = field(default_factory=dict)
    answer: str = ""
    is_error: bool = False
    model: str = ""
    # The --model value the run asked for ("" = CLI default). `model` is what
    # the CLI reports; this tells tiers apart even when aliases are used.
    requested_model: str = ""
    contaminated: bool = False
    prov: dict[str, str] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read + self.cache_creation

    @property
    def weighted_tokens(self) -> float:
        return weighted_tokens(
            self.input_tokens, self.output_tokens, self.cache_creation, self.cache_read
        )

    @property
    def reads(self) -> int:
        return explore_reads(self.tool_calls)

    @property
    def rekal_calls(self) -> int:
        return sum(c for n, c in self.tool_calls.items() if n.startswith("mcp__rekal__"))


def weighted_tokens(inp: int, out: int, cache_creation: int, cache_read: int) -> float:
    """Cache reads are priced at ~10% of fresh input; counting them 1:1 made
    warm arms look 2x worse than their bill. Cost is the headline; this is
    the token-shaped view of the same truth. Single definition — the live
    rollup and the final aggregate must never disagree on the weighting."""
    return inp + out + cache_creation + 0.1 * cache_read


def explore_reads(tool_calls: dict[str, int]) -> int:
    """Exploration tool calls — the count memory is supposed to displace."""
    return sum(
        c for n, c in tool_calls.items() if n in ("Read", "Grep", "Glob") or n.startswith("Bash")
    )


def build_cmd(
    arm: str, repo: str, question: str, *, store: bool = False, model: str = ""
) -> tuple[list[str], dict[str, str]]:
    """Assemble the headless claude argv + full env for one arm.

    Every arm shares one authenticated config dir (CLAUDE_CONFIG_DIR=WARM_CFG)
    and the same hookless base settings.json. cold adds nothing
    (--strict-mcp-config with no --mcp-config = zero MCP, no hooks). Measured
    warm arms are INJECTION-ONLY: same zero-MCP shape and the SAME tool
    allowlist as cold, plus the recall hook (--settings hooks.json) and the
    env it reads (REKAL_DB_PATH, REKAL_PROJECT, REKAL_READONLY=1). The only
    delta vs cold is the hook payload — a rekal tool call is structurally
    impossible, so overhead decomposes cleanly.

    REKAL_PROJECT must match what `learn` stored (memories carry
    project={repo}); without it recall searches project=None and the strict
    project filter drops every hit — the bug that silenced every previous
    warm-seed run.

    `learn` (store=True) mounts the full MCP server to write the seed DB.
    The opt-in warm-tool arm mounts the READONLY server alongside the hook to
    price model-initiated recall against injection.

    `--bare` is deliberately NOT used: it disables subscription auth, so a
    headless run under it always comes back "Not logged in". Isolation to a
    dedicated config dir (no global CLAUDE.md, no plugins) gives an equivalent
    clean baseline while staying authenticated. Returns (argv, env) with env
    already merged onto the parent environment.

    `model` adds `--model NAME` (measured arms only: learn never passes it,
    so the seed stays the same frozen memory across tiers).
    """
    argv = [
        "claude",
        "-p",
        question,
        "--output-format",
        "stream-json",
        "--verbose",
        *HEADLESS,
        "--strict-mcp-config",
        *(["--model", model] if model else []),
    ]
    # ENABLE_TOOL_SEARCH=false loads MCP tool schemas eagerly where a server
    # is mounted (learn, warm-tool). Set for every arm so env is uniform.
    env = environ | {"CLAUDE_CONFIG_DIR": str(WARM_CFG), "ENABLE_TOOL_SEARCH": "false"}
    if arm == Arm.COLD:
        return [*argv, "--allowedTools", COLD_TOOLS], env
    db = DBS / "empty.db" if arm == Arm.WARM_EMPTY else seed_db(repo)
    warm_env = env | {"REKAL_DB_PATH": str(db), "REKAL_PROJECT": repo}
    argv += ["--settings", str(WARM_CFG / "hooks.json")]
    if store:
        # learn: full server, write tools allowed.
        argv += ["--mcp-config", mcp_config(), "--allowedTools", LEARN_TOOLS]
        return argv, warm_env
    warm_env |= {"REKAL_READONLY": "1"}
    if arm == Arm.WARM_TOOL:
        # Comparison arm: readonly server mounted, recall tool pre-approved.
        argv += ["--mcp-config", mcp_config(), "--allowedTools", COLD_TOOLS + "," + RECALL_TOOLS]
        return argv, warm_env
    if arm == Arm.WARM_CLI:
        # Comparison arm: zero MCP like the measured arms, plus the shell
        # escalation channel the injected header advertises. PATH prepend
        # makes the bare `rekal` the header names resolve to the same binary
        # the hook runs, so Bash(rekal:*) matches the command name.
        warm_env |= {"PATH": f"{Path(rekal_bin()).parent}:{warm_env['PATH']}"}
        argv += ["--allowedTools", COLD_TOOLS + ",Bash(rekal:*)"]
        return argv, warm_env
    # Measured injection-only arms: zero MCP, cold's exact tool surface.
    argv += ["--allowedTools", COLD_TOOLS]
    return argv, warm_env


def _tool_detail(block: dict) -> str:
    """Short human hint of what a tool_use touched (path/pattern), for live logs."""
    inp = block.get("input", {})
    return next(
        (str(inp[k]) for k in ("file_path", "pattern", "path", "command", "query") if inp.get(k)),
        "",
    )


_K = 1_000
_M = 1_000_000


def _tokens(n: float) -> str:
    """Compact token count: 190531 -> '191k', 1_250_000 -> '1.25M'."""
    if n >= _M:
        return f"{n / _M:.2f}M"
    if n >= _K:
        return f"{n / _K:.0f}k"
    return f"{n:.0f}"


def _tool_bucket(name: str) -> str:
    """Collapse a tool name to a display bucket; rekal calls become 'memory'."""
    if name.startswith("mcp__rekal__"):
        return "memory"
    if name.startswith("Bash"):
        return "bash"
    return name.lower()


def tool_summary(calls: dict[str, int]) -> str:
    """One-line breakdown of a run's tool use, memory calls first so rekal
    activity is easy to spot: '18 tools | 3 memory, 8 read, 5 grep, 2 glob'."""
    buckets: dict[str, int] = {}
    for name, c in calls.items():
        buckets[_tool_bucket(name)] = buckets.get(_tool_bucket(name), 0) + c
    total = sum(buckets.values())
    order = sorted(buckets.items(), key=lambda kv: (kv[0] != "memory", -kv[1]))
    parts = ", ".join(f"{v} {k}" for k, v in order)
    return f"{total} tools | {parts}" if parts else "0 tools"


def _pulse(name: str, detail: str, root: Path) -> str:
    """Format one live tool-call line: repo-relative path, memory calls flagged
    with '*' so rekal recall/store stands out from plain '-' exploration."""
    detail = detail.replace(f"{root}/", "").replace("\n", " ")
    if name.startswith("mcp__rekal__"):
        mark, label = "*", name.removeprefix("mcp__rekal__")
    else:
        mark, label = "-", _tool_bucket(name)
    return f"    {mark} {label} {detail}".rstrip()[:88]


# Attempts per headless run. One transient API error (rate limit, overloaded)
# 30 runs into a 180-run matrix must not abort the whole thing.
RETRIES = 3

# Quality-signal saturation: if score=2 exceeds this share on a large enough
# sample, aggregate/judge warn that parity checks are weak.
SCORE2_SATURATION = 0.95
SCORE2_SATURATION_MIN_N = 10

T = TypeVar("T")


def with_retries(attempt: Callable[[], tuple[T, str | None]], what: str) -> T:
    """Run `attempt` up to RETRIES times with linear backoff; exit on exhaustion.

    `attempt` returns (value, failure): failure None means success. One
    definition of the retry/backoff/give-up policy for every flaky external
    call (headless claude runs, the grader) so tuning it happens in one place.
    """
    fail: str | None = ""
    for i in range(1, RETRIES + 1):
        value, fail = attempt()
        if fail is None:
            return value
        if i < RETRIES:
            wait = 30 * i
            print(f"      ! {what} ({fail}); retrying in {wait}s", flush=True)
            time.sleep(wait)
    sys.exit(f"{what} {RETRIES}x -- {fail}")


def run_claude(
    argv: list[str], cwd: Path, env: dict[str, str], rr: RunResult, *, live: bool = True
) -> None:
    """Run headless claude, retrying transient failures, folding events into `rr`.

    A successful headless run always emits a terminal `result` event; its
    absence (or a zero-token error) means the run failed — auth, crash, usage
    limit. Such runs are retried with backoff; only RETRIES consecutive
    failures abort the matrix, so one flaky API call can't kill a long run.
    """
    with_retries(
        lambda: (None, run_claude_once(argv, cwd, env, rr, live=live)),
        "claude run failed",
    )


def run_claude_once(
    argv: list[str], cwd: Path, env: dict[str, str], rr: RunResult, *, live: bool = True
) -> str | None:
    """One streaming claude pass: fold events into `rr`, echo each tool call
    live so long runs show a pulse instead of silence.

    Returns None on success, else a short failure description. claude prints
    errors like "usage limit reached" as PLAIN TEXT on stdout (not stderr, not
    a result event), so non-JSON stdout lines are kept as the primary failure
    detail rather than silently skipped.
    """
    # Reset accumulated state so a retry doesn't double-count the failed attempt.
    rr.input_tokens = rr.output_tokens = rr.cache_read = rr.cache_creation = 0
    rr.num_turns, rr.cost_usd, rr.answer, rr.is_error = 0, 0.0, "", False
    rr.tool_calls = {}
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None and proc.stderr is not None
    # Drain stderr concurrently: streaming stdout line-by-line while stderr fills
    # its pipe buffer would otherwise deadlock the child on a chatty run.
    stderr = proc.stderr
    err_chunks: list[str] = []
    drain = threading.Thread(target=lambda: err_chunks.append(stderr.read()))
    drain.start()
    saw_result = False
    junk: list[str] = []
    for line in proc.stdout:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            if line.strip():
                junk.append(line.strip())
            continue
        if not isinstance(ev, dict):
            continue
        match ev.get("type"):
            case "system":
                if ev.get("subtype") == "init":
                    rr.model = ev.get("model", "")
            case "assistant":
                for b in ev.get("message", {}).get("content", []):
                    if b.get("type") == "tool_use":
                        name = b.get("name", "?")
                        rr.tool_calls[name] = rr.tool_calls.get(name, 0) + 1
                        if live:
                            print(_pulse(name, _tool_detail(b), cwd), flush=True)
            case "result":
                u = ev.get("usage", {})
                rr.input_tokens = u.get("input_tokens", 0)
                rr.output_tokens = u.get("output_tokens", 0)
                rr.cache_read = u.get("cache_read_input_tokens", 0)
                rr.cache_creation = u.get("cache_creation_input_tokens", 0)
                rr.num_turns = ev.get("num_turns", 0)
                rr.cost_usd = ev.get("total_cost_usd", 0.0)
                rr.answer = ev.get("result", "")
                rr.is_error = bool(ev.get("is_error"))
                saw_result = True
    code = proc.wait()
    drain.join()
    if not saw_result or (rr.is_error and rr.total_tokens == 0):
        err = "".join(err_chunks).strip()
        detail = junk[-1] if junk else (err.splitlines()[-1] if err else "(no output)")
        return f"exit {code}: {detail[:200]}"
    return None


def one_run(
    repo: str, arm: str, q: dict, role: str, *, run: int, pos: str, model: str = ""
) -> RunResult:
    """Execute one headless question, stream its tool pulse, print a result line."""
    rr = RunResult(
        repo=repo,
        arm=arm,
        pair=q["pair"],
        role=role,
        run=run,
        requested_model=model,
        prov=provenance(),
    )
    # Every arm gets the bare question — the trust framing lives inside the
    # injected memory block, not the prompt, so arms differ only in the hook.
    argv, env = build_cmd(arm, repo, q[role], model=model)
    print(f"\n{pos} {q['pair']}/{role} | {arm} #{run}", flush=True)
    run_claude(argv, REPOS / repo, env, rr)
    # In an injection-only arm any rekal tool_use means the run was not wired
    # the way this file believes — the exact silent failure that invalidated
    # run #1. Flag it; aggregate excludes and reports flagged rows.
    if arm != Arm.WARM_TOOL and rr.rekal_calls > 0:
        rr.contaminated = True
    line = (
        f"      = ${rr.cost_usd:.2f} | wtok {_tokens(rr.weighted_tokens)} "
        f"(raw {_tokens(rr.total_tokens)}) | {rr.num_turns} turns | "
        f"{rr.reads} explore | {tool_summary(rr.tool_calls)}"
    )
    print(line)
    if rr.contaminated:
        rekal_used = {n: c for n, c in rr.tool_calls.items() if n.startswith("mcp__rekal__")}
        print(f"      ! CONTAMINATED: rekal tool calls in measured arm: {rekal_used}")
    return rr


def rollup(pair: str, role: str, by_arm: dict[str, list[RunResult]]) -> None:
    """After a (pair, role) group's arms all run, print the running verdict.

    Cost leads (the honest axis — cache reads are ~10% of input price);
    weighted tokens, turns, and explore-call medians follow so displacement
    (memory replacing reads) is visible live, not just in aggregate."""

    def med(arm: str, value: str) -> float | None:
        rrs = by_arm.get(arm)
        if not rrs:
            return None
        return statistics.median([float(getattr(r, value)) for r in rrs])

    cold_cost = med(Arm.COLD, "cost_usd")
    cold_reads = med(Arm.COLD, "reads")
    print(f"  +- {pair}/{role} -- medians over runs --")
    for arm in Arm:  # fixed cold -> warm-empty -> warm-seed (-> warm-tool) order
        cost = med(arm, "cost_usd")
        if cost is None:
            continue
        wtok = med(arm, "weighted_tokens") or 0.0
        turns = med(arm, "num_turns") or 0.0
        reads = med(arm, "reads") or 0.0
        delta = (
            f"  {(cost - cold_cost) / cold_cost * 100:+.0f}% cost vs cold"
            if cold_cost and arm != Arm.COLD
            else ""
        )
        print(
            f"  |  {arm:<11} ${cost:.2f}  wtok {_tokens(wtok):>6}  "
            f"{turns:>3.0f} turns  {reads:>3.0f} explore{delta}"
        )
    ws_cost = med(Arm.WARM_SEED, "cost_usd")
    ws_reads = med(Arm.WARM_SEED, "reads")
    if cold_cost and ws_cost is not None:
        cost_pct = (cold_cost - ws_cost) / cold_cost * 100
        displaced = (cold_reads or 0.0) - (ws_reads or 0.0)
        verdict = "rekal SAVED" if cost_pct > 0 else "rekal COST MORE"
        print(
            f"  +- net ${cold_cost - ws_cost:+.2f} ({cost_pct:+.0f}% cost) | "
            f"reads displaced {displaced:.0f} -> {verdict}"
        )
    else:
        print("  +-")


def _split_valid(raw: str, enum: type[StrEnum], label: str) -> list[str]:
    """Split a comma list and reject unknown values — a typo would otherwise
    run as a bogus arm and get silently dropped by `aggregate`."""
    valid = set(enum)
    items = [x.strip() for x in raw.split(",") if x.strip()]
    if bad := [x for x in items if x not in valid]:
        sys.exit(f"unknown {label}: {', '.join(bad)}; known: {', '.join(enum)}")
    return items


def check_seed(repo: str) -> None:
    """Fail loudly (and distinctly) on an unusable seed DB before spending money."""
    seed = seed_db(repo)
    state, _ = seed_status(seed)
    if state == "ok":
        return
    if state == "unopenable":
        sys.exit(
            f"ERROR: {seed.name} exists but the current rekal build cannot open it\n"
            f"       (old schema and/or frozen file needing migration).\n"
            f"       Re-run `learn {repo}` to rebuild it under the current stack."
        )
    sys.exit(f"warm-seed requested but {seed.name} is {state} -- run `learn {repo}` first")


def preflight_injection(repo: str, question: str) -> None:
    """Prove the recall hook injects memories under the exact measured-run env.

    recall_text swallows every exception by contract (a hook must never block
    a turn), so a broken hook degrades silently to directive-only injection —
    this preflight is the only guard between that and 180 wasted runs.
    """
    _argv, env = build_cmd(Arm.WARM_SEED, repo, question)
    proc = subprocess.run(
        [rekal_bin(), "hook", "user-prompt-submit"],
        input=json.dumps({"prompt": question}),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if "## rekal memory" not in proc.stdout:
        sys.exit(
            "ERROR: injection preflight failed -- the recall hook returned no memory\n"
            f"       block for the first seed question. stdout: {proc.stdout[:200]!r}\n"
            f"       stderr: {proc.stderr.strip()[:200]!r}\n"
            f"       Check seed DB, REKAL_PROJECT, and `probe {repo}`."
        )
    print("injection preflight OK -- hook returns a '## rekal memory' block")


def load_questions(repo: str, pairs: str | None = None) -> list[dict]:
    qs = json.loads((QUESTIONS / f"{repo}.json").read_text())
    if not pairs:
        return qs
    wanted = {p.strip() for p in pairs.split(",") if p.strip()}
    known = {q["pair"] for q in qs}
    if bad := wanted - known:
        sys.exit(f"unknown pairs: {', '.join(sorted(bad))}; known: {', '.join(sorted(known))}")
    return [q for q in qs if q["pair"] in wanted]


def load_jsonl(path: Path) -> list[dict]:
    """Rows of a results/*.jsonl file."""
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def arms_need_seed(arm_list: list[str]) -> bool:
    """Whether any requested arm reads the frozen seed DB."""
    return bool({Arm.WARM_SEED, Arm.WARM_TOOL, Arm.WARM_CLI} & set(arm_list))


def same_tier(row: dict, model: str) -> bool:
    """Whether a recorded row was run with this --model ("" = none given).

    --resume skips only same-tier rows, so a second tier on the same file is
    measured, not skipped. Rows written before requested_model existed count
    as "" — exactly the old resume behaviour.
    """
    return row.get("requested_model", "") == model


@app.command()
def run(
    repo: str,
    *,
    n: Annotated[int, typer.Option(help="runs per (question, arm)")] = 3,
    arms: Annotated[str, typer.Option(help="comma list of arms")] = ",".join(DEFAULT_ARMS),
    roles: Annotated[str, typer.Option(help="comma list: seed,heldout")] = ",".join(Role),
    pairs: Annotated[
        str | None, typer.Option(help="comma list of pair names (default: all)")
    ] = None,
    resume: Annotated[
        bool, typer.Option(help="skip (pair, role, arm, run) rows already in results/REPO.jsonl")
    ] = False,
    accept_regime: Annotated[
        bool,
        typer.Option(
            help="resume across a bench.py/config change (rows from any regime accepted)"
        ),
    ] = False,
    model: Annotated[
        str,
        typer.Option(help="claude --model for the measured arms (default: the CLI's own default)"),
    ] = "",
) -> None:
    """Run all questions across arms, N times each; append to results/REPO.jsonl."""
    ensure_repo(repo)
    # Regenerate the config EVERY run: a stale hooks.json on disk silently
    # shaped the entire first (invalidated) measurement series.
    config_hash = write_warm_config()
    prov = provenance() | {"config_hash": config_hash}
    arm_list = _split_valid(arms, Arm, "arm")
    role_list = _split_valid(roles, Role, "role")
    qs = load_questions(repo, pairs)
    if arms_need_seed(arm_list):
        check_seed(repo)
        prov |= {"seed_sha": file_sha(seed_db(repo)), "seed_mems": str(mem_count(seed_db(repo)))}
        preflight_injection(repo, qs[0]["seed"])
    if Arm.WARM_EMPTY in arm_list:
        # A leftover empty.db can go stale exactly like the seed did; recall
        # treats a missing DB as [] by design, so point at nothing instead.
        (DBS / "empty.db").unlink(missing_ok=True)
    total = len(qs) * len(role_list) * len(arm_list) * n
    print(
        f"\n{repo}: {len(qs)} pairs x {len(role_list)} roles x "
        f"{len(arm_list)} arms x {n} runs = {total} runs"
    )
    out = RESULTS / f"{repo}.jsonl"
    # --resume trusts rows already flushed to the results file: failures are
    # never written (run_claude exits first), so every recorded row is a
    # completed run. Rows from a different stack (rekal/bench/config hash)
    # are refused — mixing regimes is what invalidated run #1.
    prior: dict[tuple[str, str, str, int], RunResult] = {}
    if resume and out.exists():
        stale = accepted = 0
        for r in load_jsonl(out):
            if not same_tier(r, model):
                continue
            row_prov = r.get("prov", {})
            same_regime = all(row_prov.get(k) == prov[k] for k in ("bench_sha", "config_hash"))
            if not same_regime:
                # The guard exists to catch ACCIDENTAL stack mixing; a
                # deliberate, behavior-neutral bench.py change should not
                # hold hours of recorded runs hostage — --accept-regime
                # overrides loudly instead of silently.
                if not accept_regime:
                    stale += 1
                    continue
                accepted += 1
            prior[(r["pair"], r["role"], r["arm"], r["run"])] = RunResult(**r)
        note = f" ({accepted} cross-regime ACCEPTED)" if accepted else ""
        print(f"resume: {len(prior)} recorded runs will be skipped ({stale} ignored){note}")
    done = 0
    with out.open("a") as f:
        # Group by (pair, role) so each group's arms can be compared the moment
        # it finishes — the live verdict, not just a wall of per-run lines.
        for q in qs:
            for role in role_list:
                by_arm: dict[str, list[RunResult]] = {}
                for arm, i in product(arm_list, range(n)):
                    done += 1
                    if rr := prior.get((q["pair"], role, arm, i)):
                        by_arm.setdefault(arm, []).append(rr)
                        continue
                    rr = one_run(repo, arm, q, role, run=i, pos=f"[{done}/{total}]", model=model)
                    rr.prov = dict(prov)
                    f.write(json.dumps(rr.__dict__) + "\n")
                    f.flush()
                    by_arm.setdefault(arm, []).append(rr)
                rollup(q["pair"], role, by_arm)
    print(f"\nwrote {done} runs to {out} -- run `judge {repo}` then `aggregate {repo}`")


# --------------------------------------------------------------------------- #
# learn — build + freeze the seed DB
# --------------------------------------------------------------------------- #
def learn_prompt(repo: str, q: dict) -> str:
    """The seed question plus the knowledge-base contract.

    Loose facts failed: recall surfaced fragments, the model saw an incomplete
    picture and re-read everything. The unit that displaces reads is one
    anchored subsystem BRIEF (complete picture = permission to stop reading)
    plus a few gotcha atoms whose leading symbols make hybrid search rank the
    right subsystem for held-out questions.
    """
    pair = q["pair"]
    return (
        q["seed"] + "\n\n---\n"
        "You are also building a knowledge base so a FUTURE session can answer "
        "any question about this subsystem with near-zero file reads. After you "
        f'have explored and answered, store memories with memory_store (project="{repo}").\n\n'
        "STORE EXACTLY ONE SUBSYSTEM BRIEF (one memory_store call), 350-500 words:\n"
        f'- First line: "{pair} brief — <one-line summary>. keywords: <8-12 search '
        'terms: key symbols, filenames, feature words a question might use>".\n'
        "- Then the mechanism narrative: the full lifecycle of this subsystem end "
        "to end (registration/build time AND request time, happy path AND "
        "error/teardown paths, nesting, caching, config knobs) — not just what "
        "this question asked.\n"
        "- EVERY claim carries an inline anchor: (relative/path.py:LINE symbol). "
        "Use line numbers you actually verified in THIS session; never cite from "
        "general knowledge of the library.\n"
        '- End with "Deviations:" — where THIS checkout differs from the public/'
        "upstream version (renamed or non-public machinery, extra parameters, "
        "changed semantics). These are the facts a future agent will get wrong "
        'if it trusts its training data. If none found, write "Deviations: none '
        'found" — but look hard first.\n'
        f'- Tags: ["{pair}", "brief"].\n\n'
        "THEN STORE 2-4 GOTCHAS (one memory_store call each), one sentence apiece:\n"
        "- Each is a single surprising, non-obvious fact a future agent would "
        "otherwise re-derive or get wrong, with its inline anchor.\n"
        "- Put the searchable terms FIRST (symbol names, feature keywords), then "
        "the fact.\n"
        f'- Tags: ["{pair}", "gotcha", "<key-symbol>"].\n\n'
        "Rules: state facts so a fresh agent can act WITHOUT re-verifying — exact "
        "names, exact call order, exact anchors. Do not store your answer as "
        "prose Q&A. Do not store facts obvious from public documentation unless "
        "this checkout deviates from them."
    )


def learn_results(repo: str) -> Path:
    """Where `learn` records what building the seed DB cost."""
    return RESULTS / f"{repo}.learn.jsonl"


def write_learn_rows(path: Path, rows: list[RunResult]) -> None:
    """Rewrite the learn cost file: one RunResult row per seed question.

    Rewritten, never appended: learn always rebuilds the seed DB from empty,
    so rows from an older learn would price a DB that no longer exists.
    """
    path.write_text("".join(json.dumps(rr.__dict__) + "\n" for rr in rows))


@app.command()
def learn(repo: str) -> None:
    """Build this repo's seed DB: answer each seed question with store on, then
    freeze the DB read-only and VERIFY it still opens frozen.

    The one pass that WRITES memory. Starts from an empty per-repo DB, and
    after every question reports how many memories the agent actually stored —
    a zero delta means the agent answered without storing, which would leave
    the warm arm with nothing to recall.
    """
    ensure_repo(repo)
    seed = seed_db(repo)
    # start fresh: unfreeze + remove any prior seed so re-learning is clean and
    # a leftover read-only file can't silently block writes.
    if seed.exists():
        seed.chmod(0o644)
        seed.unlink()
    out = learn_results(repo)
    out.unlink(missing_ok=True)  # its rows priced the seed DB just deleted
    write_warm_config()
    qs = load_questions(repo)
    rows: list[RunResult] = []
    for q in qs:
        # warm-seed shape targets this repo's seed DB; store=True exposes the
        # write tool (measured runs don't get it) and the prompt turns it on.
        argv, env = build_cmd(Arm.WARM_SEED, repo, learn_prompt(repo, q), store=True)
        before = mem_count(seed)
        print(f"\nlearning {q['pair']} ...", flush=True)
        rr = RunResult(
            repo=repo, arm="learn", pair=q["pair"], role=Role.SEED, run=0, prov=provenance()
        )
        run_claude(argv, REPOS / repo, env, rr)
        rows.append(rr)
        write_learn_rows(out, rows)  # per question, so a crashed learn keeps what it paid for
        stored = mem_count(seed) - before
        print(f"learned: {q['pair']:<22} (+{stored} memories)")
        if stored == 0:
            print("  WARNING: nothing stored -- agent answered without memory_store")
    seed.chmod(0o444)  # freeze so measured runs can't mutate it
    # Verify readback under measured conditions: the frozen file itself must
    # open. A frozen-but-unopenable seed silently zeroed out a whole run once.
    state, total = seed_status(seed)
    if state != "ok":
        sys.exit(
            f"ERROR: frozen seed DB failed readback ({state}) — measured warm-seed "
            f"runs would see no memory. Fix rekal readonly open or re-learn."
        )
    print(f"seed DB frozen + verified: {seed} ({total} memories)")


# --------------------------------------------------------------------------- #
# judge — score each answer 0-2 against the real source
# --------------------------------------------------------------------------- #
GRADER = (
    "You are a STRICT source-verifying grader for the {repo} codebase "
    "(checked out in the current directory). Read the source BEFORE scoring; "
    "do not trust the answer's line numbers or mechanism claims.\n\n"
    "Question:\n{q}\n\n"
    "Answer under review:\n{a}\n\n"
    "Pick the LOWEST score that applies:\n"
    "0 = empty/refusal, OR invents a mechanism that contradicts the source, "
    "OR answers a different question, OR most material claims are wrong.\n"
    "1 = main idea is right but incomplete (missing a key step/branch/"
    "mechanism the question asked about), OR one material factual error, OR "
    "correct-sounding prose that you did not verify against the checkout.\n"
    "2 = EVERY clause of the question is answered, EVERY material claim was "
    "verified against the checkout, and there are NO material factual errors. "
    "Length and confidence do not raise the score.\n\n"
    "Tie-break: unsure between 1 and 2 -> 1; between 0 and 1 -> 0. A long "
    "fluent answer with one unverified or wrong detail is a 1, not a 2.\n\n"
    "Output ONLY JSON: "
    '{{"score": <0|1|2>, "reason": "<one sentence naming the deciding flaw '
    'or the verified key claims>"}}'
)


def parse_verdict(stdout: str) -> tuple[int, str]:
    """Pull (score, reason) out of the grader's `claude --output-format json`
    stdout, tolerating a result string that wraps the JSON in prose or ```json
    fences — so a well-graded answer isn't scored 0 just for formatting."""
    try:
        result = json.loads(stdout).get("result", "")
    except (json.JSONDecodeError, AttributeError):
        return 0, "unparseable"
    m = re.search(r"\{.*\}", result, re.DOTALL)
    if not m:
        return 0, "unparseable"
    try:
        v = json.loads(m.group())
        return int(v.get("score", 0)), v.get("reason", "")
    except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
        return 0, "unparseable"


def print_score_dist(scores: list[int], *, label: str) -> None:
    """Print 0/1/2 histogram; warn when score=2 dominates a large sample."""
    dist = {s: scores.count(s) for s in (0, 1, 2)}
    n = len(scores) or 1
    print(
        f"{label}: 0={dist[0]} ({100 * dist[0] / n:.0f}%) "
        f"1={dist[1]} ({100 * dist[1] / n:.0f}%) "
        f"2={dist[2]} ({100 * dist[2] / n:.0f}%)"
    )
    if dist[2] / n > SCORE2_SATURATION and n >= SCORE2_SATURATION_MIN_N:
        print(
            "WARNING: score=2 exceeds 95% - rubric may still be saturated; "
            "inspect score_reason samples before trusting quality parity."
        )


def row_key(r: dict) -> tuple[str, str, str, int, str]:
    # requested_model keeps two tiers' rows in one results file apart ("" =
    # rows recorded without --model, including every pre-tier row).
    return (r["pair"], r["role"], r["arm"], r["run"], r.get("requested_model", ""))


def judged_index(judged: list[dict]) -> dict[tuple[str, str, str, int, str], dict]:
    """Prior judged rows by row_key: what judge --resume and the merge reuse."""
    return {row_key(j): j for j in judged}


def select_judge_rows(
    rows: list[dict],
    *,
    pair_set: set[str] | None,
    role_list: list[str],
    arm_list: list[str],
    limit: int | None,
) -> list[dict]:
    selected = [
        r
        for r in rows
        if (pair_set is None or r["pair"] in pair_set)
        and r["role"] in role_list
        and r["arm"] in arm_list
    ]
    return selected if limit is None else selected[:limit]


def judge_one(repo: str, prompt: str) -> tuple[int, str]:
    """One graded verdict, retrying unparseable output.

    `--bare` is NOT used — it disables subscription auth and headless runs
    under it always return "Not logged in", which parse_verdict would score 0.
    (That combination silently zeroed every earlier judging attempt.) The
    grader runs under the shared authenticated config dir with zero MCP —
    the exact cold shape, so it inherits neither arm's advantage. An
    unparseable verdict is a grader failure, never a real 0: retry, and give
    up loudly after RETRIES attempts.
    """
    argv = [
        "claude",
        "-p",
        prompt,
        "--output-format",
        "json",
        *HEADLESS,
        "--strict-mcp-config",
        "--allowedTools",
        "Read,Grep,Glob",
    ]
    env = environ | {"CLAUDE_CONFIG_DIR": str(WARM_CFG)}

    def attempt() -> tuple[tuple[int, str], str | None]:
        proc = subprocess.run(
            argv,
            cwd=REPOS / repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        score, reason = parse_verdict(proc.stdout)
        if reason == "unparseable":
            return (0, reason), f"verdict unparseable; check auth: CLAUDE_CONFIG_DIR={WARM_CFG}"
        return (score, reason), None

    return with_retries(attempt, "grader failed")


@app.command()
def judge(
    repo: str,
    *,
    resume: Annotated[
        bool, typer.Option(help="skip rows already in the output judged file")
    ] = False,
    pairs: Annotated[
        str | None, typer.Option(help="comma list of pair names (default: all)")
    ] = None,
    roles: Annotated[str, typer.Option(help="comma list: seed,heldout")] = ",".join(Role),
    arms: Annotated[str, typer.Option(help="comma list of arms")] = ",".join(DEFAULT_ARMS),
    limit: Annotated[
        int | None, typer.Option(help="grade at most N matching rows (smoke)")
    ] = None,
    out: Annotated[
        str | None,
        typer.Option(
            help="output path (default: results/REPO.judged.jsonl). Required when filtering."
        ),
    ] = None,
) -> None:
    """Grade every recorded answer 0-2 against the real source.

    Guards the headline claim: a warm run that spends less is only a win if it
    answered as well. Writes REPO.judged.jsonl by default.

    Filtered runs (``--pairs`` / ``--roles`` / ``--arms`` / ``--limit``) must
    pass ``--out`` so a partial regrade cannot silently replace the full
    judged matrix with a slice.
    """
    ensure_repo(repo)
    rows = load_jsonl(RESULTS / f"{repo}.jsonl")
    qmap = {q["pair"]: q for q in load_questions(repo)}
    pair_set = {p.strip() for p in pairs.split(",")} if pairs else None
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    arm_list = [a.strip() for a in arms.split(",") if a.strip()]
    default_roles = ",".join(Role)
    default_arms = ",".join(DEFAULT_ARMS)
    filtered = (
        pair_set is not None or roles != default_roles or arms != default_arms or limit is not None
    )
    if filtered and out is None:
        sys.exit(
            "filtered judge requires --out PATH so a slice cannot overwrite "
            f"results/{repo}.judged.jsonl"
        )
    out_path = Path(out) if out is not None else RESULTS / f"{repo}.judged.jsonl"
    done: dict[tuple[str, str, str, int, str], dict] = {}
    if out_path.exists():
        done = judged_index(load_jsonl(out_path))
        if resume:
            print(f"resume: {len(done)} judged rows will be skipped")
        elif filtered:
            print(f"merge: keeping {len(done)} prior judged rows outside the filter")

    selected = select_judge_rows(
        rows, pair_set=pair_set, role_list=role_list, arm_list=arm_list, limit=limit
    )
    fresh_scores: list[int] = []
    graded_keys = {row_key(r) for r in selected}
    write_all = not filtered or out_path.exists() or out_path == RESULTS / f"{repo}.judged.jsonl"
    with out_path.open("w") as f:
        for i, r in enumerate(rows, start=1):
            key = row_key(r)
            if key not in graded_keys:
                if write_all:
                    f.write(json.dumps(done.get(key, r)) + "\n")
                continue
            if resume and (prior := done.get(key)) is not None:
                f.write(json.dumps(prior) + "\n")
                if "score" in prior:
                    fresh_scores.append(prior["score"])
                continue
            question = qmap[r["pair"]][r["role"]]
            score, reason = judge_one(repo, GRADER.format(repo=repo, q=question, a=r["answer"]))
            r["score"], r["score_reason"] = score, reason
            f.write(json.dumps(r) + "\n")
            f.flush()
            fresh_scores.append(score)
            print(f"[{i}/{len(rows)}] {r['pair']}/{r['role']} {r['arm']}: score {score}")
    print_score_dist(fresh_scores, label=f"wrote {out_path}  score dist (this run)")


# --------------------------------------------------------------------------- #
# aggregate
# --------------------------------------------------------------------------- #
def row_metrics(r: dict) -> tuple[float, float, int]:
    """(cost, weighted_tokens, reads) for a raw result row."""
    wtok = weighted_tokens(
        r["input_tokens"], r["output_tokens"], r["cache_creation"], r["cache_read"]
    )
    return r.get("cost_usd", 0.0), wtok, explore_reads(r.get("tool_calls", {}))


@dataclass
class Pools:
    """Per-(pair, role, arm) metric pools for aggregation."""

    costs: dict[Key, list[float]] = field(default_factory=dict)
    wtoks: dict[Key, list[float]] = field(default_factory=dict)
    reads: dict[Key, list[int]] = field(default_factory=dict)
    scores: dict[Key, list[int]] = field(default_factory=dict)

    def add(self, r: dict) -> None:
        key: Key = (r["pair"], r["role"], r["arm"])
        cost, wtok, reads = row_metrics(r)
        self.costs.setdefault(key, []).append(cost)
        self.wtoks.setdefault(key, []).append(wtok)
        self.reads.setdefault(key, []).append(reads)
        if "score" in r:
            self.scores.setdefault(key, []).append(r["score"])

    def med(self, store: dict[Key, list], pair: str, role: str, arm: str) -> float | None:
        xs = store.get((pair, role, arm))
        return float(statistics.median(xs)) if xs else None

    def pooled(self, store: dict[Key, list], arm: str, role: str) -> list:
        return [g for (_p, rl, a), xs in store.items() if a == arm and rl == role for g in xs]

    def pooled_med(self, store: dict[Key, list], arm: str, role: str) -> float:
        return float(statistics.median(self.pooled(store, arm, role) or [0.0]))


def load_aggregate_rows(repo: str, allow_unjudged: bool) -> list[dict]:
    """Read judged (preferred) rows, dropping contaminated ones loudly."""
    judged = RESULTS / f"{repo}.judged.jsonl"
    if not judged.exists() and not allow_unjudged:
        sys.exit(
            "ERROR: no judged file — quality unverified, so savings can't be "
            "trusted. Run `judge` first, or pass --allow-unjudged."
        )
    path = judged if judged.exists() else RESULTS / f"{repo}.jsonl"
    rows = load_jsonl(path)
    contaminated = sum(1 for r in rows if r.get("contaminated"))
    if contaminated:
        print(
            f"WARNING: {contaminated} contaminated rows (rekal tool calls in a "
            "measured arm) EXCLUDED — the run env was not what bench.py intended."
        )
        rows = [r for r in rows if not r.get("contaminated")]
    models = {r.get("model", "") for r in rows if r.get("model")}
    if len(models) > 1:
        print(f"WARNING: mixed models across rows: {sorted(models)}")
    return rows


def tier_rows(rows: list[dict], model: str) -> list[dict]:
    """Rows of one model tier: `model` equals the requested --model OR the
    id the CLI reported, so an alias and its resolved id both work and rows
    recorded before requested_model existed match by reported id."""
    return [r for r in rows if model in (r.get("requested_model", ""), r.get("model", ""))]


def no_tier_message(rows: list[dict], model: str) -> str:
    """Why `aggregate --model` found nothing: the tiers the file does hold."""
    requested = sorted({r.get("requested_model", "") for r in rows} - {""})
    reported = sorted({r.get("model", "") for r in rows} - {""})
    return (
        f"ERROR: no rows for model {model!r}. Requested models present: "
        f"{requested or 'none'}; reported models present: {reported or 'none'}"
    )


def print_pair_table(repo: str, pairs: list[str], p: Pools) -> None:
    print(f"\n=== {repo}: medians per (pair, role) — cost first ===")
    print(
        f"{'pair':<20}{'role':<9}{'$cold':>7}{'$wempty':>9}{'$wseed':>8}{'net$%':>8}"
        f"{'wtokC':>8}{'wtokWS':>8}{'explC>WS':>10}{'qualC/WS':>10}"
    )
    for pair in pairs:
        for role in Role:
            cc = p.med(p.costs, pair, role, Arm.COLD)
            wsc = p.med(p.costs, pair, role, Arm.WARM_SEED)
            if cc is None or wsc is None:
                continue
            wec = p.med(p.costs, pair, role, Arm.WARM_EMPTY)
            wtc = p.med(p.wtoks, pair, role, Arm.COLD) or 0.0
            wts = p.med(p.wtoks, pair, role, Arm.WARM_SEED) or 0.0
            rc = p.med(p.reads, pair, role, Arm.COLD) or 0.0
            rs = p.med(p.reads, pair, role, Arm.WARM_SEED) or 0.0
            qc = statistics.mean(p.scores.get((pair, role, Arm.COLD), []) or [0.0])
            qs_ = statistics.mean(p.scores.get((pair, role, Arm.WARM_SEED), []) or [0.0])
            wec_s = "-" if wec is None else f"{wec:.2f}"
            net = f"{100 * (cc - wsc) / cc:+.1f}%" if cc else "-"
            print(
                f"{pair:<20}{role:<9}{cc:>7.2f}{wec_s:>9}{wsc:>8.2f}{net:>8}"
                f"{_tokens(wtc):>8}{_tokens(wts):>8}{f'{rc:.0f}>{rs:.0f}':>10}"
                f"{f'{qc:.1f}/{qs_:.1f}':>10}"
            )


def role_verdict(role: str, p: Pools) -> str | None:
    """Print one role's pooled summary; return its HEADLINE verdict."""
    cc = p.pooled_med(p.costs, Arm.COLD, role)
    if not cc:
        return None
    wec = p.pooled_med(p.costs, Arm.WARM_EMPTY, role)
    wsc = p.pooled_med(p.costs, Arm.WARM_SEED, role)
    wtc = p.pooled_med(p.wtoks, Arm.COLD, role)
    wts = p.pooled_med(p.wtoks, Arm.WARM_SEED, role)
    rc = p.pooled_med(p.reads, Arm.COLD, role)
    rs = p.pooled_med(p.reads, Arm.WARM_SEED, role)
    print(
        f"\n[{role}] COST cold=${cc:.2f} warm-empty=${wec:.2f} warm-seed=${wsc:.2f}\n"
        f"       overhead=${wec - cc:+.2f}  benefit=${wec - wsc:+.2f}  "
        f"net=${cc - wsc:+.2f} ({100 * (cc - wsc) / cc:+.1f}%)\n"
        f"       wtok cold={_tokens(wtc)} warm-seed={_tokens(wts)}   "
        f"explore {rc:.0f} -> {rs:.0f} ({rc - rs:+.0f} displaced)"
    )
    qc_pool = p.pooled(p.scores, Arm.COLD, role)
    qw_pool = p.pooled(p.scores, Arm.WARM_SEED, role)
    if qc_pool and qw_pool:
        qc, qw = statistics.mean(qc_pool), statistics.mean(qw_pool)
        quality_ok = qw >= qc - 0.1
        flag = "" if quality_ok else "  <-- WARM WORSE, savings suspect"
        print(f"       quality: cold={qc:.2f} warm-seed={qw:.2f}{flag}")
    else:
        quality_ok = False
        print("       quality: UNGRADED")
    if cc > wsc and quality_ok:
        return f"{role}: WINS ({100 * (cc - wsc) / cc:+.1f}% cost)"
    if cc > wsc:
        return f"{role}: INCONCLUSIVE (cheaper but quality unverified/worse)"
    return f"{role}: LOSES ({100 * (cc - wsc) / cc:+.1f}% cost)"


def break_even(cost: float, saving: float) -> int | None:
    """Warm queries needed to repay `cost` at `saving` per query; None = never."""
    if saving <= 0:
        return None
    return math.ceil(cost / saving)


def ingest_lines(repo: str, learn_rows: list[dict] | None, p: Pools) -> list[str]:
    """The ingest section: what building the seed DB cost, and per role how
    many warm queries repay it at that role's median net saving per query."""
    if learn_rows is None:
        return [
            f"\ningest: cost not recorded (no results/{repo}.learn.jsonl) -- "
            f"re-run `learn {repo}` to record it"
        ]
    cost = sum(r.get("cost_usd", 0.0) for r in learn_rows)
    lines = [f"\ningest: learn cost ${cost:.2f} over {len(learn_rows)} seed questions"]
    if p.pooled(p.costs, Arm.COLD, Role.SEED):
        # learn also answers the questions, which cold pays anyway: the marginal
        # line is the lower reading, break-even below stays on the full cost.
        cold = p.pooled_med(p.costs, Arm.COLD, Role.SEED) * len(learn_rows)
        lines.append(
            f"  cold answers the same {len(learn_rows)} seed questions for about ${cold:.2f}; "
            f"marginal cost of writing memory ${cost - cold:.2f}"
        )
    for role in Role:
        cc = p.pooled_med(p.costs, Arm.COLD, role)
        if not cc:
            continue
        saving = cc - p.pooled_med(p.costs, Arm.WARM_SEED, role)
        n = break_even(cost, saving)
        when = "never" if n is None else f"after {n} warm queries"
        lines.append(f"  [{role}] break-even {when} (net ${saving:+.2f}/query)")
    return lines


@app.command()
def aggregate(
    repo: str,
    allow_unjudged: Annotated[
        bool, typer.Option(help="report without quality grades (savings unverifiable)")
    ] = False,
    model: Annotated[
        str,
        typer.Option(
            help="report one tier only: rows whose requested --model OR reported model id "
            "equals NAME (default: all rows)"
        ),
    ] = "",
) -> None:
    """Cost-first medians per arm + overhead/benefit decomposition + HEADLINE.

    Refuses ungraded data by default: a warm 'saving' without a quality score
    can be cheaper AND worse. Exits nonzero on LOSES or quality-suspect wins
    so pipelines can't miss the verdict.
    """
    rows = load_aggregate_rows(repo, allow_unjudged)
    if model:
        tier = tier_rows(rows, model)
        if not tier:
            sys.exit(no_tier_message(rows, model))
        rows = tier
        print(f"model tier {model!r}: {len(rows)} rows")
    pools = Pools()
    for r in rows:
        pools.add(r)
    print_pair_table(repo, sorted({r["pair"] for r in rows}), pools)
    graded = [r["score"] for r in rows if "score" in r]
    if graded:
        print_score_dist(graded, label="\nscore dist")
    verdicts = [v for role in Role if (v := role_verdict(role, pools)) is not None]
    learn_path = learn_results(repo)
    learn_rows = load_jsonl(learn_path) if learn_path.exists() else None
    print("\n".join(ingest_lines(repo, learn_rows, pools)))
    print(f"\nHEADLINE {repo}: " + " | ".join(verdicts))
    if any("LOSES" in v or "INCONCLUSIVE" in v for v in verdicts):
        raise typer.Exit(code=1)


def recall_stdout(seed: Path, repo: str, query: str, fmt: str) -> str:
    """Stdout of `rekal recall` for one query against the frozen seed, offline ($0)."""
    proc = subprocess.run(
        [
            rekal_bin(),
            "--db",
            str(seed),
            "recall",
            "--project",
            repo,
            "--query",
            query,
            "--format",
            fmt,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout


def recall_json(seed: Path, repo: str, query: str) -> tuple[list[dict], int]:
    """Recall one query against the frozen seed as parsed JSON, offline ($0).

    Returns (memories, payload_bytes). Non-JSON or non-list stdout (a crashed
    recall) degrades to [] so a broken recall reads as 'blind', never as an
    error — the shared plumbing behind both `probe` and `eval`.
    """
    stdout = recall_stdout(seed, repo, query, "json")
    try:
        memories = json.loads(stdout)
    except json.JSONDecodeError:
        memories = []
    if not isinstance(memories, list):
        memories = []
    return memories, len(stdout)


def rank_of_pair(memories: list[dict], pair: str) -> int:
    """1-based rank of the first recalled memory tagged with `pair`, else 0.

    `learn` tags every stored memory with its pair name first (brief and
    gotchas alike), so a correct recall surfaces a memory carrying the
    question's own pair tag. This is the offline correctness signal."""
    for i, m in enumerate(memories, start=1):
        if pair in (m.get("tags") or []):
            return i
    return 0


def injected_rank(memories: list[dict], rendered: str, pair: str) -> int:
    """1-based rank of the first `pair`-tagged memory the hook would inject, else 0.

    `rendered` is `rekal recall --format text` for the same query: the exact
    block the hook injects, cut at the recall budget. A memory counts as
    injected when its full content appears verbatim in that block, so a
    right-subsystem memory recalled below the budget cut scores 0."""
    for i, m in enumerate(memories, start=1):
        content = m.get("content") or ""
        if pair in (m.get("tags") or []) and content and content in rendered:
            return i
    return 0


@app.command()
def probe(repo: str) -> None:
    """Offline ($0): how many memories the frozen seed DB recalls per question.

    The deterministic 'was there memory to use' signal. A question with zero
    matches is known-blind BEFORE any paid run; if most questions probe blind,
    fix learn/retrieval, not the arms.
    """
    seed = seed_db(repo)
    state, count = seed_status(seed)
    if state != "ok":
        sys.exit(f"seed DB {state} -- run `learn {repo}` first")
    qs = load_questions(repo)
    print(f"\n{repo}: probing {seed.name} ({count} memories)\n")
    blind = 0
    for q in qs:
        for role in Role:
            memories, payload = recall_json(seed, repo, q[role])
            n = len(memories)
            blind += n == 0
            marker = "  <-- BLIND" if n == 0 else ""
            print(f"  {q['pair']:<22} {role:<8} {n:>2} memories  {payload:>6}B{marker}")
    total_qs = len(qs) * len(list(Role))
    print(f"\n{total_qs - blind}/{total_qs} questions have memory to use ({blind} blind)")


@app.command(name="eval")
def retrieval_eval(
    repo: str,
    *,
    min_hit1: Annotated[
        float, typer.Option(help="fail if mean hit@1 falls below this floor")
    ] = 0.5,
) -> None:
    """Offline ($0): score whether the frozen seed recalls the RIGHT subsystem.

    Tier 1, the default gate. For each question a recall is 'correct' when a
    returned memory carries the question's own pair tag (`learn` tags every
    memory with its pair). Reports per question:

    - rank: 1-based rank of the first right-subsystem hit ('-' if none)
    - hit@1: 1 when the TOP result is the right subsystem
    - mrr: reciprocal of that rank (0 when no hit)
    - top: relevance of the top result
    - inj: 1 when a right-subsystem memory is inside the block the hook would
      actually inject (`recall --format text`, cut at the recall budget)

    Then prints pooled hit@1 / MRR / blind / injected and a PASS/FAIL against --min-hit1,
    exiting nonzero on FAIL so CI can catch a retrieval regression for $0.
    """
    seed = seed_db(repo)
    state, count = seed_status(seed)
    if state != "ok":
        sys.exit(f"seed DB {state} -- run `learn {repo}` first")
    qs = load_questions(repo)
    print(f"\n{repo}: eval {seed.name} ({count} memories)\n")
    print(f"  {'pair':<22} {'role':<8} {'rank':>4} {'hit@1':>6} {'mrr':>5} {'top':>6} {'inj':>3}")
    hits: list[int] = []
    rrs: list[float] = []
    injected = 0
    blind = 0
    for q in qs:
        for role in Role:
            memories, _payload = recall_json(seed, repo, q[role])
            rank = rank_of_pair(memories, q["pair"])
            hit1 = 1 if rank == 1 else 0
            rr = 1.0 / rank if rank else 0.0
            rendered = recall_stdout(seed, repo, q[role], "text")
            inj = 1 if injected_rank(memories, rendered, q["pair"]) else 0
            injected += inj
            blind += not memories
            hits.append(hit1)
            rrs.append(rr)
            top = memories[0].get("relevance") if memories else None
            top_s = f"{top:.3f}" if isinstance(top, (int, float)) else "-"
            rank_s = str(rank) if rank else "-"
            print(
                f"  {q['pair']:<22} {role:<8} {rank_s:>4} {hit1:>6} {rr:>5.2f} {top_s:>6} {inj:>3}"
            )
    mean_hit1 = statistics.mean(hits) if hits else 0.0
    mean_mrr = statistics.mean(rrs) if rrs else 0.0
    total = len(hits)
    verdict = "PASS" if mean_hit1 >= min_hit1 else "FAIL"
    print(
        f"\n{repo}: hit@1={mean_hit1:.2f} mrr={mean_mrr:.2f} "
        f"blind={blind}/{total} injected={injected}/{total} -- {verdict} (floor {min_hit1:.2f})"
    )
    if verdict == "FAIL":
        raise typer.Exit(code=1)


@app.command()
def pipeline(
    repo: str,
    *,
    n: Annotated[int, typer.Option(help="runs per (question, arm)")] = 3,
    arms: Annotated[str, typer.Option(help="comma list of arms")] = ",".join(DEFAULT_ARMS),
    roles: Annotated[str, typer.Option(help="comma list: seed,heldout")] = ",".join(Role),
    pairs: Annotated[
        str | None, typer.Option(help="comma list of pair names (default: all)")
    ] = None,
    resume: Annotated[bool, typer.Option(help="resume run+judge from recorded rows")] = False,
    accept_regime: Annotated[
        bool,
        typer.Option(
            help="resume across a bench.py/config change (rows from any regime accepted)"
        ),
    ] = False,
    relearn: Annotated[bool, typer.Option(help="rebuild the seed DB even if one exists")] = False,
    model: Annotated[
        str,
        typer.Option(help="claude --model for the run step; aggregate reports that tier only"),
    ] = "",
) -> None:
    """(learn if needed) -> run -> judge -> aggregate. The verdict is the exit code.

    Learn runs only when the seed DB is missing/empty/unopenable (or with
    --relearn): the seed is a frozen artifact for the whole measurement
    series, and silently rebuilding it between pipeline invocations would
    swap the memories under the experiment mid-series.
    """
    if arms_need_seed(_split_valid(arms, Arm, "arm")):
        state, count = seed_status(seed_db(repo))
        if relearn or state != "ok":
            reason = "--relearn" if relearn else f"seed DB {state}"
            print(f"pipeline: running learn first ({reason})")
            learn(repo)
        else:
            print(f"pipeline: reusing frozen seed DB ({count} memories); --relearn to rebuild")
    run(
        repo,
        n=n,
        arms=arms,
        roles=roles,
        pairs=pairs,
        resume=resume,
        accept_regime=accept_regime,
        model=model,
    )
    judge(repo, resume=resume)
    aggregate(repo, model=model)


# Tier 2 smoke defaults: the smallest paid slice that still exercises the whole
# run -> judge -> aggregate path. One pair, seed role only, cold vs warm-seed,
# N=1 = two paid agent runs + two grades — a spot-check, not the full matrix.
SMOKE_ARMS = (Arm.COLD, Arm.WARM_SEED)


@app.command()
def smoke(
    repo: str,
    *,
    pair: Annotated[
        str | None, typer.Option(help="pair to smoke (default: first in questions)")
    ] = None,
    relearn: Annotated[bool, typer.Option(help="rebuild the seed DB even if one exists")] = False,
    model: Annotated[
        str,
        typer.Option(help="claude --model for the run step; aggregate reports that tier only"),
    ] = "",
) -> None:
    """Tiny paid spot-check ($): one pair, seed role, cold vs warm-seed, N=1.

    The cheap rung between the free `eval` gate and the full `pipeline`. Builds
    the seed DB if missing (like `pipeline`), then runs the smallest slice that
    still proves the live-agent path end to end. The aggregate verdict is the
    exit code — nonzero means rekal did not clearly win on this slice.
    """
    state, count = seed_status(seed_db(repo))
    if relearn or state != "ok":
        reason = "--relearn" if relearn else f"seed DB {state}"
        print(f"smoke: running learn first ({reason})")
        learn(repo)
    else:
        print(f"smoke: reusing frozen seed DB ({count} memories); --relearn to rebuild")
    target = pair or load_questions(repo)[0]["pair"]
    arms = ",".join(SMOKE_ARMS)
    run(repo, n=1, arms=arms, roles=Role.SEED, pairs=target, model=model)
    judge(repo)
    aggregate(repo, model=model)


if __name__ == "__main__":
    app()
