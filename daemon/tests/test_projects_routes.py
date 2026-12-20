from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.projects_routes import handle  # noqa: E402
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
    def __init__(self, store):
        self.store = store
        self._projects_clock = lambda: 1700000000.0


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_projects_routes_crud_and_auth(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    daemon = FakeDaemon(store)
    assert call(daemon, "GET", "/api/projects", authed=False) == (
        401,
        {"error": "missing_bearer"},
    )
    code, listing = call(daemon, "GET", "/api/projects")
    assert code == 200
    assert listing == {"projects": [], "active_project_id": None}
    assert call(daemon, "GET", "/api/projects/active") == (
        200,
        {"project": None, "active_project_id": None},
    )

    code, created = call(
        daemon,
        "POST",
        "/api/projects",
        {"name": "Alpha", "path": "/work/alpha", "description": "First"},
    )
    assert code == 200
    assert created["ok"] is True
    project = created["project"]
    project_id = project["id"]
    assert project["name"] == "Alpha"
    assert "state" in project

    code, fetched = call(daemon, "GET", f"/api/projects/{project_id}")
    assert code == 200
    assert fetched["id"] == project_id
    assert fetched["state"]["version"] == 1

    code, updated = call(
        daemon,
        "PUT",
        f"/api/projects/{project_id}",
        {"name": "Alpha 2", "description": "Updated"},
    )
    assert code == 200
    assert updated["project"]["name"] == "Alpha 2"
    assert updated["project"]["description"] == "Updated"

    assert call(daemon, "POST", "/api/projects", {"name": ""})[0] == 400
    assert call(daemon, "PUT", f"/api/projects/{project_id}", {"bad": 1})[0] == 400
    assert call(daemon, "GET", "/api/projects/proj-missing") == (
        404,
        {"error": "project_not_found"},
    )
    assert call(daemon, "PUT", "/api/projects/proj-missing", {"name": "X"}) == (
        404,
        {"error": "project_not_found"},
    )
    assert call(daemon, "DELETE", "/api/projects/proj-missing") == (
        404,
        {"error": "project_not_found"},
    )
    code, deleted = call(daemon, "DELETE", f"/api/projects/{project_id}")
    assert code == 200
    assert deleted["ok"] is True
    assert handle(daemon, FakeHandler(), "PATCH", "/api/projects") is False


def test_projects_routes_capture_switch_active_and_errors(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    store._conn.execute("DROP TABLE IF EXISTS mcp_servers")
    store._conn.execute("CREATE TABLE mcp_servers (id TEXT PRIMARY KEY, name TEXT)")
    store._conn.execute("INSERT INTO mcp_servers (id, name) VALUES ('fs', 'Filesystem')")
    store._conn.commit()
    daemon = FakeDaemon(store)
    code, created = call(daemon, "POST", "/api/projects", {"name": "Alpha"})
    alpha = created["project"]

    code, captured = call(daemon, "POST", f"/api/projects/{alpha['id']}/capture")
    assert code == 200
    assert captured["ok"] is True
    assert captured["project"]["summary"]["mcp_servers"] == 1

    code, switched = call(daemon, "POST", f"/api/projects/{alpha['id']}/switch")
    assert code == 200
    assert switched["ok"] is True
    assert switched["active_project_id"] == alpha["id"]
    assert switched["safety_id"] >= 1
    assert "restart_notice" in switched

    code, active = call(daemon, "GET", "/api/projects/active")
    assert code == 200
    assert active["active_project_id"] == alpha["id"]
    assert active["project"]["is_active"] is True

    assert call(daemon, "POST", "/api/projects/proj-missing/switch") == (
        404,
        {"error": "project_not_found"},
    )
    assert call(daemon, "POST", "/api/projects/proj-missing/capture") == (
        404,
        {"error": "project_not_found"},
    )
    store._conn.execute(
        "UPDATE dsoft_projects SET state_json='{\"version\": 1, \"tables\": []}' WHERE id=?",
        (alpha["id"],),
    )
    store._conn.commit()
    assert call(daemon, "POST", f"/api/projects/{alpha['id']}/switch")[0] == 400
    assert call(daemon, "DELETE", f"/api/projects/{alpha['id']}")[0] == 200
    assert call(daemon, "GET", "/api/projects/active") == (
        200,
        {"project": None, "active_project_id": None},
    )
