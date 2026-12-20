"""M0-R regression tests — the four fixes that shipped in 1.7.10 (commit c0f40f8).

Drop this file into `<repo>/tests/` next to test_skillswitch.py and run:

    python3 -m unittest tests.test_skillswitch_1710_regressions -v
    # or from repo root:
    python3 -m pytest tests/test_skillswitch_1710_regressions.py -q

It guards against the 1.8.x branch losing the 1.7.10 fixes:
  1. Codex TOML top-level key ordering (JS core + Python enforce)
  2. MCP JSON-RPC notifications must not get responses; list/search capping
  3. Non-blocking Auto-Skill-Loop prompt + legacy prompt migration
  4. VS Code chat.agentSkillsLocations legacy path dedup
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
ENGINE_DIR = ROOT / "app" / "resources" / "engine"
NODE_BIN = "/home/dearsoft/.nvm/versions/node/v22.23.5/bin/node"
if not Path(NODE_BIN).exists():
    NODE_BIN = "node"


def _import_hub(module: str):
    if str(ENGINE_DIR) not in sys.path:
        sys.path.insert(0, str(ENGINE_DIR))
    for name in tuple(sys.modules):
        if name == "hub" or name.startswith("hub."):
            del sys.modules[name]
    imported = __import__(f"hub.{module}", fromlist=["*"])
    return imported


class Test1710Regressions(unittest.TestCase):
    # ------------------------------------------------------------------ MCP
    def test_mcp_notifications_get_no_response_and_list_search_are_capped(self) -> None:
        mcp = _import_hub("mcp_server")

        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "id": None, "method": "notifications/cancelled"}))
        self.assertIsNone(mcp.handle_request({"jsonrpc": "2.0", "id": None, "method": "ping"}))

        init = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIsNotNone(init)
        self.assertEqual(init["id"], 1)
        self.assertEqual(init["result"]["serverInfo"]["name"], "dearsoft-skills-mcp")

        class Skill:
            def __init__(self, i: int) -> None:
                self.name = f"skill-{i:02d}"
                self.category = "Test"
                self.description = "x" * 300

        class FakeHub:
            def list_skills(self, category=None):
                return [Skill(i) for i in range(45)]

            def search(self, q):
                return [Skill(i) for i in range(30)]

        old_hub = mcp.hub
        mcp.hub = FakeHub()
        try:
            listed = mcp.handle_request(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_skills", "arguments": {}}}
            )
            searched = mcp.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "search_skills", "arguments": {"query": "x"}},
                }
            )
        finally:
            mcp.hub = old_hub

        list_text = listed["result"]["content"][0]["text"]
        self.assertIn("Found 45 skills", list_text)
        self.assertIn("showing 40 of 45 skills", list_text)
        self.assertEqual(list_text.count("- **skill-"), 40)
        # list_skills descriptions capped to 140 chars
        self.assertIn("x" * 140, list_text)
        self.assertNotIn("x" * 141, list_text)

        search_text = searched["result"]["content"][0]["text"]
        self.assertIn("Found 30 matching skills", search_text)
        self.assertIn("showing 25 of 30 matches", search_text)
        self.assertEqual(search_text.count("- **skill-"), 25)

    # ---------------------------------------------------- Python enforce.py
    def test_python_enforce_rescues_codex_top_level_keys_and_non_blocking_prompt(self) -> None:
        enforce = _import_hub("enforce")
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            skills = home / "data" / "skills"
            (skills / "demo").mkdir(parents=True)
            (skills / "demo" / "SKILL.md").write_text("---\nname: demo\ndescription: Demo\n---\n# Demo\n")

            codex = home / ".codex"
            codex.mkdir(parents=True)
            cfg = codex / "config.toml"
            cfg.write_text(
                '[mcp_servers.dearsoft-skills]\ncommand = "old"\nargs = ["mcp"]\n\n'
                '[mcp_servers.dearsoft-skills.env]\nDEARSOFT_SKILLS_DIR = "/bad"\n\n'
                'model = "qwen3-4b-instruct"\nopenai_base_url = "http://127.0.0.1:15721/v1"\n\n'
                '[mcp_servers.other]\ncommand = "other"\n'
            )

            old_home = os.environ.get("HOME")
            os.environ["HOME"] = str(home)
            try:
                rep = enforce.enforce_all(home=home, skills_dir=skills)
            finally:
                if old_home is not None:
                    os.environ["HOME"] = old_home

            self.assertFalse(rep.errors, f"Unexpected enforce errors: {rep.errors}")
            text = cfg.read_text()
            self.assertLess(text.index('model = "qwen3-4b-instruct"'), text.index("[mcp_servers.dearsoft-skills]"))
            self.assertLess(text.index('openai_base_url = "http://127.0.0.1:15721/v1"'), text.index("[mcp_servers.dearsoft-skills]"))
            self.assertIn("[mcp_servers.other]", text)
            self.assertIn('DEARSOFT_SKILLS_DIR = ' + json.dumps(str(skills)), text)
            # env section must not contain the rescued keys
            env_part = text.split("[mcp_servers.dearsoft-skills.env]", 1)[1].split("[mcp_servers.other]", 1)[0]
            self.assertNotIn("model =", env_part)
            self.assertNotIn("openai_base_url", env_part)

            agents = (codex / "AGENTS.md").read_text()
            self.assertIn("non-blocking", agents.lower())
            self.assertNotIn("127.0.0.1:8766", agents)
            self.assertNotIn("Before spending provider tokens", agents)

    # ------------------------------------------- JS core.cjs (Node script)
    def test_node_js_1710_fixes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            data_skills = home / "data" / "skills"
            for name in ("skill-alpha", "skill-beta"):
                d = data_skills / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Test {name}\n---\n# {name}\n")

            # Legacy blocking prompt in CLAUDE.md (user rule must survive)
            (home / ".claude").mkdir(parents=True)
            (home / ".claude" / "CLAUDE.md").write_text(
                "# Custom User Rule\nKeep this.\n\n"
                "# DearSoft Auto-Skill-Loop (Zero-Token-First + Auto-Upsert)\n"
                "3. Token permission: POST http://127.0.0.1:8766/api/permission/request?wait=1 ... If denied, keep working with local skills.\n"
            )
            (home / ".claude.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))

            # Legacy blocking Copilot canonical prompt
            (home / ".copilot" / "instructions").mkdir(parents=True)
            (home / ".copilot" / "mcp-config.json").write_text(json.dumps({"mcpServers": {}}))
            copilot_prompt = home / ".copilot" / "instructions" / "dearsoft-auto-skill-loop.instructions.md"
            copilot_prompt.write_text(
                "---\ndescription: DearSoft Auto-Skill-Loop (Zero-Token-First + Auto-Upsert)\napplyTo: '**'\n---\n"
                "Before spending provider tokens, call resolve_task. POST http://127.0.0.1:8766/...\n"
            )

            # VS Code settings + profile with legacy private repo skill path
            code_user = home / ".config" / "Code" / "User"
            (code_user / "profiles" / "prof1").mkdir(parents=True)
            (code_user / "mcp.json").write_text(json.dumps({"servers": {"other": {"type": "stdio", "command": "x"}}}))
            legacy_path = str(home / "projects" / "dearsoft-skills-private" / "skills")
            (code_user / "settings.json").write_text(
                json.dumps(
                    {
                        "chat.agentSkillsLocations": {
                            "~/.dearsoft-skills-private": True,
                            legacy_path: True,
                        },
                        "workbench.settings.applyToAllProfiles": ["claudeCode.useTerminal"],
                    }
                )
            )
            (code_user / "profiles" / "prof1" / "settings.json").write_text(
                json.dumps({"editor.fontSize": 14, "chat.agentSkillsLocations": {legacy_path: True}})
            )

            # Codex config with swallowed top-level keys
            (home / ".codex").mkdir(parents=True)
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.write_text(
                '[mcp_servers.dearsoft-skills]\ncommand = "old"\nargs = ["mcp"]\n\n'
                '[mcp_servers.dearsoft-skills.env]\nDEARSOFT_SKILLS_DIR = "/bad"\n\n'
                'model = "qwen3-4b-instruct"\nopenai_base_url = "http://127.0.0.1:15721/v1"\n\n'
                '[mcp_servers.other]\ncommand = "other"\n'
            )

            script = f"""
