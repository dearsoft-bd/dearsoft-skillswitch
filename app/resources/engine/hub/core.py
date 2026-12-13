"""DearSoft Skills Engine - Core Module.

A lightweight, zero-dependency universal AI agent skills parser, formatter, and registry.
Supports OpenAI, Gemini, Claude, Codex, Cursor, and plain system prompt formatting.
"""

from __future__ import annotations
import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Dict, List, Optional, Any


DEFAULT_SKILLS_DIR = Path.home() / ".gemini" / "config" / "plugins" / "dearsoft-skills" / "skills"


def get_default_skills_dirs() -> List[Path]:
    """Finds available skills directories in order of priority."""
    candidates = []
    # 1. Environment variable
    env_dir = os.environ.get("DEARSOFT_SKILLS_DIR")
    if env_dir:
        candidates.append(Path(env_dir))

    # 2. Local workspace skills
    candidates.append(Path.cwd() / "skills")
    candidates.append(Path.cwd() / ".agents" / "skills")

    # 3. User data/skills and DearSoft Private repo location
    candidates.append(Path.home() / "data" / "skills")
    candidates.append(Path.home() / "projects" / "dearsoft-skills-private" / "skills")

    # 4. Global Antigravity Plugin location
    candidates.append(Path.home() / ".gemini" / "config" / "plugins" / "dearsoft-skills" / "skills")

    # 5. Global Agent standard location
    candidates.append(Path.home() / ".agents" / "skills")

    for path in candidates:
        if path.exists() and path.is_dir():
            return [path]
    return [Path.home() / ".agents" / "skills"]


@dataclass
class Skill:
    name: str
    description: str
    category: str
    path: str
    instructions: str
    references: List[str] = field(default_factory=list)
    scripts: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_system_prompt(self, target_llm: str = "plain", variables: Optional[Dict[str, str]] = None) -> Any:
        content = self.instructions
        if variables:
            for k, v in variables.items():
                content = content.replace(f"{{{{{k}}}}}", str(v))
                content = content.replace(f"${{{k}}}", str(v))

        header = f"### [SKILL: {self.name}]\nDescription: {self.description}\n\n"
        full_text = f"{header}{content}"

        if target_llm.lower() == "openai":
            return {
                "role": "system",
                "name": f"skill_{self.name.replace('-', '_')}",
                "content": full_text
            }
        elif target_llm.lower() == "gemini":
            return {
                "role": "system",
                "parts": [{"text": full_text}]
            }
        elif target_llm.lower() == "anthropic":
            return {
                "type": "text",
                "text": full_text
            }
        return full_text


def _determine_category(name: str, desc: str) -> str:
    combined = f"{name} {desc}".lower()
    if any(k in combined for k in ["seo", "keyword", "linking", "ranking", "crawl", "schema"]):
        return "SEO & Growth"
    elif any(k in combined for k in ["sprint", "roadmap", "metric", "spec", "brainstorm", "stakeholder", "brief"]):
        return "Product Management"
    elif any(k in combined for k in ["terminal", "obsidian", "health", "desktop", "tools-setup", "knowledge"]):
        return "Desktop & OS Control"
    elif any(k in combined for k in ["task", "memory", "update", "start"]):
        return "Productivity & Memory"
    elif any(k in combined for k in ["cudf", "gpu", "polars", "pandas", "narwhals"]):
        return "CUDF & GPU Engineering"
    elif any(k in combined for k in ["pr-", "code-", "review", "ci", "git", "tui", "eval", "changelog", "string"]):
        return "Code & CI/CD Review"
    elif any(k in combined for k in ["builder", "creator", "engine"]):
        return "Artifact & Skill Builders"
    return "General Agent Tools"


class SkillsHub:
    def __init__(self, skills_dir: Optional[Path | str] = None):
        if skills_dir:
            self.skills_dirs = [Path(skills_dir)]
        else:
            self.skills_dirs = get_default_skills_dirs()

        self._skills: Dict[str, Skill] = {}
        self.reload()

    def reload(self) -> None:
        self._skills.clear()
        for base_dir in self.skills_dirs:
            if not base_dir.exists():
                continue
            for entry in sorted(base_dir.iterdir()):
                if entry.is_dir() and entry.name not in self._skills:
                    skill_file = entry / "SKILL.md"
                    if skill_file.is_file():
                        skill = self._parse_skill(entry, skill_file)
                        if skill:
                            self._skills[skill.name] = skill

    def _parse_skill(self, dir_path: Path, file_path: Path) -> Optional[Skill]:
        try:
            text = file_path.read_text(encoding="utf-8")
        except Exception:
            return None

        from .ingest import _parse_frontmatter
        meta, body = _parse_frontmatter(text)
        name = str(meta.get("name") or dir_path.name).strip()
        desc = str(meta.get("description") or "").strip()
        instructions = body if meta else text

        category = str(meta.get("category") or "").strip() or _determine_category(name, desc)

        references = []
        ref_dir = dir_path / "references"
        if ref_dir.is_dir():
            references = [f.name for f in ref_dir.glob("*.md")]

        scripts = []
        scr_dir = dir_path / "scripts"
        if scr_dir.is_dir():
            scripts = [f.name for f in scr_dir.iterdir() if f.is_file()]

        return Skill(
            name=name,
            description=desc,
            category=category,
            path=str(dir_path),
            instructions=instructions.strip(),
            references=references,
            scripts=scripts
        )

    def list_skills(self, category: Optional[str] = None) -> List[Skill]:
        skills = list(self._skills.values())
        if category:
            skills = [s for s in skills if s.category.lower() == category.lower()]
        return sorted(skills, key=lambda s: s.name)

    def get_skill(self, name: str) -> Optional[Skill]:
        return self._skills.get(name)

    def search(self, query: str) -> List[Skill]:
        q = query.lower()
        results = []
        for s in self._skills.values():
            if q in s.name.lower() or q in s.description.lower() or q in s.category.lower():
                results.append(s)
        return sorted(results, key=lambda s: s.name)

    def categories(self) -> List[str]:
        return sorted(list({s.category for s in self._skills.values()}))
