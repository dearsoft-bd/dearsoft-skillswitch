"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const toolsPage = require(path.join(SRC_DIR, "shell", "tools_page.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 24;
  for (let i = 0; i < count; i += 1) {
    chain = chain.then(() => new Promise((resolve) => setImmediate(resolve)));
  }
  return chain;
}

function makeRoot() {
  return {
    innerHTML: "",
    handlers: {},
    addEventListener(type, fn) {
      this.handlers[type] = fn;
    },
    removeEventListener(type) {
      delete this.handlers[type];
    },
    contains() {
      return true;
    },
    querySelector() {
      return null;
    },
  };
}

function clickAction(root, dataset) {
  const btn = { dataset, tagName: "BUTTON", getAttribute: () => "" };
  root.handlers.click({
    target: {
      closest: (selector) => (selector === "[data-action]" ? btn : null),
    },
    preventDefault() {},
  });
}

function formWith(dataset, values) {
  return {
    dataset,
    elements: {
      namedItem: (name) => ({
        value: values[name] != null ? String(values[name]) : "",
        checked: Boolean(values[name]),
      }),
    },
  };
}

const TOOLS = [
  {
    id: "claude",
    label: "Claude Code",
    binary: "claude",
    package: "@anthropic-ai/claude-code",
    installed: true,
    path: "/usr/bin/claude",
    version: "2.1.0",
    version_ok: true,
    duplicate_locations: ["/usr/bin/claude", "/usr/local/bin/claude"],
    duplicate_warning: true,
    install_supported: true,
    install_hint: "npm install -g @anthropic-ai/claude-code",
  },
  {
    id: "hermes",
    label: "Hermes",
    binary: "hermes",
    package: null,
    installed: false,
    path: "",
    version: "",
    version_ok: false,
    duplicate_locations: [],
    duplicate_warning: false,
    install_supported: false,
    install_hint: "Install Hermes with its official installer.",
  },
  {
    id: "codex",
    label: "Codex",
    binary: "codex",
    package: "@openai/codex",
    installed: true,
    path: "/usr/bin/codex",
    version: "0.5.0",
    version_ok: true,
    duplicate_locations: ["/usr/bin/codex"],
    duplicate_warning: false,
    install_supported: true,
    install_hint: "npm install -g @openai/codex",
  },
];

const NODE = {
  installed: true,
  path: "/usr/bin/node",
  version: "v20.11.0",
  ok: true,
  minimum: "18.0.0",
};

const ENV = {
  ok: true,
  entries: [
    {
      variable: "ANTHROPIC_AUTH_TOKEN",
      app: "claude",
      impact: "Overrides the Claude Code auth token",
      severity: "high",
      secret: true,
      value: "sk-…56",
      masked: true,
    },
    {
      variable: "HTTP_PROXY",
      app: "network",
      impact: "Routes outbound HTTP traffic through a proxy",
      severity: "medium",
      secret: false,
      value: "http://127.0.0.1:8080",
      masked: false,
    },
  ],
  conflicts: [
    {
      id: "env:claude",
      app: "claude",
      severity: "high",
      variables: ["ANTHROPIC_AUTH_TOKEN"],
      message: "Environment variables override claude configuration.",
      resolution: "unset ANTHROPIC_AUTH_TOKEN",
    },
  ],
  conflict_count: 1,
  unset_commands: ["unset ANTHROPIC_AUTH_TOKEN"],
};

