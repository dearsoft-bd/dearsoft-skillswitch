from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.usage import UsageService  # noqa: E402
from dearsoft_skillsd.usage_routes import handle as usage_handle  # noqa: E402
from dearsoft_skillsd.usage_scan import UsageScanner  # noqa: E402


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def make_home(tmp_path: Path):
    claude_line = {
        "type": "assistant",
        "timestamp": "2026-01-02T03:04:05Z",
        "requestId": "req-1",
        "message": {
            "model": "claude-sonnet-4-5",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_input_tokens": 20,
                "cache_creation_input_tokens": 10,
            },
        },
    }
    claude_dup = dict(claude_line)
    claude_no_usage = {"type": "user", "message": {"role": "user", "content": "hi"}}
    write(
        tmp_path / ".claude" / "projects" / "proj-a" / "session1.jsonl",
        "\n".join(
            [
                "not json",
                json.dumps(claude_no_usage),
                json.dumps(claude_line),
                json.dumps(claude_dup),
            ]
        )
        + "\n",
    )
    codex_line = {
        "timestamp": "2026-01-02T04:00:00Z",
        "model": "gpt-5.2",
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": {"input_tokens": 99999, "output_tokens": 99999},
                "last_token_usage": {
                    "input_tokens": 1000,
                    "cached_input_tokens": 200,
                    "output_tokens": 300,
                },
            },
        },
    }
    write(
        tmp_path / ".codex" / "sessions" / "2026" / "rollout-1.jsonl",
        json.dumps(codex_line) + "\n" + "{broken\n",
    )
    write(
        tmp_path / ".local" / "share" / "opencode" / "storage" / "session" / "chat1.json",
        json.dumps(
            {
                "model": "gpt-4o",
                "usage": {"prompt_tokens": 50, "completion_tokens": 25},
                "created_at": 1767326400,
            }
        ),
    )
    write(
        tmp_path / ".gemini" / "tmp" / "chat-session.json",
        json.dumps(
            [
                {
                    "timestamp": "2026-01-02T05:00:00Z",
                    "model": "gemini-2.5-pro",
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "cached_tokens": 2,
                    },
                }
            ]
        ),
    )
    write(
        tmp_path / ".codex" / "sessions" / "2026" / "empty.jsonl",
        "",
    )


def make_service(tmp_path: Path):
    store = Store(tmp_path / "db.sqlite")
    service = UsageService(store, clock=lambda: 1767400000.0, home=tmp_path)
    return service, store


def test_sync_scans_claude_codex_opencode_gemini_and_dedupes(tmp_path):
    make_home(tmp_path)
    service, _store = make_service(tmp_path)
    result = service.sync()
    assert result["ok"] is True
    assert result["inserted"] == 4
    assert result["skipped_duplicates"] == 1
    assert result["scanned_sessions"] == 4
    assert result["scanned_files"] == 4
    assert result["sources"] == ["claude", "codex", "gemini", "opencode"]
    assert result["app_id"] is None

    logs = service.logs(range_name="all", limit=100)["logs"]
    by_app = {row["app_id"]: row for row in logs}
    claude = by_app["claude"]
    assert claude["source"] == "session"
    assert claude["provider_label"] == "Claude Code"
    assert claude["model"] == "claude-sonnet-4-5"
    assert claude["input_tokens"] == 100
    assert claude["output_tokens"] == 50
    assert claude["cache_read_tokens"] == 20
    assert claude["cache_write_tokens"] == 10
    assert claude["status_code"] == 200
    assert claude["request_id"].startswith("session:claude:")
    expected_ts = datetime.fromisoformat("2026-01-02T03:04:05+00:00").timestamp()
    assert abs(claude["ts"] - expected_ts) < 0.001
    assert claude["details"]["session_file"].endswith("session1.jsonl")

    codex = by_app["codex"]
    assert codex["model"] == "gpt-5.2"
    assert codex["input_tokens"] == 800
    assert codex["cache_read_tokens"] == 200
    assert codex["output_tokens"] == 300
    assert codex["provider_label"] == "Codex"

    opencode = by_app["opencode"]
    assert opencode["model"] == "gpt-4o"
    assert opencode["input_tokens"] == 50
    assert opencode["output_tokens"] == 25
    assert opencode["ts"] == 1767326400

    gemini = by_app["gemini"]
    assert gemini["model"] == "gemini-2.5-pro"
    assert gemini["input_tokens"] == 10
    assert gemini["output_tokens"] == 5
    assert gemini["cache_read_tokens"] == 2

    again = service.sync()
    assert again["inserted"] == 0
    assert again["skipped_duplicates"] == 5
    assert again["scanned_sessions"] == 0
    assert again["scanned_files"] == 4
    assert service.logs(range_name="all", limit=100)["total"] == 4


