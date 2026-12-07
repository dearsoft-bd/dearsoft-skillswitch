"""Phase 3 tests: provider registry, 5-tier fallback router, exporters."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path.home() / "projects" / "dearsoft-skills-engine"))

from dearsoft_skillsd.auth_vault import AuthVault  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.index_cache import IndexCache  # noqa: E402
from dearsoft_skillsd.providers.registry import ProviderRegistry  # noqa: E402
from dearsoft_skillsd.providers.router import FallbackRouter  # noqa: E402
from dearsoft_skillsd.providers import exporters  # noqa: E402
from dearsoft_skillsd.adapters._jsonutil import read_json  # noqa: E402


def _stack(tmp_path):
    return Store(db_path=tmp_path / "s.db"), AuthVault(vault_dir=tmp_path)


def test_registry_add_and_keyring(tmp_path, monkeypatch):
    monkeypatch.setattr("dearsoft_skillsd.auth_vault._try_keyring", lambda: None)
    store, vault = _stack(tmp_path)
    vault.unlock("pw")
    reg = ProviderRegistry(store, vault)
    rec = reg.add({"id": "ds", "display_name": "DeepSeek", "protocol": "openai-compatible",
                   "tier": "paid-fallback", "base_url": "https://api.deepseek.com/v1",
                   "default_model": "deepseek-chat"}, api_key="sk-secret")
    assert rec["keyring_ref"] == "provider/ds"
    assert vault.get_secret("provider/ds") == "sk-secret"
    # key never lands in sqlite
    assert "sk-secret" not in str(store.list_providers())


def test_registry_preset(tmp_path):
    store, vault = _stack(tmp_path)
    reg = ProviderRegistry(store, vault)
    rec = reg.add_preset("local-llamacpp")
    assert rec["tier"] == "local"
    assert "8081" in rec["base_url"]


def test_router_tier0_local_skill(tmp_path):
    skills = tmp_path / "skills"
    sk = skills / "demo"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: demo\ndescription: demo skill\n---\nRun the demo task now.")
    store, vault = _stack(tmp_path)
    index = IndexCache(skills_dirs=[skills])
    router = FallbackRouter(index, store, vault)
    res = router.route("demo task")
    assert res.tier == 0
    assert res.source == "skills"
    assert store.savings_summary()["zero_token_hits"] == 1


def test_router_tier5_safe_error(tmp_path):
    skills = tmp_path / "skills" / "empty"
    skills.mkdir(parents=True)
    store, vault = _stack(tmp_path)
    index = IndexCache(skills_dirs=[skills])
    # no providers, no local LLM -> safe error
    router = FallbackRouter(index, store, vault, local_llm_url="http://127.0.0.1:9/v1")
    res = router.route("totally unmatched task zzz")
    assert res.tier == 5
    assert res.source == "error"


def test_exporter_keeps_dearsoft_first(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    p = home / ".claude.json"
    p.write_text('{"mcpServers": {"other": {"command": "x"}}}')
    prov = {"id": "ds", "base_url": "https://api.deepseek.com/v1", "default_model": "deepseek-chat"}
    out = exporters.export("claude", prov, home=home)
    assert out["ok"] is True
    data = read_json(p)
    assert next(iter(data["mcpServers"])) == "dearsoft-skills"
    assert "other" in data["mcpServers"]
    assert data["env"]["DEARSOFT_PROVIDER_BASE_URL"] == prov["base_url"]


def test_exporter_dearsoft_ai_env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    prov = {"id": "ds", "base_url": "https://x/v1", "default_model": "m"}
    out = exporters.export("dearsoft-ai", prov, api_key="sk-1", home=home)
    assert out["ok"] is True
    env = (home / "dearsoft-ai" / ".env").read_text()
    assert "DEARSOFT_PROVIDER_API_KEY=sk-1" in env
    assert "DEARSOFT_PROVIDER_BASE_URL=https://x/v1" in env