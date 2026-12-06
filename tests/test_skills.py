from __future__ import annotations

from pathlib import Path

import pytest

from rekal.hooks import (
    BLOCK_WRITE_REASON,
    PROMPT_SUBMIT_DIRECTIVE,
    REDIRECT_READ_REASON,
    SESSION_END_PROMPT,
    SESSION_START_DIRECTIVE,
)

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"
SKILL_FILES = sorted(SKILLS_DIR.glob("*/SKILL.md"))
RECALL_SKILLS = [p for p in SKILL_FILES if "rekal recall" in p.read_text()]
RECALL_RULES = {"SESSION_START_DIRECTIVE": SESSION_START_DIRECTIVE}
# Every agent-facing text that names a rekal command.
AGENT_TEXTS = {
    "SESSION_START_DIRECTIVE": SESSION_START_DIRECTIVE,
    "PROMPT_SUBMIT_DIRECTIVE": PROMPT_SUBMIT_DIRECTIVE,
    "SESSION_END_PROMPT": SESSION_END_PROMPT,
    "BLOCK_WRITE_REASON": BLOCK_WRITE_REASON,
    "REDIRECT_READ_REASON": REDIRECT_READ_REASON,
    "hooks.json": (ROOT / "hooks" / "hooks.json").read_text(),
    **{p.parent.name: p.read_text() for p in SKILL_FILES},
}


def flat(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_does_not_pass_project(path: Path) -> None:
    assert "--project" not in path.read_text()


@pytest.mark.parametrize("name", AGENT_TEXTS)
def test_agent_text_names_no_mcp_tools(name: str) -> None:
    # rekal has no MCP server: a tool name sends the agent after a tool that
    # does not exist.
    text = AGENT_TEXTS[name]
    for gone in ("memory_store", "memory_build_context", "memory_delete", "mcp__rekal"):
        assert gone not in text


def test_usage_skill_is_injection_first() -> None:
    text = (SKILLS_DIR / "rekal-usage" / "SKILL.md").read_text()
    assert "EVERY session" not in text
    assert "does not cover what you need" in flat(text)


@pytest.mark.parametrize("name", RECALL_RULES)
def test_recall_rule_states_uncovered_case(name: str) -> None:
    assert "does not cover what you need" in flat(RECALL_RULES[name])


@pytest.mark.parametrize(
    "text",
    [*RECALL_RULES.values(), *(p.read_text() for p in RECALL_SKILLS)],
    ids=[*RECALL_RULES, *(p.parent.name for p in RECALL_SKILLS)],
)
def test_recall_rule_not_limited_to_missing_block(text: str) -> None:
    # A present block often misses the topic; forbidding recall then strands the agent.
    assert "block is missing and you need prior knowledge" not in flat(text)
    assert "only when that block is missing" not in flat(text)


@pytest.mark.parametrize("name", ["rekal-usage", "rekal-save", "rekal-init"])
def test_writing_skills_require_anchors(name: str) -> None:
    assert "path.py:LINE" in (SKILLS_DIR / name / "SKILL.md").read_text()


def test_usage_skill_allows_briefs() -> None:
    text = (SKILLS_DIR / "rekal-usage" / "SKILL.md").read_text()
    assert "1-2 sentences max" not in text
    assert "Deviations:" in text
