"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP_DIR = path.resolve(__dirname, "../../app");
const SRC_DIR = path.join(APP_DIR, "renderer", "src", "shell");

const toolsPage = require(path.join(SRC_DIR, "tools_page.js"));
const { createDaemonClient } = require(path.join(SRC_DIR, "api.js"));
const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("WSL section renders availability states and distro tools", () => {
  const state = toolsPage.makeToolsState();
  assert.ok(state.wsl && Array.isArray(state.wsl.distros));
  assert.equal(state.wsl.selected, "");
  const initial = toolsPage.renderWslSection(state);
  assert.ok(initial.includes("WSL tools (Windows)"));
  assert.ok(initial.includes('data-action="wsl-refresh"'));
  assert.ok(initial.includes("Click Refresh WSL"));

  state.wsl.loaded = true;
  state.wsl.available = false;
  state.wsl.reason = "not_windows";
  assert.ok(toolsPage.renderWslSection(state).includes("only available on Windows"));
  state.wsl.reason = "wsl_not_found";
  assert.ok(toolsPage.renderWslSection(state).includes("wsl.exe was not found"));

  state.wsl.available = true;
  state.wsl.reason = "";
  state.wsl.distros = [
    { name: "Ubuntu", default: true },
    { name: "Debian", default: false },
  ];
  state.wsl.selected = "Ubuntu";
  state.wsl.tools = [
    {
      id: "claude",
      label: "Claude Code",
      binary: "claude",
      installed: true,
      path: "/home/u/.npm-global/bin/claude",
      install_supported: true,
    },
    {
      id: "grokbuild",
      label: "Grok Build",
      binary: "grok",
      installed: false,
      path: "",
      install_supported: false,
    },
    {
      id: "node",
      label: "Node.js",
      binary: "node",
      installed: true,
      path: "/usr/bin/node",
      install_supported: false,
    },
  ];
  const html = toolsPage.renderWslSection(state);
  assert.ok(html.includes("Ubuntu (default)"));
  assert.ok(html.includes('data-action="wsl-select" data-distro="Debian"'));
  assert.ok(html.includes("Claude Code"));
  assert.ok(html.includes("/home/u/.npm-global/bin/claude"));
  assert.ok(html.includes('data-action="wsl-tool-action"'));
  assert.ok(html.includes('data-tool-action="install"'));
  assert.ok(html.includes('data-tool-action="upgrade"'));
  assert.ok(html.includes('data-tool-action="uninstall"'));
  assert.ok(html.includes("Grok Build"));
  assert.ok(html.includes("Missing"));

  state.wsl.confirm = "Ubuntu:claude:install";
  assert.ok(toolsPage.renderWslSection(state).includes("Confirm install"));
  state.wsl.result = {
    distro: "Ubuntu",
    toolId: "claude",
    action: "install",
    result: {
      ok: true,
      argv: ["wsl.exe", "-d", "Ubuntu", "--", "npm", "install", "-g", "@anthropic-ai/claude-code"],
      stdout: "added 1 package",
    },
  };
  const withResult = toolsPage.renderWslSection(state);
  assert.ok(withResult.includes('data-role="wsl-action-result"'));
  assert.ok(withResult.includes("added 1 package"));
  assert.ok(withResult.includes("npm install -g"));

  state.wsl.error = "unknown_distro";
  assert.ok(toolsPage.renderWslSection(state).includes("banner-error"));
});

test("tools page includes WSL section and default state", () => {
  const state = toolsPage.makeToolsState();
  state.loaded = true;
  state.tools = [];
  state.node = { installed: true, ok: true, version: "v18.19.1", minimum: "18.0.0" };
  state.summary = { total: 0, installed: 0, missing: 0, duplicate_warnings: 0 };
  const html = toolsPage.renderToolsPage(state);
  assert.ok(html.includes('data-role="wsl-tools"'));
  assert.ok(html.includes('data-role="tools-list"'));
});

test("api client and daemon bridge allow WSL tool routes", async () => {
  const calls = [];
  const client = createDaemonClient({
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  });
  await client.wslDistros();
  await client.wslTools("Ubuntu 24.04");
  await client.runWslToolAction("Ubuntu 24.04", {
    tool_id: "claude",
    action: "install",
    confirm: true,
  });
  assert.deepEqual(calls, [
    { method: "GET", route: "/api/tools/wsl", body: undefined },
    { method: "GET", route: "/api/tools/wsl/Ubuntu%2024.04", body: undefined },
    {
      method: "POST",
      route: "/api/tools/wsl/Ubuntu%2024.04/action",
      body: { tool_id: "claude", action: "install", confirm: true },
    },
  ]);
  const check = validateDaemonRequest(
    "POST",
    "/api/tools/wsl/Ubuntu/action",
    { tool_id: "claude", action: "install", confirm: true }
  );
  assert.equal(check.ok, true);
  assert.equal(check.timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/tools/wsl/Ubuntu", undefined).timeoutMs, 10000);
});

test("tools page wires WSL actions and syntax checks", () => {
  const source = fs.readFileSync(path.join(SRC_DIR, "tools_page.js"), "utf8");
  assert.ok(source.includes("async function loadWslDistros"));
  assert.ok(source.includes("async function selectWslDistro"));
  assert.ok(source.includes("async function runWslAction"));
  assert.ok(source.includes('case "wsl-refresh"'));
  assert.ok(source.includes('case "wsl-select"'));
  assert.ok(source.includes('case "wsl-tool-action"'));
  const apiSource = fs.readFileSync(path.join(SRC_DIR, "api.js"), "utf8");
  assert.ok(apiSource.includes("/api/tools/wsl"));
  const bridgeSource = fs.readFileSync(path.join(APP_DIR, "engine", "daemon-bridge.cjs"), "utf8");
  assert.ok(bridgeSource.includes("\\/api\\/tools\\/wsl\\/[^/]+\\/action$"));
});

(async () => {
  let failed = 0;
  for (const t of tests) {
    let timer = null;
    try {
      const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("test timeout")), 5000);
      });
      await Promise.race([t.fn(), timeout]);
      console.log(`ok - ${t.name}`);
    } catch (error) {
      failed += 1;
      console.error(`FAIL - ${t.name}`);
      console.error(error && error.stack ? error.stack : error);
    } finally {
      if (timer) clearTimeout(timer);
    }
  }
  if (failed) process.exit(1);
  console.log(`${tests.length} WSL UI tests passed`);
})();
