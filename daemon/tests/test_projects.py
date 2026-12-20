from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.projects import ProjectError, ProjectService  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402

import pytest  # noqa: E402


def seed_tables(store):
    conn = store._conn
    for table in ("mcp_servers", "mcp_bindings", "prompts", "prompt_states", "skills", "skill_bindings"):
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.execute("CREATE TABLE mcp_servers (id TEXT PRIMARY KEY, name TEXT)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS mcp_bindings (server_id TEXT, app TEXT, enabled INTEGER, "
        "PRIMARY KEY (server_id, app))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS prompts (id TEXT PRIMARY KEY, name TEXT, content TEXT)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS skills (id TEXT PRIMARY KEY, name TEXT, data BLOB)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS skill_bindings (skill_id TEXT, app TEXT, "
        "PRIMARY KEY (skill_id, app))"
    )
    conn.execute("INSERT INTO daemon_settings (key, value) VALUES ('active_provider_id', 'p1')")
    conn.execute("INSERT INTO mcp_servers (id, name) VALUES ('fs', 'Filesystem')")
    conn.execute("INSERT INTO mcp_bindings (server_id, app, enabled) VALUES ('fs', 'claude', 1)")
    conn.execute("INSERT INTO prompts (id, name, content) VALUES ('pr1', 'Review', 'Be careful')")
    conn.execute("INSERT INTO skills (id, name, data) VALUES ('sk1', 'Alpha Skill', X'00FF10')")
    conn.execute("INSERT INTO skill_bindings (skill_id, app) VALUES ('sk1', 'claude')")
    conn.commit()


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    seed_tables(store)
    now = [1700000000.0]
    service = ProjectService(store, clock=lambda: now[0])
    return service, store, now


def test_create_list_get_update_delete_and_validation(tmp_path):
    service, store, now = make_service(tmp_path)
    project = service.create_project(
        {"name": " Alpha ", "path": "/work/alpha", "description": "First project"}
    )
    assert project["id"].startswith("proj-")
    assert project["name"] == "Alpha"
    assert project["path"] == "/work/alpha"
    assert project["description"] == "First project"
    assert project["is_active"] is False
    assert project["summary"]["mcp_servers"] == 1
    assert project["summary"]["prompts"] == 1
    assert project["summary"]["skills"] == 1
    state = project["state"]
    assert state["version"] == 1
    assert state["components"] == {"mcp": 2, "prompts": 1, "skills": 2, "providers": 0}
    assert state["tables"]["mcp_servers"]["rows"] == [["fs", "Filesystem"]]
    skill_rows = state["tables"]["skills"]["rows"]
    assert skill_rows[0][0] == "sk1"
    assert skill_rows[0][2] == {"$b64": "AP8Q"}
    setting_keys = [row[0] for row in state["tables"]["daemon_settings"]["rows"]]
    assert "active_provider_id" in setting_keys
    assert "projects.active_id" not in setting_keys

    listing = service.list_projects()
    assert listing["active_project_id"] is None
    assert len(listing["projects"]) == 1
    assert listing["projects"][0]["id"] == project["id"]
    assert "state" not in listing["projects"][0]

    now[0] += 10
    updated = service.update_project(
        project["id"], {"name": "Alpha Renamed", "path": "/work/alpha2", "description": "Updated"}
    )
    assert updated["name"] == "Alpha Renamed"
    assert updated["path"] == "/work/alpha2"
    assert updated["description"] == "Updated"
    assert updated["updated_at"] == 1700000010.0

    for bad in (
        {"name": ""},
        {"name": "x" * 121},
        {"name": "X", "unknown": 1},
        {"name": "X", "path": 5},
        {"name": "X", "description": "y" * 2001},
        ["list"],
    ):
        with pytest.raises(ProjectError):
            service.create_project(bad)
    with pytest.raises(ProjectError):
        service.update_project(project["id"], {"bad": 1})
    with pytest.raises(KeyError):
        service.get_project("proj-missing")
    with pytest.raises(KeyError):
        service.update_project("proj-missing", {"name": "X"})
    with pytest.raises(KeyError):
        service.delete_project("proj-missing")
    with pytest.raises(ProjectError):
        service.get_project("")

    deleted = service.delete_project(project["id"])
    assert deleted == {"ok": True, "id": project["id"], "was_active": False}
    assert service.list_projects()["projects"] == []


