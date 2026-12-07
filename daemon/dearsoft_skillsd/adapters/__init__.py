"""Per-app config adapters: detect / backup / enforce / verify / rollback (Phase 2).

Each adapter conforms to ``BaseAdapter`` and is registered per target app. The
daemon's enforcer hook (``Daemon.set_enforcer``) dispatches to these.
"""

from __future__ import annotations

__all__ = ["base", "vscode", "claude", "codex", "gemini_agy", "copilot", "opencode", "hermes", "cc_switch"]