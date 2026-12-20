from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.sessions import SESSION_APP_IDS, SessionService  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


def write_jsonl(path: Path, records) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in records) + "\n",
        encoding="utf-8",
    )


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def make_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    # Claude Code
    write_jsonl(
        home / ".claude" / "projects" / "project-a" / "session1.jsonl",
        [
            {"type": "summary", "summary": "Fix login bug"},
            {
                "type": "user",
                "sessionId": "claude-native-1",
                "cwd": "/tmp/project-a",
                "timestamp": "2023-11-14T22:13:20Z",
                "uuid": "u1",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "Please fix the login bug"}],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2023-11-14T22:13:25Z",
                "uuid": "a1",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "Let me inspect auth.py"},
                        {"type": "text", "text": "I will inspect auth.py"},
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "Read",
                            "input": {"file_path": "auth.py"},
                        },
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2023-11-14T22:13:26Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "t1",
                            "content": "def login(): TOOL_ONLY_TOKEN",
                        }
                    ],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2023-11-14T22:13:30Z",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Fixed login bug in auth.py"}],
                },
            },
        ],
    )
    # Codex active + archived
    write_jsonl(
        home / ".codex" / "sessions" / "2023" / "11" / "14" / "rollout-codex1.jsonl",
        [
            {
                "timestamp": "2023-11-14T22:20:00Z",
                "type": "session_meta",
                "payload": {
                    "id": "codex-native-1",
                    "cwd": "/tmp/project-b",
                    "timestamp": "2023-11-14T22:20:00Z",
                },
            },
            {
                "timestamp": "2023-11-14T22:20:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Codex question about cache"}],
                },
            },
            {
                "timestamp": "2023-11-14T22:20:02Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "name": "shell",
                    "arguments": "{\"cmd\":\"ls\"}",
                    "call_id": "c1",
                },
            },
            {
                "timestamp": "2023-11-14T22:20:03Z",
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "c1",
                    "output": "file.txt",
                },
            },
            {
                "timestamp": "2023-11-14T22:20:04Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Codex answer about cache"}],
                },
            },
        ],
    )
    write_jsonl(
        home / ".codex" / "archived_sessions" / "arch.jsonl",
        [
            {
                "timestamp": "2023-11-10T10:00:00Z",
                "type": "session_meta",
                "payload": {"id": "codex-arch-1", "cwd": "/tmp/project-old"},
            },
            {
                "timestamp": "2023-11-10T10:00:01Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Old archived chat"}],
                },
            },
            {
                "timestamp": "2023-11-10T10:00:02Z",
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Archived answer"}],
                },
            },
        ],
    )
    # Gemini
    write_json(
        home / ".gemini" / "tmp" / "abc" / "chats" / "session-g1.json",
        {
            "sessionId": "gemini-1",
            "projectDir": "/tmp/project-c",
            "messages": [
                {
                    "type": "user",
                    "content": "Gemini hello",
                    "timestamp": "2023-11-14T22:30:00Z",
                },
                {
                    "type": "gemini",
                    "content": [{"type": "text", "text": "Gemini reply"}],
                    "timestamp": "2023-11-14T22:30:05Z",
                },
            ],
        },
    )
    # Pi
    write_jsonl(
        home / ".pi" / "agent" / "sessions" / "pi1.jsonl",
        [
            {
                "type": "session",
                "id": "pi-native-1",
                "cwd": "/tmp/project-p",
                "timestamp": "2023-11-14T22:40:00Z",
            },
            {
                "type": "message",
                "timestamp": "2023-11-14T22:40:01Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "Pi question"}],
                },
            },
            {
                "type": "message",
                "timestamp": "2023-11-14T22:40:02Z",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Pi answer"}],
                },
            },
        ],
    )
    # Hermes (no resume command)
    write_jsonl(
        home / ".hermes" / "sessions" / "h1.jsonl",
        [
            {"role": "user", "content": "Hermes hi", "ts": 1700000000},
            {"role": "assistant", "content": "Hermes reply", "ts": 1700000001},
        ],
    )
    # OpenClaw (no resume command)
    write_jsonl(
        home / ".openclaw" / "agents" / "main" / "sessions" / "oc1.jsonl",
        [
            {
                "type": "message",
                "timestamp": 1700000000,
                "message": {"role": "user", "content": "OpenClaw hello"},
            },
            {
                "type": "message",
                "timestamp": 1700000001,
                "message": {"role": "assistant", "content": "OpenClaw reply"},
            },
        ],
    )
    # Qoder
    write_jsonl(
        home / ".qoder" / "projects" / "proj" / "q1.jsonl",
        [
            {"role": "user", "content": "Qoder ask", "ts": 1700000000},
            {"role": "assistant", "content": "Qoder answer", "ts": 1700000001},
        ],
    )
    # OpenCode data dir
    write_jsonl(
        home / ".local" / "share" / "opencode" / "storage" / "oc-session.jsonl",
        [
            {"role": "user", "content": "OpenCode ask", "ts": 1700000000},
            {"role": "assistant", "content": "OpenCode answer", "ts": 1700000001},
        ],
    )
    return home


