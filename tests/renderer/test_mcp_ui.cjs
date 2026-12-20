"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const mcpPage = require(path.join(SRC_DIR, "shell", "mcp_page.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 12;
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

function makeServer(id, name, bindings) {
  return {
    id,
    name,
    transport: "stdio",
    command: "uvx",
    args: ["mcp-server-fetch"],
    env: {},
    env_secret_keys: ["GITHUB_TOKEN"],
    headers: {},
    header_secret_keys: [],
    url: "",
    description: "Fetch pages",
    tags: ["web"],
    homepage: "",
    docs_url: "",
    bindings: bindings || {
      claude: { enabled: true, sync_error: null },
      codex: { enabled: false, sync_error: "broken file" },
    },
  };
}

function baseClient(overrides) {
  const calls = [];
  const base = {
    listMcp: async () => ({
      ok: true,
      data: {
        servers: [makeServer("mcp-1", "fetch")],
        apps: [
          { id: "claude", label: "Claude Code" },
          { id: "codex", label: "Codex" },
        ],
        templates: [
          {
            id: "fetch",
            name: "fetch",
            title: "Fetch",
            transport: "stdio",
            command: "uvx",
            args: ["mcp-server-fetch"],
            description: "Fetch web pages",
          },
        ],
      },
    }),
  };
  const names = Object.keys(overrides || {});
  for (const name of names) base[name] = overrides[name];
  const client = {};
  for (const name of Object.keys(base)) {
    client[name] = async (...args) => {
      calls.push({ name, args });
      return base[name](...args);
    };
  }
  return { client, calls };
}

test("daemon bridge allows MCP routes", () => {
  const allowed = [
    ["GET", "/api/mcp"],
    ["GET", "/api/mcp/templates"],
    ["POST", "/api/mcp", { name: "fetch" }],
    ["GET", "/api/mcp/mcp-123"],
    ["PUT", "/api/mcp/mcp-123", { args: ["x"] }],
    ["DELETE", "/api/mcp/mcp-123"],
    ["PUT", "/api/mcp/mcp-123/bindings", { bindings: { claude: true } }],
    ["POST", "/api/mcp/mcp-123/sync", {}],
    ["POST", "/api/mcp/sync", {}],
    ["POST", "/api/mcp/parse", { config: "{}" }],
    ["POST", "/api/mcp/import-scan", {}],
    ["POST", "/api/mcp/import", { app_id: "claude" }],
    ["POST", "/api/mcp/mcp-123/test", {}],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/mcp-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/mcp", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/mcp/../secret").ok, false);
});

test("daemon client covers MCP routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listMcp();
  await client.mcpTemplates();
  await client.createMcpServer({ name: "fetch" });
  await client.updateMcpServer("mcp-1", { args: ["x"] });
  await client.deleteMcpServer("mcp-1");
  await client.updateMcpBindings("mcp-1", { claude: true });
  await client.syncMcpServer("mcp-1");
  await client.syncAllMcp();
  await client.parseMcpConfig("{}");
  await client.scanMcp();
  await client.importMcp("claude", ["uno"]);
  await client.testMcpServer("mcp-1", {});

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/mcp",
      "GET /api/mcp/templates",
      "POST /api/mcp",
      "PUT /api/mcp/mcp-1",
      "DELETE /api/mcp/mcp-1",
      "PUT /api/mcp/mcp-1/bindings",
      "POST /api/mcp/mcp-1/sync",
      "POST /api/mcp/sync",
      "POST /api/mcp/parse",
      "POST /api/mcp/import-scan",
      "POST /api/mcp/import",
      "POST /api/mcp/mcp-1/test",
    ]
  );
  assert.deepEqual(calls[5].body, { bindings: { claude: true } });
  assert.deepEqual(calls[10].body, { app_id: "claude", names: ["uno"] });
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("parseKeyValueText handles JSON, KEY=VALUE and rejects invalid input", () => {
  assert.deepEqual(mcpPage.parseKeyValueText('{"A":"1","B":2}', "Environment"), {
    A: "1",
    B: "2",
  });
  assert.deepEqual(
    mcpPage.parseKeyValueText('DEBUG=1\nTOKEN="abc def"\nEMPTY=', "Environment"),
    { DEBUG: "1", TOKEN: "abc def", EMPTY: "" }
  );
  assert.deepEqual(mcpPage.parseKeyValueText("", "Headers"), {});
  assert.throws(() => mcpPage.parseKeyValueText("not-valid", "Environment"));
  assert.throws(() => mcpPage.parseKeyValueText("[1,2]", "Environment"));
});

