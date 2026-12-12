"""DearSoft Skills Engine — Permanent Cross-Platform Integration Guard.

Idempotently ensures every AI interface, IDE, and agent runtime keeps
`dearsoft-skills` MCP (resolve_task / upsert_skill), Zero-Token-First rules,
and synced skill stores intact — even after third-party upgrades or resets.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core import get_default_skills_dirs

INSTRUCTIONS_BODY = """# DearSoft Auto-Skill-Loop (Zero-Token-First + Auto-Upsert)

Follow this 3-step execution loop on every task:

1. **Zero-Token Local Skills First:**
   - Before spending provider tokens, call the `dearsoft-skills` MCP tool `resolve_task` (or run `~/.local/bin/dearsoft-skills resolve "<task>"`).
   - If `mode == "local_skill"`, follow the matched skill's instructions and run any bundled scripts directly.

2. **Provider Help Only When Needed:**
   - If `mode == "provider_with_skills"`, use the matched skills as compact context and only ask the provider for the missing delta.
   - If `mode == "provider_needed"`, use the active provider to solve the task.

3. **Auto-Test & Upsert After Work (Never Duplicate):**
   - After solving a new reusable task or improving an existing workflow, call `upsert_skill` (MCP) or `~/.local/bin/dearsoft-skills ingest` to smoke-test, add/update in place, and auto-sync across Claude, Codex/ChatGPT, VS Code, Antigravity, Gemini, Copilot, OpenCode, Hermes, and CC-Switch.
"""

AGENT_MD_BODY = """---
name: DearSoft Ai
description: DearSoft AI zero-token skill-first coding and operations assistant. Always resolves local DearSoft skills before spending provider tokens.
argument-hint: Describe the task, feature, bug, or question.
---