def make_service(tmp_path: Path):
    store = Store(tmp_path / "db.sqlite")
    home = make_home(tmp_path)
    service = SessionService(
        store,
        home=home,
        env={},
        clock=lambda: 1700010000.0,
    )
    return service, home, store


def test_rescan_list_filter_archive_and_groups(tmp_path):
    service, _home, _store = make_service(tmp_path)
    result = service.rescan()
    assert result["ok"] is True
    assert result["sessions"] == 9
    assert result["counts"]["claude"] == 1
    assert result["counts"]["codex"] == 2
    assert result["counts"]["gemini"] == 1
    assert result["counts"]["pi"] == 1
    assert result["counts"]["hermes"] == 1
    assert result["counts"]["openclaw"] == 1
    assert result["counts"]["qoder"] == 1
    assert result["counts"]["opencode"] == 1
    assert result["counts"]["mcode"] == 0

    listed = service.list_sessions()
    assert listed["total"] == 9
    assert len(listed["locations"]) == len(SESSION_APP_IDS) == 10
    assert listed["index"]["enabled"] is True
    assert listed["index"]["ready"] is True
    titles = [item["title"] for item in listed["sessions"]]
    assert "Fix login bug" in titles
    assert "Codex question about cache" in titles
    assert "Gemini hello" in titles
    assert "Pi question" in titles

    claude_only = service.list_sessions(app_id="claude")
    assert claude_only["total"] == 1
    claude_item = claude_only["sessions"][0]
    assert claude_item["native_id"] == "claude-native-1"
    assert claude_item["project_dir"] == "/tmp/project-a"
    assert claude_item["resume_command"] == "claude --resume claude-native-1"
    assert claude_item["can_delete"] is True
    assert claude_item["message_count"] >= 5
    # counts stay global after app filtering
    assert claude_only["counts"]["codex"] == 2

    archived = service.list_sessions(app_id="codex", archive="archived")
    assert [item["native_id"] for item in archived["sessions"]] == ["codex-arch-1"]
    assert archived["sessions"][0]["archived"] is True
    unarchived = service.list_sessions(app_id="codex", archive="unarchived")
    assert [item["native_id"] for item in unarchived["sessions"]] == ["codex-native-1"]

    by_project = service.list_sessions(group="project")
    project_keys = [group["key"] for group in by_project["groups"]]
    assert "/tmp/project-a" in project_keys
    assert "/tmp/project-b" in project_keys
    by_time = service.list_sessions(group="time")
    assert by_time["groups"]
    assert sum(len(group["sessions"]) for group in by_time["groups"]) == 9

    search_meta = service.list_sessions(query="gemini hello")
    assert [item["title"] for item in search_meta["sessions"]] == ["Gemini hello"]

    hermes = service.list_sessions(app_id="hermes")["sessions"][0]
    assert hermes["resume_command"] == ""
    assert hermes["can_resume"] is False
    openclaw = service.list_sessions(app_id="openclaw")["sessions"][0]
    assert openclaw["can_resume"] is False
    gemini = service.list_sessions(app_id="gemini")["sessions"][0]
    assert gemini["resume_command"] == "gemini --resume gemini-1"
    pi = service.list_sessions(app_id="pi")["sessions"][0]
    assert pi["native_id"] == "pi-native-1"
    assert pi["project_dir"] == "/tmp/project-p"
    with pytest.raises(ValueError):
        service.list_sessions(app_id="nope")
    with pytest.raises(ValueError):
        service.list_sessions(archive="bad")


