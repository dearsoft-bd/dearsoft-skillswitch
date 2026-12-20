from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.config_engine import (  # noqa: E402
    DotenvDocument,
    IntentJournal,
    JsonParseError,
    JsoncDocument,
    TomlDocument,
    atomic_write_text,
    backup_first_write,
    ensure_private_dir,
    external_change,
    file_fingerprint,
    loads_jsonc,
    parse_toml_value,
    render_toml_value,
    snapshot_file,
    strip_jsonc,
)

try:  # Python 3.11+
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None


# ------------------------------------------------------------------ JSONC


def test_strip_jsonc_removes_comments_and_trailing_commas_outside_strings():
    raw = """
    {
      // line comment
      "url": "https://example.com/a//b", /* block */
      "env": { "A": "x,}", },
      "s": "keep this /* not a comment */",
    }
    """
    data = loads_jsonc(raw)
    assert data["url"] == "https://example.com/a//b"
    assert data["env"]["A"] == "x,}"
    assert data["s"] == "keep this /* not a comment */"
    assert json.loads(strip_jsonc('{"x": "https://a//b"}'))["x"] == "https://a//b"


def test_strip_jsonc_handles_trailing_commas_before_closing_tokens():
    assert json.loads(strip_jsonc('{"a": [1, 2, 3,], "b": {"c": 1,},}')) == {"a": [1, 2, 3], "b": {"c": 1}}


