"""CLI tool manager and environment conflict diagnostics (M5d).

Detects installed app CLIs on PATH, reports versions and duplicate binaries,
checks Node.js, runs whitelisted argv-only npm install/upgrade/uninstall
commands (requires explicit confirmation and no shell), and reports
environment variables that can override app configuration or leak secrets
with values masked.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

TOOL_SPECS: List[Dict[str, Any]] = [
    {"id": "claude", "label": "Claude Code", "binary": "claude", "package": "@anthropic-ai/claude-code"},
    {"id": "codex", "label": "Codex", "binary": "codex", "package": "@openai/codex"},
    {"id": "gemini", "label": "Gemini CLI", "binary": "gemini", "package": "@google/gemini-cli"},
    {"id": "grokbuild", "label": "Grok Build", "binary": "grok", "package": None},
    {"id": "opencode", "label": "OpenCode", "binary": "opencode", "package": "opencode-ai"},
    {"id": "openclaw", "label": "OpenClaw", "binary": "openclaw", "package": "openclaw"},
    {"id": "hermes", "label": "Hermes", "binary": "hermes", "package": None},
    {"id": "pi", "label": "Pi", "binary": "pi", "package": None},
    {"id": "mcode", "label": "MiniMax Code", "binary": "mcode", "package": None},
    {"id": "kimi", "label": "Kimi Code", "binary": "kimi", "package": None},
    {"id": "dsh", "label": "DeepSeek Harness", "binary": "dsh", "package": None},
    {"id": "agy", "label": "Antigravity CLI", "binary": "agy", "package": None},
    {"id": "omp", "label": "Oh My Pi", "binary": "omp", "package": None},
    {"id": "copilot", "label": "GitHub Copilot CLI", "binary": "copilot", "package": "@github/copilot"},
    {"id": "workbuddy", "label": "WorkBuddy", "binary": "workbuddy", "package": None},
    {"id": "codebuddy", "label": "CodeBuddy CLI", "binary": "codebuddy", "package": None},
    {"id": "zcode", "label": "ZCode", "binary": "zcode", "package": None},
    {"id": "qoder", "label": "Qoder CLI", "binary": "qoder", "package": None},
    {"id": "node", "label": "Node.js", "binary": "node", "package": None},
    {"id": "npm", "label": "npm", "binary": "npm", "package": None},
]
TOOL_BY_ID = {item["id"]: item for item in TOOL_SPECS}
MIN_NODE = (18, 0, 0)
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
SECRET_ENV_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)

ENV_RULES: List[Dict[str, Any]] = [
    {"variable": "ANTHROPIC_BASE_URL", "app": "claude", "impact": "Overrides the Claude Code API endpoint", "severity": "high", "secret": False},
    {"variable": "ANTHROPIC_AUTH_TOKEN", "app": "claude", "impact": "Overrides the Claude Code auth token", "severity": "high", "secret": True},
    {"variable": "ANTHROPIC_API_KEY", "app": "claude", "impact": "Overrides the Claude Code API key", "severity": "high", "secret": True},
    {"variable": "CLAUDE_CONFIG_DIR", "app": "claude", "impact": "Changes the Claude Code config directory", "severity": "medium", "secret": False},
    {"variable": "OPENAI_BASE_URL", "app": "codex", "impact": "Overrides the Codex OpenAI endpoint", "severity": "high", "secret": False},
    {"variable": "OPENAI_API_KEY", "app": "codex", "impact": "Overrides the Codex OpenAI API key", "severity": "high", "secret": True},
    {"variable": "CODEX_HOME", "app": "codex", "impact": "Changes the Codex config directory", "severity": "medium", "secret": False},
    {"variable": "GEMINI_API_KEY", "app": "gemini", "impact": "Overrides the Gemini API key", "severity": "high", "secret": True},
    {"variable": "GEMINI_BASE_URL", "app": "gemini", "impact": "Overrides the Gemini endpoint", "severity": "high", "secret": False},
    {"variable": "GOOGLE_GEMINI_BASE_URL", "app": "gemini", "impact": "Overrides the Gemini endpoint", "severity": "high", "secret": False},
    {"variable": "GROK_API_KEY", "app": "grokbuild", "impact": "Overrides the Grok Build API key", "severity": "high", "secret": True},
    {"variable": "OPENROUTER_API_KEY", "app": "opencode", "impact": "May override provider auth for OpenCode", "severity": "medium", "secret": True},
    {"variable": "HTTP_PROXY", "app": "network", "impact": "Routes outbound HTTP traffic through a proxy", "severity": "medium", "secret": False},
    {"variable": "HTTPS_PROXY", "app": "network", "impact": "Routes outbound HTTPS traffic through a proxy", "severity": "medium", "secret": False},
    {"variable": "ALL_PROXY", "app": "network", "impact": "Routes all outbound traffic through a proxy", "severity": "medium", "secret": False},
    {"variable": "NO_PROXY", "app": "network", "impact": "Bypasses the proxy for listed hosts", "severity": "low", "secret": False},
]
RULE_BY_VAR = {rule["variable"]: rule for rule in ENV_RULES}
PREFIX_PATTERNS = (
    ("ANTHROPIC_", "claude"),
    ("CLAUDE_", "claude"),
    ("OPENAI_", "codex"),
    ("CODEX_", "codex"),
    ("GEMINI_", "gemini"),
    ("GROK_", "grokbuild"),
)


class ToolsError(ValueError):
    pass


def _mask_secret(value: str) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 6:
        return "••••"
    return text[:3] + "…" + text[-2:]


def _parse_version(text: str) -> Optional[Tuple[int, int, int]]:
    match = VERSION_RE.search(text or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


class ToolsService:
    def __init__(
        self,
        *,
        runner: Optional[Callable[[List[str], float], Tuple[int, str, str]]] = None,
        which: Optional[Callable[[str], Optional[str]]] = None,
        path_scan: Optional[Callable[[str], List[str]]] = None,
        env: Optional[Dict[str, str]] = None,
        clock: Any = None,
    ) -> None:
        self.env = dict(env) if env is not None else dict(os.environ)
        self.runner = runner or self._default_runner
        self.which = which or self._default_which
        self.path_scan = path_scan or self._default_path_scan
        self.clock = clock

    def _default_which(self, binary: str) -> Optional[str]:
        return shutil.which(binary, path=self.env.get("PATH"))

    def _default_path_scan(self, binary: str) -> List[str]:
        found: List[str] = []
        path = self.env.get("PATH", "")
        for directory in path.split(os.pathsep):
            if not directory:
                continue
            candidate = Path(directory) / binary
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    value = os.path.abspath(str(candidate))
                    if value not in found:
                        found.append(value)
            except OSError:
                continue
        return found

    def _default_runner(self, argv: List[str], timeout: float) -> Tuple[int, str, str]:
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=self.env,
                check=False,
            )
            return int(completed.returncode), completed.stdout or "", completed.stderr or ""
        except FileNotFoundError:
            return 127, "", "command not found"
        except subprocess.TimeoutExpired:
            return 124, "", "timeout"
        except OSError as exc:
            return 126, "", str(exc)

    def _run_version(self, binary_path: str, argv_tail: Optional[List[str]] = None) -> Tuple[str, bool]:
        argv = [binary_path] + (argv_tail if argv_tail is not None else ["--version"])
        try:
            code, stdout, stderr = self.runner(argv, 5.0)
        except Exception:  # noqa: BLE001
            return "", False
        if int(code) != 0:
            output = (stdout or stderr or "").strip()
            return output.splitlines()[0][:120] if output else "", False
        output = (stdout or stderr or "").strip()
        line = output.splitlines()[0].strip() if output else ""
        return line[:160], bool(line)

    def detect_tool(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        binary = spec["binary"]
        path = self.which(binary)
        installed = bool(path)
        version = ""
        version_ok = False
        if installed:
            version, version_ok = self._run_version(str(path))
        duplicates: List[str] = []
        try:
            scanned = self.path_scan(binary) or []
        except Exception:  # noqa: BLE001
            scanned = []
        seen = set()
        for item in scanned:
            if isinstance(item, str) and item and item not in seen:
                seen.add(item)
                duplicates.append(item)
        if path and str(path) not in seen:
            duplicates.insert(0, str(path))
        duplicate_warning = len(duplicates) > 1
        return {
            "id": spec["id"],
            "label": spec["label"],
            "binary": binary,
            "package": spec.get("package"),
            "installed": installed,
            "path": str(path) if path else "",
            "version": version,
            "version_ok": bool(version_ok),
            "duplicate_locations": duplicates,
            "duplicate_warning": duplicate_warning,
            "install_supported": bool(spec.get("package")),
            "install_hint": (
                f"npm install -g {spec['package']}"
                if spec.get("package")
                else f"Install {spec['label']} with its official installer."
            ),
        }

    def list_tools(self) -> Dict[str, Any]:
        tools = [self.detect_tool(spec) for spec in TOOL_SPECS]
        node = next((item for item in tools if item["id"] == "node"), None)
        node_ok = False
        if node and node["installed"]:
            parsed = _parse_version(node["version"])
            node_ok = bool(parsed and parsed >= MIN_NODE)
        node_report = {
            "installed": bool(node and node["installed"]),
            "path": node["path"] if node else "",
            "version": node["version"] if node else "",
            "ok": node_ok,
            "minimum": ".".join(str(part) for part in MIN_NODE),
        }
        installed_count = sum(1 for item in tools if item["installed"])
        return {
            "ok": True,
            "tools": tools,
            "node": node_report,
            "summary": {
                "total": len(tools),
                "installed": installed_count,
                "missing": len(tools) - installed_count,
                "duplicate_warnings": sum(1 for item in tools if item["duplicate_warning"]),
            },
        }

    def run_action(self, tool_id: Any, body: Any) -> Dict[str, Any]:
        if not isinstance(tool_id, str) or tool_id not in TOOL_BY_ID:
            raise ToolsError("unknown tool")
        spec = TOOL_BY_ID[tool_id]
        if not isinstance(body, dict):
            raise ToolsError("request body must be an object")
        action = body.get("action")
        if action not in ("install", "upgrade", "uninstall"):
            raise ToolsError("action must be install, upgrade or uninstall")
        if body.get("confirm") is not True:
            raise ToolsError("confirmation_required")
        package = spec.get("package")
        if not package:
            raise ToolsError("install_not_supported")
        npm_path = self.which("npm") if tool_id != "npm" else self.which("npm")
        if not npm_path:
            raise ToolsError("npm_not_found")
        if action == "install":
            argv = [str(npm_path), "install", "-g", package]
        elif action == "upgrade":
            argv = [str(npm_path), "install", "-g", f"{package}@latest"]
        else:
            if tool_id in ("node", "npm"):
                raise ToolsError("uninstall_not_supported")
            argv = [str(npm_path), "uninstall", "-g", package]
        try:
            code, stdout, stderr = self.runner(argv, 120.0)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "action": action,
                "tool_id": tool_id,
                "argv": argv,
                "returncode": 1,
                "error": f"runner_failed: {exc}",
                "stdout": "",
                "stderr": "",
            }
        code = int(code)
        return {
            "ok": code == 0,
            "action": action,
            "tool_id": tool_id,
            "argv": argv,
            "returncode": code,
            "stdout": (stdout or "")[:4000],
            "stderr": (stderr or "")[:4000],
        }

    # -- environment conflict diagnostics -------------------------------

    def env_report(self) -> Dict[str, Any]:
        entries: List[Dict[str, Any]] = []
        unset_commands: List[str] = []
        seen = set()
        for variable, raw_value in self.env.items():
            if variable not in RULE_BY_VAR:
                continue
            if raw_value is None or str(raw_value) == "":
                continue
            rule = RULE_BY_VAR[variable]
            secret = bool(rule["secret"]) or bool(SECRET_ENV_RE.search(variable))
            value = _mask_secret(raw_value) if secret else str(raw_value)[:300]
            entries.append(
                {
                    "variable": variable,
                    "app": rule["app"],
                    "impact": rule["impact"],
                    "severity": rule["severity"],
                    "secret": secret,
                    "value": value,
                    "masked": secret,
                }
            )
            seen.add(variable)
            unset_commands.append(f"unset {variable}")
        for variable, raw_value in self.env.items():
            if variable in seen or raw_value is None or str(raw_value) == "":
                continue
            for prefix, app_id in PREFIX_PATTERNS:
                if variable.startswith(prefix):
                    secret = bool(SECRET_ENV_RE.search(variable))
                    entries.append(
                        {
                            "variable": variable,
                            "app": app_id,
                            "impact": "May override app configuration or authentication",
                            "severity": "medium",
                            "secret": secret,
                            "value": _mask_secret(raw_value) if secret else str(raw_value)[:300],
                            "masked": secret,
                        }
                    )
                    seen.add(variable)
                    unset_commands.append(f"unset {variable}")
                    break
        entries.sort(key=lambda item: (item["app"], item["variable"]))
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for entry in entries:
            if entry["app"] == "network":
                continue
            groups.setdefault(entry["app"], []).append(entry)
        conflicts: List[Dict[str, Any]] = []
        for app_id, items in sorted(groups.items()):
            has_endpoint = any(
                "endpoint" in item["impact"].lower() or "base" in item["impact"].lower()
                or "config directory" in item["impact"].lower()
                for item in items
            )
            if len(items) > 1 or has_endpoint or any(item["severity"] == "high" for item in items):
                conflicts.append(
                    {
                        "id": f"env:{app_id}",
                        "app": app_id,
                        "severity": "high"
                        if any(item["severity"] == "high" for item in items)
                        else "medium",
                        "variables": [item["variable"] for item in items],
                        "message": (
                            f"Environment variables override {app_id} configuration "
                            f"({', '.join(item['variable'] for item in items)}). "
                            "App switches may not take effect until they are unset."
                        ),
                        "resolution": "; ".join(f"unset {item['variable']}" for item in items),
                    }
                )
        return {
            "ok": True,
            "entries": entries,
            "conflicts": conflicts,
            "conflict_count": len(conflicts),
            "unset_commands": unset_commands,
            "checked_count": len(entries),
        }


__all__ = ["ToolsError", "ToolsService", "TOOL_SPECS", "ENV_RULES", "MIN_NODE"]
