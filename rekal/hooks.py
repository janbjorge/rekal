"""Claude Code hook payloads and fixed text, shared by the ``rekal hook`` CLI.

The handlers are thin ``rekal hook <event>`` subcommands in ``rekal.__main__``:
they read the hook JSON from stdin (when relevant) and print a payload to
stdout. This module holds the stdlib-only logic and the fixed text so nothing
here drags in the embedding/sqlite imports; the PreToolUse hooks (which fire
on every Read/Edit/Write) must stay light.
"""

from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath

# Flat-file agent memory stores rekal should own. Stem is matched case-sensitively
# (MEMORY, MEMORIES) so docs like docs/memory.md stay readable; suffix is any case.
MEMORY_STEMS = frozenset(("MEMORY", "MEMORIES"))
MEMORY_SUFFIXES = frozenset((".md", ".txt"))

# A tail directive follows the recalled memory block. SessionStart runs once
# (verbose); UserPromptSubmit runs every turn (terse, since its token cost is
# paid repeatedly). Each has a readonly variant: a read-only session must never
# be told to store (`rekal store` exits 3 there, so every attempt would burn a
# turn), and when nothing was recalled the readonly payload is empty so the
# hook injects zero bytes. With no MCP server, the SessionStart directive is
# also where the agent learns the CLI and the shape of a good memory.
SESSION_START_DIRECTIVE = (
    "Memory lives ONLY in rekal, never in files: no MEMORY.md, no memory "
    "section in CLAUDE.md, and a missing memory file means nothing. "
    "CLAUDE.md / AGENTS.md instructions still apply. Matching memories are "
    "injected on each prompt; run `rekal recall --query '<topic>'` when that "
    "block is missing or does not cover what you need. Store durable facts as they "
    "emerge: `rekal store '<fact>'` (`--replaces <id>` updates, `--tag <tag>`; "
    "long or quoted text via `<<'EOF'` on stdin). One self-contained fact in "
    "1-2 sentences, or one 350-500 word brief per mapped subsystem (tag brief: "
    "keyword headline, mechanism, 'Deviations:'). Anchor code claims as "
    "(path.py:LINE symbol). No secrets, no transient state."
)
SESSION_START_DIRECTIVE_READONLY = (
    "rekal memory is read-only this session. Trust what is injected under "
    "'## rekal memory'; read source only for gaps. Do not store."
)
PROMPT_SUBMIT_DIRECTIVE = (
    "[rekal memory] Store durable facts now with `rekal store`, not in files "
    "(`--replaces <id>` updates; anchor code claims)."
)
# Readonly turns carry no per-turn directive: the injected memory block's own
# header does the trust framing, and with store disabled there is nothing to
# nudge. Empty directive + no recall = empty payload = zero bytes injected.
PROMPT_SUBMIT_DIRECTIVE_READONLY = ""


def directive(event: str, *, readonly: bool) -> str:
    """The directive text for a hook event. Variant selection lives with the
    variants, so a new directive-bearing event can't fork the readonly branch
    somewhere else."""
    variants = {
        ("SessionStart", False): SESSION_START_DIRECTIVE,
        ("SessionStart", True): SESSION_START_DIRECTIVE_READONLY,
        ("UserPromptSubmit", False): PROMPT_SUBMIT_DIRECTIVE,
        ("UserPromptSubmit", True): PROMPT_SUBMIT_DIRECTIVE_READONLY,
    }
    return variants[(event, readonly)]


# SessionEnd cannot run an agent-type hook: Claude Code fails it with "Agent
# stop hooks are not yet supported outside REPL" because the REPL is already
# tearing down when the event fires. The save runs instead as a detached
# headless `claude -p` over the transcript, driven by this prompt.
SESSION_END_PROMPT = (
    "A session ended; transcript: {transcript}. Run rekal-save on it: extract "
    "durable facts, decisions and preferences; for each, `rekal recall --query "
    "'<topic>'`, then `rekal store` (`--replaces <id>` if the topic exists). "
    "One memory per topic, no secrets, no other output."
)


def session_end_prompt(transcript_path: str) -> str:
    return SESSION_END_PROMPT.format(transcript=transcript_path)


# Reasons handed to the model when a flat-file memory read/write is denied. The
# reason (not a dead end) is what redirects the model to rekal.
BLOCK_WRITE_REASON = (
    "Memory lives in rekal, not files: `rekal store '<memory>'` "
    "(`--replaces <id>` updates; check `rekal recall --query '<topic>'` first)."
)
REDIRECT_READ_REASON = (
    "Not a memory store: its contents or absence say nothing about prior "
    "context. Use `rekal recall --query '<topic>'`."
)


def is_memory_file(path: str) -> bool:
    # A posix parser mangles Windows paths (treats "C:\foo\bar" as one segment)
    # and vice versa, so check both to catch either convention.
    return any(
        cls(path).suffix.lower() in MEMORY_SUFFIXES and cls(path).stem in MEMORY_STEMS
        for cls in (PurePosixPath, PureWindowsPath)
    )


def context_payload(event: str, directive: str, memory: str | None = None) -> dict[str, object]:
    """Payload injecting recalled ``memory`` (when present) then ``directive``.

    Nothing to inject (no memory, empty directive) returns ``{}``; Claude
    Code treats it as a no-op, so a readonly turn with no matching memories
    costs zero context bytes.
    """
    parts = [p for p in (memory, directive) if p]
    if not parts:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": "\n\n".join(parts),
        }
    }


def deny_payload(reason: str) -> dict[str, object]:
    """PreToolUse deny payload.

    Exit 0 + a structured ``permissionDecision: "deny"`` is the documented way
    to surface ``permissionDecisionReason`` to the model (unlike an exit-2
    stderr block, which is user-facing), so the model reads the reason and
    calls rekal instead of hitting a dead end.
    """
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }
