"""Phase 1 tests: auth vault, store, warm index RPC, and daemon REST API."""

from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import pytest

# Make the daemon package + engine importable.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path.home() / "projects" / "dearsoft-skills-engine"))

from dearsoft_skillsd.auth_vault import AuthVault  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.index_cache import IndexCache, call, serve  # noqa: E402


def test_auth_login_and_authorize(tmp_path):
    v = AuthVault(vault_dir=tmp_path)
    sess = v.login("founder", "ds_secret_123")
    assert sess.token.startswith("sess_")
    assert v.authorize(sess.token).profile == "founder"
    with pytest.raises(PermissionError):
        v.authorize("bogus")
    with pytest.raises(PermissionError):
        v.login("founder", "wrong")


def test_auth_headless_fallback_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr("dearsoft_skillsd.auth_vault._try_keyring", lambda: None)
    monkeypatch.setattr("dearsoft_skillsd.auth_vault.FALLBACK_VAULT", tmp_path / "vault.enc")
    v = AuthVault(vault_dir=tmp_path)
    assert v.backend == "encrypted-file"
    v.unlock("passphrase")
    v.set_secret("provider/x", "sk-abc")
    assert v.get_secret("provider/x") == "sk-abc"
    # simulate restart: reload from disk with same passphrase
    v2 = AuthVault(vault_dir=tmp_path)
    v2.unlock("passphrase")
    assert v2.get_secret("provider/x") == "sk-abc"


def test_store_provider_and_metrics(tmp_path):
    s = Store(db_path=tmp_path / "t.db")
    s.upsert_provider({
        "id": "deepseek-primary", "display_name": "DeepSeek", "protocol": "openai-compatible",
        "tier": "paid-fallback", "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat", "models": ["deepseek-chat"], "priority": 40,
        "enabled_apps": ["codex"],
    })
    provs = s.list_providers()
    assert provs[0]["models"] == ["deepseek-chat"]
    s.record_metric("zero_token_hit", task="x", tokens_saved=500)
    s.record_metric("provider_call", task="y")
    summary = s.savings_summary()
    assert summary["zero_token_hits"] == 1
    assert summary["tokens_saved"] == 500
    assert summary["provider_calls"] == 1


def test_index_cache_rpc(tmp_path):
    skills = tmp_path / "skills"
    demo = skills / "demo"
    demo.mkdir(parents=True)
    (demo / "SKILL.md").write_text(
        "---\nname: demo\ndescription: a demo skill\n---\nDo the demo task."
    )
    cache = IndexCache(skills_dirs=[skills])
    sock = tmp_path / "d.sock"
    ready = threading.Event()
    t = threading.Thread(target=serve, args=(cache, sock, ready), daemon=True)
    t.start()
    assert ready.wait(5), "server did not become ready"
    stats = call(sock, "stats")
    assert stats["skills"] >= 1
    res = call(sock, "resolve_task", {"query": "demo task"})
    assert "mode" in res