def test_jsonc_document_roundtrip_preserves_key_order(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{\n  // keep me\n  "zeta": 1,\n  "alpha": {"keep": true,},\n}\n', encoding="utf-8")

    doc = JsoncDocument.read(path)
    doc.set("env.ANTHROPIC_BASE_URL", "https://api.example.com")
    doc.set("env.ANTHROPIC_API_KEY", "sk-test")
    doc.delete("zeta")
    doc.write(path, mode=0o600)

    loaded = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=lambda pairs: pairs)
    top_keys = [key for key, _ in loaded]
    assert top_keys == ["alpha", "env"]
    assert dict(loaded)["env"] == [
        ("ANTHROPIC_BASE_URL", "https://api.example.com"),
        ("ANTHROPIC_API_KEY", "sk-test"),
    ]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_jsonc_document_rejects_non_object_and_invalid_json():
    with pytest.raises(JsonParseError):
        JsoncDocument.loads("[1, 2]")
    with pytest.raises(JsonParseError):
        JsoncDocument.loads('{"a": }')


def test_jsonc_document_get_and_delete_missing():
    doc = JsoncDocument({"a": {"b": 1}})
    assert doc.get("a.b") == 1
    assert doc.get("a.missing", "fallback") == "fallback"
    assert doc.delete("a.missing") is False
    assert doc.delete("a.b") is True
    assert doc.data == {"a": {}}


# ------------------------------------------------------------------ atomic


def test_atomic_write_text_preserves_existing_mode_and_leaves_no_temp(tmp_path):
    path = tmp_path / "cfg.json"
    path.write_text("old", encoding="utf-8")
    os.chmod(path, 0o640)

    atomic_write_text(path, "new-content")

    assert path.read_text(encoding="utf-8") == "new-content"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cfg.json"]


def test_atomic_write_text_new_file_is_private(tmp_path):
    path = tmp_path / "nested" / "secret.json"
    atomic_write_text(path, "{}")
    assert path.read_text(encoding="utf-8") == "{}"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_external_change_detection(tmp_path):
    path = tmp_path / "cfg.txt"
    path.write_text("one", encoding="utf-8")
    fp = file_fingerprint(path)
    assert external_change(path, fp) is False

    path.write_text("two", encoding="utf-8")
    assert external_change(path, fp) is True
    assert external_change(tmp_path / "missing.txt", "abc") is True
    assert external_change(tmp_path / "missing.txt", None) is False


def test_ensure_private_dir(tmp_path):
    target = ensure_private_dir(tmp_path / "data")
    assert target.is_dir()
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o700


# ------------------------------------------------------------------ backups


def test_backup_first_write_creates_one_immutable_snapshot(tmp_path):
    cfg = tmp_path / "settings.json"
    cfg.write_text('{"v": 1}', encoding="utf-8")
    root = tmp_path / "backups"

    first = backup_first_write(cfg, root)
    assert first is not None and first.is_file()
    assert first.read_text(encoding="utf-8") == '{"v": 1}'
    assert first.parent.name == "live-first-write"

    cfg.write_text('{"v": 2}', encoding="utf-8")
    again = backup_first_write(cfg, root)
    assert again == first
    assert again.read_text(encoding="utf-8") == '{"v": 1}'

    assert backup_first_write(tmp_path / "missing.json", root) is None


def test_snapshot_file_copies_and_deduplicates_names(tmp_path):
    src = tmp_path / "config.toml"
    src.write_text("a = 1\n", encoding="utf-8")
    dest = tmp_path / "snaps"
    one = snapshot_file(src, dest, label="codex")
    two = snapshot_file(src, dest, label="codex")
    assert one is not None and two is not None
    assert one != two
    assert one.read_text(encoding="utf-8") == "a = 1\n"


# -------------------------------------------------------------------- TOML


def test_toml_editor_preserves_comments_order_and_unrelated_lines():
    text = (
        "# Codex config\n"
        'model = "old-model"\n'
        "model_reasoning_effort = \"high\"  # keep comment\n"
        "\n"
        "[model_providers.custom]\n"
        'name = "custom"\n'
        'base_url = "https://old.example/v1"\n'
        "\n"
        "[mcp_servers.dearsoft-skills]\n"
        'command = "dearsoft-skills"\n'
        'args = ["mcp"]\n'
    )
    doc = TomlDocument(text)
    doc.set_value(None, "model", "gpt-5.6")
    doc.set_value("model_providers.custom", "base_url", "https://new.example/v1")
    doc.set_value("model_providers.custom", "wire_api", "responses")
    doc.set_value(None, "model_provider", "custom")
    rendered = doc.render()

    assert "# Codex config" in rendered
    assert "# keep comment" in rendered
    assert 'model = "gpt-5.6"' in rendered
    assert rendered.index('model = "gpt-5.6"') < rendered.index("[model_providers.custom]")
    assert 'base_url = "https://new.example/v1"' in rendered
    assert 'wire_api = "responses"' in rendered
    # untrimmed ordering of unrelated lines preserved
    assert rendered.index('name = "custom"') < rendered.index('wire_api = "responses"')
    assert '[mcp_servers.dearsoft-skills]' in rendered

    if tomllib is not None:
        parsed = tomllib.loads(rendered)
        assert parsed["model"] == "gpt-5.6"
        assert parsed["model_provider"] == "custom"
        assert parsed["model_providers"]["custom"]["base_url"] == "https://new.example/v1"
        assert parsed["model_providers"]["custom"]["wire_api"] == "responses"
        assert parsed["mcp_servers"]["dearsoft-skills"]["args"] == ["mcp"]


def test_toml_editor_creates_missing_section_and_removes_sections_and_keys():
    doc = TomlDocument('model = "x"\n\n[other]\nkey = 1\n')
    assert doc.set_value("model_providers.custom", "base_url", "https://api.example.com/v1") is True
    assert doc.has_key("model_providers.custom", "base_url")
    assert doc.get_value("model_providers.custom", "base_url") == "https://api.example.com/v1"

    assert doc.remove_key("other", "key") is True
    assert doc.remove_key("other", "key") is False
    assert doc.get_value(None, "model") == "x"

    assert doc.remove_section("model_providers.custom") is True
    assert "model_providers.custom" not in doc.section_names()
    assert doc.remove_section("does.not.exist") is False


def test_toml_editor_preserves_crlf_and_parses_values():
    doc = TomlDocument('model = "a"\r\nflag = true\r\nlimit = 10\r\nratio = 0.5\r\nlist = ["x", "y"]\r\n')
    assert doc.get_value(None, "flag") is True
    assert doc.get_value(None, "limit") == 10
    assert doc.get_value(None, "ratio") == 0.5
    assert doc.get_value(None, "list") == ["x", "y"]
    assert "\r\n" in doc.render()
    assert "\r\n" not in doc.render().replace("\r\n", "")


def test_toml_value_rendering_and_comment_stripping():
    assert render_toml_value(True) == "true"
    assert render_toml_value("a b") == '"a b"'
    assert render_toml_value(["mcp"]) == '["mcp"]'
    assert parse_toml_value('"hello # not a comment" # trailing') == "hello # not a comment"
    assert parse_toml_value("false # c") is False
    with pytest.raises(ValueError):
        render_toml_value(None)


# ------------------------------------------------------------------.env


def test_dotenv_editor_preserves_comments_and_updates_in_place():
    text = "# Gemini env\nGEMINI_API_KEY=old-key\nexport GOOGLE_GEMINI_BASE_URL=\"https://old.example\"\n\n# tail\n"
    doc = DotenvDocument(text)
    assert doc.get("GEMINI_API_KEY") == "old-key"
    doc.set("GEMINI_API_KEY", "new key#with specials")
    doc.set("GOOGLE_GEMINI_BASE_URL", "https://new.example")
    doc.set("GEMINI_MODEL", "gemini-2.5-pro")
    rendered = doc.render()

    assert "# Gemini env" in rendered
    assert "# tail" in rendered
    assert 'GEMINI_API_KEY="new key#with specials"' in rendered
    assert 'export GOOGLE_GEMINI_BASE_URL=https://new.example' in rendered
    assert "GEMINI_MODEL=gemini-2.5-pro" in rendered
    assert doc.get("GEMINI_API_KEY") == "new key#with specials"
    assert doc.get("GEMINI_MODEL") == "gemini-2.5-pro"

    assert doc.remove("GEMINI_MODEL") is True
    assert doc.remove("GEMINI_MODEL") is False
    assert "GEMINI_MODEL" not in doc.as_dict()


def test_dotenv_handles_quotes_and_empty_values():
    doc = DotenvDocument("")
    doc.set("EMPTY", "")
    doc.set("QUOTED", 'say "hi"')
    assert doc.get("EMPTY") == ""
    assert doc.get("QUOTED") == 'say "hi"'
    assert 'EMPTY=""' in doc.render()
    assert 'QUOTED="say \\"hi\\""' in doc.render()


# ----------------------------------------------------------------- journal


def test_intent_journal_begin_complete_recover(tmp_path):
    journal = IntentJournal(tmp_path)
    first = journal.begin("codex", "switch", {"card": "abc"})
    second = journal.begin("claude", "switch", {"card": "def"})
    assert len(journal.list("pending")) == 2

    journal.complete(first, result={"ok": True})
    assert [item["id"] for item in journal.list("pending")] == [second]
    assert journal.get(first)["state"] == "done"

    third = journal.begin("gemini", "switch", {})
    calls = []

    def handler(record):
        calls.append(record["id"])
        if record["id"] == second:
            raise RuntimeError("upstream config locked")
        return {"recovered": record["id"]}

    processed = journal.recover(handler)
    assert calls == [second, third]
    assert processed[0]["ok"] is False and "locked" in processed[0]["error"]
    assert processed[1]["ok"] is True
    assert journal.get(second)["state"] == "failed"
    assert journal.get(third)["state"] == "done"
    assert journal.list("pending") == []


def test_intent_journal_survives_corrupt_files(tmp_path):
    journal = IntentJournal(tmp_path)
    journal.begin("codex", "switch", {})
    bad = journal.root / "broken.json"
    journal.root.mkdir(parents=True, exist_ok=True)
    bad.write_text("{not json", encoding="utf-8")
    assert len(journal.list("pending")) == 1
