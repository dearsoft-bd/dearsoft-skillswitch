"""MCP server store, sync engine and import scanner (M3a).

Clean-room implementation of CC Switch's MCP matrix backend: server CRUD,
per-app bindings, templates, JSON/TOML config parsing, surgical sync into 8
app formats and unmanaged-server discovery/import.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .app_registry import resolve_app_config_dir
from .config_engine import (
    JsonEditError,
    SurgicalJsonDocument,
    TomlDocument,
    atomic_write_text,
    backup_first_write,
    loads_jsonc,
)
from .writers.yaml_lite import (
    YamlLiteError,
    parse_top_level_section,
    replace_top_level_section,
)

MCP_SYNC_APPS: Tuple[str, ...] = (
    "claude",
    "codex",
    "gemini",
    "grokbuild",
    "opencode",
    "hermes",
    "pi",
    "mcode",
)

MCP_APP_LABELS: Dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "gemini": "Gemini CLI",
    "grokbuild": "Grok Build",
    "opencode": "OpenCode",
    "hermes": "Hermes",
    "pi": "Pi",
    "mcode": "MiniMax Code",
}

MCP_TEMPLATES: List[Dict[str, Any]] = [
    {
        "id": "fetch",
        "name": "fetch",
        "title": "Fetch",
        "description": "Fetch web pages and convert them to markdown.",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
    },
    {
        "id": "time",
        "name": "time",
        "title": "Time",
        "description": "Time and timezone conversion tools.",
        "transport": "stdio",
        "command": "uvx",
        "args": ["mcp-server-time"],
    },
    {
        "id": "memory",
        "name": "memory",
        "title": "Memory",
        "description": "Knowledge graph based persistent memory server.",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-memory"],
    },
    {
        "id": "sequential-thinking",
        "name": "sequential-thinking",
        "title": "Sequential Thinking",
        "description": "Structured step-by-step reasoning helper.",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-sequential-thinking"],
    },
    {
        "id": "context7",
        "name": "context7",
        "title": "Context7",
        "description": "Up-to-date library documentation lookup.",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@upstash/context7-mcp"],
    },
]

MANAGED_KEY = "mcp.managed_configs"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SENSITIVE_EXACT = {
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
    "AUTHORIZATION",
    "X-API-KEY",
    "API-KEY",
}
_SENSITIVE_SUFFIXES = (
    "_API_KEY",
    "_AUTH_TOKEN",
    "_ACCESS_TOKEN",
    "_BEARER_TOKEN",
    "_SECRET",
    "_SECRET_ACCESS_KEY",
    "_PASSWORD",
    "_TOKEN",
)


def _is_sensitive_key(key: str) -> bool:
    upper = str(key or "").upper()
    if upper in _SENSITIVE_EXACT:
        return True
    if upper.startswith("X-") and upper.endswith("-API-KEY"):
        return True
    return any(upper.endswith(suffix) for suffix in _SENSITIVE_SUFFIXES)


def _clean_str(value: Any, field: str, *, max_len: int = 8000) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > max_len:
        raise ValueError(f"{field} is too long")
    return value


def _clean_str_map(
    value: Any, field: str
) -> Dict[str, str]:
    if value in (None, {}):
        return {}
    if not isinstance(value, dict) or len(value) > 100:
        raise ValueError(f"{field} must be an object of up to 100 entries")
    result: Dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key or len(key) > 128:
            raise ValueError(f"{field} keys must be non-empty strings")
        if key == "credential_ref":
            raise ValueError("credential_ref is managed by the server")
        if isinstance(item, (str, int, float)) and not isinstance(item, bool):
            result[key] = str(item)
        else:
            raise ValueError(f"{field}.{key} must be a string")
    return result


def _clean_args(value: Any) -> List[str]:
    if value in (None, []):
        return []
    if not isinstance(value, list) or len(value) > 100:
        raise ValueError("args must be a list of up to 100 strings")
    result: List[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("args entries must be strings")
        result.append(item)
    return result


def _clean_tags(value: Any) -> List[str]:
    if value in (None, []):
        return []
    if not isinstance(value, list) or len(value) > 50:
        raise ValueError("tags must be a list of up to 50 strings")
    result: List[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("tags entries must be non-empty strings")
        if item.strip() not in result:
            result.append(item.strip())
    return result


class McpService:
    def __init__(
        self,
        store: Any,
        *,
        vault: Any = None,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        backup_root: Optional[Any] = None,
    ) -> None:
        self.store = store
        self.vault = vault
        self.home = home
        self.platform = platform
        self.env = env
        db_dir = Path(store.db_path).parent
        self.backup_root = (
            Path(backup_root) if backup_root is not None else db_dir / "backups"
        )

    # -- row helpers -----------------------------------------------------

    def _row_to_server(
        self, row: Any, *, resolve_secrets: bool = False
    ) -> Dict[str, Any]:
        try:
            config = json.loads(row["config_json"] or "{}")
        except (TypeError, ValueError):
            config = {}
        if not isinstance(config, dict):
            config = {}
        env_public = dict(config.get("env") or {})
        headers_public = dict(config.get("headers") or {})
        env_secret_keys = list(config.get("env_secret_keys") or [])
        header_secret_keys = list(config.get("header_secret_keys") or [])
        if resolve_secrets:
            env_public = self._resolve_map(
                row["id"], "env", env_public, env_secret_keys
            )
            headers_public = self._resolve_map(
                row["id"], "headers", headers_public, header_secret_keys
            )
        return {
            "id": row["id"],
            "name": row["name"],
            "transport": row["transport"],
            "command": config.get("command") or "",
            "args": list(config.get("args") or []),
            "env": env_public,
            "env_secret_keys": env_secret_keys,
            "url": config.get("url") or "",
            "headers": headers_public,
            "header_secret_keys": header_secret_keys,
            "description": row["description"] or "",
            "tags": json.loads(row["tags_json"] or "[]")
            if _safe_json_list(row["tags_json"])
            else [],
            "homepage": row["homepage"] or "",
            "docs_url": row["docs_url"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _resolve_map(
        self,
        server_id: str,
        kind: str,
        public: Dict[str, str],
        secret_keys: List[str],
    ) -> Dict[str, str]:
        result = dict(public)
        if self.vault is not None:
            for key in secret_keys:
                try:
                    value = self.vault.get_secret(
                        self._secret_ref(server_id, kind, key)
                    )
                except Exception:  # noqa: BLE001
                    value = None
                if value is not None:
                    result[key] = value
        return result

    @staticmethod
    def _secret_ref(server_id: str, kind: str, key: str) -> str:
        return f"mcp/{server_id}/{kind}/{key}"

    def _store_map(
        self,
        server_id: str,
        kind: str,
        values: Dict[str, str],
        previous_secret_keys: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, str], List[str]]:
        public: Dict[str, str] = {}
        secret_keys: List[str] = []
        for key, value in values.items():
            if _is_sensitive_key(key):
                if self.vault is not None:
                    self.vault.set_secret(self._secret_ref(server_id, kind, key), value)
                secret_keys.append(key)
            else:
                public[key] = value
        if self.vault is not None:
            for old_key in previous_secret_keys or []:
                if old_key not in secret_keys:
                    try:
                        self.vault.delete_secret(self._secret_ref(server_id, kind, old_key))
                    except Exception:  # noqa: BLE001
                        pass
        return public, secret_keys

    def _validate_payload(
        self, data: Dict[str, Any], *, existing: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("MCP server must be an object")
        name = data.get("name", existing.get("name") if existing else None)
        if not isinstance(name, str) or not NAME_RE.fullmatch(name.strip()):
            raise ValueError(
                "name must be 1-64 characters (letters, digits, . _ -)"
            )
        name = name.strip()
        transport = data.get(
            "transport",
            existing.get("transport") if existing else None,
        )
        command = data.get(
            "command", existing.get("command") if existing else ""
        ) or ""
        url = data.get("url", existing.get("url") if existing else "") or ""
        if transport in (None, ""):
            transport = "http" if url else "stdio"
        if transport not in ("stdio", "http", "sse"):
            raise ValueError("transport must be stdio, http, or sse")
        command = _clean_str(command, "command", max_len=1000)
        url = _clean_str(url, "url", max_len=2000)
        if transport == "stdio":
            if not command.strip():
                raise ValueError("command is required for stdio MCP servers")
            if url.strip():
                raise ValueError("url is not allowed for stdio MCP servers")
        else:
            if not (url.startswith("http://") or url.startswith("https://")):
                raise ValueError("url must start with http:// or https://")
            if command.strip():
                raise ValueError("command is not allowed for remote MCP servers")
        args = _clean_args(data.get("args", existing.get("args") if existing else []))
        env = _clean_str_map(data.get("env", existing.get("env") if existing else {}), "env")
        headers = _clean_str_map(
            data.get("headers", existing.get("headers") if existing else {}),
            "headers",
        )
        description = _clean_str(
            data.get("description", existing.get("description") if existing else ""),
            "description",
            max_len=2000,
        )
        tags = _clean_tags(data.get("tags", existing.get("tags") if existing else []))
        homepage = _clean_str(
            data.get("homepage", existing.get("homepage") if existing else ""),
            "homepage",
            max_len=2000,
        )
        docs_url = _clean_str(
            data.get("docs_url", existing.get("docs_url") if existing else ""),
            "docs_url",
            max_len=2000,
        )
        return {
            "name": name,
            "transport": transport,
            "command": command.strip(),
            "args": args,
            "env": env,
            "url": url.strip(),
            "headers": headers,
            "description": description,
            "tags": tags,
            "homepage": homepage,
            "docs_url": docs_url,
        }

    # -- bindings --------------------------------------------------------

    def get_bindings(self, server_id: str) -> Dict[str, Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT app_id, enabled, sync_error FROM mcp_bindings WHERE server_id=?",
                (server_id,),
            ).fetchall()
        found = {
            row["app_id"]: {
                "enabled": bool(row["enabled"]),
                "sync_error": row["sync_error"],
            }
            for row in rows
        }
        return {
            app_id: found.get(app_id, {"enabled": False, "sync_error": None})
            for app_id in MCP_SYNC_APPS
        }

    def set_bindings(
        self, server_id: str, updates: Dict[str, Any]
    ) -> Dict[str, Dict[str, Any]]:
        if not isinstance(updates, dict):
            raise ValueError("bindings must be an object")
        self.get_server_row(server_id)
        for app_id, enabled in updates.items():
            if app_id not in MCP_SYNC_APPS:
                raise ValueError(f"unsupported MCP app: {app_id}")
            if not isinstance(enabled, bool):
                raise ValueError("binding enabled must be a boolean")
        with self.store._lock:
            for app_id, enabled in updates.items():
                self.store._conn.execute(
                    """INSERT INTO mcp_bindings (server_id, app_id, enabled, sync_error)
                       VALUES (?,?,?,?)
                       ON CONFLICT(server_id, app_id) DO UPDATE SET
                           enabled=excluded.enabled,
                           sync_error=NULL""",
                    (server_id, app_id, 1 if enabled else 0, None),
                )
            self.store._conn.commit()
        return self.get_bindings(server_id)

    def all_bindings(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT server_id, app_id, enabled, sync_error FROM mcp_bindings"
            ).fetchall()
        result: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for row in rows:
            result.setdefault(row["server_id"], {})[row["app_id"]] = {
                "enabled": bool(row["enabled"]),
                "sync_error": row["sync_error"],
            }
        return result

    # -- CRUD ------------------------------------------------------------

    def get_server_row(self, server_id: str) -> Any:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM mcp_servers WHERE id=?", (server_id,)
            ).fetchone()
        if row is None:
            raise KeyError("mcp_server_not_found")
        return row

    def get_server(
        self, server_id: str, *, include_bindings: bool = True
    ) -> Dict[str, Any]:
        row = self.get_server_row(server_id)
        server = self._row_to_server(row)
        if include_bindings:
            server["bindings"] = self.get_bindings(server_id)
        return server

    def list_servers(self, *, include_bindings: bool = True) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM mcp_servers ORDER BY name COLLATE NOCASE, id"
            ).fetchall()
        bindings = self.all_bindings() if include_bindings else {}
        result = []
        for row in rows:
            server = self._row_to_server(row)
            if include_bindings:
                server["bindings"] = {
                    app_id: bindings.get(row["id"], {}).get(
                        app_id, {"enabled": False, "sync_error": None}
                    )
                    for app_id in MCP_SYNC_APPS
                }
            result.append(server)
        return result

    def create_server(self, data: Dict[str, Any]) -> Dict[str, Any]:
        cleaned = self._validate_payload(data)
        server_id = "mcp-" + secrets.token_hex(8)
        now = time.time()
        env_public, env_secret_keys = self._store_map(
            server_id, "env", cleaned["env"]
        )
        headers_public, header_secret_keys = self._store_map(
            server_id, "headers", cleaned["headers"]
        )
        config = {
            "command": cleaned["command"],
            "args": cleaned["args"],
            "env": env_public,
            "env_secret_keys": env_secret_keys,
            "url": cleaned["url"],
            "headers": headers_public,
            "header_secret_keys": header_secret_keys,
        }
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO mcp_servers
                   (id, name, transport, config_json, description, tags_json,
                    homepage, docs_url, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    server_id,
                    cleaned["name"],
                    cleaned["transport"],
                    json.dumps(config, ensure_ascii=False),
                    cleaned["description"],
                    json.dumps(cleaned["tags"], ensure_ascii=False),
                    cleaned["homepage"],
                    cleaned["docs_url"],
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        return self.get_server(server_id)

    def update_server(self, server_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        row = self.get_server_row(server_id)
        existing = self._row_to_server(row, resolve_secrets=True)
        if not isinstance(data, dict):
            raise ValueError("MCP server update must be an object")
        data = dict(data)
        for field in ("env", "headers"):
            if field not in data or not isinstance(data[field], dict):
                continue
            provided = dict(data[field])
            existing_values = existing.get(field) or {}
            for key in existing.get(field + "_secret_keys") or []:
                if provided.get(key) in (None, ""):
                    provided[key] = existing_values.get(key, "")
            data[field] = provided
        merged = dict(existing)
        for key in (
            "name",
            "transport",
            "command",
            "args",
            "env",
            "url",
            "headers",
            "description",
            "tags",
            "homepage",
            "docs_url",
        ):
            if key in data:
                merged[key] = data[key]
        cleaned = self._validate_payload(merged, existing=existing)
        env_public, env_secret_keys = self._store_map(
            server_id,
            "env",
            cleaned["env"],
            existing.get("env_secret_keys"),
        )
        headers_public, header_secret_keys = self._store_map(
            server_id,
            "headers",
            cleaned["headers"],
            existing.get("header_secret_keys"),
        )
        config = {
            "command": cleaned["command"],
            "args": cleaned["args"],
            "env": env_public,
            "env_secret_keys": env_secret_keys,
            "url": cleaned["url"],
            "headers": headers_public,
            "header_secret_keys": header_secret_keys,
        }
        with self.store._lock:
            self.store._conn.execute(
                """UPDATE mcp_servers SET name=?, transport=?, config_json=?,
                   description=?, tags_json=?, homepage=?, docs_url=?, updated_at=?
                   WHERE id=?""",
                (
                    cleaned["name"],
                    cleaned["transport"],
                    json.dumps(config, ensure_ascii=False),
                    cleaned["description"],
                    json.dumps(cleaned["tags"], ensure_ascii=False),
                    cleaned["homepage"],
                    cleaned["docs_url"],
                    time.time(),
                    server_id,
                ),
            )
            self.store._conn.commit()
        return self.get_server(server_id)

    def delete_server(self, server_id: str) -> Dict[str, Any]:
        row = self.get_server_row(server_id)
        server = self._row_to_server(row)
        affected = self._affected_apps_for_server(server_id)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM mcp_bindings WHERE server_id=?", (server_id,)
            )
            self.store._conn.execute(
                "DELETE FROM mcp_servers WHERE id=?", (server_id,)
            )
            self.store._conn.commit()
        if self.vault is not None:
            for key in server.get("env_secret_keys") or []:
                self.vault.delete_secret(self._secret_ref(server_id, "env", key))
            for key in server.get("header_secret_keys") or []:
                self.vault.delete_secret(
                    self._secret_ref(server_id, "headers", key)
                )
        sync_results = {}
        for app_id in affected:
            sync_results[app_id] = self.sync_app(app_id)
        return {"id": server_id, "sync": sync_results}

    # -- config paths + document transforms -----------------------------

    def config_path(self, app_id: str) -> Path:
        if app_id not in MCP_SYNC_APPS:
            raise ValueError(f"unsupported MCP app: {app_id}")
        base = resolve_app_config_dir(
            app_id,
            home=self.home,
            platform=self.platform,
            env=self.env,
        )
        if app_id == "claude":
            return base.parent / ".claude.json"
        if app_id in ("codex", "grokbuild"):
            return base / "config.toml"
        if app_id == "gemini":
            return base / "settings.json"
        if app_id == "opencode":
            return base / "opencode.json"
        if app_id == "hermes":
            return base / "config.yaml"
        if app_id == "pi":
            return base / "mcp.json"
        if app_id == "mcode":
            return base / "mcp.json"
        raise ValueError(f"unsupported MCP app: {app_id}")

    @staticmethod
    def _render_standard_entry(server: Dict[str, Any]) -> Dict[str, Any]:
        transport = server.get("transport") or "stdio"
        if transport == "stdio":
            entry: Dict[str, Any] = {
                "command": server.get("command") or "",
                "args": list(server.get("args") or []),
            }
            env = server.get("env") or {}
            if env:
                entry["env"] = dict(env)
            return entry
        entry = {"type": transport, "url": server.get("url") or ""}
        headers = server.get("headers") or {}
        if headers:
            entry["headers"] = dict(headers)
        return entry

    @staticmethod
    def _render_opencode_entry(server: Dict[str, Any]) -> Dict[str, Any]:
        transport = server.get("transport") or "stdio"
        if transport == "stdio":
            command = [server.get("command") or ""] + list(
                server.get("args") or []
            )
            entry: Dict[str, Any] = {
                "type": "local",
                "command": command,
                "enabled": True,
            }
            env = server.get("env") or {}
            if env:
                entry["environment"] = dict(env)
            return entry
        entry = {
            "type": "remote",
            "url": server.get("url") or "",
            "enabled": True,
        }
        headers = server.get("headers") or {}
        if headers:
            entry["headers"] = dict(headers)
        return entry

    def _read_text(self, path: Path) -> Optional[str]:
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8")

    def _write_text(
        self, path: Path, original: Optional[str], new_text: str
    ) -> bool:
        if original == new_text:
            return False
        if path.exists():
            try:
                backup_first_write(path, self.backup_root)
            except Exception:  # noqa: BLE001
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, new_text, mode=0o600)
        return True

    @staticmethod
    def _update_json_map(
        original: Optional[str],
        top_key: str,
        desired: Dict[str, Dict[str, Any]],
        stale_names: List[str],
    ) -> str:
        text = original if original is not None and original.strip() else "{}"
        try:
            document = SurgicalJsonDocument.loads(text)
        except JsonEditError as exc:
            raise ValueError(f"invalid JSON config: {exc}") from exc
        existing = document.get([top_key])
        if existing is not None and not isinstance(existing, dict):
            raise ValueError(f"{top_key} must be a JSON object")
        existing_map = existing if isinstance(existing, dict) else {}
        for name in stale_names:
            if name in existing_map:
                document.delete([top_key, name])
        for name, entry in desired.items():
            if existing_map.get(name) != entry:
                document.set([top_key, name], entry)
        return document.render()

    @staticmethod
    def _toml_matches(
        doc: TomlDocument, section: str, entry: Dict[str, Any]
    ) -> bool:
        env = entry.get("env") or {}
        headers = entry.get("headers") or {}
        plain_keys = {
            key: value
            for key, value in entry.items()
            if key not in ("env", "headers")
        }
        if set(doc.keys(section)) != set(plain_keys.keys()):
            return False
        for key, value in plain_keys.items():
            if doc.get_value(section, key) != value:
                return False
        env_section = section + ".env"
        if env:
            if set(doc.keys(env_section)) != set(env.keys()):
                return False
            for key, value in env.items():
                if doc.get_value(env_section, key) != value:
                    return False
        elif doc.section_names().count(env_section):
            return False
        headers_section = section + ".headers"
        if headers:
            if set(doc.keys(headers_section)) != set(headers.keys()):
                return False
            for key, value in headers.items():
                if doc.get_value(headers_section, key) != value:
                    return False
        elif doc.section_names().count(headers_section):
            return False
        return True

    @staticmethod
    def _update_toml(
        original: Optional[str],
        desired: Dict[str, Dict[str, Any]],
        stale_names: List[str],
    ) -> str:
        doc = TomlDocument(original or "")
        for name in stale_names:
            base = f"mcp_servers.{name}"
            doc.remove_section(base + ".env")
            doc.remove_section(base + ".headers")
            doc.remove_section(base)
        for name, entry in desired.items():
            base = f"mcp_servers.{name}"
            exists = (
                base in doc.section_names()
                or base + ".env" in doc.section_names()
                or base + ".headers" in doc.section_names()
            )
            if exists:
                if McpService._toml_matches(doc, base, entry):
                    continue
                doc.remove_section(base + ".env")
                doc.remove_section(base + ".headers")
                doc.remove_section(base)
            plain = {
                key: value
                for key, value in entry.items()
                if key not in ("env", "headers")
            }
            for key, value in plain.items():
                doc.set_value(base, key, value)
            for key, value in (entry.get("env") or {}).items():
                doc.set_value(base + ".env", key, value)
            for key, value in (entry.get("headers") or {}).items():
                doc.set_value(base + ".headers", key, value)
        return doc.render()

    @staticmethod
    def _update_yaml(
        original: Optional[str],
        desired: Dict[str, Dict[str, Any]],
        stale_names: List[str],
    ) -> str:
        try:
            existing = parse_top_level_section(original, "mcp_servers")
        except YamlLiteError as exc:
            raise ValueError(f"invalid YAML config: {exc}") from exc
        if existing is not None and not isinstance(existing, dict):
            raise ValueError("mcp_servers must be a YAML mapping")
        merged = dict(existing or {})
        for name in stale_names:
            merged.pop(name, None)
        for name, entry in desired.items():
            merged[name] = entry
        if not merged and original is None:
            return original or ""
        try:
            return replace_top_level_section(original, "mcp_servers", merged)
        except YamlLiteError as exc:
            raise ValueError(f"invalid YAML config: {exc}") from exc

    # -- sync ------------------------------------------------------------

    def _managed(self) -> Dict[str, Dict[str, str]]:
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
            app_id: dict(mapping)
            for app_id, mapping in value.items()
            if isinstance(app_id, str) and isinstance(mapping, dict)
        }

    def _write_managed(self, managed: Dict[str, Dict[str, str]]) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (MANAGED_KEY, json.dumps(managed, ensure_ascii=False)),
            )
            self.store._conn.commit()

    def _desired_for_app(self, app_id: str) -> Dict[str, Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                """SELECT s.* FROM mcp_servers s
                   JOIN mcp_bindings b ON b.server_id = s.id
                   WHERE b.app_id = ? AND b.enabled = 1
                   ORDER BY s.name COLLATE NOCASE""",
                (app_id,),
            ).fetchall()
        desired: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            server = self._row_to_server(row, resolve_secrets=True)
            name = server["name"]
            if name in desired:
                raise ValueError(f"duplicate MCP server name: {name}")
            if app_id == "opencode":
                desired[name] = self._render_opencode_entry(server)
            else:
                desired[name] = self._render_standard_entry(server)
        return desired

    def _affected_apps_for_server(self, server_id: str) -> List[str]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT app_id FROM mcp_bindings WHERE server_id=? AND enabled=1",
                (server_id,),
            ).fetchall()
        apps = [row["app_id"] for row in rows if row["app_id"] in MCP_SYNC_APPS]
        managed = self._managed()
        for app_id, mapping in managed.items():
            if server_id in mapping and app_id in MCP_SYNC_APPS and app_id not in apps:
                apps.append(app_id)
        return apps

    def _update_sync_error(
        self, server_id: str, app_id: str, error: Optional[str]
    ) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE mcp_bindings SET sync_error=? WHERE server_id=? AND app_id=?",
                (error, server_id, app_id),
            )
            self.store._conn.commit()

    def sync_app(self, app_id: str) -> Dict[str, Any]:
        if app_id not in MCP_SYNC_APPS:
            raise ValueError(f"unsupported MCP app: {app_id}")
        path = self.config_path(app_id)
        managed = self._managed()
        previous = dict(managed.get(app_id) or {})
        desired_servers = self._desired_for_app(app_id)
        desired_names = set(desired_servers.keys())
        stale_names = [
            name for sid, name in previous.items() if name not in desired_names
        ]
        try:
            original = self._read_text(path)
            if original is None and not desired_servers and not stale_names:
                return {
                    "ok": True,
                    "app_id": app_id,
                    "path": str(path),
                    "written": False,
                    "servers": [],
                }
            if app_id in ("codex", "grokbuild"):
                new_text = self._update_toml(original, desired_servers, stale_names)
            elif app_id == "hermes":
                new_text = self._update_yaml(original, desired_servers, stale_names)
            elif app_id == "opencode":
                new_text = self._update_json_map(
                    original, "mcp", desired_servers, stale_names
                )
            else:
                new_text = self._update_json_map(
                    original, "mcpServers", desired_servers, stale_names
                )
            written = self._write_text(path, original, new_text)
            with self.store._lock:
                rows = self.store._conn.execute(
                    """SELECT s.id, s.name FROM mcp_servers s
                       JOIN mcp_bindings b ON b.server_id = s.id
                       WHERE b.app_id=? AND b.enabled=1""",
                    (app_id,),
                ).fetchall()
            managed[app_id] = {row["id"]: row["name"] for row in rows}
            self._write_managed(managed)
            for row in rows:
                self._update_sync_error(row["id"], app_id, None)
            return {
                "ok": True,
                "app_id": app_id,
                "path": str(path),
                "written": written,
                "servers": sorted(desired_names),
            }
        except Exception as exc:  # noqa: BLE001
            with self.store._lock:
                rows = self.store._conn.execute(
                    "SELECT server_id FROM mcp_bindings WHERE app_id=? AND enabled=1",
                    (app_id,),
                ).fetchall()
            for row in rows:
                self._update_sync_error(row["server_id"], app_id, str(exc))
            return {
                "ok": False,
                "app_id": app_id,
                "path": str(path),
                "error": str(exc),
            }

    def sync_server(self, server_id: str) -> Dict[str, Any]:
        self.get_server_row(server_id)
        affected = self._affected_apps_for_server(server_id)
        results = {app_id: self.sync_app(app_id) for app_id in affected}
        return {
            "ok": all(item.get("ok") for item in results.values()),
            "server_id": server_id,
            "results": results,
        }

    def sync_all(self) -> Dict[str, Any]:
        results = {app_id: self.sync_app(app_id) for app_id in MCP_SYNC_APPS}
        return {
            "ok": all(item.get("ok") for item in results.values()),
            "results": results,
        }

    # -- parse / templates / scan / import ------------------------------

    @staticmethod
    def parse_config(raw: Any) -> List[Dict[str, Any]]:
        if isinstance(raw, dict):
            text = json.dumps(raw)
            data: Any = raw
        elif isinstance(raw, str):
            text = raw.strip()
            if not text:
                raise ValueError("config is empty")
            data = None
            try:
                data = json.loads(text)
            except ValueError:
                data = None
            if data is None:
                try:
                    data = loads_jsonc(text)
                except Exception:  # noqa: BLE001
                    data = None
            if data is None:
                return McpService._parse_toml_servers(text)
        else:
            raise ValueError("config must be a JSON/TOML string or object")
        if not isinstance(data, dict):
            raise ValueError("config root must be an object")
        entries = data.get("mcpServers")
        if entries is None:
            entries = data.get("mcp")
        if entries is None:
            if "command" in data or "url" in data:
                entry = dict(data)
                name = str(entry.pop("name", "") or "server")
                return [McpService._canonical_from_entry(name, entry)]
            raise ValueError("config must contain mcpServers/mcp or a server object")
        if not isinstance(entries, dict):
            raise ValueError("mcpServers must be an object")
        result = []
        for name, entry in entries.items():
            if isinstance(entry, dict):
                result.append(McpService._canonical_from_entry(str(name), entry))
        return result

    @staticmethod
    def _parse_toml_servers(text: str) -> List[Dict[str, Any]]:
        doc = TomlDocument(text)
        names: List[str] = []
        for section in doc.section_names():
            if not section.startswith("mcp_servers."):
                continue
            rest = section[len("mcp_servers.") :]
            if "." in rest:
                continue
            if rest and rest not in names:
                names.append(rest)
        if not names:
            raise ValueError("no mcp_servers tables found in TOML")
        result = []
        for name in names:
            base = f"mcp_servers.{name}"
            entry: Dict[str, Any] = {}
            for key in doc.keys(base):
                value = doc.get_value(base, key)
                if value is not None:
                    entry[key] = value
            env = {
                key: doc.get_value(base + ".env", key)
                for key in doc.keys(base + ".env")
            }
            if env:
                entry["env"] = env
            headers = {
                key: doc.get_value(base + ".headers", key)
                for key in doc.keys(base + ".headers")
            }
            if headers:
                entry["headers"] = headers
            result.append(McpService._canonical_from_entry(name, entry))
        return result

    @staticmethod
    def _canonical_from_entry(name: str, entry: Dict[str, Any]) -> Dict[str, Any]:
        if entry.get("type") in ("local", "remote"):
            if entry["type"] == "local":
                command = entry.get("command")
                if isinstance(command, list):
                    cmd = str(command[0]) if command else ""
                    args = [str(item) for item in command[1:]]
                else:
                    cmd = str(command or "")
                    args = []
                env = entry.get("environment") or entry.get("env") or {}
                remote_url = ""
                headers = {}
                transport = "stdio"
            else:
                cmd = ""
                args = []
                env = {}
                remote_url = str(entry.get("url") or "")
                headers = entry.get("headers") or {}
                transport = "http"
        else:
            cmd = str(entry.get("command") or "")
            args = [str(item) for item in entry.get("args") or []]
            env = entry.get("env") or {}
            remote_url = str(entry.get("url") or "")
            headers = entry.get("headers") or {}
            transport = str(entry.get("type") or ("http" if remote_url else "stdio"))
            if transport not in ("stdio", "http", "sse"):
                transport = "stdio" if cmd else "http"
        return {
            "name": name,
            "transport": transport,
            "command": cmd,
            "args": args,
            "env": env if isinstance(env, dict) else {},
            "url": remote_url,
            "headers": headers if isinstance(headers, dict) else {},
            "description": str(entry.get("description") or ""),
            "tags": [],
            "homepage": "",
            "docs_url": "",
        }

    @staticmethod
    def _mask_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
        masked = dict(entry)
        for field in ("env", "headers"):
            values = masked.get(field)
            if not isinstance(values, dict):
                continue
            cleaned: Dict[str, str] = {}
            for key, value in values.items():
                cleaned[key] = "••••••" if _is_sensitive_key(str(key)) else value
            masked[field] = cleaned
        return masked

    def scan_app(
        self, app_id: str, *, include_secrets: bool = False
    ) -> Dict[str, Any]:
        if app_id not in MCP_SYNC_APPS:
            raise ValueError(f"unsupported MCP app: {app_id}")
        path = self.config_path(app_id)
        result: Dict[str, Any] = {
            "app_id": app_id,
            "label": MCP_APP_LABELS.get(app_id, app_id),
            "path": str(path),
            "managed": [],
            "unmanaged": [],
        }
        if not path.exists():
            return result
        try:
            original = path.read_text(encoding="utf-8")
            entries: Dict[str, Any] = {}
            if app_id in ("codex", "grokbuild"):
                try:
                    items = self._parse_toml_servers(original)
                except ValueError as exc:
                    if "no mcp_servers tables" in str(exc):
                        items = []
                    else:
                        raise
                for item in items:
                    entries[item["name"]] = item
            elif app_id == "hermes":
                section = parse_top_level_section(original, "mcp_servers") or {}
                if isinstance(section, dict):
                    entries = section
            else:
                data = loads_jsonc(original)
                if isinstance(data, dict):
                    entries = data.get("mcpServers") or data.get("mcp") or {}
                    if not isinstance(entries, dict):
                        entries = {}
        except Exception as exc:  # noqa: BLE001
            result["error"] = str(exc)
            return result
        managed = self._managed().get(app_id) or {}
        managed_names = set(managed.values())
        result["managed"] = sorted(managed_names)
        for name, entry in entries.items():
            if name in managed_names or not isinstance(entry, dict):
                continue
            canonical = self._canonical_from_entry(name, entry)
            result["unmanaged"].append(
                {
                    "name": name,
                    "config": canonical
                    if include_secrets
                    else self._mask_entry(canonical),
                }
            )
        return result

    def scan_all(self) -> Dict[str, Any]:
        return {"apps": [self.scan_app(app_id) for app_id in MCP_SYNC_APPS]}

    def import_from_app(
        self, app_id: str, names: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        scan = self.scan_app(app_id, include_secrets=True)
        if scan.get("error"):
            raise ValueError(scan["error"])
        selected = set(names) if names else None
        created = []
        skipped = []
        for item in scan.get("unmanaged") or []:
            name = item["name"]
            if selected is not None and name not in selected:
                continue
            config = item["config"]
            try:
                server = self.create_server(config)
                self.set_bindings(server["id"], {app_id: True})
                created.append(server)
            except ValueError as exc:
                skipped.append({"name": name, "reason": str(exc)})
        sync = self.sync_app(app_id)
        return {
            "ok": True,
            "app_id": app_id,
            "created": created,
            "skipped": skipped,
            "sync": sync,
        }

    @staticmethod
    def _default_probe(server: Dict[str, Any], timeout: float) -> Tuple[bool, str]:
        if server.get("transport") == "stdio":
            command = server.get("command") or ""
            path = shutil.which(command)
            if path:
                return True, f"command found: {path}"
            return False, "command not found in PATH"
        url = server.get("url") or ""
        request = urllib.request.Request(url, method="GET")
        for key, value in (server.get("headers") or {}).items():
            request.add_header(str(key), str(value))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return True, f"HTTP {response.status}"
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 405):
                return True, f"HTTP {exc.code}"
            return False, f"HTTP {exc.code}"
        except Exception as exc:  # noqa: BLE001
            return False, str(exc)

    def test_server(
        self,
        server_id: str,
        *,
        timeout: float = 3.0,
        probe: Optional[Callable[[Dict[str, Any], float], Tuple[bool, str]]] = None,
    ) -> Dict[str, Any]:
        row = self.get_server_row(server_id)
        server = self._row_to_server(row, resolve_secrets=True)
        probe = probe or self._default_probe
        try:
            ok, detail = probe(server, timeout)
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, str(exc)
        return {
            "ok": bool(ok),
            "id": server_id,
            "name": server["name"],
            "transport": server["transport"],
            "detail": detail,
        }


def _safe_json_list(raw: Any) -> bool:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return False
    return isinstance(value, list)


__all__ = [
    "MCP_APP_LABELS",
    "MCP_SYNC_APPS",
    "MCP_TEMPLATES",
    "McpService",
]
