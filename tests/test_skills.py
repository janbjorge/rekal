from __future__ import annotations

from pathlib import Path

import pytest

from rekal.adapters.mcp_adapter import INSTRUCTIONS

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
SKILL_FILES = sorted(SKILLS_DIR.glob("*/SKILL.md"))


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_does_not_pass_project(path: Path) -> None:
    assert 'project="' not in path.read_text()


def test_usage_skill_is_injection_first() -> None:
    text = (SKILLS_DIR / "rekal-usage" / "SKILL.md").read_text()
    assert "EVERY session" not in text
    assert "only when that block is missing" in text
    assert "only when that block is missing" in INSTRUCTIONS


@pytest.mark.parametrize("name", ["rekal-usage", "rekal-save", "rekal-init"])
def test_writing_skills_require_anchors(name: str) -> None:
    assert "path.py:LINE" in (SKILLS_DIR / name / "SKILL.md").read_text()


def test_usage_skill_allows_briefs() -> None:
    text = (SKILLS_DIR / "rekal-usage" / "SKILL.md").read_text()
    assert "1-2 sentences max" not in text
    assert "Deviations:" in text