test("daemon bridge allows M5 routes with slow timeouts", () => {
  const cases = [
    ["GET", "/api/tools", 10000],
    ["GET", "/api/tools/env", 10000],
    ["POST", "/api/tools/claude/action", 30000],
    ["GET", "/api/projects", 10000],
    ["POST", "/api/projects", 10000],
    ["POST", "/api/projects/proj-1/switch", 10000],
    ["GET", "/api/cloud/sync/config", 10000],
    ["POST", "/api/cloud/sync/upload", 30000],
    ["POST", "/api/cloud/sync/download", 30000],
    ["POST", "/api/cloud/sync/restore", 30000],
    ["GET", "/api/data/info", 10000],
    ["POST", "/api/data/sql/import", 30000],
    ["POST", "/api/data/db-backups", 10000],
    ["POST", "/api/deeplinks/preview", 10000],
  ];
  for (const [method, route, timeoutMs] of cases) {
    const res = validateDaemonRequest(
      method,
      route,
      method === "GET" || method === "DELETE" ? undefined : {}
    );
    assert.equal(res.ok, true, `${method} ${route}: ${res.error}`);
    assert.equal(res.timeoutMs, timeoutMs, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/toolsevil").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/data/../tools").ok, false);
});

test("daemon client maps tools and M5 system methods", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listTools();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/tools", body: undefined });
  await client.toolsEnv();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/tools/env", body: undefined });
  await client.runToolAction("claude", { action: "install", confirm: true });
  assert.deepEqual(calls.pop(), {
    method: "POST",
    route: "/api/tools/claude/action",
    body: { action: "install", confirm: true },
  });
  await client.listProjects();
  assert.equal(calls.pop().route, "/api/projects");
  await client.createProject({ name: "A" });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/projects", body: { name: "A" } });
  await client.switchProject("proj-1");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/projects/proj-1/switch", body: {} });
  await client.updateCloudSyncConfig({ enabled: true });
  assert.deepEqual(calls.pop(), { method: "PUT", route: "/api/cloud/sync/config", body: { enabled: true } });
  await client.uploadCloudSync();
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/cloud/sync/upload", body: {} });
  await client.restoreCloudSync({ dry_run: true });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/cloud/sync/restore", body: { dry_run: true } });
  await client.dataInfo();
  assert.equal(calls.pop().route, "/api/data/info");
  await client.exportSql(true);
  assert.equal(calls.pop().route, "/api/data/sql/export?include_usage=1");
  await client.importSql({ sql: "SELECT 1", dry_run: true });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/data/sql/import", body: { sql: "SELECT 1", dry_run: true } });
  await client.createDbBackup("evening");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/data/db-backups", body: { label: "evening" } });
  await client.renameDbBackup("id.sqlite3", "new");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/data/db-backups/id.sqlite3/rename", body: { label: "new" } });
  await client.deleteDbBackup("id.sqlite3");
  assert.deepEqual(calls.pop(), { method: "DELETE", route: "/api/data/db-backups/id.sqlite3", body: undefined });
  await client.previewDeepLink("ccswitch://v1/import?resource=skill&repo=a/b");
  assert.deepEqual(calls.pop(), {
    method: "POST",
    route: "/api/deeplinks/preview",
    body: { url: "ccswitch://v1/import?resource=skill&repo=a/b" },
  });
});