def test_switch_project_restores_tables_and_records_safety(tmp_path):
    service, store, now = make_service(tmp_path)
    alpha = service.create_project({"name": "Alpha"})

    conn = store._conn
    conn.execute("INSERT INTO mcp_servers (id, name) VALUES ('web', 'Web')")
    conn.execute("DELETE FROM prompts")
    conn.execute("INSERT INTO prompts (id, name, content) VALUES ('pr2', 'Beta Review', 'Beta')")
    conn.execute("DELETE FROM skills")
    conn.execute("INSERT INTO skills (id, name, data) VALUES ('sk2', 'Beta Skill', X'AA')")
    conn.execute("UPDATE daemon_settings SET value='p2' WHERE key='active_provider_id'")
    conn.execute("INSERT INTO daemon_settings (key, value) VALUES ('other.setting', 'beta')")
    conn.commit()
    now[0] += 20
    beta = service.create_project({"name": "Beta"})
    assert beta["summary"]["mcp_servers"] == 2

    now[0] += 20
    result = service.switch_project(alpha["id"])
    assert result["ok"] is True
    assert result["active_project_id"] == alpha["id"]
    assert result["previous_project_id"] is None
    assert result["safety_id"] >= 1
    assert "restart_notice" in result
    for table in ("mcp_servers", "mcp_bindings", "prompts", "skills", "skill_bindings", "daemon_settings"):
        assert table in result["restored_tables"]
    assert [r["id"] for r in conn.execute("SELECT id FROM mcp_servers").fetchall()] == ["fs"]
    assert [r["id"] for r in conn.execute("SELECT id FROM prompts").fetchall()] == ["pr1"]
    assert [r["id"] for r in conn.execute("SELECT id FROM skills").fetchall()] == ["sk1"]
    data = conn.execute("SELECT data FROM skills WHERE id='sk1'").fetchone()["data"]
    assert bytes(data) == b"\x00\xff\x10"
    assert conn.execute("SELECT value FROM daemon_settings WHERE key='active_provider_id'").fetchone()["value"] == "p1"
    assert conn.execute("SELECT value FROM daemon_settings WHERE key='other.setting'").fetchone() is None
    assert conn.execute("SELECT value FROM daemon_settings WHERE key='projects.active_id'").fetchone()["value"] == alpha["id"]
    active = service.active_project()
    assert active["active_project_id"] == alpha["id"]
    assert active["project"]["id"] == alpha["id"]
    assert active["project"]["is_active"] is True
    listing = service.list_projects()
    alpha_item = next(item for item in listing["projects"] if item["id"] == alpha["id"])
    beta_item = next(item for item in listing["projects"] if item["id"] == beta["id"])
    assert alpha_item["is_active"] is True
    assert beta_item["is_active"] is False
    safety = service.list_safety()
    assert len(safety) == 1
    assert safety[0]["source_project_id"] is None

    now[0] += 20
    switched = service.switch_project(beta["id"])
    assert switched["active_project_id"] == beta["id"]
    assert switched["previous_project_id"] == alpha["id"]
    assert [r["id"] for r in conn.execute("SELECT id FROM mcp_servers ORDER BY id").fetchall()] == ["fs", "web"]
    assert [r["id"] for r in conn.execute("SELECT id FROM prompts").fetchall()] == ["pr2"]
    assert [r["id"] for r in conn.execute("SELECT id FROM skills").fetchall()] == ["sk2"]
    assert conn.execute("SELECT value FROM daemon_settings WHERE key='active_provider_id'").fetchone()["value"] == "p2"
    assert conn.execute("SELECT value FROM daemon_settings WHERE key='other.setting'").fetchone()["value"] == "beta"
    safety = service.list_safety()
    assert len(safety) == 2
    assert safety[0]["source_project_id"] == alpha["id"]

    # Capture updates an existing project from the current live state.
    conn.execute("DELETE FROM mcp_servers WHERE id='web'")
    conn.execute("INSERT INTO mcp_servers (id, name) VALUES ('cli', 'CLI')")
    conn.commit()
    now[0] += 20
    captured = service.capture_project(beta["id"])
    assert captured["ok"] is True
    assert captured["project"]["summary"]["mcp_servers"] == 2
    service.switch_project(alpha["id"])
    assert [r["id"] for r in conn.execute("SELECT id FROM mcp_servers").fetchall()] == ["fs"]
    service.switch_project(beta["id"])
    assert [r["id"] for r in conn.execute("SELECT id FROM mcp_servers ORDER BY id").fetchall()] == ["cli", "fs"]

    # Safety snapshots are pruned to the latest five.
    for _ in range(4):
        now[0] += 5
        service.switch_project(alpha["id"])
        service.switch_project(beta["id"])
    assert len(service.list_safety()) == 5


def test_delete_active_clears_active_and_corrupt_state_is_rejected(tmp_path):
    service, store, now = make_service(tmp_path)
    project = service.create_project({"name": "Only"})
    service.switch_project(project["id"])
    assert service.active_project()["active_project_id"] == project["id"]
    deleted = service.delete_project(project["id"])
    assert deleted["was_active"] is True
    assert service.active_project() == {"project": None, "active_project_id": None}

    second = service.create_project({"name": "Broken"})
    store._conn.execute(
        "UPDATE dsoft_projects SET state_json=? WHERE id=?",
        (json.dumps({"version": 99, "tables": {}}), second["id"]),
    )
    store._conn.commit()
    with pytest.raises(ProjectError):
        service.switch_project(second["id"])
    store._conn.execute(
        "UPDATE dsoft_projects SET state_json='{not json' WHERE id=?", (second["id"],)
    )
    store._conn.commit()
    with pytest.raises(ProjectError):
        service.switch_project(second["id"])
    with pytest.raises(KeyError):
        service.switch_project("proj-missing")
