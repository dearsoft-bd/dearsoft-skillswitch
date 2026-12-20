from __future__ import annotations

import base64
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.m2_routes import handle  # noqa: E402
from dearsoft_skillsd.skills_center import SkillsCenterService  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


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
    def __init__(self, store, vault, home, tmp_path):
        self.store = store
        self.vault = vault
        self.home = home
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


class RepoFetcher:
    def __init__(self):
        self.version = "v1"

    def __call__(self, url, headers=None):
        if "api.github.com" in url and "/git/trees/" in url:
            return 200, json.dumps(
                {
                    "tree": [
                        {"path": "skills/alpha/SKILL.md", "type": "blob", "size": 100},
                        {"path": "skills/beta/SKILL.md", "type": "blob", "size": 80},
                    ]
                }
            ).encode("utf-8")
        if "raw.githubusercontent.com" in url:
            name = "Alpha" if "/skills/alpha/" in url else "Beta"
            body = (
                f"---\nname: {name} Skill\ndescription: {name} {self.version}\n---\n"
                f"# {name} {self.version}\n"
            )
            return 200, body.encode("utf-8")
        if "skills.sh/api/search" in url:
            return 200, json.dumps(
                {
                    "results": [
                        {
                            "name": "find-skills",
                            "description": "Find skills",
                            "url": "https://skills.sh/find",
                        }
                    ]
                }
            ).encode("utf-8")
        return 404, b"not found"


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    daemon = FakeDaemon(store, vault, home, tmp_path)
    fetcher = RepoFetcher()
    daemon._skills_center_service = SkillsCenterService(
        store,
        home=home,
        platform="linux",
        env={},
        backup_root=tmp_path / "backups",
        vault=vault,
        fetcher=fetcher,
    )
    return daemon, fetcher


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def make_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_skills_discovery_routes_repos_registry_zip_and_updates(tmp_path):
    daemon, fetcher = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/skills/repos", authed=False)
    assert code == 401
    code, payload = call(daemon, "GET", "/api/skills/repos")
    assert code == 200
    assert len(payload["repos"]) == 1
    builtin_id = payload["repos"][0]["id"]

    code, payload = call(
        daemon,
        "POST",
        "/api/skills/repos",
        {"repo": "owner/skills", "branch": "main"},
    )
    assert code == 200
    repo_id = payload["repo"]["id"]
    code, payload = call(
        daemon, "POST", "/api/skills/repos", {"repo": "bad"}
    )
    assert code == 400

    code, payload = call(daemon, "GET", "/api/skills/discover?tab=repos")
    assert code == 200
    assert len(payload["repos"]) == 2
    code, payload = call(
        daemon, "GET", "/api/skills/discover?tab=skills_sh&query=find"
    )
    assert code == 200
    assert payload["results"][0]["name"] == "find-skills"
    code, payload = call(
        daemon, "GET", f"/api/skills/discover?repo={repo_id}"
    )
    assert code == 200
    assert [item["name"] for item in payload["skills"]] == ["alpha", "beta"]

    code, payload = call(
        daemon, "POST", f"/api/skills/repos/{repo_id}/discover", {}
    )
    assert code == 200
    assert payload["count"] == 2

    code, payload = call(
        daemon,
        "POST",
        f"/api/skills/repos/{repo_id}/install",
        {"path": "skills/alpha", "name": "Alpha"},
    )
    assert code == 200
    assert payload["ok"] is True
    skill_id = payload["skill"]["id"]
    assert payload["skill"]["source_repo"] == "owner/skills"

    code, payload = call(
        daemon,
        "POST",
        "/api/skills/install",
        {"repo_id": repo_id, "path": "skills/beta"},
    )
    assert code == 200
    assert payload["skill"]["name"] == "Beta Skill"

    archive = make_zip(
        {
            "zip-skill/SKILL.md": "---\nname: Zip Skill\ndescription: Zip\n---\n",
            "zip-skill/data.txt": "hello",
        }
    )
    code, payload = call(
        daemon,
        "POST",
        "/api/skills/install",
        {
            "zip_base64": base64.b64encode(archive).decode("ascii"),
            "filename": "bundle.zip",
        },
    )
    assert code == 200
    assert payload["count"] == 1
    assert payload["created"][0]["dir_name"] == "zip-skill"

    code, payload = call(daemon, "GET", f"/api/skills/{skill_id}")
    assert code == 200
    assert payload["id"] == skill_id

    fetcher.version = "v2"
    code, payload = call(daemon, "POST", "/api/skills/check-updates", {})
    assert code == 200
    assert payload["update_count"] >= 1

    code, payload = call(daemon, "POST", f"/api/skills/{skill_id}/update", {})
    assert code == 200
    assert payload["updated"] is True
    assert "v2" in (
        Path(payload["skill"]["master_path"]) / "SKILL.md"
    ).read_text(encoding="utf-8")

    fetcher.version = "v3"
    code, payload = call(daemon, "POST", "/api/skills/update-all", {})
    assert code == 200
    assert payload["ok"] is True

    code, payload = call(
        daemon, "PUT", f"/api/skills/repos/{repo_id}", {"enabled": False}
    )
    assert code == 200
    assert payload["repo"]["enabled"] is False

    code, payload = call(daemon, "DELETE", f"/api/skills/repos/{builtin_id}")
    assert code == 400
    code, payload = call(daemon, "DELETE", f"/api/skills/repos/{repo_id}")
    assert code == 200
    code, payload = call(
        daemon, "GET", "/api/skills/discover?repo=repo-missing"
    )
    assert code == 404
    code, payload = call(
        daemon, "POST", "/api/skills/repos/repo-missing/discover", {}
    )
    assert code == 404
    code, payload = call(daemon, "POST", "/api/skills/install", {})
    assert code == 400