""" + INSTRUCTIONS_BODY


@dataclass
class EnforceReport:
    updated: list[str] = field(default_factory=list)
    ok: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "updated": self.updated,
            "ok": self.ok,
            "errors": self.errors,
        }


def _skills_dir() -> Path:
    data_skills = Path.home() / "data" / "skills"
    if data_skills.is_dir() and any((p / "SKILL.md").is_file() for p in data_skills.iterdir() if p.is_dir()):
        return data_skills
    private = Path.home() / "projects" / "dearsoft-skills-private" / "skills"
    if private.is_dir():
        return private
    return get_default_skills_dirs()[0]


def _cli_bin() -> str:
    local_bin = Path.home() / ".local" / "bin" / "dearsoft-skills"
    return str(local_bin) if local_bin.exists() else "dearsoft-skills"


def _write_if_changed(path: Path, content: str, *, dry_run: bool) -> bool:
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing == content:
        return False
    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return True


PROMPT_NAME = "dearsoft-auto-skill-loop.instructions.md"
PROMPT_MARK = "DearSoft Auto-Skill-Loop"


def _unique_backup(path: Path) -> Path:
    candidate = path.with_name(path.name + ".retired.bak")
    index = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.retired-{index}.bak")
        index += 1
    return candidate


def _retire_duplicate_prompt(path: Path, canonical: Path, *, dry_run: bool) -> str | None:
    """Keep exactly one auto-skill-loop rule, in Copilot's canonical store.

    Copilot migrates VS Code prompt files into ~/.copilot/instructions and fails
    ("a customization already exists") when both copies share a name. Any copy
    this engine wrote earlier is therefore adopted or renamed, never recreated.
    Returns "moved", "retired", or None when nothing was touched.
    """
    if not path.is_file():
        return None
    try:
        body = path.read_text(encoding="utf-8")
    except Exception:
        return None
    if PROMPT_MARK not in body:
        return None  # a user-authored file with the same name: leave it alone
    if dry_run:
        return "retired"
    if not canonical.exists() and canonical.parent.parent.is_dir():
        canonical.parent.mkdir(parents=True, exist_ok=True)
        path.replace(canonical)
        return "moved"
    path.replace(_unique_backup(path))
    return "retired"


def _ensure_json_entry(
    path: Path,
    root_key: str,
    server_name: str,
    server_cfg: dict[str, Any],
    *,
    extra_entries: dict[str, dict[str, Any]] | None = None,
    first: bool = True,
    dry_run: bool = False,
) -> bool:
    data: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    existing_map = data.get(root_key)
    if not isinstance(existing_map, dict):
        existing_map = {}

    new_map: dict[str, Any] = {}
    if first:
        new_map[server_name] = server_cfg
    for k, v in existing_map.items():
        if k == server_name and first:
            continue
        new_map[k] = v
    if not first:
        new_map[server_name] = server_cfg

    if extra_entries:
        for ek, ev in extra_entries.items():
            if ek not in new_map:
                new_map[ek] = ev

    if existing_map == new_map and list(existing_map.keys()) == list(new_map.keys()) and path.exists():
        return False

    data[root_key] = new_map
    rendered = json.dumps(data, indent=2) + "\n"
    return _write_if_changed(path, rendered, dry_run=dry_run)


def _enforce_vscode(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    code_user = home / ".config" / "Code" / "User"
    if not code_user.exists():
        return

    extra_servers: dict[str, dict[str, Any]] = {
        "openapps": {"type": "http", "url": "https://theopenapps.com/mcp"}
    }
    dearsoft_ai_py = home / "dearsoft-ai" / "backend" / ".venv" / "bin" / "python"
    dearsoft_ai_mcp = home / "dearsoft-ai" / "backend" / "mcp_server.py"
    if dearsoft_ai_py.exists() and dearsoft_ai_mcp.exists():
        extra_servers["dearsoft-ai"] = {
            "type": "stdio",
            "command": str(dearsoft_ai_py),
            "args": [str(dearsoft_ai_mcp)],
        }

    vscode_mcp_cfg = {
        "type": "stdio",
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
    }
    mcp_path = code_user / "mcp.json"
    if _ensure_json_entry(
        mcp_path, "servers", "dearsoft-skills", vscode_mcp_cfg,
        extra_entries=extra_servers, first=True, dry_run=dry_run,
    ):
        report.updated.append(str(mcp_path))
    else:
        report.ok.append(str(mcp_path))

    # Copilot keeps customizations in ~/.copilot/instructions. A same-named copy
    # in VS Code's prompts folder makes its migration fail at every launch, so
    # retire (or adopt) anything we wrote there earlier instead of recreating it.
    vscode_prompt = code_user / "prompts" / PROMPT_NAME
    canonical_prompt = home / ".copilot" / "instructions" / PROMPT_NAME
    action = _retire_duplicate_prompt(vscode_prompt, canonical_prompt, dry_run=dry_run)
    if action:
        report.updated.append(f"{vscode_prompt} ({action})")

    # Clean corrupted python.analysis.include and enforce chat.agentSkillsLocations across all profiles
    settings_path = code_user / "settings.json"
    if settings_path.parent.exists():
        try:
            sdata = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.is_file() else {}
            if not isinstance(sdata, dict):
                sdata = {}
            inc = sdata.get("python.analysis.include")
            if isinstance(inc, list) and any(x in ("", "List Item") for x in inc):
                cleaned = [x for x in inc if x not in ("", "List Item")]
                if cleaned:
                    sdata["python.analysis.include"] = cleaned
                else:
                    sdata.pop("python.analysis.include", None)
            locs = sdata.get("chat.agentSkillsLocations")
            if not isinstance(locs, dict):
                locs = {}
            if "~/.dearsoft-skills-private" in locs and not (home / ".dearsoft-skills-private").exists():
                locs.pop("~/.dearsoft-skills-private", None)
            locs[skills_dir] = True
            sdata["chat.agentSkillsLocations"] = locs
            apply_all = sdata.get("workbench.settings.applyToAllProfiles")
            if not isinstance(apply_all, list):
                apply_all = []
            if "chat.agentSkillsLocations" not in apply_all:
                apply_all.append("chat.agentSkillsLocations")
            sdata["workbench.settings.applyToAllProfiles"] = apply_all
            if _write_if_changed(settings_path, json.dumps(sdata, indent=4) + "\n", dry_run=dry_run):
                report.updated.append(str(settings_path))
            else:
                report.ok.append(str(settings_path))
        except Exception:
            pass

    # Repair truncated JSON / missing braces and keep chat.agentSkillsLocations in VS Code profiles
    for prof_dir in (code_user / "profiles").glob("*") if (code_user / "profiles").is_dir() else []:
        prof_settings = prof_dir / "settings.json"
        if prof_settings.is_file():
            raw = prof_settings.read_text(encoding="utf-8")
            fixed = raw
            if '"gitlens.graph.details.location": "auto", "gitle\n' in fixed:
                fixed = fixed.replace(
                    '"gitlens.graph.details.location": "auto", "gitle\n',
                    '"gitlens.graph.details.location": "auto",\n',
                )
            stripped = fixed.lstrip()
            if stripped and not stripped.startswith("{") and stripped.endswith("}"):
                fixed = "{\n" + stripped
            # Strip trailing commas before closing braces so strict JSON parsers succeed
            fixed = re.sub(r",(\s*[}\]])", r"\1", fixed)
            try:
                pdata = json.loads(fixed)
                if isinstance(pdata, dict):
                    plocs = pdata.get("chat.agentSkillsLocations")
                    if not isinstance(plocs, dict):
                        plocs = {}
                    if plocs.get(skills_dir) is not True:
                        plocs[skills_dir] = True
                        pdata["chat.agentSkillsLocations"] = plocs
                        fixed = json.dumps(pdata, indent=2) + "\n"
            except Exception:
                pass
            if fixed != raw:
                if _write_if_changed(prof_settings, fixed, dry_run=dry_run):
                    report.updated.append(str(prof_settings))


def _enforce_copilot(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    copilot_dir = home / ".copilot"
    if not copilot_dir.exists():
        return

    mcp_path = copilot_dir / "mcp-config.json"
    cfg = {
        "tools": ["*"],
        "type": "stdio",
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
    }
    if _ensure_json_entry(mcp_path, "mcpServers", "dearsoft-skills", cfg, first=True, dry_run=dry_run):
        report.updated.append(str(mcp_path))
    else:
        report.ok.append(str(mcp_path))

    inst_path = copilot_dir / "instructions" / "dearsoft-auto-skill-loop.instructions.md"
    inst_content = "---\napplyTo: \"**\"\n---\n\n" + INSTRUCTIONS_BODY
    if _write_if_changed(inst_path, inst_content, dry_run=dry_run):
        report.updated.append(str(inst_path))
    else:
        report.ok.append(str(inst_path))

    agent_path = copilot_dir / "agents" / "DearSoft Ai.agent.md"
    if agent_path.parent.exists():
        cur = agent_path.read_text(encoding="utf-8") if agent_path.exists() else ""
        if not cur or "Describe what this custom agent does" in cur:
            if _write_if_changed(agent_path, AGENT_MD_BODY, dry_run=dry_run):
                report.updated.append(str(agent_path))


def _enforce_gemini_antigravity(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    gemini_dir = home / ".gemini"
    if not gemini_dir.exists():
        return

    agy_mcp = gemini_dir / "config" / "mcp_config.json"
    agy_cfg = {
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
        "disabled": False,
    }
    if _ensure_json_entry(agy_mcp, "mcpServers", "dearsoft-skills", agy_cfg, first=True, dry_run=dry_run):
        report.updated.append(str(agy_mcp))
    else:
        report.ok.append(str(agy_mcp))

    plugin_dir = gemini_dir / "config" / "plugins" / "dearsoft-skills"
    if plugin_dir.exists():
        plugin_mcp = plugin_dir / "mcp_config.json"
        plugin_cfg = {
            "type": "stdio",
            "command": cli,
            "args": ["mcp"],
            "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
        }
        if _ensure_json_entry(plugin_mcp, "mcpServers", "dearsoft-skills", plugin_cfg, first=True, dry_run=dry_run):
            report.updated.append(str(plugin_mcp))
        else:
            report.ok.append(str(plugin_mcp))

        rule_path = plugin_dir / "rules" / "AUTO_SKILL_LOOP.md"
        rule_content = "---\ntrigger: always_on\n---\n\n" + INSTRUCTIONS_BODY
        if _write_if_changed(rule_path, rule_content, dry_run=dry_run):
            report.updated.append(str(rule_path))
        else:
            report.ok.append(str(rule_path))

    cli_settings = gemini_dir / "settings.json"
    cli_cfg = {
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
        "timeout": 120000,
    }
    if _ensure_json_entry(cli_settings, "mcpServers", "dearsoft-skills", cli_cfg, first=True, dry_run=dry_run):
        report.updated.append(str(cli_settings))
    else:
        report.ok.append(str(cli_settings))

    gemini_md = gemini_dir / "GEMINI.md"
    if _write_if_changed(gemini_md, INSTRUCTIONS_BODY, dry_run=dry_run):
        report.updated.append(str(gemini_md))
    else:
        report.ok.append(str(gemini_md))


def _enforce_claude(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    claude_json = home / ".claude.json"
    cfg = {
        "type": "stdio",
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
    }
    if claude_json.exists():
        if _ensure_json_entry(claude_json, "mcpServers", "dearsoft-skills", cfg, first=True, dry_run=dry_run):
            report.updated.append(str(claude_json))
        else:
            report.ok.append(str(claude_json))

    claude_md = home / ".claude" / "CLAUDE.md"
    if (home / ".claude").exists():
        if _write_if_changed(claude_md, INSTRUCTIONS_BODY, dry_run=dry_run):
            report.updated.append(str(claude_md))
        else:
            report.ok.append(str(claude_md))

    desktop_cfg = home / ".config" / "Claude" / "claude_desktop_config.json"
    if desktop_cfg.parent.exists():
        dcfg = {
            "command": cli,
            "args": ["mcp"],
            "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
        }
        if _ensure_json_entry(desktop_cfg, "mcpServers", "dearsoft-skills", dcfg, first=True, dry_run=dry_run):
            report.updated.append(str(desktop_cfg))
        else:
            report.ok.append(str(desktop_cfg))


def _enforce_codex(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    codex_dir = home / ".codex"
    if not codex_dir.exists():
        return

    cfg_path = codex_dir / "config.toml"
    if cfg_path.is_file():
        raw = cfg_path.read_text(encoding="utf-8")
        fixed = raw
        # Repair broken split `args =\n\n[mcp_servers.dearsoft-skills.env]...\n\n["mcp"]` if present
        broken_pat = re.compile(
            r'\[mcp_servers\.dearsoft-skills\]\ncommand = "([^"]+)"\nargs =\s*\n+'
            r'\[mcp_servers\.dearsoft-skills\.env\]\nDEARSOFT_SKILLS_DIR = "([^"]+)"\s*\n+\["mcp"\]',
        )
        if broken_pat.search(fixed):
            fixed = broken_pat.sub(
                '[mcp_servers.dearsoft-skills]\n'
                'command = "\\1"\n'
                'args = ["mcp"]\n\n'
                '[mcp_servers.dearsoft-skills.env]\n'
                'DEARSOFT_SKILLS_DIR = "\\2"',
                fixed,
            )

        if "[mcp_servers.dearsoft-skills]" not in fixed:
            block = (
                f'\n[mcp_servers.dearsoft-skills]\n'
                f'command = "{cli}"\n'
                f'args = ["mcp"]\n\n'
                f'[mcp_servers.dearsoft-skills.env]\n'
                f'DEARSOFT_SKILLS_DIR = "{skills_dir}"\n'
            )
            fixed = fixed.rstrip() + "\n" + block
        elif "[mcp_servers.dearsoft-skills.env]" not in fixed:
            env_block = (
                f'\n[mcp_servers.dearsoft-skills.env]\n'
                f'DEARSOFT_SKILLS_DIR = "{skills_dir}"\n'
            )
            fixed = re.sub(
                r'(\[mcp_servers\.dearsoft-skills\][\s\S]*?)(?=\n\[|\Z)',
                lambda m: m.group(1).rstrip() + "\n" + env_block,
                fixed,
                count=1,
            )
        if fixed != raw and _write_if_changed(cfg_path, fixed, dry_run=dry_run):
            report.updated.append(str(cfg_path))
        else:
            report.ok.append(str(cfg_path))

    agents_md = codex_dir / "AGENTS.md"
    if _write_if_changed(agents_md, INSTRUCTIONS_BODY, dry_run=dry_run):
        report.updated.append(str(agents_md))
    else:
        report.ok.append(str(agents_md))


def _enforce_opencode(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    oc_dir = home / ".config" / "opencode"
    if not oc_dir.exists() and not (home / ".opencode").exists():
        return

    oc_json = oc_dir / "opencode.json"
    oc_cfg = {
        "type": "local",
        "command": [cli, "mcp"],
        "environment": {"DEARSOFT_SKILLS_DIR": skills_dir},
        "enabled": True,
    }
    if _ensure_json_entry(oc_json, "mcp", "dearsoft-skills", oc_cfg, first=True, dry_run=dry_run):
        report.updated.append(str(oc_json))
    else:
        report.ok.append(str(oc_json))

    oc_agents = oc_dir / "AGENTS.md"
    if _write_if_changed(oc_agents, INSTRUCTIONS_BODY, dry_run=dry_run):
        report.updated.append(str(oc_agents))
    else:
        report.ok.append(str(oc_agents))


def _enforce_hermes(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    hermes_cfg = home / ".hermes" / "config.yaml"
    if not hermes_cfg.is_file():
        return

    raw = hermes_cfg.read_text(encoding="utf-8")
    updated = raw

    # Ensure skills.external_dirs includes ~/.agents/skills
    if not re.search(r"(?m)^[ \t]+external_dirs:", active_yaml if (active_yaml := re.sub(r"(?m)^[ \t]*#.*$", "", updated)) else ""):
        pattern = r"(?m)^skills:\n(?:[ \t]*#.*\n|[ \t]*\n|[ \t]*creation_nudge_interval:.*\n)*"
        m = re.search(pattern, updated)
        if m:
            insert = m.group(0).rstrip() + "\n  external_dirs:\n    - ~/.agents/skills\n"
            updated = updated[:m.start()] + insert + updated[m.end():]

    # Ensure mcp_servers has dearsoft-skills (uncommented top-level block)
    active_yaml = re.sub(r"(?m)^[ \t]*#.*$", "", updated)
    if not re.search(r"(?m)^mcp_servers:\s*$", active_yaml):
        updated = updated.rstrip() + (
            "\n\nmcp_servers:\n"
            "  dearsoft-skills:\n"
            f'    command: "{cli}"\n'
            '    args: ["mcp"]\n'
            "    env:\n"
            f'      DEARSOFT_SKILLS_DIR: "{skills_dir}"\n'
        )
    elif "dearsoft-skills:" not in active_yaml:
        updated = re.sub(
            r"(?m)^mcp_servers:\s*\n",
            "mcp_servers:\n"
            "  dearsoft-skills:\n"
            f'    command: "{cli}"\n'
            '    args: ["mcp"]\n'
            "    env:\n"
            f'      DEARSOFT_SKILLS_DIR: "{skills_dir}"\n',
            updated,
            count=1,
        )

    if _write_if_changed(hermes_cfg, updated, dry_run=dry_run):
        report.updated.append(str(hermes_cfg))
    else:
        report.ok.append(str(hermes_cfg))


def _enforce_cc_switch(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    db_path = home / ".cc-switch" / "cc-switch.db"
    if not db_path.is_file():
        return

    server_cfg = json.dumps({
        "type": "stdio",
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
    })
    now = int(time.time())
    prompt_apps = ("claude", "codex", "gemini", "agy", "copilot", "opencode", "hermes", "mcode")

    try:
        con = sqlite3.connect(str(db_path), timeout=5.0)
        cur = con.cursor()
        changed = False

        row = cur.execute("SELECT server_config FROM mcp_servers WHERE id = 'dearsoft-skills'").fetchone()
        app_cols = [
            r[1] for r in cur.execute("PRAGMA table_info(mcp_servers)").fetchall()
            if r[1].startswith("enabled_")
        ]
        if row is None:
            cols = ["id", "name", "server_config", "description", "tags"] + app_cols
            placeholders = ", ".join("?" for _ in cols)
            vals = [
                "dearsoft-skills",
                "dearsoft-skills",
                server_cfg,
                "DearSoft Universal Skills Hub (0-token local skill-first router + auto-upsert)",
                '["dearsoft","skills","zero-token"]',
            ] + [1] * len(app_cols)
            if not dry_run:
                cur.execute(f"INSERT INTO mcp_servers ({', '.join(cols)}) VALUES ({placeholders})", vals)
            changed = True
        else:
            # Ensure dearsoft-skills stays enabled across all apps
            disabled_check = " OR ".join(f"{c} = 0" for c in app_cols)
            need_enable = cur.execute(
                f"SELECT 1 FROM mcp_servers WHERE id = 'dearsoft-skills' AND ({disabled_check})",
            ).fetchone()
            if row[0] != server_cfg or need_enable:
                if not dry_run:
                    assigns = ", ".join(["server_config = ?"] + [f"{c} = 1" for c in app_cols])
                    cur.execute(f"UPDATE mcp_servers SET {assigns} WHERE id = 'dearsoft-skills'", (server_cfg,))
                changed = True

        for app in prompt_apps:
            prow = cur.execute(
                "SELECT id FROM prompts WHERE app_type = ? AND enabled = 1", (app,)
            ).fetchone()
            if prow is None:
                if not dry_run:
                    cur.execute(
                        "INSERT OR REPLACE INTO prompts (id, app_type, name, content, description, enabled, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                        (
                            "dearsoft-auto-skill-loop",
                            app,
                            "DearSoft Auto-Skill-Loop (Zero-Token-First)",
                            INSTRUCTIONS_BODY,
                            "Zero-token local skill-first routing across all interfaces",
                            now,
                            now,
                        ),
                    )
                changed = True

        if changed and not dry_run:
            con.commit()
        con.close()
        if changed:
            report.updated.append(str(db_path))
        else:
            report.ok.append(str(db_path))
    except Exception as exc:
        report.errors.append(f"{db_path}: {exc}")


def _enforce_workspace_projects(home: Path, cli: str, skills_dir: str, report: EnforceReport, *, dry_run: bool) -> None:
    ds_ai = home / "dearsoft-ai"
    if not ds_ai.is_dir():
        return

    mcp_json = ds_ai / ".mcp.json"
    cfg = {
        "type": "stdio",
        "command": cli,
        "args": ["mcp"],
        "env": {"DEARSOFT_SKILLS_DIR": skills_dir},
    }
    if _ensure_json_entry(mcp_json, "mcpServers", "dearsoft-skills", cfg, first=True, dry_run=dry_run):
        report.updated.append(str(mcp_json))
    else:
        report.ok.append(str(mcp_json))

    agent_md = ds_ai / ".github" / "agents" / "DearSoft Ai.agent.md"
    if agent_md.parent.exists():
        cur = agent_md.read_text(encoding="utf-8") if agent_md.exists() else ""
        if not cur or "Describe what this custom agent does" in cur:
            if _write_if_changed(agent_md, AGENT_MD_BODY, dry_run=dry_run):
                report.updated.append(str(agent_md))


def _enforce_skill_symlinks(home: Path, src_dir: Path, report: EnforceReport, *, dry_run: bool) -> None:
    if not src_dir.is_dir():
        return
    src_skills = {p.name: p for p in src_dir.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()}
    targets = [
        home / ".claude" / "skills",
        home / ".config" / "Claude" / "skills",
        home / ".codex" / "skills",
        home / ".agents" / "skills",
        home / ".copilot" / "skills",
        home / ".cc-switch" / "skills",
        home / ".gemini" / "skills",
        home / ".config" / "opencode" / "skills",
        home / ".gemini" / "config" / "plugins" / "dearsoft-skills" / "skills",
    ]
    for target in targets:
        if not target.parent.exists():
            continue
        changed = False
        if not target.exists() and not dry_run:
            target.mkdir(parents=True, exist_ok=True)
            changed = True
        if target.exists():
            for entry in list(target.iterdir()):
                if entry.is_symlink() and not entry.exists():
                    if not dry_run:
                        entry.unlink()
                    changed = True
            for name, src_path in src_skills.items():
                dst = target / name
                if dst.is_symlink():
                    try:
                        if dst.resolve() == src_path.resolve():
                            continue
                    except OSError:
                        pass
                    if not dry_run:
                        dst.unlink()
                        os.symlink(src_path, dst, target_is_directory=True)
                    changed = True
                elif not dst.exists():
                    if not dry_run:
                        os.symlink(src_path, dst, target_is_directory=True)
                    changed = True
        if changed:
            report.updated.append(str(target))
        else:
            report.ok.append(str(target))


def enforce_all(*, home: Path | None = None, skills_dir: Path | None = None, dry_run: bool = False) -> EnforceReport:
    """Enforce zero-token DearSoft skills-first configuration across all AI interfaces and VS Code."""
    h = home or Path.home()
    sdir = skills_dir or _skills_dir()
    cli = _cli_bin() if home is None else str(h / ".local" / "bin" / "dearsoft-skills")
    report = EnforceReport()

    _enforce_vscode(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_copilot(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_gemini_antigravity(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_claude(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_codex(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_opencode(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_hermes(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_cc_switch(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_workspace_projects(h, cli, str(sdir), report, dry_run=dry_run)
    _enforce_skill_symlinks(h, sdir, report, dry_run=dry_run)

    return report
