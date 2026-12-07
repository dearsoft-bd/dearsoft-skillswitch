"""DearSoft Skills Engine - Auto-Ingest Module.

Auto-detects skill type from any input (text, file path, directory, URL-like string),
validates the content, and upserts (add new / update existing) into the skills store.

Rules:
- Same skill name exists → UPDATE the existing skill (never duplicate)
- New skill name        → ADD as a new skill directory
- Always test/validate SKILL.md structure before writing
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Lightweight YAML front-matter parser (no external dependency required)
# ---------------------------------------------------------------------------

def _unquote_yaml_scalar(val: str) -> str:
    """Unquote a single-line YAML scalar (double-quoted, single-quoted, or bare)."""
    val = val.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            return json.loads(val)
        except Exception:
            return val[1:-1].replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    return val


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split YAML front-matter from markdown body.

    Returns (meta_dict, body_str).  meta_dict is empty if no front-matter.
    """
    text = text.lstrip("\ufeff")          # strip BOM
    if not text.startswith("---"):
        return {}, text

    end = text.find("\n---", 3)
    if end == -1:
        return {}, text

    raw_yaml = text[3:end].strip()
    body = text[end + 4:].lstrip("\n")
    try:
        import yaml as _yaml
        meta = _yaml.safe_load(raw_yaml) or {}
        if isinstance(meta, dict):
            return meta, body
    except Exception:
        pass

    # Zero-dependency YAML subset parser (handles block scalars, lists, quotes, continuations)
    meta: dict = {}
    lines = raw_yaml.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$", line)
        if not m:
            i += 1
            continue
        key, rest = m.group(1), m.group(2).rstrip()
        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            fold = rest.startswith(">")
            block_lines: list[str] = []
            i += 1
            base_indent: Optional[int] = None
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() == "":
                    block_lines.append("")
                    i += 1
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent == 0:
                    break
                if base_indent is None:
                    base_indent = indent
                block_lines.append(nxt[base_indent:] if len(nxt) >= base_indent else nxt.lstrip())
                i += 1
            joined = " ".join(l.strip() for l in block_lines if l.strip()) if fold else "\n".join(block_lines)
            meta[key] = joined.strip()
            continue
        if rest == "":
            # Nested list or indented continuation or empty value
            items: list[str] = []
            cont_lines: list[str] = []
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    i += 1
                    continue
                indent = len(nxt) - len(nxt.lstrip(" "))
                if indent == 0 and not nxt.lstrip().startswith("- "):
                    break
                if nxt.lstrip().startswith("- "):
                    items.append(_unquote_yaml_scalar(nxt.lstrip()[2:]))
                else:
                    cont_lines.append(nxt.strip())
                i += 1
            if items:
                meta[key] = items
            elif cont_lines:
                meta[key] = " ".join(cont_lines)
            else:
                meta[key] = ""
            continue
        # Single-line scalar (possibly followed by indented continuation lines if unquoted)
        if not (rest.startswith('"') or rest.startswith("'") or rest.startswith("[") or rest.startswith("{")):
            cont: list[str] = [rest]
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if nxt.strip() and (len(nxt) - len(nxt.lstrip(" "))) > 0 and not nxt.lstrip().startswith("- "):
                    cont.append(nxt.strip())
                    i += 1
                else:
                    break
            meta[key] = _unquote_yaml_scalar(" ".join(cont))
        else:
            if (rest.startswith("[") and rest.endswith("]")) or (rest.startswith("{") and rest.endswith("}")):
                try:
                    meta[key] = json.loads(rest)
                    i += 1
                    continue
                except Exception:
                    pass
            meta[key] = _unquote_yaml_scalar(rest)
            i += 1
    return meta, body


_YAML_UNSAFE_RE = re.compile(r'[:#\[\]\{\}"\'\\,\n\r\t*&!%@`|>?]|^\s|\s$|^[-?]')