test("renderMcpPage renders matrix, forms, parse and scan panels", () => {
  const state = mcpPage.makeMcpState();
  state.loaded = true;
  state.servers = [makeServer("mcp-1", "fetch")];
  state.apps = [
    { id: "claude", label: "Claude Code" },
    { id: "codex", label: "Codex" },
  ];
  state.templates = [
    {
      id: "fetch",
      name: "fetch",
      title: "Fetch",
      transport: "stdio",
      command: "uvx",
      args: ["mcp-server-fetch"],
    },
  ];
  const html = mcpPage.renderMcpPage(state);
  assert.ok(html.includes('data-page="mcp"'));
  assert.ok(html.includes("MCP servers"));
  assert.ok(html.includes('data-action="mcp-new"'));
  assert.ok(html.includes('data-action="mcp-sync-all"'));
  assert.ok(html.includes('data-action="mcp-scan"'));
  assert.ok(html.includes('data-role="mcp-matrix"'));
  assert.ok(html.includes('data-mcp-server="mcp-1"'));
  assert.ok(html.includes("vault secrets"));
  assert.ok(html.includes('data-action="mcp-toggle-binding"'));
  assert.ok(html.includes('data-server-id="mcp-1" data-app-id="claude"'));
  assert.ok(html.includes('data-server-id="mcp-1" data-app-id="codex"'));
  assert.ok(html.includes("title=\"broken file\""));
  assert.ok(html.includes('data-action="mcp-edit"'));
  assert.ok(html.includes('data-action="mcp-test"'));
  assert.ok(html.includes('data-action="mcp-sync-one"'));
  assert.ok(html.includes('data-action="mcp-delete"'));

  state.form = {
    mode: "create",
    template_id: "fetch",
    name: "fetch",
    transport: "stdio",
    command: "uvx",
    argsText: "mcp-server-fetch",
    envText: '{"DEBUG":"1"}',
    url: "",
    headersText: "",
    description: "Fetch pages",
    tagsText: "web",
    homepage: "",
    docs_url: "",
    error: "",
  };
  const formHtml = mcpPage.renderMcpPage(state);
  assert.ok(formHtml.includes('data-form="mcp-server"'));
  assert.ok(formHtml.includes('name="template_id"'));
  assert.ok(formHtml.includes('value="fetch"'));
  assert.ok(formHtml.includes("mcp-server-fetch"));
  assert.ok(formHtml.includes("Fetch pages"));

  state.form = null;
  state.parseOpen = true;
  state.parseServers = [{ name: "time", transport: "stdio", command: "uvx" }];
  state.parseError = "bad config";
  const parseHtml = mcpPage.renderMcpPage(state);
  assert.ok(parseHtml.includes('data-form="mcp-parse"'));
  assert.ok(parseHtml.includes("bad config"));
  assert.ok(parseHtml.includes('data-action="mcp-create-parsed"'));
  assert.ok(parseHtml.includes("time"));

  state.parseOpen = false;
  state.scanApps = [
    {
      app_id: "claude",
      label: "Claude Code",
      path: "/home/.claude.json",
      managed: [],
      unmanaged: [
        { name: "uno", config: { command: "uvx", args: ["uno-mcp"] } },
      ],
    },
  ];
  const scanHtml = mcpPage.renderMcpPage(state);
  assert.ok(scanHtml.includes("Discover unmanaged MCP servers"));
  assert.ok(scanHtml.includes('data-action="mcp-import"'));
  assert.ok(scanHtml.includes('data-name="uno"'));
  assert.ok(scanHtml.includes("Import all"));
});

