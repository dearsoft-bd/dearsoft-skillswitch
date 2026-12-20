"""Plugins service: list/install/enable/disable plugins via app CLIs (M3h).

Runs official CLI binaries with argv arrays (no shell), supports an injectable
runner for tests, and normalizes CLI JSON output into a common plugin shape.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Callable, Dict, List, Optional

PLUGIN_APPS: Dict[str, Dict[str, Any]] = {
    "claude": {"label": "Claude Code", "binary": "claude", "base": ["plugin"]},
    "codex": {"label": "Codex", "binary": "codex", "base": ["plugin"]},
    "grokbuild": {"label": "Grok Build", "binary": "grok", "base": ["plugin"]},
    "openclaw": {"label": "OpenClaw", "binary": "openclaw", "base": ["plugins"]},
    "pi": {"label": "Pi", "binary": "pi", "base": ["plugin"]},
    "mcode": {"label": "MiniMax Code", "binary": "minimax", "base": ["plugin"]},
    "agy": {"label": "Antigravity CLI", "binary": "agy", "base": ["plugin"]},
}
PLUGIN_APP_IDS = tuple(PLUGIN_APPS)
PLUGIN_ACTIONS = ("install", "uninstall", "enable", "disable")


class PluginError(ValueError):
    pass


def _truncate(text: Any, limit: int = 4000) -> str:
    value = str(text if text is not None else "")
    if len(value) > limit:
        return value[: limit - 1] + "…"
    return value


def _default_runner(command: List[str], timeout: float) -> Dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
        return {
            "returncode": int(completed.returncode),
            "stdout": completed.stdout or "",
            "stderr": completed.stderr or "",
        }
    except FileNotFoundError:
        return {"returncode": 127, "stdout": "", "stderr": "cli_not_found", "error": "cli_not_found"}
    except subprocess.TimeoutExpired:
        return {"returncode": -1, "stdout": "", "stderr": "timeout", "error": "timeout"}
    except OSError as exc:
        return {"returncode": 126, "stdout": "", "stderr": str(exc), "error": str(exc)}


class PluginService:
    def __init__(
        self,
        *,
        runner: Optional[Callable[[List[str], float], Any]] = None,
        which: Optional[Callable[[str], Optional[str]]] = None,
        timeout: float = 60.0,
    ) -> None:
        self.runner = runner or _default_runner
        self.which = which or shutil.which
        self.timeout = float(timeout)

    # -- command helpers -------------------------------------------------

    def _app(self, app_id: Any) -> Dict[str, Any]:
        if not isinstance(app_id, str) or app_id not in PLUGIN_APPS:
            raise PluginError(f"unsupported plugin app: {app_id}")
        return PLUGIN_APPS[app_id]

    def validate_target(self, target: Any) -> str:
        if not isinstance(target, str):
            raise PluginError("target must be a string")
        value = target.strip()
        if not value or len(value) > 300:
            raise PluginError("target must be 1-300 characters")
        if value.startswith("-") or any(ord(ch) < 32 or ch == "\x7f" for ch in value):
            raise PluginError("target contains invalid characters")
        return value

    def build_list_command(self, app_id: str) -> List[str]:
        app = self._app(app_id)
        return [app["binary"]] + list(app["base"]) + ["list", "--json"]

    def build_action_command(self, app_id: str, action: str, target: str) -> List[str]:
        app = self._app(app_id)
        if action not in PLUGIN_ACTIONS:
            raise PluginError("action must be install, uninstall, enable, or disable")
        clean_target = self.validate_target(target)
        return [app["binary"]] + list(app["base"]) + [action, clean_target]

    def _call(self, command: List[str]) -> Dict[str, Any]:
        try:
            raw = self.runner(command, self.timeout)
        except FileNotFoundError:
            return {"returncode": 127, "stdout": "", "stderr": "cli_not_found", "error": "cli_not_found"}
        except Exception as exc:  # noqa: BLE001
            return {"returncode": 126, "stdout": "", "stderr": str(exc), "error": str(exc)}
        if isinstance(raw, dict):
            return {
                "returncode": int(raw.get("returncode", 0)),
                "stdout": raw.get("stdout") or "",
                "stderr": raw.get("stderr") or "",
                "error": raw.get("error"),
            }
        if isinstance(raw, (tuple, list)) and len(raw) >= 3:
            return {
                "returncode": int(raw[0]),
                "stdout": raw[1] or "",
                "stderr": raw[2] or "",
            }
        if hasattr(raw, "returncode"):
            return {
                "returncode": int(raw.returncode),
                "stdout": getattr(raw, "stdout", "") or "",
                "stderr": getattr(raw, "stderr", "") or "",
            }
        raise PluginError("runner returned unsupported result")

    # -- listing ---------------------------------------------------------

    @staticmethod
    def parse_plugins(stdout: Any, *, app_id: str) -> List[Dict[str, Any]]:
        text = str(stdout or "").strip()
        if not text:
            return []
        data: Any
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if data is None:
            # Fallback: one plugin per non-empty text line.
            entries = [line.strip() for line in text.splitlines() if line.strip()]
            return [
                {
                    "id": line,
                    "name": line,
                    "version": "",
                    "description": "",
                    "enabled": True,
                    "status": "enabled",
                    "app_id": app_id,
                }
                for line in entries[:500]
            ]
        if isinstance(data, dict):
            items = (
                data.get("plugins")
                or data.get("items")
                or data.get("data")
                or []
            )
        elif isinstance(data, list):
            items = data
        else:
            items = []
        result: List[Dict[str, Any]] = []
        for item in items[:500]:
            if isinstance(item, str):
                result.append(
                    {
                        "id": item,
                        "name": item,
                        "version": "",
                        "description": "",
                        "enabled": True,
                        "status": "enabled",
                        "app_id": app_id,
                    }
                )
                continue
            if not isinstance(item, dict):
                continue
            plugin_id = str(
                item.get("id")
                or item.get("name")
                or item.get("plugin")
                or item.get("slug")
                or ""
            ).strip()
            if not plugin_id:
                continue
            status = str(item.get("status") or "").lower()
            enabled = item.get("enabled")
            if isinstance(enabled, bool):
                enabled_value = enabled
            else:
                enabled_value = status in ("enabled", "active", "installed", "true", "")
            result.append(
                {
                    "id": plugin_id,
                    "name": str(item.get("name") or plugin_id),
                    "version": str(item.get("version") or ""),
                    "description": str(item.get("description") or ""),
                    "enabled": enabled_value,
                    "status": status or ("enabled" if enabled_value else "disabled"),
                    "source": str(item.get("source") or item.get("marketplace") or ""),
                    "app_id": app_id,
                }
            )
        return result

    def list_plugins(self, app_id: str, *, timeout: Optional[float] = None) -> Dict[str, Any]:
        app = self._app(app_id)
        command = self.build_list_command(app_id)
        result = self._call(command)
        if result.get("error") == "cli_not_found" or result.get("returncode") == 127:
            return {
                "ok": False,
                "app_id": app_id,
                "label": app["label"],
                "plugins": [],
                "error": "cli_not_found",
                "command": command,
            }
        if result["returncode"] != 0:
            return {
                "ok": False,
                "app_id": app_id,
                "label": app["label"],
                "plugins": [],
                "error": _truncate(result.get("stderr") or result.get("error") or "cli_failed", 500),
                "returncode": result["returncode"],
                "command": command,
            }
        try:
            plugins = self.parse_plugins(result.get("stdout"), app_id=app_id)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "app_id": app_id,
                "label": app["label"],
                "plugins": [],
                "error": f"invalid_plugin_list: {exc}",
                "command": command,
            }
        return {
            "ok": True,
            "app_id": app_id,
            "label": app["label"],
            "plugins": plugins,
            "command": command,
        }

    def list_all(self) -> Dict[str, Any]:
        apps: List[Dict[str, Any]] = []
        cli_info = self.cli_status()
        by_id = {item["app_id"]: item for item in cli_info}
        for app_id in PLUGIN_APP_IDS:
            listed = self.list_plugins(app_id)
            listed["cli_installed"] = bool(by_id.get(app_id, {}).get("installed"))
            apps.append(listed)
        return {"apps": apps, "cli": cli_info}

    def cli_status(self) -> List[Dict[str, Any]]:
        result = []
        for app_id, app in PLUGIN_APPS.items():
            try:
                path = self.which(app["binary"])
            except Exception:  # noqa: BLE001
                path = None
            result.append(
                {
                    "app_id": app_id,
                    "label": app["label"],
                    "binary": app["binary"],
                    "installed": bool(path),
                    "path": path or "",
                }
            )
        return result

    def app_info(self, app_id: str) -> Dict[str, Any]:
        app = self._app(app_id)
        try:
            path = self.which(app["binary"])
        except Exception:  # noqa: BLE001
            path = None
        return {
            "app_id": app_id,
            "label": app["label"],
            "binary": app["binary"],
            "installed": bool(path),
            "path": path or "",
        }

    # -- actions ---------------------------------------------------------

    def run_action(
        self, app_id: str, action: str, target: str, *, timeout: Optional[float] = None
    ) -> Dict[str, Any]:
        command = self.build_action_command(app_id, action, target)
        clean_target = command[-1]
        result = self._call(command)
        ok = result.get("returncode") == 0 and not result.get("error")
        return {
            "ok": ok,
            "app_id": app_id,
            "action": action,
            "target": clean_target,
            "returncode": result.get("returncode"),
            "stdout": _truncate(result.get("stdout")),
            "stderr": _truncate(result.get("stderr") or result.get("error") or ""),
            "error": result.get("error") if not ok else None,
        }


__all__ = [
    "PLUGIN_ACTIONS",
    "PLUGIN_APP_IDS",
    "PLUGIN_APPS",
    "PluginError",
    "PluginService",
]