def test_detail_export_resume_and_search(tmp_path):
    service, _home, _store = make_service(tmp_path)
    listed = service.list_sessions(app_id="claude")
    session_id = listed["sessions"][0]["id"]

    detail = service.get_session(session_id)
    assert detail["id"] == session_id
    assert detail["title"] == "Fix login bug"
    roles_kinds = [(msg.get("role"), msg.get("kind")) for msg in detail["messages"]]
    assert ("user", None) in roles_kinds
    assert ("assistant", "thinking") in roles_kinds
    assert ("tool", "call") in roles_kinds
    assert ("tool", "result") in roles_kinds
    tool_call = next(msg for msg in detail["messages"] if msg.get("kind") == "call")
    assert tool_call["name"] == "Read"
    assert "auth.py" in tool_call["input"]
    assert detail["resume_cwd"] == "/tmp/project-a"
    assert detail["export_filename"].endswith(".md")

    exported = service.export_markdown(session_id)
    markdown = exported["markdown"]
    assert "# Fix login bug" in markdown
    assert "## User" in markdown
    assert "Please fix the login bug" in markdown
    assert "### Tool call — Read" in markdown
    assert "Fixed login bug in auth.py" in markdown
    assert "Claude Code" in markdown

    resume = service.resume_info(session_id)
    assert resume["command"] == "claude --resume claude-native-1"
    assert resume["cwd"] == "/tmp/project-a"

    hermes_id = service.list_sessions(app_id="hermes")["sessions"][0]["id"]
    with pytest.raises(ValueError):
        service.resume_info(hermes_id)
    with pytest.raises(KeyError):
        service.get_session("missing-id")

    results = service.search_text("login bug")
    assert results["enabled"] is True
    assert results["total"] >= 1
    hit = next(item for item in results["results"] if item["session_id"] == session_id)
    assert hit["excerpt"]
    assert "login bug" in hit["excerpt"].lower()
    assert len(hit["matches"]) >= 1

    # Tool output and thinking are not part of the message text index.
    assert service.search_text("TOOL_ONLY_TOKEN")["total"] == 0
    assert service.search_text("Let me inspect auth.py")["total"] == 0

    codex_results = service.search_text("cache", app_id="codex")
    assert codex_results["total"] >= 1
    assert all(item["app_id"] == "codex" for item in codex_results["results"])
    assert service.search_text("")["total"] == 0
    with pytest.raises(ValueError):
        service.search_text("x", app_id="nope")


def test_index_toggle_disables_and_rebuilds_text_search(tmp_path):
    service, _home, _store = make_service(tmp_path)
    service.rescan()
    session_id = service.list_sessions(app_id="claude")["sessions"][0]["id"]

    status = service.set_index_enabled(False)
    assert status["enabled"] is False
    assert status["messages"] == 0
    disabled_search = service.search_text("login bug")
    assert disabled_search["enabled"] is False
    assert disabled_search["results"] == []
    # Session list still works while the text index is off.
    assert service.list_sessions(app_id="claude")["total"] == 1
    detail = service.get_session(session_id)
    assert detail["messages"]

    status = service.set_index_enabled(True)
    assert status["enabled"] is True
    assert status["messages"] > 0
    rebuilt = service.search_text("login bug")
    assert rebuilt["enabled"] is True
    assert rebuilt["total"] >= 1
    with pytest.raises(ValueError):
        service.set_index_enabled("yes")


def test_delete_batch_delete_and_rescan_stale(tmp_path):
    service, home, _store = make_service(tmp_path)
    service.rescan()
    claude = service.list_sessions(app_id="claude")["sessions"][0]
    claude_path = Path(claude["source_path"])
    assert claude_path.is_file()

    deleted = service.delete_session(claude["id"])
    assert deleted["ok"] is True
    assert deleted["deleted"] is True
    assert not claude_path.exists()
    with pytest.raises(KeyError):
        service.get_session(claude["id"])

    codex = service.list_sessions(app_id="codex")["sessions"]
    assert len(codex) == 2
    batch = service.batch_delete([codex[0]["id"], codex[1]["id"], "missing-id"])
    assert batch["deleted"] == 2
    assert batch["failed"] == 1
    assert any(item["error"] == "session_not_found" for item in batch["results"])
    assert service.list_sessions(app_id="codex")["total"] == 0

    # Removing a file behind the index's back is cleaned up on rescan.
    gemini_path = Path(
        service.list_sessions(app_id="gemini")["sessions"][0]["source_path"]
    )
    gemini_path.unlink()
    rescan = service.rescan()
    assert rescan["counts"]["gemini"] == 0
    assert service.list_sessions(app_id="gemini")["total"] == 0

    # New files appear after rescan.
    write_jsonl(
        home / ".hermes" / "sessions" / "h2.jsonl",
        [
            {"role": "user", "content": "Fresh Hermes session", "ts": 1700005000},
            {"role": "assistant", "content": "Fresh reply", "ts": 1700005001},
        ],
    )
    service.rescan()
    titles = [item["title"] for item in service.list_sessions(app_id="hermes")["sessions"]]
    assert "Fresh Hermes session" in titles
    assert service.search_text("Fresh Hermes")["total"] >= 1

    with pytest.raises(ValueError):
        service.batch_delete("not-a-list")
    with pytest.raises(ValueError):
        service.rescan("nope")

    locations = service.locations()
    codex_location = next(item for item in locations if item["app_id"] == "codex")
    assert codex_location["archived"] is True
    mcode_location = next(item for item in locations if item["app_id"] == "mcode")
    assert mcode_location["delete_supported"] is False
