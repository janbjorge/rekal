from __future__ import annotations

from pathlib import Path

import pytest

SKILL_FILES = sorted((Path(__file__).resolve().parent.parent / "skills").glob("*/SKILL.md"))


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_skill_does_not_pass_project(path: Path) -> None:
    assert 'project="' not in path.read_text()