def test_sync_app_filter_new_events_and_unknown_app(tmp_path):
    make_home(tmp_path)
    service, store = make_service(tmp_path)
    assert service.sync()["inserted"] == 4

    claude_file = tmp_path / ".claude" / "projects" / "proj-a" / "session2.jsonl"
    write(
        claude_file,
        json.dumps(
            {
                "type": "assistant",
                "timestamp": 1767400000,
                "uuid": "u-2",
                "message": {
                    "model": "claude-opus-4-1",
                    "usage": {"input_tokens": 7, "output_tokens": 3},
                },
            }
        )
        + "\n",
    )
    only_claude = service.sync("claude")
    assert only_claude["app_id"] == "claude"
    assert only_claude["inserted"] == 1
    assert only_claude["sources"] == ["claude"]
    assert only_claude["scanned_files"] == 2
    assert service.logs(range_name="all", limit=100)["total"] == 5

    unknown = service.sync("unknown-app")
    assert unknown["ok"] is True
    assert unknown["inserted"] == 0
    assert unknown["sources"] == []

    with store._lock:
        row = store._conn.execute(
            "SELECT request_id, source, app_id FROM usage_events WHERE model='claude-opus-4-1'"
        ).fetchone()
    assert row["request_id"] == "session:claude:.claude/projects/proj-a/session2.jsonl:u-2"
    assert row["source"] == "session"
    assert row["app_id"] == "claude"


def test_scanner_custom_roots_skips_symlinks_and_bad_files(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = UsageService(store, clock=lambda: 1767400000.0, home=tmp_path)
    custom = tmp_path / "custom-sessions"
    write(
        custom / "s1.jsonl",
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-01-02T03:04:05Z",
                "requestId": "r1",
                "message": {
                    "model": "m1",
                    "usage": {"input_tokens": 5, "output_tokens": 6},
                },
            }
        )
        + "\n",
    )
    write(custom / "bad.jsonl", "{oops\n")
    write(custom / "notes.txt", "ignored")
    scanner = UsageScanner(store, service, home=tmp_path, roots={"claude": [custom]}, clock=lambda: 1767400000.0)
    result = scanner.scan("claude")
    assert result["inserted"] == 1
    assert result["scanned_files"] == 2
    assert result["scanned_sessions"] == 1
    assert service.logs(range_name="all")["logs"][0]["model"] == "m1"

    missing = UsageScanner(store, service, home=tmp_path, roots={"claude": [tmp_path / "nope"]})
    assert missing.scan("claude")["inserted"] == 0
    assert missing.scan("claude")["scanned_files"] == 0


def test_usage_sync_route_scans_daemon_home(tmp_path):
    make_home(tmp_path)
    store = Store(tmp_path / "db.sqlite")

    class FakeHandler:
        def __init__(self, body=None, authed=True):
            self.body = body if body is not None else {}
            self.authed = authed
            self.sent = []

        def _auth(self):
            if not self.authed:
                self._send(401, {"error": "missing_bearer"})
                return None
            return "sess"

        def _body(self):
            return self.body

        def _send(self, code, payload):
            self.sent.append((code, payload))

    class FakeDaemon:
        def __init__(self):
            self.store = store
            self.home = tmp_path
            self._usage_clock = lambda: 1767400000.0

    daemon = FakeDaemon()
    handler = FakeHandler(body={})
    assert usage_handle(daemon, handler, "POST", "/api/usage/sync") is True
    code, payload = handler.sent[-1]
    assert code == 200
    assert payload["inserted"] == 4
    assert payload["app_id"] is None

    handler2 = FakeHandler(body={})
    usage_handle(daemon, handler2, "POST", "/api/usage/sync")
    assert handler2.sent[-1][1]["inserted"] == 0
    assert handler2.sent[-1][1]["skipped_duplicates"] == 5
