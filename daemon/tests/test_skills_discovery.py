from __future__ import annotations

import base64
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.skills_center import SkillsCenterService  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


class RepoFetcher:
    def __init__(self):
        self.version = "v1"
        self.urls = []

    def __call__(self, url, headers=None):
        self.urls.append(url)
        if "api.github.com" in url and "/git/trees/" in url:
            tree = {
                "tree": [
                    {"path": "skills/alpha/SKILL.md", "type": "blob", "size": 100},
                    {"path": "skills/alpha/helper.txt", "type": "blob", "size": 20},
                    {"path": "skills/beta/SKILL.md", "type": "blob", "size": 80},
                    {"path": "README.md", "type": "blob", "size": 10},
                ]
            }
            return 200, json.dumps(tree).encode("utf-8")
        if "raw.githubusercontent.com" in url:
            if url.endswith("/skills/alpha/SKILL.md"):
                body = (
                    f"---\nname: Alpha Skill\ndescription: Alpha {self.version}\n---\n"
                    f"# Alpha {self.version}\n"
                )
                return 200, body.encode("utf-8")
            if url.endswith("/skills/alpha/helper.txt"):
                return 200, f"helper-{self.version}".encode("utf-8")
            if url.endswith("/skills/beta/SKILL.md"):
                body = (
                    f"---\nname: Beta Skill\ndescription: Beta {self.version}\n---\n"
                    f"# Beta {self.version}\n"
                )
                return 200, body.encode("utf-8")
            return 404, b"not found"
        if "skills.sh/api/search" in url:
            return 200, json.dumps(
                {
                    "skills": [
                        {
                            "name": "find-skills",
                            "description": "Find skills",
                            "url": "https://skills.sh/find-skills",
                            "repo": "owner/find-skills",
                            "installs": 120,
                        }
                    ]
                }
            ).encode("utf-8")
        return 404, b"not found"


def make_service(tmp_path, fetcher=None):
    store = Store(tmp_path / "db.sqlite")
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    service = SkillsCenterService(
        store,
        home=home,
        platform="linux",
        env={},
        backup_root=tmp_path / "backups",
        fetcher=fetcher or RepoFetcher(),
    )
    return store, home, service


def make_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_repos_crud_discover_and_install(tmp_path):
    fetcher = RepoFetcher()
    store, home, service = make_service(tmp_path, fetcher)
    repos = service.list_repos()
    assert len(repos) == 1
    assert repos[0]["is_builtin"] is True
    assert repos[0]["repo"] == "anthropics/skills"
    with pytest.raises(ValueError):
        service.delete_repo(repos[0]["id"])

    created = service.add_repo(
        {"repo": "https://github.com/Owner/Repo.git", "branch": "main", "subpath": "skills"}
    )
    assert created["repo"] == "Owner/Repo"
    assert created["subpath"] == "skills"
    assert created["is_builtin"] is False
    with pytest.raises(ValueError):
        service.add_repo({"repo": "not-a-repo"})
    with pytest.raises(ValueError):
        service.add_repo({"repo": "owner/repo", "subpath": "../escape"})
    updated = service.update_repo(created["id"], {"branch": "dev", "enabled": False})
    assert updated["branch"] == "dev"
    assert updated["enabled"] is False

    discovered = service.discover_repo(created["id"])
    assert discovered["count"] == 2
    assert [item["name"] for item in discovered["skills"]] == ["alpha", "beta"]
    assert discovered["skills"][0]["path"] == "skills/alpha"

    installed = service.install_repo_skill(created["id"], "skills/alpha", name="Alpha Skill")
    skill = installed["skill"]
    assert skill["name"] == "Alpha Skill"
    assert skill["source_repo"] == "Owner/Repo"
    assert skill["source_path"] == "skills/alpha"
    master = Path(skill["master_path"])
    assert (master / "SKILL.md").read_text(encoding="utf-8").startswith("---\nname: Alpha Skill")
    assert (master / "helper.txt").read_text(encoding="utf-8") == "helper-v1"
    assert skill["description"] == "Alpha v1"

    all_installed = service.install_all_repo(created["id"])
    assert all_installed["ok"] is True
    assert len(all_installed["created"]) == 2

    removed = service.delete_repo(created["id"])
    assert removed["ok"] is True
    with pytest.raises(KeyError):
        service.get_repo(created["id"])


