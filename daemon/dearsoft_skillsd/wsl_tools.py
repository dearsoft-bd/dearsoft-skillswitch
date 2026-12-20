"""Windows WSL tool detection and management (M6k).

On Windows, detects installed WSL distributions and the CLI tools available
inside each distribution, and runs whitelisted npm install/upgrade/uninstall
actions via argv-only wsl.exe calls (no PowerShell, no user-supplied shell
text). On non-Windows platforms it reports ``not_windows``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from .tools_manager import TOOL_BY_ID, TOOL_SPECS

DISTRO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
BINARY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class WSLError(ValueError):
    pass


def _truncate(text: str, limit: int = 4000) -> str:
    value = str(text or "")
    return value if len(value) <= limit else value[:limit] + "\n…(truncated)"


class WSLService:
    def __init__(
        self,
        *,
        runner: Optional[Callable[[List[str], float], Tuple[int, str, str]]] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        self.platform = platform or sys.platform
        self.env = dict(os.environ if env is None else env)
        self.runner = runner or self._default_runner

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

    def wsl_executable(self) -> str:
        override = str(self.env.get("WSL_EXE") or "").strip()
        if override:
            return override
        path = self.env.get("PATH")
        found = shutil.which("wsl.exe", path=path) or shutil.which("wsl", path=path)
        return found or ""

    def _availability(self) -> Tuple[bool, str, str]:
        if self.platform != "win32":
            return False, "not_windows", ""
        executable = self.wsl_executable()
        if not executable:
            return False, "wsl_not_found", ""
        return True, "", executable

    def list_distros(self) -> Dict[str, Any]:
        available, reason, executable = self._availability()
        if not available:
            return {
                "ok": True,
                "available": False,
                "reason": reason,
                "distros": [],
            }
        try:
            code, stdout, stderr = self.runner([executable, "-l", "-q"], 10.0)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "available": True,
                "reason": "wsl_list_failed",
                "detail": str(exc)[:200],
                "distros": [],
            }
        if int(code) != 0:
            return {
                "ok": False,
                "available": True,
                "reason": "wsl_list_failed",
                "detail": _truncate(stderr or stdout, 300),
                "distros": [],
            }
        distros: List[Dict[str, Any]] = []
        seen = set()
        for line in str(stdout or "").replace("\x00", "").splitlines():
            name = line.strip()
            if not name or name in seen or not DISTRO_RE.match(name):
                continue
            seen.add(name)
            distros.append({"name": name, "default": len(distros) == 0})
            if len(distros) >= 32:
                break
        return {
            "ok": True,
            "available": True,
            "reason": "",
            "distros": distros,
        }

    def _require_distro(self, distro: Any) -> Tuple[str, str]:
        available, reason, executable = self._availability()
        if not available:
            raise WSLError(reason)
        name = str(distro or "").strip()
        if not name or not DISTRO_RE.match(name):
            raise WSLError("invalid_distro")
        listing = self.list_distros()
        if not listing.get("ok"):
            raise WSLError(str(listing.get("reason") or "wsl_list_failed"))
        names = [item["name"] for item in listing.get("distros", [])]
        if name not in names:
            raise WSLError("unknown_distro")
        return name, executable

    @staticmethod
    def _detect_script() -> str:
        binaries = [
            spec["binary"]
            for spec in TOOL_SPECS
            if isinstance(spec.get("binary"), str) and BINARY_RE.match(spec["binary"])
        ]
        quoted = " ".join(binaries)
        return (
            "for b in "
            + quoted
            + '; do p=$(command -v "$b" 2>/dev/null || true); '
            'if [ -n "$p" ]; then printf "%s|%s\\n" "$b" "$p"; fi; done'
        )

    def distro_tools(self, distro: Any) -> Dict[str, Any]:
        name, executable = self._require_distro(distro)
        try:
            code, stdout, stderr = self.runner(
                [executable, "-d", name, "--", "sh", "-lc", self._detect_script()],
                20.0,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "distro": name,
                "error": "wsl_exec_failed",
                "detail": str(exc)[:200],
                "tools": [],
            }
        if int(code) != 0:
            return {
                "ok": False,
                "distro": name,
                "error": "wsl_exec_failed",
                "detail": _truncate(stderr or stdout, 300),
                "tools": [],
            }
        found: Dict[str, str] = {}
        for line in str(stdout or "").splitlines():
            if "|" not in line:
                continue
            binary, path = line.split("|", 1)
            binary = binary.strip()
            path = path.strip()
            if binary and path:
                found[binary] = path
        tools: List[Dict[str, Any]] = []
        installed_count = 0
        for spec in TOOL_SPECS:
            path = found.get(spec["binary"], "")
            installed = bool(path)
            if installed:
                installed_count += 1
            tools.append(
                {
                    "id": spec["id"],
                    "label": spec["label"],
                    "binary": spec["binary"],
                    "package": spec.get("package"),
                    "installed": installed,
                    "path": path,
                    "install_supported": bool(spec.get("package")),
                    "install_hint": (
                        f"npm install -g {spec['package']}"
                        if spec.get("package")
                        else f"Install {spec['label']} inside WSL with its official installer."
                    ),
                }
            )
        return {
            "ok": True,
            "distro": name,
            "installed_count": installed_count,
            "total": len(tools),
            "tools": tools,
        }

    def run_action(self, distro: Any, body: Any) -> Dict[str, Any]:
        name, executable = self._require_distro(distro)
        if not isinstance(body, dict):
            raise WSLError("request body must be an object")
        tool_id = body.get("tool_id")
        if not isinstance(tool_id, str) or tool_id not in TOOL_BY_ID:
            raise WSLError("unknown tool")
        action = body.get("action")
        if action not in ("install", "upgrade", "uninstall"):
            raise WSLError("action must be install, upgrade or uninstall")
        if body.get("confirm") is not True:
            raise WSLError("confirmation_required")
        spec = TOOL_BY_ID[tool_id]
        if action == "uninstall" and tool_id in ("node", "npm"):
            raise WSLError("uninstall_not_supported")
        package = spec.get("package")
        if not package:
            raise WSLError("install_not_supported")
        if action == "install":
            npm_args = ["npm", "install", "-g", package]
        elif action == "upgrade":
            npm_args = ["npm", "install", "-g", f"{package}@latest"]
        else:
            npm_args = ["npm", "uninstall", "-g", package]
        argv = [executable, "-d", name, "--"] + npm_args
        try:
            code, stdout, stderr = self.runner(argv, 120.0)
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "distro": name,
                "tool_id": tool_id,
                "action": action,
                "argv": argv,
                "returncode": None,
                "error": str(exc)[:200],
                "stdout": "",
                "stderr": "",
            }
        return {
            "ok": int(code) == 0,
            "distro": name,
            "tool_id": tool_id,
            "action": action,
            "argv": argv,
            "returncode": int(code),
            "stdout": _truncate(stdout),
            "stderr": _truncate(stderr),
        }


__all__ = ["WSLService", "WSLError", "DISTRO_RE"]
