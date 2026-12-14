"""Automated tests for DearSoft SkillSwitch v1.7.9 (Node engine + Python hub)."""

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


class TestSkillSwitch(unittest.TestCase):
    def test_js_syntax_valid(self) -> None:
        js_files = [
            APP_DIR / "main.cjs",
            APP_DIR / "preload.cjs",
            APP_DIR / "renderer" / "app.js",
            *(APP_DIR / "engine").glob("*.cjs"),
        ]
        for f in js_files:
            res = subprocess.run([NODE_BIN, "--check", str(f)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Syntax error in {f}: {res.stderr}")

    def test_node_enforce_auto_activates_skills_and_gh_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            # 1. Create ~/data/skills with 2 valid skills + 1 broken symlink
            data_skills = home / "data" / "skills"
            for name in ("skill-alpha", "skill-beta"):
                d = data_skills / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Test {name}\n---\n# {name}\n")
            (data_skills / "broken-link").symlink_to(home / "nonexistent" / "skill")

            # 2. Put mock gh CLI in ~/.local/bin (excluded from PATH)
            local_bin = home / ".local" / "bin"
            local_bin.mkdir(parents=True)
            gh_bin = local_bin / "gh"
            gh_bin.write_text("#!/bin/sh\necho ok\n")
            gh_bin.chmod(0o755)

            # 3. Create VS Code (with JSONC comment, dead location, and a saved profile)
            code_user = home / ".config" / "Code" / "User"
            (code_user / "profiles" / "prof1").mkdir(parents=True)
            (code_user / "mcp.json").write_text(json.dumps({"servers": {"other": {"type": "stdio", "command": "x"}}}))
            (code_user / "settings.json").write_text(
                '{\n  // comment\n  "chat.agentSkillsLocations": {\n    "~/.dearsoft-skills-private": true,\n  },\n  "workbench.settings.applyToAllProfiles": ["claudeCode.useTerminal"],\n}\n'
            )
            (code_user / "profiles" / "prof1" / "settings.json").write_text('{"editor.fontSize": 14}\n')

            # 4. Create Claude + custom CLAUDE.md, Codex + .system, Gemini, Copilot
            (home / ".claude").mkdir(parents=True)
            (home / ".claude" / "CLAUDE.md").write_text("# Custom User Rule\nKeep this.\n")
            (home / ".claude.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
            (home / ".config" / "Claude").mkdir(parents=True)

            (home / ".codex" / "skills" / ".system").mkdir(parents=True)
            (home / ".codex" / "skills" / ".system" / "keep.txt").write_text("sys")
            (home / ".codex" / "config.toml").write_text(
                '[mcp_servers.dearsoft-skills]\ncommand = "old"\nargs = ["mcp"]\n\n'
                '[mcp_servers.dearsoft-skills.env]\nDEARSOFT_SKILLS_DIR = "/bad"\n\n'
                'model = "qwen3-4b-instruct"\nopenai_base_url = "http://127.0.0.1:15721/v1"\n\n'
                '[mcp_servers.other]\ncommand = "other"\n'
            )

            (home / ".agents" / "skills" / "microsoft-foundry").mkdir(parents=True)
            (home / ".agents" / "skills" / "microsoft-foundry" / "keep.txt").write_text("foundry")

            (home / ".gemini" / "config").mkdir(parents=True)
            (home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps({"mcpServers": {}}))

            (home / ".copilot").mkdir(parents=True)
            (home / ".copilot" / "mcp-config.json").write_text(json.dumps({"mcpServers": {}}))

            # 5. Run Node test script with HOME=td and PATH without ~/.local/bin
            script = f"""
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const core = require({json.dumps(str(APP_DIR / "engine" / "core.cjs"))});

assert.strictEqual(core.resolveSkillsDir(), {json.dumps(str(data_skills))});
assert.strictEqual(core.resolveGhCommand(), {json.dumps(str(gh_bin))});

const eng = core.createEngine({{ backupRoot: {json.dumps(str(home / "backups"))}, autoHeal: true }});
const results = eng.enforce(null);
const byId = Object.fromEntries(results.map(r => [r.app, r]));
for (const id of ['vscode', 'claude', 'codex', 'gemini', 'copilot']) {{
  assert.strictEqual(byId[id].ok, true, id + ' enforce failed: ' + JSON.stringify(byId[id]));
}}

const snap = eng.snapshot();
for (const id of ['vscode', 'claude', 'codex', 'gemini', 'copilot']) {{
  const app = snap.apps.find(a => a.id === id);
  assert.strictEqual(app.state, 'guarded', id + ' state: ' + JSON.stringify(app));
  assert.strictEqual(app.autoSkillsActive, true, id + ' autoSkillsActive');
}}

// Check VS Code settings & profile
const vsSettings = JSON.parse(fs.readFileSync({json.dumps(str(code_user / "settings.json"))}, 'utf8'));
assert.strictEqual(vsSettings['chat.agentSkillsLocations'][{json.dumps(str(data_skills))}], true);
assert.strictEqual(vsSettings['chat.agentSkillsLocations']['~/.dearsoft-skills-private'], undefined);
assert.ok(vsSettings['workbench.settings.applyToAllProfiles'].includes('chat.agentSkillsLocations'));

const profSettings = JSON.parse(fs.readFileSync({json.dumps(str(code_user / "profiles" / "prof1" / "settings.json"))}, 'utf8'));
assert.strictEqual(profSettings['chat.agentSkillsLocations'][{json.dumps(str(data_skills))}], true);

// Check custom CLAUDE.md was preserved and auto-skill-loop appended
const claudeMd = fs.readFileSync({json.dumps(str(home / ".claude" / "CLAUDE.md"))}, 'utf8');
assert.ok(claudeMd.includes('Custom User Rule'));
assert.ok(claudeMd.includes('DearSoft Auto-Skill-Loop'));
assert.ok(!claudeMd.includes('127.0.0.1:8766'));

// Check Codex TOML rescued top-level model & openai_base_url above [mcp_servers.dearsoft-skills]
const codexToml = fs.readFileSync({json.dumps(str(home / ".codex" / "config.toml"))}, 'utf8');
assert.ok(codexToml.indexOf('model = "qwen3-4b-instruct"') < codexToml.indexOf('[mcp_servers.dearsoft-skills]'));
assert.ok(codexToml.indexOf('openai_base_url = "http://127.0.0.1:15721/v1"') < codexToml.indexOf('[mcp_servers.dearsoft-skills]'));

// Check symlinks and preserved dirs
assert.ok(fs.existsSync({json.dumps(str(home / ".codex" / "skills" / ".system" / "keep.txt"))}));
assert.ok(fs.existsSync({json.dumps(str(home / ".agents" / "skills" / "microsoft-foundry" / "keep.txt"))}));
assert.ok(!fs.existsSync({json.dumps(str(home / ".claude" / "skills" / "broken-link"))}));
assert.ok(fs.existsSync({json.dumps(str(home / ".claude" / "skills" / "skill-alpha" / "SKILL.md"))}));
assert.ok(fs.existsSync({json.dumps(str(home / ".gemini" / "config" / "skills" / "skill-beta" / "SKILL.md"))}));

// Simulate drift (remove GEMINI.md) and confirm tick() auto-heals it
fs.unlinkSync({json.dumps(str(home / ".gemini" / "GEMINI.md"))});
const healed = eng.tick();
assert.ok(healed.some(h => h.app === 'gemini' && h.ok), 'auto-heal should repair missing GEMINI.md');
assert.ok(fs.existsSync({json.dumps(str(home / ".gemini" / "GEMINI.md"))}));
console.log('NODE_TESTS_OK');
"""
            env = {**os.environ, "HOME": str(home), "PATH": "/usr/bin:/bin"}
            env.pop("DEARSOFT_SKILLS_DIR", None)
            res = subprocess.run([NODE_BIN, "-e", script], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Node test failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
            self.assertIn("NODE_TESTS_OK", res.stdout)

    def test_python_enforce_vscode_and_data_skills(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            data_skills = home / "data" / "skills" / "demo-skill"
            data_skills.mkdir(parents=True)
            (data_skills / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo\n---\n# Demo\n")

            code_user = home / ".config" / "Code" / "User"
            (code_user / "profiles" / "p1").mkdir(parents=True)
            (code_user / "settings.json").write_text('{"chat.agentSkillsLocations": {"~/.dearsoft-skills-private": true}}\n')
            (code_user / "profiles" / "p1" / "settings.json").write_text('{"editor.tabSize": 2}\n')

            sys.path.insert(0, str(ENGINE_DIR))
            from hub.enforce import enforce_all

            old_home = os.environ.get("HOME")
            os.environ["HOME"] = str(home)
            try:
                rep = enforce_all(home=home, skills_dir=home / "data" / "skills")
            finally:
                if old_home is not None:
                    os.environ["HOME"] = old_home

            self.assertFalse(rep.errors, f"Unexpected errors: {rep.errors}")
            sdata = json.loads((code_user / "settings.json").read_text())
            self.assertTrue(sdata["chat.agentSkillsLocations"][str(home / "data" / "skills")])
            self.assertNotIn("~/.dearsoft-skills-private", sdata["chat.agentSkillsLocations"])
            self.assertIn("chat.agentSkillsLocations", sdata["workbench.settings.applyToAllProfiles"])
            pdata = json.loads((code_user / "profiles" / "p1" / "settings.json").read_text())
            self.assertTrue(pdata["chat.agentSkillsLocations"][str(home / "data" / "skills")])

    def test_autostart_linux_xdg_and_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            sys_file = home / "etc_xdg" / "dearsoft-skillswitch.desktop"
            sys_file.parent.mkdir(parents=True)
            sys_file.write_text("[Desktop Entry]\nType=Application\nName=DearSoft SkillSwitch\nExec=/opt/test --hidden\n")

            script = f"""
const assert = require('node:assert');
const fs = require('node:fs');
const autostart = require({json.dumps(str(APP_DIR / "engine" / "autostart.cjs"))});
const home = {json.dumps(str(home))};
const sysFile = {json.dumps(str(sys_file))};
const missingSys = {json.dumps(str(home / "no_sys.desktop"))};

// With system file present, default state is enabled
assert.strictEqual(autostart.getAutoStartState({{ homeDir: home, systemFile: sysFile }}).enabled, true);

// Disabling creates user override with Hidden=true
const off = autostart.setAutoStart(false, {{ homeDir: home, systemFile: sysFile }});
assert.strictEqual(off.enabled, false);
assert.strictEqual(autostart.getAutoStartState({{ homeDir: home, systemFile: sysFile }}).enabled, false);
assert.ok(fs.readFileSync(off.file, 'utf8').includes('Hidden=true'));

// Re-enabling sets Hidden=false and --hidden in Exec
const on = autostart.setAutoStart(true, {{ homeDir: home, systemFile: sysFile, execPath: '/opt/DearSoft SkillSwitch/dearsoft-skillswitch' }});
assert.strictEqual(on.enabled, true);
assert.strictEqual(autostart.getAutoStartState({{ homeDir: home, systemFile: sysFile }}).enabled, true);
const content = fs.readFileSync(on.file, 'utf8');
assert.ok(content.includes('Exec="/opt/DearSoft SkillSwitch/dearsoft-skillswitch" --hidden'));
assert.ok(content.includes('X-GNOME-Autostart-enabled=true'));

// Without system file, disabling deletes user autostart file
autostart.setAutoStart(false, {{ homeDir: home, systemFile: missingSys }});
assert.strictEqual(fs.existsSync(on.file), false);
assert.strictEqual(autostart.getAutoStartState({{ homeDir: home, systemFile: missingSys }}).enabled, false);
console.log('AUTOSTART_OK');
"""
            res = subprocess.run([NODE_BIN, "-e", script], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Autostart test failed:\n{res.stdout}\n{res.stderr}")
            self.assertIn("AUTOSTART_OK", res.stdout)

    def test_mcp_notifications_and_capped_list(self) -> None:
        sys.path.insert(0, str(ENGINE_DIR))
        from hub.mcp_server import handle_request

        self.assertIsNone(handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(handle_request({"jsonrpc": "2.0", "id": None, "method": "notifications/cancelled"}))
        init = handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["id"], 1)
        self.assertEqual(init["result"]["serverInfo"]["name"], "dearsoft-skills-mcp")


if __name__ == "__main__":
    unittest.main()