const assert = require('node:assert');
const fs = require('node:fs');
const core = require({json.dumps(str(APP_DIR / "engine" / "core.cjs"))});
const home = {json.dumps(str(home))};

const eng = core.createEngine({{ backupRoot: {json.dumps(str(home / "backups"))} }});
const results = eng.enforce(null);
const byId = Object.fromEntries(results.map(r => [r.app, r]));

for (const id of ['vscode', 'claude', 'copilot', 'codex']) {{
  assert.strictEqual(byId[id].ok, true, id + ' enforce failed: ' + JSON.stringify(byId[id]));
}}

// 1) Codex TOML top-level keys rescued above the dearsoft block
const toml = fs.readFileSync({json.dumps(str(codex_cfg))}, 'utf8');
assert.ok(toml.indexOf('model = "qwen3-4b-instruct"') < toml.indexOf('[mcp_servers.dearsoft-skills]'));
assert.ok(toml.indexOf('openai_base_url = "http://127.0.0.1:15721/v1"') < toml.indexOf('[mcp_servers.dearsoft-skills]'));
assert.ok(toml.includes('[mcp_servers.other]'));

// 2) Non-blocking CLAUDE.md migration keeps user prefix, removes legacy blocking text
const claudeMd = fs.readFileSync({json.dumps(str(home / ".claude" / "CLAUDE.md"))}, 'utf8');
assert.ok(claudeMd.includes('Custom User Rule'));
assert.ok(claudeMd.includes('non-blocking'));
assert.ok(!claudeMd.includes('127.0.0.1:8766'));
assert.ok(!claudeMd.includes('Before spending provider tokens'));

// 3) Legacy Copilot canonical prompt rewritten
const copilot = fs.readFileSync({json.dumps(str(copilot_prompt))}, 'utf8');
assert.ok(copilot.includes('Optional Local Skills'));
assert.ok(!copilot.includes('127.0.0.1:8766'));
assert.ok(!copilot.includes('Before spending provider tokens'));

// 4) VS Code settings/profile drop the legacy private-repo path and keep the active skills dir
const vs = JSON.parse(fs.readFileSync({json.dumps(str(code_user / "settings.json"))}, 'utf8'));
const locs = vs['chat.agentSkillsLocations'];
assert.strictEqual(locs[{json.dumps(str(data_skills))}], true);
assert.strictEqual(locs[{json.dumps(legacy_path)}], undefined);
const prof = JSON.parse(fs.readFileSync({json.dumps(str(code_user / "profiles" / "prof1" / "settings.json"))}, 'utf8'));
assert.strictEqual(prof['chat.agentSkillsLocations'][{json.dumps(str(data_skills))}], true);
assert.strictEqual(prof['chat.agentSkillsLocations'][{json.dumps(legacy_path)}], undefined);

console.log('NODE_1710_OK');
"""
            env = {**os.environ, "HOME": str(home), "PATH": "/usr/bin:/bin"}
            env.pop("DEARSOFT_SKILLS_DIR", None)
            res = subprocess.run([NODE_BIN, "-e", script], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Node test failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
            self.assertIn("NODE_1710_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
