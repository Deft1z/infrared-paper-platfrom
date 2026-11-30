"""Read the shared, bounded model policy from the project Skill."""

from __future__ import annotations

import hashlib
from pathlib import Path


CORE_START = "<!-- MODEL_CORE_START -->"
CORE_END = "<!-- MODEL_CORE_END -->"
SKILL_PATH = Path("skills/hgcdte-literature-extraction/SKILL.md")


def load_model_core(project_root: Path) -> tuple[str, dict[str, str]]:
    path = project_root / SKILL_PATH
    source = path.read_text(encoding="utf-8")
    if source.count(CORE_START) != 1 or source.count(CORE_END) != 1:
        raise ValueError(f"Expected one model-core marker pair in {path}")
    before, remainder = source.split(CORE_START, 1)
    core, after = remainder.split(CORE_END, 1)
    if not before or not after or not core.strip():
        raise ValueError(f"Model core is empty or misplaced in {path}")
    content = core.strip()
    return content, {
        "path": SKILL_PATH.as_posix(),
        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
    }