def test_daemon_rest_api(tmp_path, monkeypatch):
    monkeypatch.setenv("DEARSOFT_SKILLSWITCH_HOME", str(tmp_path))
    # use a tiny skills dir so the warm index builds instantly
    skills = tmp_path / "skills"
    sk = skills / "demo"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: demo\ndescription: demo skill\n---\nDo demo.")
    monkeypatch.setenv("DEARSOFT_SKILLS_DIR", str(skills))

    # import here so env overrides apply
    from dearsoft_skillsd.app import Daemon
    from dearsoft_skillsd.index_cache import IndexCache

    d = Daemon(
        vault=AuthVault(vault_dir=tmp_path),
        store=Store(db_path=tmp_path / "d.db"),
        index=IndexCache(skills_dirs=[skills]),
    )
    port = 8799
    threading.Thread(target=lambda: _serve(d, port), daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    _wait(base + "/api/health")

    # login
    req = urllib.request.Request(
        base + "/api/auth/login",
        data=json.dumps({"profile": "founder", "secret": "ds_x"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    tok = json.loads(urllib.request.urlopen(req).read())["token"]

    headers = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
    profile = {
        "id": "test-provider", "display_name": "Test provider",
        "protocol": "openai-compatible", "tier": "custom",
        "base_url": "https://api.example.test/v1", "default_model": "test-model",
        "api_key": "sk-do-not-export",
    }
    req = urllib.request.Request(base + "/api/providers", data=json.dumps(profile).encode(), headers=headers)
    assert json.loads(urllib.request.urlopen(req).read())["ok"] is True

    d._providers.test = lambda provider_id: {
        "id": provider_id, "status": "ready", "models": ["discovered-model"],
    }
    req = urllib.request.Request(
        base + "/api/providers/test-provider/test",
        headers={"Authorization": f"Bearer {tok}"},
    )
    discovery = json.loads(urllib.request.urlopen(req).read())
    assert discovery["models_saved"] >= 1
    assert "discovered-model" in d.store.list_providers()[0]["models"]

    req = urllib.request.Request(
        base + "/api/providers/active",
        data=json.dumps({"id": "test-provider", "model": "discovered-model"}).encode(),
        headers=headers,
        method="PUT",
    )
    assert json.loads(urllib.request.urlopen(req).read())["id"] == "test-provider"
    req = urllib.request.Request(
        base + "/api/providers/active", headers={"Authorization": f"Bearer {tok}"},
    )
    assert json.loads(urllib.request.urlopen(req).read())["default_model"] == "discovered-model"
    req = urllib.request.Request(
        base + "/api/providers/active", data=b"{}", headers=headers, method="PUT",
    )
    assert json.loads(urllib.request.urlopen(req).read())["id"] is None

    req = urllib.request.Request(base + "/api/providers", headers={"Authorization": f"Bearer {tok}"})
    listed = json.loads(urllib.request.urlopen(req).read())
    assert listed[0]["has_api_key"] is True
    assert listed[0]["api_key_keyring_ref"] == "provider/test-provider"
    assert "sk-do-not-export" not in json.dumps(listed)

    req = urllib.request.Request(base + "/api/providers/export", headers={"Authorization": f"Bearer {tok}"})
    exported = json.loads(urllib.request.urlopen(req).read())
    assert exported["secrets_included"] is False
    assert "api_key_keyring_ref" not in exported["providers"][0]
    assert "sk-do-not-export" not in json.dumps(exported)

    imported = {"schema_version": 1, "secrets_included": False, "providers": [{
        **{key: value for key, value in profile.items() if key != "api_key"},
        "id": "imported-provider",
    }]}
    req = urllib.request.Request(base + "/api/providers/import", data=json.dumps(imported).encode(), headers=headers)
    assert json.loads(urllib.request.urlopen(req).read())["imported"] == 1

    routing = {
        "mode": "routing",
        "queue": ["imported-provider", "test-provider"],
        "aggregation": ["test-provider"],
    }
    req = urllib.request.Request(
        base + "/api/routing/config", data=json.dumps(routing).encode(), headers=headers, method="PUT",
    )
    routing_saved = json.loads(urllib.request.urlopen(req).read())
    assert routing_saved["mode"] == "routing"
    assert routing_saved["queue"] == ["imported-provider", "test-provider"]
    assert routing_saved["aggregation"] == ["test-provider"]

    credential_import = {"schema_version": 1, "secrets_included": False, "providers": [{
        **{key: value for key, value in profile.items() if key != "api_key"},
        "api_key": "sk-import-must-not-overwrite",
    }]}
    req = urllib.request.Request(base + "/api/providers/import", data=json.dumps(credential_import).encode(), headers=headers)
    with pytest.raises(urllib.error.HTTPError) as import_error:
        urllib.request.urlopen(req)
    assert import_error.value.code == 400
    assert d.vault.get_secret("provider/test-provider") == "sk-do-not-export"

    req = urllib.request.Request(
        base + "/api/config/profiles",
        data=json.dumps({"display_name": "Before edit"}).encode(), headers=headers,
    )
    config_profile = json.loads(urllib.request.urlopen(req).read())["profile"]
    edited = {**profile, "default_model": "changed-model", "api_key": "sk-do-not-export"}
    req = urllib.request.Request(base + "/api/providers", data=json.dumps(edited).encode(), headers=headers)
    urllib.request.urlopen(req).read()
    req = urllib.request.Request(
        base + "/api/routing/config",
        data=json.dumps({"mode": "direct", "queue": ["test-provider", "imported-provider"], "aggregation": ["imported-provider"]}).encode(),
        headers=headers,
        method="PUT",
    )
    urllib.request.urlopen(req).read()
    req = urllib.request.Request(
        base + f"/api/config/profiles/{config_profile['id']}/activate", method="PUT",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert json.loads(urllib.request.urlopen(req).read())["ok"] is True
    req = urllib.request.Request(base + "/api/providers", headers={"Authorization": f"Bearer {tok}"})
    restored = json.loads(urllib.request.urlopen(req).read())
    assert next(p for p in restored if p["id"] == "test-provider")["default_model"] == "discovered-model"
    req = urllib.request.Request(base + "/api/routing/config", headers={"Authorization": f"Bearer {tok}"})
    routing_restored = json.loads(urllib.request.urlopen(req).read())
    assert routing_restored["mode"] == "routing"
    assert routing_restored["queue"] == ["imported-provider", "test-provider"]
    assert routing_restored["aggregation"] == ["test-provider"]

    req = urllib.request.Request(base + "/api/config/profiles/export", headers={"Authorization": f"Bearer {tok}"})
    config_export = json.loads(urllib.request.urlopen(req).read())
    assert config_export["secrets_included"] is False
    assert "sk-do-not-export" not in json.dumps(config_export)
    assert "api_key_keyring_ref" not in json.dumps(config_export)
    assert config_export["profiles"][0]["routing"]["mode"] == "routing"
    req = urllib.request.Request(base + "/api/config/profiles/import", data=json.dumps(config_export).encode(), headers=headers)
    assert json.loads(urllib.request.urlopen(req).read())["imported"] == 1
    req = urllib.request.Request(base + "/api/config/profiles", headers={"Authorization": f"Bearer {tok}"})
    profiles_after_import = json.loads(urllib.request.urlopen(req).read())
    assert any(item["connection_mode"] == "routing" for item in profiles_after_import)

    req = urllib.request.Request(
        base + f"/api/config/profiles/{config_profile['id']}",
        method="DELETE", headers={"Authorization": f"Bearer {tok}"},
    )
    assert json.loads(urllib.request.urlopen(req).read())["ok"] is True

    req = urllib.request.Request(base + "/api/providers/test-provider", method="DELETE", headers={"Authorization": f"Bearer {tok}"})
    assert json.loads(urllib.request.urlopen(req).read())["ok"] is True

    # guarded write requires bearer
    req = urllib.request.Request(base + "/api/providers", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(req)
    assert ei.value.code == 401

    # metrics is open
    assert json.loads(urllib.request.urlopen(base + "/api/metrics/savings").read())["zero_token_hits"] == 0


def _serve(d, port):
    import dearsoft_skillsd.app as appmod

    appmod.PORT = port
    d.start(block=True)


def _wait(url, timeout=25.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=0.5)
            return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("daemon did not start")