test("MCP controller loads, toggles, creates, parses, scans, imports, tests and deletes", async () => {
  let servers = [makeServer("mcp-1", "fetch")];
  const { client, calls } = baseClient({
    listMcp: async () => ({
      ok: true,
      data: {
        servers,
        apps: [
          { id: "claude", label: "Claude Code" },
          { id: "codex", label: "Codex" },
        ],
        templates: [
          {
            id: "fetch",
            name: "fetch",
            title: "Fetch",
            transport: "stdio",
            command: "uvx",
            args: ["mcp-server-fetch"],
            description: "Fetch web pages",
          },
        ],
      },
    }),
    updateMcpBindings: async (id, bindings) => {
      const server = servers.find((item) => item.id === id);
      for (const appId of Object.keys(bindings)) {
        server.bindings[appId] = { enabled: Boolean(bindings[appId]), sync_error: null };
      }
      return { ok: true, data: { ok: true, bindings: server.bindings, sync: { ok: true } } };
    },
    createMcpServer: async (payload) => {
      const created = makeServer("mcp-2", payload.name, {
        claude: { enabled: false, sync_error: null },
        codex: { enabled: false, sync_error: null },
      });
      Object.assign(created, payload);
      servers = servers.concat([created]);
      return { ok: true, data: { ok: true, server: created, sync: { ok: true } } };
    },
    updateMcpServer: async () => ({ ok: true, data: { ok: true, sync: { ok: true } } }),
    parseMcpConfig: async () => ({
      ok: true,
      data: {
        ok: true,
        servers: [
          {
            name: "time",
            transport: "stdio",
            command: "uvx",
            args: ["mcp-server-time"],
            env: {},
            headers: {},
          },
        ],
      },
    }),
    scanMcp: async () => ({
      ok: true,
      data: {
        apps: [
          {
            app_id: "claude",
            label: "Claude Code",
            path: "/home/.claude.json",
            managed: [],
            unmanaged: [{ name: "uno", config: { command: "uvx" } }],
          },
        ],
      },
    }),
    importMcp: async () => ({
      ok: true,
      data: { ok: true, created: [{ id: "mcp-3", name: "uno" }], skipped: [] },
    }),
    testMcpServer: async () => ({
      ok: true,
      data: { ok: true, detail: "command found: /usr/bin/uvx" },
    }),
    syncMcpServer: async () => ({ ok: true, data: { ok: true, results: {} } }),
    syncAllMcp: async () => ({ ok: true, data: { ok: true, results: {} } }),
    deleteMcpServer: async (id) => {
      servers = servers.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id } };
    },
  });
  const root = makeRoot();
  const page = mcpPage.createMcpPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes('data-mcp-server="mcp-1"'));
  assert.equal(calls[0].name, "listMcp");

  root.handlers.change({
    target: {
      dataset: { action: "mcp-toggle-binding", serverId: "mcp-1", appId: "codex" },
      checked: true,
      getAttribute: () => "",
    },
  });
  await flush();
  const toggleCall = calls.find((call) => call.name === "updateMcpBindings");
  assert.deepEqual(toggleCall.args, ["mcp-1", { codex: true }]);
  assert.ok(root.innerHTML.includes('data-app-id="codex" checked'));

  clickAction(root, { action: "mcp-new" });
  assert.ok(root.innerHTML.includes('data-form="mcp-server"'));
  root.handlers.change({
    target: {
      dataset: { field: "template_id" },
      value: "fetch",
      getAttribute: () => "",
    },
  });
  assert.ok(root.innerHTML.includes("mcp-server-fetch"));

  root.handlers.submit({
    target: formWith(
      { form: "mcp-server" },
      {
        name: "fetch-copy",
        transport: "stdio",
        command: "uvx",
        args: "mcp-server-fetch\n--json",
        env: "DEBUG=1\nGITHUB_TOKEN=secret-token",
        headers: "{}",
        description: "Fetch copy",
        tags: "web, fetch, web",
        homepage: "",
        docs_url: "",
      }
    ),
    preventDefault() {},
  });
  await flush();
  const createCall = calls.find((call) => call.name === "createMcpServer");
  assert.equal(createCall.args[0].name, "fetch-copy");
  assert.deepEqual(createCall.args[0].args, ["mcp-server-fetch", "--json"]);
  assert.deepEqual(createCall.args[0].env, {
    DEBUG: "1",
    GITHUB_TOKEN: "secret-token",
  });
  assert.deepEqual(createCall.args[0].tags, ["web", "fetch"]);

  clickAction(root, { action: "mcp-parse-toggle" });
  assert.ok(root.innerHTML.includes('data-form="mcp-parse"'));
  root.handlers.submit({
    target: formWith({ form: "mcp-parse" }, { config: '{"mcpServers":{}}' }),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.find((call) => call.name === "parseMcpConfig").args[0], '{"mcpServers":{}}');
  assert.ok(root.innerHTML.includes('data-action="mcp-create-parsed"'));
  clickAction(root, { action: "mcp-create-parsed", index: "0" });
  assert.ok(root.innerHTML.includes('data-form="mcp-server"'));
  assert.ok(root.innerHTML.includes('value="time"'));
  clickAction(root, { action: "mcp-cancel-form" });
  assert.ok(!root.innerHTML.includes('data-form="mcp-server"'));

  clickAction(root, { action: "mcp-scan" });
  await flush();
  assert.ok(root.innerHTML.includes("Discover unmanaged MCP servers"));
  clickAction(root, { action: "mcp-import", appId: "claude", name: "uno" });
  await flush();
  const importCall = calls.find((call) => call.name === "importMcp");
  assert.deepEqual(importCall.args, ["claude", ["uno"]]);

  clickAction(root, { action: "mcp-test", serverId: "mcp-1" });
  await flush();
  assert.ok(root.innerHTML.includes("Test OK"));
  assert.ok(root.innerHTML.includes("/usr/bin/uvx"));

  clickAction(root, { action: "mcp-sync-all" });
  await flush();
  assert.ok(calls.some((call) => call.name === "syncAllMcp"));

  clickAction(root, { action: "mcp-delete", serverId: "mcp-1" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "mcp-delete", serverId: "mcp-1" });
  await flush();
  assert.ok(calls.some((call) => call.name === "deleteMcpServer"));
  assert.ok(!root.innerHTML.includes('data-mcp-server="mcp-1"'));
});

test("MCP renderer sources pass node syntax checks", () => {
  for (const file of [
    path.join(SRC_DIR, "shell", "mcp_page.js"),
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
    console.log(`renderer MCP UI tests: ${passed} passed`);
  }
})();
