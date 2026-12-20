"""Registry of the 19 AI tools managed by DearSoft SkillSwitch (M0-B).

Capability matrix mirrors CC Switch v4.0.53 `src/config/appSpecs.ts`:
claude, claude-desktop, codex, gemini, grokbuild, opencode, openclaw, hermes,
pi, mcode (MiniMax Code), kimi, dsh (DeepSeek Harness), agy (Antigravity CLI),
omp (Oh My Pi), copilot, workbuddy, codebuddy, zcode, qoder.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

APP_IDS: List[str] = [
    "claude",
    "claude-desktop",
    "codex",
    "gemini",
    "grokbuild",
    "opencode",
    "openclaw",
    "hermes",
    "pi",
    "mcode",
    "kimi",
    "dsh",
    "agy",
    "omp",
    "copilot",
    "workbuddy",
    "codebuddy",
    "zcode",
    "qoder",
]


@dataclass(frozen=True)
class AppSpec:
    id: str
    label: str
    config_dir: str  # "~/.xxx" template (resolved per platform by resolve_app_config_dir)
    # capability flags (CC Switch AppCaps naming adapted to snake_case)
    local_proxy: bool
    route_mode: bool
    aggregation: bool  # CC: stack
    additive: bool  # coexist app
    skills: bool
    mcp: bool
    prompts: bool
    plugins: bool
    managed_account: bool
    pi_family: bool
    editor_view: bool
    official_subscription: bool
    config_files: tuple[str, ...] = ()


APP_SPECS: Dict[str, AppSpec] = {
    "claude": AppSpec(
        id="claude", label="Claude Code", config_dir="~/.claude",
        local_proxy=True, route_mode=True, aggregation=True, additive=False,
        skills=True, mcp=True, prompts=True, plugins=True, managed_account=True,
        pi_family=False, editor_view=True, official_subscription=True,
        config_files=("settings.json",),
    ),
    "claude-desktop": AppSpec(
        id="claude-desktop", label="Claude Desktop", config_dir="~/.config/Claude-3p",
        local_proxy=False, route_mode=True, aggregation=True, additive=False,
        skills=False, mcp=False, prompts=False, plugins=False, managed_account=True,
        pi_family=False, editor_view=False, official_subscription=False,
        config_files=("claude_desktop_config.json",),
    ),
    "codex": AppSpec(
        id="codex", label="Codex", config_dir="~/.codex",
        local_proxy=True, route_mode=True, aggregation=True, additive=False,
        skills=True, mcp=True, prompts=True, plugins=True, managed_account=True,
        pi_family=False, editor_view=True, official_subscription=True,
        config_files=("config.toml",),
    ),
    "gemini": AppSpec(
        id="gemini", label="Gemini CLI", config_dir="~/.gemini",
        local_proxy=True, route_mode=True, aggregation=False, additive=False,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=True, official_subscription=True,
        config_files=(".env", "settings.json"),
    ),
    "grokbuild": AppSpec(
        id="grokbuild", label="Grok Build", config_dir="~/.grok",
        local_proxy=True, route_mode=True, aggregation=False, additive=False,
        skills=True, mcp=True, prompts=True, plugins=True, managed_account=True,
        pi_family=False, editor_view=True, official_subscription=True,
        config_files=("config.toml",),
    ),
    "opencode": AppSpec(
        id="opencode", label="OpenCode", config_dir="~/.config/opencode",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
        config_files=("opencode.json",),
    ),
    "openclaw": AppSpec(
        id="openclaw", label="OpenClaw", config_dir="~/.openclaw",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=False, mcp=False, prompts=False, plugins=True, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
        config_files=("openclaw.json",),
    ),
    "hermes": AppSpec(
        id="hermes", label="Hermes", config_dir="~/.hermes",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
        config_files=("config.yaml",),
    ),
    "pi": AppSpec(
        id="pi", label="Pi", config_dir="~/.pi/agent",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=True, managed_account=False,
        pi_family=True, editor_view=False, official_subscription=False,
        config_files=("models.json",),
    ),
    "mcode": AppSpec(
        id="mcode", label="MiniMax Code", config_dir="~/.minimax",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=True, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
        config_files=("config.yaml",),
    ),
    "kimi": AppSpec(
        id="kimi", label="Kimi Code", config_dir="~/.kimi-code",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
    ),
    "dsh": AppSpec(
        id="dsh", label="DeepSeek Harness", config_dir="~/.dsh",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
    ),
    "agy": AppSpec(
        id="agy", label="Antigravity CLI", config_dir="~/.gemini",
        local_proxy=True, route_mode=True, aggregation=True, additive=False,
        skills=True, mcp=True, prompts=True, plugins=True, managed_account=True,
        pi_family=False, editor_view=True, official_subscription=True,
    ),
    "omp": AppSpec(
        id="omp", label="Oh My Pi", config_dir="~/.omp/agent",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=True, editor_view=False, official_subscription=False,
        config_files=("models.json",),
    ),
    "copilot": AppSpec(
        id="copilot", label="GitHub Copilot CLI", config_dir="~/.copilot",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=True,
        pi_family=False, editor_view=False, official_subscription=False,
        config_files=("mcp-config.json",),
    ),
    "workbuddy": AppSpec(
        id="workbuddy", label="WorkBuddy", config_dir="~/.workbuddy",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=True,
        pi_family=False, editor_view=False, official_subscription=False,
    ),
    "codebuddy": AppSpec(
        id="codebuddy", label="CodeBuddy CLI", config_dir="~/.codebuddy",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=True,
        pi_family=False, editor_view=False, official_subscription=False,
    ),
    "zcode": AppSpec(
        id="zcode", label="ZCode", config_dir="~/.zcode",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
    ),
    "qoder": AppSpec(
        id="qoder", label="Qoder CLI", config_dir="~/.qoder",
        local_proxy=False, route_mode=False, aggregation=False, additive=True,
        skills=True, mcp=True, prompts=True, plugins=False, managed_account=False,
        pi_family=False, editor_view=False, official_subscription=False,
    ),
}

CAPABILITY_KEYS = (
    "local_proxy",
    "route_mode",
    "aggregation",
    "additive",
    "skills",
    "mcp",
    "prompts",
    "plugins",
    "managed_account",
    "pi_family",
    "editor_view",
    "official_subscription",
)


def get_app(app_id: str) -> Optional[AppSpec]:
    return APP_SPECS.get(app_id)


def list_apps() -> List[AppSpec]:
    return [APP_SPECS[app_id] for app_id in APP_IDS]


def resolve_app_config_dir(
    app_id: str,
    *,
    home: Optional[os.PathLike | str] = None,
    platform: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Path:
    """Expand an app's default config directory for the current platform/Home."""
    spec = APP_SPECS.get(app_id)
    if spec is None:
        raise KeyError(f"unknown app: {app_id}")
    home_path = Path(home) if home is not None else Path.home()
    plat = platform or sys.platform
    environ = env if env is not None else os.environ

    if app_id == "claude-desktop":
        if plat == "darwin":
            return home_path / "Library" / "Application Support" / "Claude-3p"
        if plat == "win32":
            base = Path(environ.get("LOCALAPPDATA") or (home_path / "AppData" / "Local"))
            return base / "Claude-3p"
        xdg = Path(environ.get("XDG_CONFIG_HOME") or (home_path / ".config"))
        return xdg / "Claude-3p"

    if app_id == "opencode" and plat == "win32":
        base = Path(environ.get("APPDATA") or (home_path / "AppData" / "Roaming"))
        return base / "opencode"

    if app_id == "qoder" and environ.get("QODER_EDITION") == "cn":
        return home_path / ".qoder-cn"

    if spec.config_dir.startswith("~/"):
        return home_path / spec.config_dir[2:]
    return Path(spec.config_dir)


def app_to_dict(
    app_id: str,
    *,
    home: Optional[os.PathLike | str] = None,
    platform: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    spec = APP_SPECS[app_id]
    resolved = resolve_app_config_dir(app_id, home=home, platform=platform, env=env)
    capabilities = {key: getattr(spec, key) for key in CAPABILITY_KEYS}
    return {
        "id": spec.id,
        "label": spec.label,
        "config_dir": str(resolved),
        "config_files": list(spec.config_files),
        "capabilities": capabilities,
    }


def apps_payload(
    *,
    home: Optional[os.PathLike | str] = None,
    platform: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    return [app_to_dict(app_id, home=home, platform=platform, env=env) for app_id in APP_IDS]
