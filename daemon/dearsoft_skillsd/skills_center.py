"""Skills center: shared skill library, per-app bindings and sync (M3e).

Copies/discovered skills into a master directory, syncs them to app skill
directories via symlink/copy, tracks per-app bindings, backs up replaced or
uninstalled skill folders and restores backups.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .app_registry import APP_SPECS, resolve_app_config_dir

GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com"
SKILLS_SH_SEARCH_URL = "https://skills.sh/api/search"
BUILTIN_REPOS = [
    {
        "repo": "anthropics/skills",
        "branch": "main",
        "subpath": "",
        "enabled": True,
    }
]
MAX_ZIP_FILES = 500
MAX_ZIP_BYTES = 20 * 1024 * 1024
MAX_REPO_FILES = 500
MAX_REPO_BYTES = 20 * 1024 * 1024

SETTINGS_KEY = "skills.sync_settings"
MANAGED_KEY = "skills.managed_state"
DEFAULT_SYNC_SETTINGS: Dict[str, str] = {
    "master_location": "center",
    "sync_method": "auto",
}
_SYNC_METHODS = ("auto", "symlink", "copy")

SKILL_TARGET_SUBDIRS: Dict[str, str] = {
    "claude": "skills",
    "codex": "skills",
    "gemini": "skills",
    "grokbuild": "skills",
    "opencode": "skills",
    "hermes": "skills",
    "pi": "skills",
    "mcode": "skills",
    "kimi": "skills",
    "dsh": "skills",
    "agy": "antigravity/skills",
    "omp": "skills",
    "copilot": "skills",
    "workbuddy": "skills",
    "codebuddy": "skills",
    "zcode": "skills",
    "qoder": "skills",
}
SKILL_APPS = tuple(SKILL_TARGET_SUBDIRS)
_LABEL_FALLBACK = {
    "claude": "Claude Code",
    "codex": "Codex",
    "gemini": "Gemini CLI",
    "grokbuild": "Grok Build",
    "opencode": "OpenCode",
    "hermes": "Hermes",
    "pi": "Pi",
    "mcode": "MiniMax Code",
    "kimi": "Kimi Code",
    "dsh": "DeepSeek Harness",
    "agy": "Antigravity CLI",
    "omp": "Oh My Pi",
    "copilot": "GitHub Copilot CLI",
    "workbuddy": "WorkBuddy",
    "codebuddy": "CodeBuddy CLI",
    "zcode": "ZCode",
    "qoder": "Qoder CLI",
}


def _slugify(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip("-._")
    return slug[:80] or "skill"


def _parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    meta: Dict[str, str] = {}
    body = text
    if text.startswith("---"):
        lines = text.splitlines()
        end = None
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                end = index
                break
        if end is not None:
            for line in lines[1:end]:
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                key = key.strip().lower()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                    value = value[1:-1]
                if key:
                    meta[key] = value
            body = "\n".join(lines[end + 1 :])
    return meta, body


def _parse_skill_md(skill_md: Path) -> Dict[str, str]:
    try:
        text = skill_md.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    meta, body = _parse_frontmatter(text)
    name = meta.get("name") or skill_md.parent.name
    description = meta.get("description") or ""
    if not description:
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            description = stripped[:300]
            break
    return {"name": str(name), "description": str(description)}


def _hash_tree(path: Path) -> str:
    digest = hashlib.sha256()
    root = Path(path)
    if not root.exists():
        return ""
    files: List[Tuple[str, Path]] = []
    for current, dirs, names in os.walk(root, followlinks=True):
        dirs[:] = sorted(d for d in dirs if d != ".git")
        for name in sorted(names):
            full = Path(current) / name
            try:
                rel = full.relative_to(root).as_posix()
            except ValueError:
                continue
            files.append((rel, full))
    for rel, full in sorted(files, key=lambda item: item[0]):
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        try:
            if full.is_symlink():
                target = full.resolve()
                if target.is_file():
                    digest.update(target.read_bytes())
                else:
                    digest.update(os.readlink(full).encode("utf-8"))
            elif full.is_file():
                digest.update(full.read_bytes())
        except (OSError, UnicodeDecodeError):
            continue
        digest.update(b"\0")
    return digest.hexdigest()


def _copy_tree(src: Path, dst: Path, _seen: Optional[Set[str]] = None) -> None:
    seen = _seen if _seen is not None else set()
    src_path = Path(src)
    dst_path = Path(dst)
    dst_path.mkdir(parents=True, exist_ok=True)
    try:
        real = str(src_path.resolve())
    except OSError:
        real = str(src_path)
    if real in seen:
        return
    seen.add(real)
    try:
        entries = sorted(src_path.iterdir(), key=lambda p: p.name)
    except OSError:
        return
    for entry in entries:
        if entry.name == ".git":
            continue
        target_path = dst_path / entry.name
        try:
            is_dir = entry.is_dir()
            is_file = entry.is_file()
        except OSError:
            continue
        if is_dir:
            _copy_tree(entry, target_path, seen)
        elif is_file:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(entry, target_path)
    seen.discard(real)


class SkillsCenterService:
    def __init__(
        self,
        store: Any,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        backup_root: Optional[Any] = None,
        vault: Any = None,
        fetcher: Optional[Callable[..., Tuple[int, bytes]]] = None,
    ) -> None:
        self.store = store
        self.home = Path(home) if home is not None else Path.home()
        self.platform = platform
        self.env = env
        self.vault = vault
        self.fetcher = fetcher or self._default_fetch
        db_dir = Path(store.db_path).parent
        self.backup_root = (
            Path(backup_root) if backup_root is not None else db_dir / "backups"
        )

    # -- settings --------------------------------------------------------

    def get_settings(self) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (SETTINGS_KEY,)
            ).fetchone()
        settings = dict(DEFAULT_SYNC_SETTINGS)
        if row is not None:
            try:
                stored = json.loads(row["value"] or "{}")
            except (TypeError, ValueError):
                stored = {}
            if isinstance(stored, dict):
                if stored.get("master_location") in ("center", "agents"):
                    settings["master_location"] = stored["master_location"]
                if stored.get("sync_method") in _SYNC_METHODS:
                    settings["sync_method"] = stored["sync_method"]
        return {
            **settings,
            "master_root": str(self.master_root(settings)),
            "backup_root": str(self.backup_root / "skill-backups"),
        }

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(updates, dict):
            raise ValueError("skills settings must be an object")
        unknown = set(updates) - set(DEFAULT_SYNC_SETTINGS)
        if unknown:
            raise ValueError(f"unknown skills settings: {', '.join(sorted(unknown))}")
        settings = dict(DEFAULT_SYNC_SETTINGS)
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (SETTINGS_KEY,)
            ).fetchone()
        if row is not None:
            try:
                stored = json.loads(row["value"] or "{}")
            except (TypeError, ValueError):
                stored = {}
            if isinstance(stored, dict):
                for key in DEFAULT_SYNC_SETTINGS:
                    if key in stored:
                        settings[key] = stored[key]
        if "master_location" in updates:
            if updates["master_location"] not in ("center", "agents"):
                raise ValueError("master_location must be center or agents")
            settings["master_location"] = updates["master_location"]
        if "sync_method" in updates:
            if updates["sync_method"] not in _SYNC_METHODS:
                raise ValueError("sync_method must be auto, symlink, or copy")
            settings["sync_method"] = updates["sync_method"]
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SETTINGS_KEY, json.dumps(settings, ensure_ascii=False)),
            )
            self.store._conn.commit()
        return self.get_settings()

    def master_root(self, settings: Optional[Dict[str, Any]] = None) -> Path:
        cfg = settings or self.get_settings()
        if cfg.get("master_location") == "agents":
            return self.home / ".agents" / "skills"
        return self.home / ".dearsoft-skills-center" / "skills"

    # -- app targets -----------------------------------------------------

    def _validate_app(self, app_id: Any) -> str:
        if not isinstance(app_id, str) or app_id not in SKILL_TARGET_SUBDIRS:
            raise ValueError(f"unsupported skills app: {app_id}")
        spec = APP_SPECS.get(app_id)
        if spec is not None and not spec.skills:
            raise ValueError(f"unsupported skills app: {app_id}")
        return app_id

    def app_skill_dir(self, app_id: str) -> Path:
        self._validate_app(app_id)
        base = resolve_app_config_dir(
            app_id,
            home=self.home,
            platform=self.platform,
            env=self.env,
        )
        return base / SKILL_TARGET_SUBDIRS[app_id]

    def targets(self) -> List[Dict[str, Any]]:
        result = []
        for app_id in SKILL_APPS:
            path = self.app_skill_dir(app_id)
            spec = APP_SPECS.get(app_id)
            result.append(
                {
                    "app_id": app_id,
                    "label": (spec.label if spec is not None else _LABEL_FALLBACK.get(app_id, app_id)),
                    "path": str(path),
                    "exists": path.exists(),
                }
            )
        return result

    # -- rows ------------------------------------------------------------

    @staticmethod
    def _row_to_skill(row: Any) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "dir_name": row["dir_name"],
            "source_repo": row["source_repo"],
            "source_path": row["source_path"],
            "content_hash": row["content_hash"],
            "description": row["description"] or "",
            "master_path": row["master_path"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _skill_row(self, skill_id: str) -> Any:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM skills_center WHERE id=?", (skill_id,)
            ).fetchone()
        if row is None:
            raise KeyError("skill_not_found")
        return row

    def get_skill(self, skill_id: str, *, include_bindings: bool = True) -> Dict[str, Any]:
        row = self._skill_row(skill_id)
        skill = self._row_to_skill(row)
        if include_bindings:
            skill["bindings"] = self.get_bindings(skill_id)
        return skill

    def _all_bindings(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM skill_app_bindings"
            ).fetchall()
        result: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for row in rows:
            result.setdefault(row["skill_id"], {})[row["app_id"]] = {
                "enabled": bool(row["enabled"]),
                "sync_method": row["sync_method"] or "auto",
                "last_sync_error": row["last_sync_error"],
            }
        return result

    def get_bindings(self, skill_id: str) -> Dict[str, Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT app_id, enabled, sync_method, last_sync_error "
                "FROM skill_app_bindings WHERE skill_id=?",
                (skill_id,),
            ).fetchall()
        found = {
            row["app_id"]: {
                "enabled": bool(row["enabled"]),
                "sync_method": row["sync_method"] or "auto",
                "last_sync_error": row["last_sync_error"],
            }
            for row in rows
        }
        return {
            app_id: found.get(
                app_id,
                {"enabled": False, "sync_method": "auto", "last_sync_error": None},
            )
            for app_id in SKILL_APPS
        }

    def set_bindings(
        self, skill_id: str, updates: Dict[str, Any]
    ) -> Dict[str, Dict[str, Any]]:
        self._skill_row(skill_id)
        if not isinstance(updates, dict):
            raise ValueError("bindings must be an object")
        cleaned: Dict[str, Tuple[bool, str]] = {}
        with self.store._lock:
            existing_rows = {
                row["app_id"]: row
                for row in self.store._conn.execute(
                    "SELECT app_id, enabled, sync_method FROM skill_app_bindings WHERE skill_id=?",
                    (skill_id,),
                ).fetchall()
            }
        for app_id, value in updates.items():
            self._validate_app(app_id)
            current = existing_rows.get(app_id)
            current_enabled = bool(current["enabled"]) if current else False
            current_method = (current["sync_method"] if current else "auto") or "auto"
            if isinstance(value, bool):
                cleaned[app_id] = (value, current_method)
            elif isinstance(value, dict):
                enabled = value.get("enabled", current_enabled)
                if not isinstance(enabled, bool):
                    raise ValueError("binding enabled must be a boolean")
                method = value.get("sync_method", current_method)
                if method not in _SYNC_METHODS:
                    raise ValueError("sync_method must be auto, symlink, or copy")
                cleaned[app_id] = (enabled, method)
            else:
                raise ValueError("binding value must be a boolean or object")
        with self.store._lock:
            for app_id, (enabled, method) in cleaned.items():
                self.store._conn.execute(
                    """INSERT INTO skill_app_bindings
                       (skill_id, app_id, enabled, sync_method, last_sync_error)
                       VALUES (?,?,?,?,NULL)
                       ON CONFLICT(skill_id, app_id) DO UPDATE SET
                           enabled=excluded.enabled,
                           sync_method=excluded.sync_method,
                           last_sync_error=NULL""",
                    (skill_id, app_id, 1 if enabled else 0, method),
                )
            self.store._conn.commit()
        return self.get_bindings(skill_id)

    def list_skills(
        self, *, query: Optional[str] = None, app_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM skills_center ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        bindings = self._all_bindings()
        result = []
        for row in rows:
            skill = self._row_to_skill(row)
            skill["bindings"] = {
                app: bindings.get(row["id"], {}).get(
                    app,
                    {"enabled": False, "sync_method": "auto", "last_sync_error": None},
                )
                for app in SKILL_APPS
            }
            if app_id and not skill["bindings"].get(app_id, {}).get("enabled"):
                continue
            if query:
                needle = str(query).strip().lower()
                if needle and needle not in skill["name"].lower() and needle not in skill["description"].lower():
                    continue
            result.append(skill)
        return result

    def _managed(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (MANAGED_KEY,)
            ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["value"] or "{}")
        except (TypeError, ValueError):
            value = {}
        if not isinstance(value, dict):
            return {}
        return {
            app_id: {
                name: dict(info)
                for name, info in mapping.items()
                if isinstance(name, str) and isinstance(info, dict)
            }
            for app_id, mapping in value.items()
            if isinstance(app_id, str) and isinstance(mapping, dict)
        }

    def _write_managed(self, managed: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (MANAGED_KEY, json.dumps(managed, ensure_ascii=False)),
            )
            self.store._conn.commit()

    # -- backups ---------------------------------------------------------

    def _create_backup(
        self, app_label: str, dir_name: str, source: Path, skill_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        if not source.exists() and not source.is_symlink():
            return None
        backup_id = "sb-" + secrets.token_hex(8)
        destination = self.backup_root / "skill-backups" / backup_id / app_label / dir_name
        if source.is_symlink():
            destination.parent.mkdir(parents=True, exist_ok=True)
            link_target = os.readlink(source)
            destination.write_text(f"symlink:{link_target}\n", encoding="utf-8")
        else:
            _copy_tree(source, destination)
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO skill_backups (id, skill_name, path, created_at) VALUES (?,?,?,?)",
                (backup_id, dir_name, str(destination), now),
            )
            self.store._conn.commit()
        return {
            "id": backup_id,
            "skill_name": dir_name,
            "path": str(destination),
            "created_at": now,
        }

    def list_backups(self) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM skill_backups ORDER BY created_at DESC, id DESC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            path = Path(item["path"])
            item["exists"] = path.exists() or path.is_symlink()
            parent = path.parent
            item["app_id"] = parent.name if parent and parent.name else ""
            item["dir_name"] = item["skill_name"]
            result.append(item)
        return result

    def restore_backup(self, backup_id: str) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM skill_backups WHERE id=?", (backup_id,)
            ).fetchone()
        if row is None:
            raise KeyError("skill_backup_not_found")
        source = Path(row["path"])
        if not source.exists():
            raise ValueError("skill_backup_missing")
        app_label = source.parent.name
        dir_name = source.name
        if app_label == "master":
            settings = self.get_settings()
            target = self.master_root(settings) / dir_name
        else:
            self._validate_app(app_label)
            target = self.app_skill_dir(app_label) / dir_name
        if target.exists() or target.is_symlink():
            self._create_backup(app_label, dir_name, target)
            if target.is_symlink() or target.is_file():
                target.unlink()
            else:
                shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = None
        if source.is_file():
            try:
                text = source.read_text(encoding="utf-8")
            except OSError:
                text = None
            if text and text.startswith("symlink:"):
                link_target = text[len("symlink:") :].strip()
                os.symlink(link_target, target, target_is_directory=True)
            else:
                shutil.copy2(source, target)
        else:
            _copy_tree(source, target)
        return {
            "ok": True,
            "backup_id": backup_id,
            "app_id": app_label,
            "dir_name": dir_name,
            "target": str(target),
        }

    # -- skill creation / import ----------------------------------------

    def _unique_dir_name(self, base: str) -> str:
        candidate = _slugify(base)
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT dir_name FROM skills_center WHERE dir_name LIKE ?",
                (candidate + "%",),
            ).fetchall()
        used = {row["dir_name"] for row in rows}
        if candidate not in used:
            return candidate
        index = 2
        while f"{candidate}-{index}" in used or (self.master_root() / f"{candidate}-{index}").exists():
            index += 1
        return f"{candidate}-{index}"

    def create_skill_from_dir(
        self,
        source_dir: Path,
        *,
        name: Optional[str] = None,
        source_repo: Optional[str] = None,
        source_path: Optional[str] = None,
        dir_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        source = Path(source_dir)
        if not (source / "SKILL.md").is_file():
            raise ValueError("skill_md_missing")
        parsed = _parse_skill_md(source / "SKILL.md")
        chosen_name = (name.strip() if isinstance(name, str) and name.strip() else parsed["name"])
        base_dir_name = dir_name or source.name or chosen_name
        master_root = self.master_root()
        master_root.mkdir(parents=True, exist_ok=True)
        final_dir = self._unique_dir_name(base_dir_name)
        master_path = master_root / final_dir
        _copy_tree(source, master_path)
        content_hash = _hash_tree(master_path)
        skill_id = "sk-" + secrets.token_hex(8)
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO skills_center
                   (id, name, dir_name, source_repo, source_path, content_hash,
                    description, master_path, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    skill_id,
                    chosen_name,
                    final_dir,
                    source_repo,
                    source_path or str(source),
                    content_hash,
                    parsed["description"],
                    str(master_path),
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        return self.get_skill(skill_id)

    def discover_local(self, app_id: Optional[str] = None) -> Dict[str, Any]:
        apps = [self._validate_app(app_id)] if app_id else list(SKILL_APPS)
        with self.store._lock:
            known = {
                row["dir_name"]
                for row in self.store._conn.execute(
                    "SELECT dir_name FROM skills_center"
                ).fetchall()
            }
        results: Dict[str, Any] = {}
        for app in apps:
            root = self.app_skill_dir(app)
            entries = []
            if root.exists():
                try:
                    children = sorted(root.iterdir(), key=lambda p: p.name)
                except OSError:
                    children = []
                for child in children:
                    try:
                        if not (child / "SKILL.md").is_file():
                            continue
                    except OSError:
                        continue
                    parsed = _parse_skill_md(child / "SKILL.md")
                    entries.append(
                        {
                            "app_id": app,
                            "name": parsed["name"],
                            "dir_name": child.name,
                            "path": str(child),
                            "description": parsed["description"],
                            "content_hash": _hash_tree(child),
                            "registered": child.name in known,
                            "is_symlink": child.is_symlink(),
                        }
                    )
            results[app] = {"app_id": app, "path": str(root), "skills": entries}
        return {"apps": results}

    def import_local(
        self, app_id: str, names: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        app = self._validate_app(app_id)
        discovered = self.discover_local(app)["apps"][app]["skills"]
        selected = set(names) if names else None
        created: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for item in discovered:
            if selected is not None and item["dir_name"] not in selected and item["name"] not in selected:
                continue
            if item["registered"]:
                skipped.append({"dir_name": item["dir_name"], "reason": "already_registered"})
                continue
            try:
                skill = self.create_skill_from_dir(
                    Path(item["path"]),
                    name=item["name"],
                    source_path=item["path"],
                    dir_name=item["dir_name"],
                )
            except ValueError as exc:
                skipped.append({"dir_name": item["dir_name"], "reason": str(exc)})
                continue
            self.set_bindings(skill["id"], {app: True})
            created.append(skill)
        sync = self.sync_app(app) if created else {"ok": True, "app_id": app, "results": {}}
        return {
            "ok": True,
            "app_id": app,
            "created": created,
            "skipped": skipped,
            "sync": sync,
        }

    # -- sync ------------------------------------------------------------

    def _effective_method(
        self, binding: Dict[str, Any], settings: Dict[str, Any]
    ) -> str:
        binding_method = binding.get("sync_method") or "auto"
        if binding_method in ("symlink", "copy"):
            return binding_method
        global_method = settings.get("sync_method") or "auto"
        if global_method in ("symlink", "copy"):
            return global_method
        return "symlink" if hasattr(os, "symlink") else "copy"

    def _update_sync_error(
        self, skill_id: str, app_id: str, error: Optional[str]
    ) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE skill_app_bindings SET last_sync_error=? "
                "WHERE skill_id=? AND app_id=?",
                (error, skill_id, app_id),
            )
            self.store._conn.commit()

    def _remove_target(self, target: Path) -> None:
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)

    def sync_app(self, app_id: str) -> Dict[str, Any]:
        app = self._validate_app(app_id)
        settings = self.get_settings()
        target_root = self.app_skill_dir(app)
        managed = self._managed()
        previous = dict(managed.get(app) or {})
        with self.store._lock:
            rows = self.store._conn.execute(
                """SELECT s.*, b.sync_method, b.enabled FROM skills_center s
                   JOIN skill_app_bindings b ON b.skill_id = s.id
                   WHERE b.app_id=? AND b.enabled=1
                   ORDER BY s.name COLLATE NOCASE""",
                (app,),
            ).fetchall()
        desired: Dict[str, Tuple[Dict[str, Any], str]] = {}
        for row in rows:
            skill = self._row_to_skill(row)
            binding = {"enabled": True, "sync_method": row["sync_method"] or "auto"}
            desired[skill["dir_name"]] = (skill, self._effective_method(binding, settings))
        results: Dict[str, Any] = {}
        managed_app: Dict[str, Dict[str, Any]] = {}
        for dir_name, (skill, method) in desired.items():
            target = target_root / dir_name
            master = Path(skill["master_path"] or (self.master_root(settings) / dir_name))
            try:
                if not master.exists():
                    raise ValueError("skill_master_missing")
                target_root.mkdir(parents=True, exist_ok=True)
                already_ok = False
                if target.is_symlink():
                    if os.path.realpath(target) == os.path.realpath(master) and method == "symlink":
                        already_ok = True
                    else:
                        target.unlink()
                elif target.exists():
                    if method == "copy" and target.is_dir() and _hash_tree(target) == skill["content_hash"]:
                        already_ok = True
                    else:
                        self._create_backup(app, dir_name, target, skill["id"])
                        self._remove_target(target)
                if not already_ok:
                    if method == "symlink":
                        try:
                            os.symlink(master, target, target_is_directory=True)
                        except OSError:
                            method = "copy"
                            _copy_tree(master, target)
                    else:
                        _copy_tree(master, target)
                managed_app[dir_name] = {
                    "skill_id": skill["id"],
                    "method": method,
                    "hash": skill["content_hash"],
                    "target": str(target),
                }
                self._update_sync_error(skill["id"], app, None)
                results[dir_name] = {"ok": True, "method": method, "target": str(target)}
            except Exception as exc:  # noqa: BLE001
                self._update_sync_error(skill["id"], app, str(exc))
                results[dir_name] = {"ok": False, "error": str(exc)}
                managed_app[dir_name] = {
                    "skill_id": skill["id"],
                    "method": method,
                    "hash": skill["content_hash"],
                    "target": str(target),
                }
        # Remove stale managed entries that are no longer enabled.
        for dir_name, info in previous.items():
            if dir_name in desired:
                continue
            target = target_root / dir_name
            try:
                if target.is_symlink():
                    target.unlink()
                    removed = True
                elif target.is_dir() and _hash_tree(target) == info.get("hash"):
                    shutil.rmtree(target)
                    removed = True
                elif target.exists():
                    removed = False
                else:
                    removed = True
                results[dir_name] = {"ok": True, "removed": removed, "stale": True}
            except OSError as exc:
                results[dir_name] = {"ok": False, "error": str(exc), "stale": True}
        managed[app] = managed_app
        self._write_managed(managed)
        return {
            "ok": all(item.get("ok", False) for item in results.values()),
            "app_id": app,
            "path": str(target_root),
            "results": results,
        }

    def _affected_apps(self, skill_id: str, dir_name: str) -> List[str]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT app_id FROM skill_app_bindings WHERE skill_id=? AND enabled=1",
                (skill_id,),
            ).fetchall()
        apps = [row["app_id"] for row in rows if row["app_id"] in SKILL_APPS]
        managed = self._managed()
        for app, mapping in managed.items():
            info = mapping.get(dir_name)
            if app in SKILL_APPS and info and info.get("skill_id") == skill_id and app not in apps:
                apps.append(app)
        return apps

    def sync_skill(self, skill_id: str) -> Dict[str, Any]:
        skill = self.get_skill(skill_id, include_bindings=False)
        affected = self._affected_apps(skill_id, skill["dir_name"])
        results = {app: self.sync_app(app) for app in affected}
        return {
            "ok": all(item.get("ok") for item in results.values()),
            "skill_id": skill_id,
            "results": results,
        }

    def resync_all(self) -> Dict[str, Any]:
        results = {app: self.sync_app(app) for app in SKILL_APPS}
        return {
            "ok": all(item.get("ok") for item in results.values()),
            "results": results,
        }

    # -- uninstall -------------------------------------------------------

    def uninstall_skill(self, skill_id: str) -> Dict[str, Any]:
        skill = self.get_skill(skill_id, include_bindings=False)
        dir_name = skill["dir_name"]
        backups: List[Dict[str, Any]] = []
        bindings = self.get_bindings(skill_id)
        enabled_apps = [
            app for app, info in bindings.items() if info.get("enabled")
        ]
        managed = self._managed()
        for app in enabled_apps:
            target = self.app_skill_dir(app) / dir_name
            if target.exists() or target.is_symlink():
                if target.is_symlink():
                    self._remove_target(target)
                else:
                    backup = self._create_backup(app, dir_name, target, skill_id)
                    if backup:
                        backups.append(backup)
                    self._remove_target(target)
        master = Path(skill["master_path"] or (self.master_root() / dir_name))
        if master.exists():
            backup = self._create_backup("master", dir_name, master, skill_id)
            if backup:
                backups.append(backup)
            _remove = master.is_symlink()
            if _remove:
                master.unlink()
            elif master.is_dir():
                shutil.rmtree(master)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM skill_app_bindings WHERE skill_id=?", (skill_id,)
            )
            self.store._conn.execute(
                "DELETE FROM skills_center WHERE id=?", (skill_id,)
            )
            self.store._conn.commit()
        for app, mapping in managed.items():
            if dir_name in mapping and mapping[dir_name].get("skill_id") == skill_id:
                mapping.pop(dir_name, None)
        self._write_managed(managed)
        return {
            "ok": True,
            "id": skill_id,
            "dir_name": dir_name,
            "backups": backups,
        }

    # -- discovery: repos / registry / zip / updates --------------------

    def _default_fetch(
        self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 15.0
    ) -> Tuple[int, bytes]:
        request_headers = {"User-Agent": "DearSoft-SkillSwitch"}
        if headers:
            request_headers.update(headers)
        if self.vault is not None and url.startswith(GITHUB_API):
            try:
                token = self.vault.get_secret("skills/github-token")
            except Exception:  # noqa: BLE001
                token = None
            if token:
                request_headers.setdefault("Authorization", f"Bearer {token}")
        request = urllib.request.Request(url, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:  # noqa: BLE001
                body = b""
            return int(exc.code), body
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(str(exc)) from exc

    def _fetch(
        self, url: str, headers: Optional[Dict[str, str]] = None
    ) -> Tuple[int, bytes]:
        try:
            result = self.fetcher(url, headers or {})
        except TypeError:
            result = self.fetcher(url)
        status, body = result
        if isinstance(body, str):
            body = body.encode("utf-8")
        return int(status), bytes(body or b"")

    def _fetch_json(
        self, url: str, headers: Optional[Dict[str, str]] = None
    ) -> Any:
        status, body = self._fetch(url, headers)
        if status < 200 or status >= 300:
            raise RuntimeError(f"http_{status}")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError("invalid_json_response") from exc

    @staticmethod
    def _normalize_repo(value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("repo is required")
        text = value.strip()
        if text.startswith("https://github.com/"):
            text = text[len("https://github.com/") :]
        elif text.startswith("http://github.com/"):
            text = text[len("http://github.com/") :]
        elif text.startswith("git@github.com:"):
            text = text[len("git@github.com:") :]
        text = text.rstrip("/")
        if text.endswith(".git"):
            text = text[:-4]
        parts = text.split("/")
        if len(parts) != 2:
            raise ValueError("repo must look like owner/name")
        owner, name = parts
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(
            r"[A-Za-z0-9_.-]+", name
        ):
            raise ValueError("repo must look like owner/name")
        if owner in (".", "..") or name in (".", ".."):
            raise ValueError("repo must look like owner/name")
        return f"{owner}/{name}"

    @staticmethod
    def _normalize_branch(value: Any, default: str = "main") -> str:
        if value in (None, ""):
            return default
        if not isinstance(value, str) or not value.strip() or len(value) > 120:
            raise ValueError("branch must be a non-empty string")
        branch = value.strip()
        if any(ch.isspace() for ch in branch) or ".." in branch:
            raise ValueError("branch is invalid")
        return branch

    @staticmethod
    def _normalize_subpath(value: Any) -> str:
        if value in (None, ""):
            return ""
        if not isinstance(value, str):
            raise ValueError("subpath must be a string")
        path = value.strip().replace("\\", "/").strip("/")
        if not path:
            return ""
        parts = path.split("/")
        if any(part in ("", ".", "..") for part in parts):
            raise ValueError("subpath is invalid")
        return path

    def _repo_to_dict(self, row: Any) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "repo": row["repo"],
            "branch": row["branch"],
            "subpath": row["subpath"] or "",
            "enabled": bool(row["enabled"]),
            "is_builtin": bool(row["is_builtin"]),
            "updated_at": row["updated_at"],
        }

    def _seed_builtin_repos(self) -> None:
        with self.store._lock:
            count = self.store._conn.execute(
                "SELECT COUNT(*) AS c FROM skill_repos"
            ).fetchone()["c"]
        if count:
            return
        now = time.time()
        with self.store._lock:
            for item in BUILTIN_REPOS:
                self.store._conn.execute(
                    """INSERT INTO skill_repos
                       (id, repo, branch, subpath, enabled, is_builtin, updated_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (
                        "repo-builtin-" + _slugify(item["repo"]),
                        item["repo"],
                        item["branch"],
                        item["subpath"],
                        1 if item["enabled"] else 0,
                        1,
                        now,
                    ),
                )
            self.store._conn.commit()

    def list_repos(self) -> List[Dict[str, Any]]:
        self._seed_builtin_repos()
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM skill_repos ORDER BY is_builtin DESC, repo COLLATE NOCASE"
            ).fetchall()
        return [self._repo_to_dict(row) for row in rows]

    def _repo_row(self, repo_id: str) -> Any:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM skill_repos WHERE id=?", (repo_id,)
            ).fetchone()
        if row is None:
            raise KeyError("skill_repo_not_found")
        return row

    def get_repo(self, repo_id: str) -> Dict[str, Any]:
        return self._repo_to_dict(self._repo_row(repo_id))

    def _repo_by_name(self, repo_name: str) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM skill_repos WHERE repo=? ORDER BY enabled DESC, is_builtin DESC LIMIT 1",
                (repo_name,),
            ).fetchone()
        return self._repo_to_dict(row) if row is not None else None

    def add_repo(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("repo must be an object")
        repo = self._normalize_repo(data.get("repo"))
        branch = self._normalize_branch(data.get("branch"))
        subpath = self._normalize_subpath(data.get("subpath"))
        enabled = data.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        repo_id = "repo-" + secrets.token_hex(8)
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO skill_repos
                   (id, repo, branch, subpath, enabled, is_builtin, updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (repo_id, repo, branch, subpath, 1 if enabled else 0, 0, now),
            )
            self.store._conn.commit()
        return self.get_repo(repo_id)

    def update_repo(self, repo_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        row = self._repo_row(repo_id)
        if not isinstance(data, dict):
            raise ValueError("repo update must be an object")
        current = self._repo_to_dict(row)
        repo = (
            self._normalize_repo(data["repo"])
            if "repo" in data
            else current["repo"]
        )
        branch = (
            self._normalize_branch(data["branch"])
            if "branch" in data
            else current["branch"]
        )
        subpath = (
            self._normalize_subpath(data["subpath"])
            if "subpath" in data
            else current["subpath"]
        )
        enabled = data.get("enabled", current["enabled"])
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE skill_repos SET repo=?, branch=?, subpath=?, enabled=?, updated_at=? WHERE id=?",
                (repo, branch, subpath, 1 if enabled else 0, time.time(), repo_id),
            )
            self.store._conn.commit()
        return self.get_repo(repo_id)

    def delete_repo(self, repo_id: str) -> Dict[str, Any]:
        row = self._repo_row(repo_id)
        if row["is_builtin"]:
            raise ValueError("builtin_repo_cannot_be_deleted")
        with self.store._lock:
            self.store._conn.execute("DELETE FROM skill_repos WHERE id=?", (repo_id,))
            self.store._conn.commit()
        return {"ok": True, "id": repo_id}

    def _repo_tree(self, repo: Dict[str, Any]) -> List[Dict[str, Any]]:
        branch = urllib.parse.quote(repo["branch"], safe="")
        url = f"{GITHUB_API}/repos/{repo['repo']}/git/trees/{branch}?recursive=1"
        data = self._fetch_json(
            url,
            {"Accept": "application/vnd.github+json", "User-Agent": "DearSoft-SkillSwitch"},
        )
        if not isinstance(data, dict) or not isinstance(data.get("tree"), list):
            raise RuntimeError("invalid_github_tree_response")
        return data["tree"]

    def discover_repo(self, repo_id: str) -> Dict[str, Any]:
        repo = self.get_repo(repo_id)
        tree = self._repo_tree(repo)
        subpath = repo.get("subpath") or ""
        skills: List[Dict[str, Any]] = []
        seen = set()
        for entry in tree:
            if not isinstance(entry, dict) or entry.get("type") != "blob":
                continue
            path = str(entry.get("path") or "").strip("/")
            if path == "SKILL.md":
                skill_dir = ""
            elif path.endswith("/SKILL.md"):
                skill_dir = path[: -len("/SKILL.md")]
            else:
                continue
            if subpath:
                if skill_dir != subpath and not skill_dir.startswith(subpath + "/"):
                    continue
            if skill_dir in seen:
                continue
            seen.add(skill_dir)
            name = (
                skill_dir.rsplit("/", 1)[-1]
                if skill_dir
                else repo["repo"].rsplit("/", 1)[-1]
            )
            skills.append(
                {
                    "name": name,
                    "path": skill_dir,
                    "dir_name": _slugify(name),
                    "repo_id": repo["id"],
                    "repo": repo["repo"],
                    "branch": repo["branch"],
                }
            )
            if len(skills) >= 500:
                break
        return {
            "ok": True,
            "repo_id": repo["id"],
            "repo": repo["repo"],
            "branch": repo["branch"],
            "subpath": subpath,
            "skills": skills,
            "count": len(skills),
        }

    @staticmethod
    def _hash_files(files: Dict[str, bytes]) -> str:
        digest = hashlib.sha256()
        for rel in sorted(files.keys()):
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0")
            digest.update(files[rel])
            digest.update(b"\0")
        return digest.hexdigest()

    def _remote_skill_files(
        self, repo: Dict[str, Any], skill_path: str
    ) -> Dict[str, bytes]:
        path = self._normalize_subpath(skill_path)
        prefix = (path + "/") if path else ""
        tree = self._repo_tree(repo)
        selected: List[Tuple[str, str, int]] = []
        has_md = False
        total_size = 0
        for entry in tree:
            if not isinstance(entry, dict) or entry.get("type") != "blob":
                continue
            full_path = str(entry.get("path") or "").strip("/")
            if not full_path:
                continue
            if path:
                if not full_path.startswith(prefix):
                    continue
                rel = full_path[len(prefix) :]
                if not rel:
                    continue
            else:
                if "/" in full_path:
                    continue
                rel = full_path
            rel_parts = rel.split("/")
            if any(part in ("", ".", "..") for part in rel_parts):
                continue
            if rel_parts[0] == ".git":
                continue
            size = int(entry.get("size") or 0)
            total_size += size
            selected.append((rel, full_path, size))
            if rel == "SKILL.md":
                has_md = True
        if not has_md:
            raise ValueError("skill_md_missing")
        if len(selected) > MAX_REPO_FILES:
            raise ValueError("repo_skill_too_many_files")
        if total_size > MAX_REPO_BYTES:
            raise ValueError("repo_skill_too_large")
        files: Dict[str, bytes] = {}
        branch = urllib.parse.quote(repo["branch"], safe="")
        for rel, full_path, _size in selected:
            url = (
                f"{GITHUB_RAW}/{repo['repo']}/{branch}/"
                + urllib.parse.quote(full_path, safe="/")
            )
            status, body = self._fetch(url, {"User-Agent": "DearSoft-SkillSwitch"})
            if status < 200 or status >= 300:
                raise RuntimeError(f"http_{status}")
            files[rel] = body
        return files

    @staticmethod
    def _write_files(root: Path, files: Dict[str, bytes]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            normalized = rel.replace("\\", "/")
            parts = normalized.split("/")
            if normalized.startswith("/") or any(
                part in ("", ".", "..") for part in parts
            ):
                raise ValueError("unsafe_skill_path")
            destination = root / normalized
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)

    def install_repo_skill(
        self, repo_id: str, skill_path: str, name: Optional[str] = None
    ) -> Dict[str, Any]:
        repo = self.get_repo(repo_id)
        files = self._remote_skill_files(repo, skill_path)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_files(root, files)
            parsed_meta, _body = _parse_frontmatter(
                files.get("SKILL.md", b"").decode("utf-8", errors="replace")
            )
            path_base = (
                str(skill_path or "").strip("/").rsplit("/", 1)[-1]
                if str(skill_path or "").strip("/")
                else repo["repo"].rsplit("/", 1)[-1]
            )
            explicit_name = name.strip() if isinstance(name, str) and name.strip() else ""
            chosen_name = explicit_name or parsed_meta.get("name") or path_base
            skill = self.create_skill_from_dir(
                root,
                name=chosen_name,
                source_repo=repo["repo"],
                source_path=str(skill_path or "").strip("/"),
                dir_name=path_base,
            )
        return {
            "ok": True,
            "repo_id": repo["id"],
            "path": str(skill_path or "").strip("/"),
            "skill": skill,
        }

    def install_all_repo(self, repo_id: str) -> Dict[str, Any]:
        discovered = self.discover_repo(repo_id)
        created: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        for item in discovered["skills"][:100]:
            try:
                result = self.install_repo_skill(repo_id, item["path"])
                created.append(result["skill"])
            except Exception as exc:  # noqa: BLE001
                errors.append({"path": item["path"], "error": str(exc)})
        return {
            "ok": not errors,
            "repo_id": repo_id,
            "created": created,
            "count": len(created),
            "errors": errors,
        }

    def search_registry(self, query: str = "") -> Dict[str, Any]:
        url = SKILLS_SH_SEARCH_URL
        if query:
            url += "?q=" + urllib.parse.quote(str(query))
        status, body = self._fetch(
            url, {"Accept": "application/json", "User-Agent": "DearSoft-SkillSwitch"}
        )
        if status < 200 or status >= 300:
            raise RuntimeError(f"http_{status}")
        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError("invalid_registry_response") from exc
        if isinstance(data, dict):
            items = (
                data.get("skills")
                or data.get("results")
                or data.get("data")
                or []
            )
        elif isinstance(data, list):
            items = data
        else:
            items = []
        results: List[Dict[str, Any]] = []
        for item in items[:50]:
            if isinstance(item, str):
                results.append({"name": item, "description": "", "url": "", "repo": ""})
            elif isinstance(item, dict):
                results.append(
                    {
                        "name": str(item.get("name") or item.get("slug") or ""),
                        "description": str(item.get("description") or ""),
                        "url": str(item.get("url") or item.get("html_url") or ""),
                        "repo": str(item.get("repo") or item.get("repository") or ""),
                        "installs": item.get("installs") or item.get("downloads"),
                    }
                )
        return {
            "ok": True,
            "query": str(query or ""),
            "source": "skills.sh",
            "results": results,
            "count": len(results),
        }

    def install_zip_bytes(
        self, data: bytes, filename: Optional[str] = None
    ) -> Dict[str, Any]:
        if not data:
            raise ValueError("zip_empty")
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise ValueError("invalid_zip") from exc
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError("zip_too_many_files")
        total_size = sum(info.file_size for info in infos)
        if total_size > MAX_ZIP_BYTES:
            raise ValueError("zip_too_large")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for info in infos:
                name = info.filename.replace("\\", "/")
                if not name or name.startswith("/"):
                    raise ValueError("unsafe_zip_path")
                parts = name.rstrip("/").split("/")
                if any(part in ("..",) for part in parts):
                    raise ValueError("unsafe_zip_path")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise ValueError("zip_symlink_not_allowed")
                destination = root / name
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source:
                    payload = source.read(MAX_ZIP_BYTES + 1)
                if len(payload) > MAX_ZIP_BYTES:
                    raise ValueError("zip_too_large")
                destination.write_bytes(payload)
        skill_dirs: List[Path] = []
        with tempfile.TemporaryDirectory() as extract_tmp:
            root = Path(extract_tmp)
            for info in infos:
                name = info.filename.replace("\\", "/")
                if not name or name.startswith("/"):
                    raise ValueError("unsafe_zip_path")
                parts = name.rstrip("/").split("/")
                if any(part == ".." for part in parts):
                    raise ValueError("unsafe_zip_path")
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    raise ValueError("zip_symlink_not_allowed")
                destination = root / name
                if info.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source:
                    destination.write_bytes(source.read())
            if (root / "SKILL.md").is_file():
                skill_dirs.append(root)
            else:
                for md in sorted(root.rglob("SKILL.md")):
                    if md.is_file():
                        skill_dirs.append(md.parent)
            if not skill_dirs:
                raise ValueError("skill_md_missing")
            created: List[Dict[str, Any]] = []
            errors: List[Dict[str, Any]] = []
            for skill_dir in skill_dirs[:50]:
                try:
                    skill = self.create_skill_from_dir(
                        skill_dir,
                        source_path=f"zip:{filename or 'upload'}",
                        dir_name=(
                            skill_dir.name
                            if skill_dir != root
                            else Path(filename or "skill.zip").stem
                        ),
                    )
                    created.append(skill)
                except ValueError as exc:
                    errors.append({"path": str(skill_dir), "error": str(exc)})
        return {
            "ok": True,
            "filename": filename,
            "created": created,
            "count": len(created),
            "errors": errors,
        }

    def install_zip_base64(
        self, data: str, filename: Optional[str] = None
    ) -> Dict[str, Any]:
        if not isinstance(data, str) or not data.strip():
            raise ValueError("zip_base64_required")
        text = data.strip()
        if text.startswith("data:") and "," in text:
            text = text.split(",", 1)[1]
        try:
            raw = base64.b64decode(text, validate=True)
        except Exception as exc:  # noqa: BLE001
            raise ValueError("invalid_zip_base64") from exc
        return self.install_zip_bytes(raw, filename=filename)

    def check_updates(self) -> Dict[str, Any]:
        results: List[Dict[str, Any]] = []
        skills = self.list_skills()
        for skill in skills:
            master = Path(skill["master_path"])
            actual_hash = _hash_tree(master) if master.exists() else ""
            entry: Dict[str, Any] = {
                "id": skill["id"],
                "name": skill["name"],
                "current_hash": skill["content_hash"],
                "actual_hash": actual_hash,
                "update_available": False,
                "reason": None,
                "error": None,
            }
            if master.exists() and actual_hash and actual_hash != skill["content_hash"]:
                entry["update_available"] = True
                entry["reason"] = "master_modified"
            elif skill.get("source_repo"):
                repo = self._repo_by_name(skill["source_repo"])
                if repo is None:
                    entry["error"] = "repo_not_found"
                else:
                    try:
                        files = self._remote_skill_files(
                            repo, skill.get("source_path") or ""
                        )
                        remote_hash = self._hash_files(files)
                    except Exception as exc:  # noqa: BLE001
                        entry["error"] = str(exc)
                    else:
                        entry["remote_hash"] = remote_hash
                        if remote_hash != skill["content_hash"]:
                            entry["update_available"] = True
                            entry["reason"] = "repo_changed"
            results.append(entry)
        return {
            "ok": True,
            "updates": results,
            "update_count": sum(1 for item in results if item["update_available"]),
        }

    def update_skill(self, skill_id: str) -> Dict[str, Any]:
        skill = self.get_skill(skill_id, include_bindings=False)
        dir_name = skill["dir_name"]
        master = Path(skill["master_path"] or (self.master_root() / dir_name))
        if skill.get("source_repo"):
            repo = self._repo_by_name(skill["source_repo"])
            if repo is None:
                raise ValueError("repo_not_found")
            files = self._remote_skill_files(repo, skill.get("source_path") or "")
            if master.exists():
                self._create_backup("master", dir_name, master, skill_id)
                self._remove_target(master)
            self._write_files(master, files)
            content_hash = _hash_tree(master)
            parsed = _parse_skill_md(master / "SKILL.md")
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE skills_center SET content_hash=?, name=?, description=?, updated_at=? WHERE id=?",
                    (
                        content_hash,
                        skill["name"] or parsed["name"],
                        parsed["description"] or skill["description"],
                        time.time(),
                        skill_id,
                    ),
                )
                self.store._conn.commit()
            sync = self.sync_skill(skill_id)
            return {
                "ok": True,
                "updated": True,
                "reason": "repo_updated",
                "skill": self.get_skill(skill_id),
                "sync": sync,
            }
        if master.exists():
            actual = _hash_tree(master)
            if actual and actual != skill["content_hash"]:
                with self.store._lock:
                    self.store._conn.execute(
                        "UPDATE skills_center SET content_hash=?, updated_at=? WHERE id=?",
                        (actual, time.time(), skill_id),
                    )
                    self.store._conn.commit()
                return {
                    "ok": True,
                    "updated": True,
                    "reason": "master_hash_refreshed",
                    "skill": self.get_skill(skill_id),
                }
            return {
                "ok": True,
                "updated": False,
                "reason": "up_to_date",
                "skill": self.get_skill(skill_id),
            }
        return {
            "ok": True,
            "updated": False,
            "reason": "master_missing",
            "skill": self.get_skill(skill_id),
        }

    def update_all(self) -> Dict[str, Any]:
        checked = self.check_updates()
        updated: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        for item in checked["updates"]:
            if not item.get("update_available"):
                continue
            try:
                result = self.update_skill(item["id"])
                updated.append({"id": item["id"], "result": result})
            except Exception as exc:  # noqa: BLE001
                errors.append({"id": item["id"], "error": str(exc)})
        return {
            "ok": not errors,
            "checked": len(checked["updates"]),
            "updated": updated,
            "errors": errors,
        }


__all__ = [
    "DEFAULT_SYNC_SETTINGS",
    "SKILL_APPS",
    "SKILL_TARGET_SUBDIRS",
    "SkillsCenterService",
]