def _yaml_scalar(val: object) -> str:
    """Serialize any Python scalar/collection to a valid single-line YAML 1.2 token."""
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, (list, dict)):
        return json.dumps(val, ensure_ascii=False)
    s = str(val)
    if not s or _YAML_UNSAFE_RE.search(s) or s.lower() in ("true", "false", "null", "yes", "no", "on", "off"):
        return json.dumps(s, ensure_ascii=False)
    return s


def _build_frontmatter(meta: dict) -> str:
    """Serialize dict back to valid YAML front-matter block."""
    try:
        import yaml as _yaml
        raw = _yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=4096).rstrip()
    except Exception:
        lines = [f"{k}: {_yaml_scalar(v)}" for k, v in meta.items()]
        raw = "\n".join(lines)
    return f"---\n{raw}\n---\n"


# ---------------------------------------------------------------------------
# Skill-type detector
# ---------------------------------------------------------------------------

class SkillSource(Enum):
    SKILL_MD_FILE   = auto()   # path to an existing SKILL.md file
    SKILL_DIR       = auto()   # path to a directory containing SKILL.md
    RAW_MARKDOWN    = auto()   # raw markdown string with front-matter
    RAW_JSON        = auto()   # JSON object with name, description, instructions/body
    RAW_TEXT        = auto()   # plain-text description (auto-wrap to SKILL.md)
    UNKNOWN         = auto()


@dataclass
class DetectedSkill:
    source_type: SkillSource
    name: str
    description: str
    category: str
    body: str                        # markdown body (instructions)
    extra_files: dict[str, bytes] = field(default_factory=dict)  # rel_path → content
    raw_meta: dict = field(default_factory=dict)


# keywords → category mapping (extends core._determine_category)
_CATEGORY_MAP = [
    (["seo", "keyword", "linking", "ranking", "crawl", "schema markup",
      "on-page", "technical-seo", "sitemap"],                      "SEO & Growth"),
    (["sprint", "roadmap", "metric", "spec", "brainstorm",
      "stakeholder", "brief", "product"],                           "Product Management"),
    (["terminal", "obsidian", "health", "desktop", "tools-setup",
      "knowledge", "computer"],                                     "Desktop & OS Control"),
    (["task", "memory", "update", "start", "productivity"],         "Productivity & Memory"),
    (["cudf", "gpu", "polars", "pandas", "narwhals", "cuda"],       "CUDF & GPU Engineering"),
    (["pr-", "code-review", "review", "ci", "git",
      "tui", "eval", "changelog", "string-review"],                 "Code & CI/CD Review"),
    (["mcp", "builder", "creator", "engine", "ingest",
      "plugin", "skill"],                                           "Artifact & Skill Builders"),
    (["automation", "composio", "rube", "api", "integration",
      "webhook", "oauth"],                                          "Automation & Integrations"),
    (["security", "auth", "permission", "privacy",
      "compliance", "access"],                                      "Security & Compliance"),
    (["python", "javascript", "typescript", "php", "node",
      "html", "css", "sql", "database"],                            "Engineering Skills"),
    (["apache", "nginx", "docker", "linux", "server",
      "deploy", "devops", "cloud"],                                 "DevOps & Infrastructure"),
    (["ai", "llm", "model", "inference", "training",
      "rlhf", "diffusion", "grpo"],                                 "AI & ML Engineering"),
]


def _infer_category(name: str, description: str) -> str:
    combined = f"{name} {description}".lower()
    for keywords, cat in _CATEGORY_MAP:
        if any(kw in combined for kw in keywords):
            return cat
    return "General Agent Tools"