test("Tools page renders tools, node, conflicts, filter and action result", () => {
  const state = toolsPage.makeToolsState();
  state.loaded = true;
  state.tools = JSON.parse(JSON.stringify(TOOLS));
  state.node = JSON.parse(JSON.stringify(NODE));
  state.summary = { total: 3, installed: 2, missing: 1, duplicate_warnings: 1 };
  state.env = JSON.parse(JSON.stringify(ENV));
  state.confirm = "claude:upgrade";
  state.actionResult = {
    toolId: "codex",
    action: "upgrade",
    result: {
      ok: false,
      returncode: 1,
      argv: ["/usr/bin/npm", "install", "-g", "@openai/codex@latest"],
      stdout: "partial output",
      stderr: "install failed",
    },
  };

  let html = toolsPage.renderToolsPage(state);
  assert.ok(html.includes('data-page="tools"'));
  assert.ok(html.includes('data-role="tools-list"'));
  assert.ok(html.includes('data-tool-id="claude"'));
  assert.ok(html.includes('data-tool-id="hermes"'));
  assert.ok(html.includes('data-tool-id="codex"'));
  assert.ok(html.includes("Claude Code"));
  assert.ok(html.includes("Installed 2 / 3 · missing 1 · duplicate warnings 1"));
  assert.ok(html.includes("Duplicate"));
  assert.ok(html.includes("/usr/bin/claude · /usr/local/bin/claude"));
  assert.ok(html.includes("Confirm upgrade"));
  assert.ok(html.includes('data-action="tool-action" data-tool-id="claude" data-tool-action="install"'));
  assert.ok(html.includes('data-tool-action="uninstall"'));
  assert.ok(html.includes("Install Hermes with its official installer."));
  assert.ok(html.includes('data-role="tools-node"') || html.includes('data-role="node-status"'));
  assert.ok(html.includes("Node OK"));
  assert.ok(html.includes("v20.11.0"));
  assert.ok(html.includes('data-role="env-conflicts"'));
  assert.ok(html.includes('data-conflict-id="env:claude"'));
  assert.ok(html.includes("Environment variables override claude configuration."));
  assert.ok(html.includes("unset ANTHROPIC_AUTH_TOKEN"));
  assert.ok(html.includes("sk-…56"));
  assert.ok(html.includes("masked"));
  assert.ok(html.includes("http://127.0.0.1:8080"));
  assert.ok(html.includes('data-role="tool-action-result"'));
  assert.ok(html.includes("result-failed"));
  assert.ok(html.includes("partial output"));
  assert.ok(html.includes("install failed"));
  assert.ok(html.includes("/usr/bin/npm install -g @openai/codex@latest"));

  state.filter = "hermes";
  html = toolsPage.renderToolsPage(state);
  assert.ok(html.includes('data-tool-id="hermes"'));
  assert.ok(!html.includes('data-tool-id="claude"'));
  assert.ok(!html.includes('data-tool-id="codex"'));

  state.filter = "";
  state.node = { installed: true, path: "/opt/node", version: "v16.1.0", ok: false, minimum: "18.0.0" };
  html = toolsPage.renderToolsPage(state);
  assert.ok(html.includes("Node too old"));
  assert.ok(html.includes("older than the required 18.0.0"));

  state.node = { installed: false, path: "", version: "", ok: false, minimum: "18.0.0" };
  html = toolsPage.renderToolsPage(state);
  assert.ok(html.includes("Node missing"));
  assert.ok(html.includes("Node.js 18.0.0+ is required"));
});

