"""DearSoft Skills Sync - Cross-Platform Multi-Agent Exporter.

Instantly links or exports skills to Claude Code, Codex Desktop, Cursor, Gemini CLI, or any project workspace.
"""

from __future__ import annotations
import os
import shutil
from pathlib import Path
from typing import List, Dict
from .core import SkillsHub, DEFAULT_SKILLS_DIR


TARGET_LOCATIONS = {
    "claude": Path.home() / ".claude" / "skills",
    "codex": Path.home() / ".codex" / "skills",
    "agents": Path.home() / ".agents" / "skills",
    "copilot": Path.home() / ".copilot" / "skills",
    "cc-switch": Path.home() / ".cc-switch" / "skills",
    "gemini": Path.home() / ".gemini" / "skills",
    "opencode": Path.home() / ".config" / "opencode" / "skills",
}


def sync_skills(
    targets: List[str],
    mode: str = "symlink",
    skills_dir: Optional[Path] = None,
    dest_dir: Optional[Path] = None
) -> Dict[str, int]:
    hub = SkillsHub(skills_dir)
    results = {}

    target_paths: List[Path] = []
    if dest_dir:
        target_paths.append(Path(dest_dir))
    else:
        for t in targets:
            if t == "all":
                target_paths.extend(TARGET_LOCATIONS.values())
                break
            elif t in TARGET_LOCATIONS:
                target_paths.append(TARGET_LOCATIONS[t])

    for target_path in target_paths:
        target_path.mkdir(parents=True, exist_ok=True)
        count = 0
        for skill in hub.list_skills():
            src = Path(skill.path)
            dst = target_path / skill.name

            if dst.is_symlink() or dst.is_file():
                dst.unlink()
            elif dst.is_dir():
                shutil.rmtree(dst)

            if mode == "symlink":
                try:
                    os.symlink(src, dst, target_is_directory=True)
                    count += 1
                except OSError:
                    # Fallback to copy if symlink is not permitted
                    shutil.copytree(src, dst)
                    count += 1
            else:
                shutil.copytree(src, dst)
                count += 1

        results[str(target_path)] = count

    return results