def _slugify(text: str) -> str:
    """Convert a human name/title to a kebab-case skill directory name."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text


def _wrap_text_to_skill(text: str) -> DetectedSkill:
    """Convert a plain-text blob into a DetectedSkill (best-effort)."""
    lines = [l.rstrip() for l in text.strip().splitlines()]

    # Try to extract a name from the first heading or first line
    name_raw = lines[0].lstrip("#").strip() if lines else "unnamed-skill"
    slug = _slugify(name_raw)

    # Description: second non-empty line or first 120 chars of content
    desc = ""
    for line in lines[1:]:
        if line.strip():
            desc = line.strip()[:200]
            break
    if not desc:
        desc = text.strip()[:120]

    category = _infer_category(slug, desc)
    body = "\n".join(lines)

    return DetectedSkill(
        source_type=SkillSource.RAW_TEXT,
        name=slug,
        description=desc,
        category=category,
        body=body,
    )


def detect(source: str | Path) -> DetectedSkill:
    """Auto-detect and parse any skill input.

    Args:
        source: One of:
            - Path to a SKILL.md file
            - Path to a directory containing SKILL.md
            - Raw markdown string (with or without front-matter)
            - Plain-text string describing a skill

    Returns:
        DetectedSkill ready for upsert.

    Raises:
        ValueError: if the source cannot be parsed into a valid skill.
    """
    # --- Path-based sources ---
    p: Optional[Path] = None
    if isinstance(source, Path):
        p = source
    elif isinstance(source, str) and "\n" not in source and len(source) < 500:
        p = Path(source)

    if p and p.exists():
        if p.is_dir():
            skill_file = p / "SKILL.md"
            if not skill_file.exists():
                raise ValueError(f"Directory '{p}' has no SKILL.md")
            meta, body = _parse_frontmatter(skill_file.read_text(encoding="utf-8"))
            # Collect extra files (scripts/, references/, agents/)
            extra: dict[str, bytes] = {}
            for sub in p.rglob("*"):
                if sub.is_file() and sub.name != "SKILL.md":
                    rel = str(sub.relative_to(p))
                    extra[rel] = sub.read_bytes()
            name = meta.get("name") or _slugify(p.name)
            desc = meta.get("description", "")
            cat  = meta.get("category") or _infer_category(name, str(desc))
            return DetectedSkill(
                source_type=SkillSource.SKILL_DIR,
                name=name, description=str(desc), category=cat,
                body=body, extra_files=extra, raw_meta=meta,
            )

        if p.is_file() and p.name.endswith(".md"):
            text = p.read_text(encoding="utf-8")
            meta, body = _parse_frontmatter(text)
            name = meta.get("name") or _slugify(p.stem)
            desc = meta.get("description", "")
            cat  = meta.get("category") or _infer_category(name, str(desc))
            return DetectedSkill(
                source_type=SkillSource.SKILL_MD_FILE,
                name=name, description=str(desc), category=cat,
                body=body, raw_meta=meta,
            )

    # --- String-based sources ---
    text = str(source)
    stripped = text.lstrip()

    # JSON object?
    if stripped.startswith("{"):
        import json
        try:
            data = json.loads(stripped)
            if isinstance(data, dict):
                raw_name = str(data.get("name") or "").strip()
                if not raw_name:
                    raise ValueError("JSON skill payload is missing required 'name' field.")
                name = _slugify(raw_name)
                desc = str(data.get("description", ""))
                body = str(data.get("instructions") or data.get("body") or "")
                cat = str(data.get("category") or _infer_category(name, desc))
                return DetectedSkill(
                    source_type=SkillSource.RAW_JSON,
                    name=name, description=desc, category=cat,
                    body=body, raw_meta=data,
                )
        except json.JSONDecodeError:
            pass

    # Has YAML front-matter?
    if stripped.startswith("---"):
        meta, body = _parse_frontmatter(text)
        name = meta.get("name")
        if not name:
            raise ValueError("SKILL.md front-matter is missing required 'name' field.")
        desc = meta.get("description", "")
        cat  = meta.get("category") or _infer_category(name, str(desc))
        return DetectedSkill(
            source_type=SkillSource.RAW_MARKDOWN,
            name=str(name), description=str(desc), category=cat,
            body=body, raw_meta=meta,
        )

    # Treat as plain text
    return _wrap_text_to_skill(text)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

@dataclass
class ValidationResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def validate(skill: DetectedSkill) -> ValidationResult:
    """Check a DetectedSkill for required fields, structure, and run a parse/prompt smoke test."""
    errors: list[str] = []
    warnings: list[str] = []

    if not skill.name:
        errors.append("Skill 'name' is empty.")
    elif not re.match(r"^[a-z0-9][a-z0-9\-_]*$", skill.name):
        errors.append(
            f"Skill name '{skill.name}' must be lowercase kebab-case (a-z, 0-9, hyphens)."
        )
    if not skill.description:
        warnings.append("Skill 'description' is empty — skill search will be less effective.")
    if not skill.body or len(skill.body.strip()) < 20:
        errors.append("Skill body (instructions) is too short (< 20 chars).")
    if not skill.category:
        warnings.append("No category detected — defaulting to 'General Agent Tools'.")
        skill.category = "General Agent Tools"

    # Smoke-test: render SKILL.md into a temp dir and verify SkillsHub parses & formats it
    if not errors:
        try:
            from hub.core import SkillsHub
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_root = Path(tmpdir)
                tmp_skill_dir = tmp_root / skill.name
                tmp_skill_dir.mkdir(parents=True, exist_ok=True)
                (tmp_skill_dir / "SKILL.md").write_text(_build_skill_md(skill), encoding="utf-8")

                hub = SkillsHub(skills_dir=tmp_root)
                parsed = hub.get_skill(skill.name)
                if not parsed:
                    errors.append("Smoke test failed: SkillsHub could not parse generated SKILL.md.")
                else:
                    for fmt in ("plain", "openai", "gemini"):
                        out = parsed.to_system_prompt(target_llm=fmt)
                        if not out:
                            errors.append(f"Smoke test failed: empty prompt for format '{fmt}'.")
        except Exception as exc:
            errors.append(f"Smoke test error: {exc}")

    return ValidationResult(valid=len(errors) == 0, errors=errors, warnings=warnings)


# ---------------------------------------------------------------------------
# Upsert (add new / update existing)
# ---------------------------------------------------------------------------

@dataclass
class UpsertResult:
    action: str          # "added" | "updated" | "unchanged"
    skill_name: str
    skill_dir: Path
    changed_files: list[str] = field(default_factory=list)


def _build_skill_md(skill: DetectedSkill) -> str:
    """Render the full SKILL.md content."""
    meta = {k: v for k, v in skill.raw_meta.items() if k not in ("instructions", "body")}
    meta["name"] = skill.name
    meta["description"] = skill.description
    if "category" not in meta:
        meta["category"] = skill.category
    fm = _build_frontmatter(meta)
    body = skill.body.strip()
    return f"{fm}\n{body}\n"


def _file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def upsert(
    skill: DetectedSkill,
    skills_dir: Path,
    *,
    dry_run: bool = False,
) -> UpsertResult:
    """Write or update a skill in skills_dir.

    - If a directory named ``skill.name`` already exists → update changed files only.
    - Otherwise → create a new directory and write SKILL.md (+ extra files).
    - ``dry_run=True`` returns what *would* happen without writing anything.
    """
    target_dir = skills_dir / skill.name
    skill_md_content = _build_skill_md(skill).encode("utf-8")
    changed: list[str] = []

    if target_dir.exists():
        # --- UPDATE path ---
        existing_md = target_dir / "SKILL.md"
        if not existing_md.exists() or _file_hash(existing_md.read_bytes()) != _file_hash(skill_md_content):
            changed.append("SKILL.md")
            if not dry_run:
                existing_md.write_bytes(skill_md_content)

        for rel_path, content in skill.extra_files.items():
            dest = target_dir / rel_path
            if not dest.exists() or _file_hash(dest.read_bytes()) != _file_hash(content):
                changed.append(rel_path)
                if not dry_run:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(content)

        action = "updated" if changed else "unchanged"
    else:
        # --- ADD path ---
        changed.append("SKILL.md")
        if not dry_run:
            target_dir.mkdir(parents=True, exist_ok=True)
            (target_dir / "SKILL.md").write_bytes(skill_md_content)
        for rel_path, content in skill.extra_files.items():
            changed.append(rel_path)
            if not dry_run:
                dest = target_dir / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(content)
        action = "added"

    return UpsertResult(
        action=action,
        skill_name=skill.name,
        skill_dir=target_dir,
        changed_files=changed,
    )


# ---------------------------------------------------------------------------
# High-level convenience: ingest()
# ---------------------------------------------------------------------------

def ingest(
    source: str | Path,
    skills_dir: Optional[Path] = None,
    *,
    dry_run: bool = False,
    auto_sync: bool = True,
) -> tuple[UpsertResult, ValidationResult]:
    """Full pipeline: detect → validate → upsert → (optionally sync).

    Args:
        source:     Any skill input (file path, directory, markdown text).
        skills_dir: Where to store skills.  Defaults to dearsoft-skills-private.
        dry_run:    If True, report changes without writing files.
        auto_sync:  If True, re-sync all agent directories after upsert.

    Returns:
        (UpsertResult, ValidationResult) tuple.
    """
    from hub.core import get_default_skills_dirs

    if skills_dir is None:
        # Always write to the private source-of-truth repo
        private = Path.home() / "projects" / "dearsoft-skills-private" / "skills"
        if private.exists():
            skills_dir = private
        else:
            skills_dir = get_default_skills_dirs()[0]

    detected = detect(source)
    vr = validate(detected)

    if not vr.valid:
        # Return early without upsert
        return UpsertResult(
            action="rejected",
            skill_name=detected.name,
            skill_dir=skills_dir / detected.name,
            changed_files=[],
        ), vr

    result = upsert(detected, skills_dir, dry_run=dry_run)

    # Sync to all agent dirs (unless dry_run)
    if auto_sync and not dry_run and result.action in ("added", "updated"):
        _sync_all(skills_dir)

    return result, vr


def _sync_all(source_skills_dir: Path) -> None:
    """Rsync skills to all known agent directories."""
    import subprocess
    targets = [
        Path.home() / ".claude" / "skills",
        Path.home() / ".config" / "Claude" / "skills",
        Path.home() / ".codex" / "skills",
        Path.home() / ".agents" / "skills",
        Path.home() / ".copilot" / "skills",
        Path.home() / ".cc-switch" / "skills",
        Path.home() / ".gemini" / "config" / "plugins" / "dearsoft-skills" / "skills",
    ]
    src = str(source_skills_dir).rstrip("/") + "/"
    for t in targets:
        t.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["rsync", "-aL", "--delete", src, str(t) + "/"],
            capture_output=True,
        )


def batch_ingest(
    directory: str | Path,
    skills_dir: Optional[Path] = None,
    *,
    dry_run: bool = False,
    auto_sync: bool = True,
) -> list[tuple[UpsertResult, ValidationResult]]:
    """Ingest all skills in a directory (sub-dirs with SKILL.md or standalone .md files).

    Syncs once at the end if any skill was added or updated.
    """
    src_root = Path(directory)
    if not src_root.is_dir():
        raise ValueError(f"Not a directory: {src_root}")

    if skills_dir is None:
        from hub.core import get_default_skills_dirs
        private = Path.home() / "projects" / "dearsoft-skills-private" / "skills"
        skills_dir = private if private.exists() else get_default_skills_dirs()[0]

    results: list[tuple[UpsertResult, ValidationResult]] = []
    any_changed = False

    for entry in sorted(src_root.iterdir()):
        if entry.is_dir() and (entry / "SKILL.md").is_file():
            res, vr = ingest(entry, skills_dir=skills_dir, dry_run=dry_run, auto_sync=False)
            results.append((res, vr))
            if res.action in ("added", "updated"):
                any_changed = True
        elif entry.is_file() and entry.suffix == ".md":
            res, vr = ingest(entry, skills_dir=skills_dir, dry_run=dry_run, auto_sync=False)
            results.append((res, vr))
            if res.action in ("added", "updated"):
                any_changed = True

    if auto_sync and not dry_run and any_changed:
        _sync_all(skills_dir)

    return results