test("Tools controller loads, filters, confirms and runs actions", async () => {
  const calls = [];
  let tools = JSON.parse(JSON.stringify(TOOLS));
  let actionResult = {
    ok: true,
    action: "install",
    tool_id: "claude",
    argv: ["/usr/bin/npm", "install", "-g", "@anthropic-ai/claude-code"],
    returncode: 0,
    stdout: "added package",
    stderr: "",
  };
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const client = {
    listTools: async () => {
      calls.push({ name: "listTools" });
      return {
        ok: true,
        data: { tools: clone(tools), node: clone(NODE), summary: { total: 3, installed: 2, missing: 1, duplicate_warnings: 1 } },
      };
    },
    toolsEnv: async () => {
      calls.push({ name: "toolsEnv" });
      return { ok: true, data: clone(ENV) };
    },
    runToolAction: async (toolId, payload) => {
      calls.push({ name: "runToolAction", args: [toolId, payload] });
      if (payload.action === "upgrade") {
        return {
          ok: true,
          data: {
            ok: false,
            action: "upgrade",
            tool_id: toolId,
            argv: ["/usr/bin/npm", "install", "-g", "@openai/codex@latest"],
            returncode: 1,
            stdout: "partial",
            stderr: "upgrade failed stderr",
          },
        };
      }
      const tool = tools.find((item) => item.id === toolId);
      tool.installed = true;
      tool.version = "2.1.0";
      tool.version_ok = true;
      return { ok: true, data: clone(actionResult) };
    },
  };
  const root = makeRoot();
  const page = toolsPage.createToolsPage({ root, client });
  await page.show();
  await flush();
  assert.deepEqual(calls.map((c) => c.name), ["listTools", "toolsEnv"]);
  assert.ok(root.innerHTML.includes('data-tool-id="claude"'));
  assert.ok(root.innerHTML.includes("Environment variables override claude configuration."));

  root.handlers.submit({
    target: formWith({ form: "tools-filter" }, { query: "hermes" }),
    preventDefault() {},
  });
  assert.ok(root.innerHTML.includes('data-tool-id="hermes"'));
  assert.ok(!root.innerHTML.includes('data-tool-id="claude"'));
  root.handlers.submit({
    target: formWith({ form: "tools-filter" }, { query: "" }),
    preventDefault() {},
  });
  assert.ok(root.innerHTML.includes('data-tool-id="claude"'));

  clickAction(root, { action: "tool-action", toolId: "claude", toolAction: "install" });
  assert.equal(calls.filter((c) => c.name === "runToolAction").length, 0);
  assert.ok(root.innerHTML.includes("Confirm install"));
  assert.ok(root.innerHTML.includes("Click Confirm install to continue for claude."));
  clickAction(root, { action: "tool-action", toolId: "claude", toolAction: "install" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "runToolAction").pop().args, [
    "claude",
    { action: "install", confirm: true },
  ]);
  assert.ok(root.innerHTML.includes("install completed for claude."));
  assert.ok(root.innerHTML.includes("added package"));
  assert.ok(root.innerHTML.includes("result-ok"));
  assert.ok(calls.filter((c) => c.name === "listTools").length >= 2);

  clickAction(root, { action: "tool-action", toolId: "codex", toolAction: "upgrade" });
  assert.ok(root.innerHTML.includes("Confirm upgrade"));
  clickAction(root, { action: "tool-action", toolId: "codex", toolAction: "upgrade" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "runToolAction").pop().args, [
    "codex",
    { action: "upgrade", confirm: true },
  ]);
  assert.ok(root.innerHTML.includes("upgrade failed for codex (exit 1)."));
  assert.ok(root.innerHTML.includes("result-failed"));
  assert.ok(root.innerHTML.includes("partial"));
  assert.ok(root.innerHTML.includes("upgrade failed stderr"));

  clickAction(root, { action: "tools-refresh" });
  await flush();
  assert.ok(!root.innerHTML.includes('data-role="tool-action-result"'));
  assert.ok(calls.filter((c) => c.name === "listTools").length >= 3);
});

test("Tools page shows load error and syntax checks pass", async () => {
  const root = makeRoot();
  const fail = async () => ({ ok: false, error: "missing_bearer" });
  const client = { listTools: fail, toolsEnv: async () => ({ ok: true, data: ENV }) };
  const page = toolsPage.createToolsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));

  const appSource = require("node:fs").readFileSync(path.join(SRC_DIR, "shell", "app.js"), "utf8");
  assert.ok(appSource.includes("createToolsPage"));
  assert.ok(appSource.includes("tools: (pageOptions)"));
  for (const file of [
    path.join(SRC_DIR, "shell", "tools_page.js"),
    path.join(SRC_DIR, "shell", "api.js"),
    path.join(SRC_DIR, "shell", "app.js"),
    path.join(APP_DIR, "engine", "daemon-bridge.cjs"),
  ]) {
    const result = spawnSync(process.execPath, ["--check", file], { encoding: "utf8" });
    assert.equal(result.status, 0, `${file}: ${result.stderr}`);
  }
});

(async () => {
  let passed = 0;
  for (const entry of tests) {
    try {
      await entry.fn();
      passed += 1;
    } catch (error) {
      console.error(`FAIL ${entry.name}`);
      console.error(error && error.stack ? error.stack : error);
      process.exitCode = 1;
    }
  }
  if (!process.exitCode) {
    console.log(`renderer tools UI tests: ${passed} passed`);
  }
})();