def test_registry_search_zip_install_and_zip_guards(tmp_path):
    fetcher = RepoFetcher()
    store, home, service = make_service(tmp_path, fetcher)
    found = service.search_registry("find")
    assert found["ok"] is True
    assert found["source"] == "skills.sh"
    assert found["results"][0]["name"] == "find-skills"
    assert found["results"][0]["installs"] == 120
    assert any("q=find" in url for url in fetcher.urls)

    archive = make_zip(
        {
            "my-skill/SKILL.md": "---\nname: Zip Skill\ndescription: From zip\n---\n# Zip\n",
            "my-skill/helper.py": "print('zip')\n",
        }
    )
    installed = service.install_zip_base64(
        base64.b64encode(archive).decode("ascii"), filename="bundle.zip"
    )
    assert installed["ok"] is True
    assert installed["count"] == 1
    skill = installed["created"][0]
    assert skill["name"] == "Zip Skill"
    assert skill["dir_name"] == "my-skill"
    assert (Path(skill["master_path"]) / "helper.py").is_file()

    root_archive = make_zip(
        {"SKILL.md": "---\nname: Root Skill\ndescription: Root zip\n---\n"}
    )
    root_installed = service.install_zip_bytes(root_archive, filename="root-bundle.zip")
    assert root_installed["created"][0]["dir_name"] == "root-bundle"

    evil = make_zip({"../evil.txt": "bad"})
    with pytest.raises(ValueError):
        service.install_zip_bytes(evil)
    link_archive = io.BytesIO()
    with zipfile.ZipFile(link_archive, "w") as archive_file:
        info = zipfile.ZipInfo("link")
        info.external_attr = (0o120777 << 16)
        archive_file.writestr(info, "/etc/passwd")
    with pytest.raises(ValueError):
        service.install_zip_bytes(link_archive.getvalue())
    with pytest.raises(ValueError):
        service.install_zip_base64("not base64!!")
    no_skill = make_zip({"other/readme.txt": "hi"})
    with pytest.raises(ValueError):
        service.install_zip_bytes(no_skill)


def test_sha256_update_check_and_update_all(tmp_path):
    fetcher = RepoFetcher()
    store, home, service = make_service(tmp_path, fetcher)
    repo = service.add_repo({"repo": "owner/skills", "branch": "main"})
    installed = service.install_repo_skill(repo["id"], "skills/alpha", name="Alpha")
    skill_id = installed["skill"]["id"]
    old_hash = installed["skill"]["content_hash"]

    clean = service.check_updates()
    assert clean["update_count"] == 0

    fetcher.version = "v2"
    checked = service.check_updates()
    entry = next(item for item in checked["updates"] if item["id"] == skill_id)
    assert entry["update_available"] is True
    assert entry["reason"] == "repo_changed"
    assert entry["remote_hash"] != old_hash

    updated = service.update_skill(skill_id)
    assert updated["updated"] is True
    assert "v2" in (Path(updated["skill"]["master_path"]) / "SKILL.md").read_text(encoding="utf-8")
    assert updated["skill"]["content_hash"] != old_hash
    assert service.check_updates()["update_count"] == 0

    fetcher.version = "v3"
    all_updated = service.update_all()
    assert all_updated["ok"] is True
    assert len(all_updated["updated"]) == 1
    assert "v3" in (
        Path(service.get_skill(skill_id)["master_path"]) / "SKILL.md"
    ).read_text(encoding="utf-8")

    # Local master drift (no source repo) is reported and hash-refreshed.
    src = tmp_path / "local-src"
    src.mkdir()
    (src / "SKILL.md").write_text(
        "---\nname: Local Skill\ndescription: local\n---\n", encoding="utf-8"
    )
    local_skill = service.create_skill_from_dir(src)
    master = Path(local_skill["master_path"])
    (master / "local-note.txt").write_text("local change", encoding="utf-8")
    drift = service.check_updates()
    drift_entry = next(
        item for item in drift["updates"] if item["id"] == local_skill["id"]
    )
    assert drift_entry["update_available"] is True
    assert drift_entry["reason"] == "master_modified"
    refreshed = service.update_skill(local_skill["id"])
    assert refreshed["reason"] == "master_hash_refreshed"
    assert service.check_updates()["update_count"] == 0
