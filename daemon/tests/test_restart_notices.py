from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_registry import APP_IDS  # noqa: E402
from dearsoft_skillsd.app_switching import restart_notice  # noqa: E402


def test_restart_notices_cover_all_apps():
    for app_id in APP_IDS:
        notice = restart_notice(app_id)
        assert isinstance(notice, str)
        assert notice
        assert "restart" in notice.lower()
    assert "Claude Desktop" in restart_notice("claude-desktop")
    assert "quit and reopen" in restart_notice("claude-desktop").lower()
    assert "Claude Code" in restart_notice("claude")
    assert "Codex" in restart_notice("codex")
    assert "Gemini" in restart_notice("gemini")
    assert "Grok Build" in restart_notice("grokbuild")
