"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const CORE = path.resolve(__dirname, "../../app/engine/core.cjs");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dss-core-unreadable-"));
try {
  const codeUser = path.join(tmp, ".config", "Code", "User");
  fs.mkdirSync(codeUser, { recursive: true });
  const mcpFile = path.join(codeUser, "mcp.json");
  const broken = '{ "servers": { "other": { "command": "x" }, ';
  fs.writeFileSync(mcpFile, broken, "utf8");

  const script = `
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const core = require(${JSON.stringify(CORE)});
const home = process.env.HOME;
const mcpFile = path.join(home, ".config", "Code", "User", "mcp.json");
const broken = ${JSON.stringify(broken)};
const eng = core.createEngine({ backupRoot: path.join(home, "backups"), autoHeal: true });

let snap = eng.snapshot();
let vscode = snap.apps.find((a) => a.id === "vscode");
assert.equal(vscode.state, "unreadable");

const [fixed] = eng.enforce("vscode");
assert.equal(fixed.ok, true, "Fix now should guard vscode: " + JSON.stringify(fixed));
const data = JSON.parse(fs.readFileSync(mcpFile, "utf8"));
assert.equal(Object.keys(data.servers)[0], "dearsoft-skills");
assert.equal(fs.readFileSync(mcpFile + ".unreadable.bak", "utf8"), broken);
const backups = fs.readdirSync(path.join(home, "backups", "vscode"));
assert.ok(backups.length >= 1);

snap = eng.snapshot();
vscode = snap.apps.find((a) => a.id === "vscode");
assert.equal(vscode.state, "guarded");

// Auto-heal should also repair an unreadable mcp.json, not only drift.
fs.writeFileSync(mcpFile, "{ still broken", "utf8");
snap = eng.snapshot();
assert.equal(snap.apps.find((a) => a.id === "vscode").state, "unreadable");
const healed = eng.tick();
assert.ok(healed.some((item) => item.app === "vscode" && item.ok), "auto-heal should repair unreadable config");
assert.equal(JSON.parse(fs.readFileSync(mcpFile, "utf8")).servers["dearsoft-skills"] !== undefined, true);

// UTF-8 BOM JSONC should already parse without resetting the config.
fs.writeFileSync(mcpFile, "\\ufeff{\\n  // comment\\n  \\"servers\\": { \\"other\\": { \\"command\\": \\"x\\" }, },\\n}\\n", "utf8");
snap = eng.snapshot();
vscode = snap.apps.find((a) => a.id === "vscode");
assert.notEqual(vscode.state, "unreadable");
const [fixedBom] = eng.enforce("vscode");
assert.equal(fixedBom.ok, true);
const bomData = JSON.parse(fs.readFileSync(mcpFile, "utf8"));
assert.equal(Object.keys(bomData.servers)[0], "dearsoft-skills");
assert.ok(bomData.servers.other, "existing MCP server should be preserved for readable JSONC");
console.log("CORE_UNREADABLE_OK");
`;

  const res = spawnSync(process.execPath, ["-e", script], {
    env: { ...process.env, HOME: tmp },
    encoding: "utf8",
  });
  if (res.status !== 0) {
    console.error(res.stdout || "");
    console.error(res.stderr || "");
    process.exitCode = 1;
  } else {
    assert.ok(res.stdout.includes("CORE_UNREADABLE_OK"));
    console.log("core unreadable config repair tests: 1 passed");
  }
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
