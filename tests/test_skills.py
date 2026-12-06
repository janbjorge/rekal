from __future__ import annotations

from pathlib import Path

import pytest

from rekal.adapters.mcp_adapter import INSTRUCTIONS, RECALL_INSTRUCTIONS
from rekal.hooks import SESSION_START_DIRECTIVE

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
SKILL_FILES = sorted(SKILLS_DIR.glob("*/SKILL.md"))
RECALL_SKILLS = [p for p in SKILL_FILES if "memory_build_context" in p.read_text()]
RECALL_RULES = {
    "SESSION_START_DIRECTIVE": SESSION_START_DIRECTIVE,
    "INSTRUCTIONS": INSTRUCTIONS,
    "RECALL_INSTRUCTIONS": RECALL_INSTRUCTIONS,
}


def flat(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_does_not_pass_project(path: Path) -> None:
    assert 'project="' not in path.read_text()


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
