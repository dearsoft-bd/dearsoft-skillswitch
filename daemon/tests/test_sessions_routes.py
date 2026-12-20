from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.m3_routes import handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


class FakeHandler:
    def __init__(self, body=None, authed=True):
        self.body = body if body is not None else {}
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _body(self):
        return self.body

    def _send(self, code, payload):
        self.sent.append((code, payload))

    @property
    def last(self):
        return self.sent[-1]


class FakeDaemon:
    def __init__(self, store, home, tmp_path):
        self.store = store
        self.vault = None
        self.home = home
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


def write_jsonl(path: Path, records) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(item) for item in records) + "\n", encoding="utf-8"
    )


def make_daemon(tmp_path):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    write_jsonl(
        home / ".claude" / "projects" / "p" / "s1.jsonl",
        [
            {
                "type": "user",
                "sessionId": "claude-1",
                "cwd": "/tmp/proj",
                "timestamp": "2023-11-14T22:00:00Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "Route test question"}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2023-11-14T22:00:02Z",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Route test answer"}],
                },
            },
        ],
    )
    write_jsonl(
        home / ".hermes" / "sessions" / "h1.jsonl",
        [
            {"role": "user", "content": "Hermes route question", "ts": 1700000000},
            {"role": "assistant", "content": "Hermes answer", "ts": 1700000001},
        ],
    )
    store = Store(tmp_path / "db.sqlite")
    return FakeDaemon(store, home, tmp_path)


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_sessions_routes_list_detail_export_search_and_resume(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/sessions", authed=False)
    assert code == 401

    code, payload = call(daemon, "GET", "/api/sessions")
    assert code == 200
    assert payload["total"] == 2
    assert payload["counts"]["claude"] == 1
    assert payload["counts"]["hermes"] == 1
    assert len(payload["apps"]) == 10
    assert len(payload["locations"]) == 10
    assert payload["index"]["enabled"] is True
    assert payload["groups"]

    code, payload = call(daemon, "GET", "/api/sessions?app=claude&group=project")
    assert code == 200
    assert payload["total"] == 1
    assert payload["sessions"][0]["native_id"] == "claude-1"
    assert payload["groups"][0]["key"] == "/tmp/proj"

    code, payload = call(daemon, "GET", "/api/sessions?app=nope")
    assert code == 400
    assert "error" in payload

    code, payload = call(daemon, "GET", "/api/sessions?query=hermes")
    assert code == 200
    assert payload["total"] == 1
    assert payload["sessions"][0]["title"] == "Hermes route question"

    code, payload = call(daemon, "GET", "/api/sessions/locations")
    assert code == 200
    assert len(payload["locations"]) == 10

    code, payload = call(daemon, "GET", "/api/sessions/search?q=route")
    assert code == 200
    assert payload["enabled"] is True
    assert payload["total"] == 2

    code, payload = call(daemon, "GET", "/api/sessions/search?q=route&app=claude")
    assert code == 200
    assert payload["total"] == 1
    assert payload["results"][0]["app_id"] == "claude"

    claude_id = payload["results"][0]["session_id"]
    code, detail = call(daemon, "GET", f"/api/sessions/{claude_id}")
    assert code == 200
    assert detail["title"] == "Route test question"
    assert detail["messages"][0]["text"] == "Route test question"
    assert detail["resume_command"] == "claude --resume claude-1"

    code, exported = call(daemon, "GET", f"/api/sessions/{claude_id}/export")
    assert code == 200
    assert exported["filename"].endswith(".md")
    assert "Route test answer" in exported["markdown"]

    code, resumed = call(daemon, "POST", f"/api/sessions/{claude_id}/resume", {})
    assert code == 200
    assert resumed["command"] == "claude --resume claude-1"
    assert resumed["cwd"] == "/tmp/proj"

    hermes_id = call(daemon, "GET", "/api/sessions?app=hermes")[1]["sessions"][0]["id"]
    code, payload = call(daemon, "POST", f"/api/sessions/{hermes_id}/resume", {})
    assert code == 400
    assert payload["error"] == "resume_not_supported"

    code, payload = call(daemon, "GET", "/api/sessions/missing-id")
    assert code == 404
    code, payload = call(daemon, "GET", "/api/sessions/missing-id/export")
    assert code == 404
    code, payload = call(daemon, "POST", "/api/sessions/missing-id/resume", {})
    assert code == 404


def test_sessions_routes_index_delete_batch_and_rescan(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/sessions/index")
    assert code == 200
    assert payload["enabled"] is True

    code, payload = call(daemon, "PUT", "/api/sessions/index", {"enabled": False})
    assert code == 200
    assert payload["enabled"] is False
    code, payload = call(daemon, "GET", "/api/sessions/search?q=route")
    assert code == 200
    assert payload["enabled"] is False
    assert payload["results"] == []
    code, payload = call(daemon, "PUT", "/api/sessions/index", {"enabled": "no"})
    assert code == 400
    code, payload = call(daemon, "PUT", "/api/sessions/index", {"enabled": True})
    assert code == 200
    assert payload["enabled"] is True

    code, payload = call(daemon, "PUT", "/api/sessions/index", {"enabled": True}, authed=False)
    assert code == 401

    claude_id = call(daemon, "GET", "/api/sessions?app=claude")[1]["sessions"][0]["id"]
    code, deleted = call(daemon, "DELETE", f"/api/sessions/{claude_id}")
    assert code == 200
    assert deleted["ok"] is True
    assert deleted["deleted"] is True
    code, payload = call(daemon, "GET", f"/api/sessions/{claude_id}")
    assert code == 404
    code, payload = call(daemon, "DELETE", f"/api/sessions/{claude_id}")
    assert code == 404

    write_jsonl(
        daemon.home / ".qoder" / "projects" / "p" / "q1.jsonl",
        [
            {"role": "user", "content": "Qoder route question", "ts": 1700000100},
            {"role": "assistant", "content": "Qoder answer", "ts": 1700000101},
        ],
    )
    code, rescan = call(daemon, "POST", "/api/sessions/rescan", {})
    assert code == 200
    assert rescan["ok"] is True
    assert rescan["counts"]["qoder"] == 1
    code, rescan = call(daemon, "POST", "/api/sessions/rescan", {"app_id": "nope"})
    assert code == 400
    code, rescan = call(daemon, "POST", "/api/sessions/rescan", ["bad"])
    assert code == 400

    code, payload = call(daemon, "GET", "/api/sessions")
    assert payload["total"] == 2
    ids = [item["id"] for item in payload["sessions"]]
    code, payload = call(daemon, "POST", "/api/sessions/batch-delete", {"ids": ids})
    assert code == 200
    assert payload["deleted"] == 2
    assert payload["failed"] == 0

    code, payload = call(daemon, "POST", "/api/sessions/batch-delete", {"ids": "bad"})
    assert code == 400
    code, payload = call(daemon, "POST", "/api/sessions/batch-delete", ["bad"])
    assert code == 400
    code, payload = call(daemon, "POST", "/api/sessions/batch-delete", {"ids": ids}, authed=False)
    assert code == 401
