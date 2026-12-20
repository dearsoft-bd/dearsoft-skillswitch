"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");
const BUILD_SCRIPT = path.join(APP_DIR, "scripts", "build-renderer.cjs");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const appPage = require(path.join(SRC_DIR, "shell", "app_page.js"));
const settingsPage = require(path.join(SRC_DIR, "shell", "settings_page.js"));
const { DEFAULT_APPS } = require(path.join(SRC_DIR, "shell", "routes.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 8;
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

test("daemon bridge allows routing routes", () => {
  const allowed = [
    ["GET", "/api/routing/status"],
    ["GET", "/api/routing/service"],
    ["PUT", "/api/routing/service", { host: "127.0.0.1", port: 8790 }],
    ["POST", "/api/routing/start", {}],
    ["POST", "/api/routing/stop", {}],
    ["POST", "/api/routing/rotate-key", {}],
    ["POST", "/api/routing/switch-all-direct", {}],
    ["GET", "/api/apps/codex/routing"],
    ["PUT", "/api/apps/codex/routing", { mode: "routing" }],
    ["PUT", "/api/apps/codex/routing/queue", { queue: ["c1"] }],
    ["GET", "/api/apps/codex/failover-settings"],
    ["PUT", "/api/apps/codex/failover-settings", { max_retries: 2 }],
    ["POST", "/api/apps/codex/routing/apply", {}],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/routing-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/routing/status", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/routing/../secret").ok, false);
});

test("daemon client covers routing service and per-app routing routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.routingStatus();
  await client.getRoutingService();
  await client.updateRoutingService({ host: "127.0.0.1", port: 8791 });
  await client.startRoutingService();
  await client.stopRoutingService();
  await client.rotateRoutingKey();
  await client.switchAllDirect();
  await client.getAppRouting("codex");
  await client.updateAppRouting("codex", { mode: "routing" });
  await client.updateRoutingQueue("codex", ["c1", "c2"]);
  await client.getFailoverSettings("codex");
  await client.updateFailoverSettings("codex", { max_retries: 2 });
  await client.applyAppRouting("codex", {});

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/routing/status",
      "GET /api/routing/service",
      "PUT /api/routing/service",
      "POST /api/routing/start",
      "POST /api/routing/stop",
      "POST /api/routing/rotate-key",
      "POST /api/routing/switch-all-direct",
      "GET /api/apps/codex/routing",
      "PUT /api/apps/codex/routing",
      "PUT /api/apps/codex/routing/queue",
      "GET /api/apps/codex/failover-settings",
      "PUT /api/apps/codex/failover-settings",
      "POST /api/apps/codex/routing/apply",
    ]
  );
  assert.deepEqual(calls[2].body, { host: "127.0.0.1", port: 8791 });
  assert.deepEqual(calls[9].body, { queue: ["c1", "c2"] });
  assert.deepEqual(calls[12].body, {});
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("settings local routing markup renders status, config and actions", () => {
  const html = settingsPage.renderRoutingSection({
    routing: {
      status: {
        running: true,
        address: "http://127.0.0.1:8790",
        access_key_configured: true,
        access_key_masked: "sk-ds-…abcd",
        stats: { requests: 4, streamed: 1, errors: 0 },
        routed_apps: { claude: { base_url: "http://127.0.0.1:8790/claude" } },
      },
      config: {
        host: "127.0.0.1",
        port: 8790,
        auto_start: true,
        restore_direct_on_quit: true,
      },
      error: "",
    },
  });
  assert.ok(html.includes("Local routing gateway"));
  assert.ok(html.includes("running"));
  assert.ok(html.includes("http://127.0.0.1:8790"));
  assert.ok(html.includes("sk-ds-…abcd"));
  assert.ok(html.includes("Routed clients: 1"));
  assert.ok(html.includes('data-form="routing-service"'));
  assert.ok(html.includes('name="host" value="127.0.0.1"'));
  assert.ok(html.includes('name="port" type="number"'));
  assert.ok(html.includes('value="8790"'));
  assert.ok(html.includes('name="auto_start" checked'));
  assert.ok(html.includes('name="restore_direct_on_quit" checked'));
  assert.ok(html.includes('data-action="routing-start"'));
  assert.ok(html.includes('data-action="routing-stop"'));
  assert.ok(html.includes('data-action="routing-rotate-key"'));
  assert.ok(html.includes('data-action="routing-switch-all-direct"'));
});

test("settings controller saves and controls the routing service", async () => {
  const calls = [];
  let routingConfig = {
    host: "127.0.0.1",
    port: 8790,
    auto_start: false,
    restore_direct_on_quit: false,
    address: "http://127.0.0.1:8790",
    access_key_configured: false,
    access_key_masked: "",
  };
  let routingStatus = {
    running: false,
    address: "http://127.0.0.1:8790",
    stats: { requests: 0, streamed: 0, errors: 0 },
    routed_apps: {},
    config: routingConfig,
  };
  const client = {
    status: async () => ({ connected: true, reachable: true }),
    login: async () => ({ ok: true }),
    logout: async () => ({ ok: true }),
    getSettings: async () => ({
      ok: true,
      data: { settings: { language: "en", theme: "system" }, feature_flags: {} },
    }),
    listApps: async () => ({ ok: true, data: { apps: [] } }),
    listBackups: async () => ({ ok: true, data: { backups: [] } }),
    listUniversalProviders: async () => ({
      ok: true,
      data: { universal_providers: [], presets: [] },
    }),
    listIcons: async () => ({ ok: true, data: { icons: [], builtin: [] } }),
    routingStatus: async () => {
      calls.push(["routingStatus"]);
      return { ok: true, data: routingStatus };
    },
    updateRoutingService: async (payload) => {
      calls.push(["updateRoutingService", payload]);
      routingConfig = { ...routingConfig, ...payload, address: `http://${payload.host}:${payload.port}` };
      routingStatus = { ...routingStatus, address: routingConfig.address, config: routingConfig };
      return { ok: true, data: routingConfig };
    },
    startRoutingService: async () => {
      calls.push(["startRoutingService"]);
      routingStatus = { ...routingStatus, running: true, config: routingConfig };
      return {
        ok: true,
        data: { ok: true, status: routingStatus, config: routingConfig },
      };
    },
    stopRoutingService: async () => {
      calls.push(["stopRoutingService"]);
      routingStatus = { ...routingStatus, running: false, config: routingConfig };
      return {
        ok: true,
        data: { ok: true, status: routingStatus, config: routingConfig },
      };
    },
    rotateRoutingKey: async () => {
      calls.push(["rotateRoutingKey"]);
      routingConfig = {
        ...routingConfig,
        access_key_configured: true,
        access_key_masked: "sk-ds-…wxyz",
      };
      routingStatus = { ...routingStatus, config: routingConfig };
      return {
        ok: true,
        data: { ok: true, access_key_masked: "sk-ds-…wxyz", config: routingConfig },
      };
    },
    switchAllDirect: async () => {
      calls.push(["switchAllDirect"]);
      routingStatus = { ...routingStatus, routed_apps: {} };
      return {
        ok: true,
        data: { ok: true, results: { claude: { ok: true } }, remaining: [] },
      };
    },
  };
  const root = makeRoot();
  const page = settingsPage.createSettingsPage({ root, client });
  await page.show();
  assert.ok(root.innerHTML.includes("Local routing gateway"));
  assert.ok(root.innerHTML.includes("stopped"));
  assert.ok(calls.some((call) => call[0] === "routingStatus"));

  root.handlers.submit({
    target: formWith(
      { form: "routing-service" },
      {
        host: "127.0.0.1",
        port: "8791",
        auto_start: true,
        restore_direct_on_quit: false,
      }
    ),
    preventDefault() {},
  });
  await flush();
  const updateCall = calls.find((call) => call[0] === "updateRoutingService");
  assert.ok(updateCall);
  assert.deepEqual(updateCall[1], {
    host: "127.0.0.1",
    port: 8791,
    auto_start: true,
    restore_direct_on_quit: false,
  });
  assert.ok(root.innerHTML.includes("Routing service configuration saved."));
  assert.ok(root.innerHTML.includes('value="8791"'));

  clickAction(root, { action: "routing-start" });
  await flush();
  assert.ok(calls.some((call) => call[0] === "startRoutingService"));
  assert.ok(root.innerHTML.includes("Routing service started."));
  assert.ok(root.innerHTML.includes("running"));

  clickAction(root, { action: "routing-stop" });
  await flush();
  assert.ok(calls.some((call) => call[0] === "stopRoutingService"));
  assert.ok(root.innerHTML.includes("Routing service stopped."));

  clickAction(root, { action: "routing-rotate-key" });
  await flush();
  assert.ok(calls.some((call) => call[0] === "rotateRoutingKey"));
  assert.ok(root.innerHTML.includes("sk-ds-…wxyz"));

  clickAction(root, { action: "routing-switch-all-direct" });
  assert.ok(!calls.some((call) => call[0] === "switchAllDirect"));
  assert.ok(root.innerHTML.includes("Confirm switch all direct"));
  clickAction(root, { action: "routing-switch-all-direct" });
  await flush();
  assert.ok(calls.some((call) => call[0] === "switchAllDirect"));
  assert.ok(root.innerHTML.includes("Switched 1 routed client(s) back to direct configs."));
});

test("app routing panel markup renders mode, failover and settings", () => {
  const state = appPage.makeAppPageState("codex", { title: "Codex", description: "" });
  state.connection.connected = true;
  state.cards = [
    { id: "c1", name: "Card One", settings: {} },
    { id: "c2", name: "Card Two", settings: {} },
  ];
  state.status = { state: { mode: "routing", active_card_id: "c1", failover_enabled: true } };
  state.routing = {
    loaded: true,
    error: "",
    state: {
      mode: "routing",
      active_card_id: "c1",
      direct_card_id: "c1",
      failover_enabled: true,
    },
    settings: {
      max_retries: 2,
      retry_backoff_ms: 100,
      timeout_ms: 30000,
      failure_threshold: 4,
      cooldown_seconds: 20,
    },
    failover_queue: ["c1", "c2"],
    candidates: ["c1", "c2"],
    result: {
      ok: true,
      routing: {
        address: "http://127.0.0.1:8790",
        base_url: "http://127.0.0.1:8790/codex/v1",
        model: "gpt-5",
      },
    },
  };
  const html = appPage.renderAppPage(state);
  assert.ok(html.includes("Local routing"));
  assert.ok(html.includes('data-form="app-routing"'));
  assert.ok(html.includes('<option value="routing" selected>Routing (failover)</option>'));
  assert.ok(html.includes('<option value="c1" selected>Card One</option>'));
  assert.ok(html.includes('name="failover_enabled" checked'));
  assert.ok(html.includes('name="queue" value="c1, c2"'));
  assert.ok(html.includes('name="max_retries" type="number" min="0" max="5" value="2"'));
  assert.ok(html.includes('name="timeout_ms" type="number" min="1000" max="600000" value="30000"'));
  assert.ok(html.includes('data-action="routing-apply"'));
  assert.ok(html.includes("http://127.0.0.1:8790/codex/v1"));
});

test("app controller saves routing settings, queue and applies client routing", async () => {
  const calls = [];
  let routingData = {
    app_id: "codex",
    state: {
      mode: "direct",
      active_card_id: "c1",
      direct_card_id: "c1",
      failover_enabled: false,
    },
    settings: {
      max_retries: 1,
      retry_backoff_ms: 250,
      timeout_ms: 60000,
      failure_threshold: 3,
      cooldown_seconds: 30,
    },
    failover_queue: [],
    candidates: ["c1"],
  };
  const client = {
    status: async () => ({ connected: true, reachable: true }),
    login: async () => ({ ok: true }),
    logout: async () => ({ ok: true }),
    listCards: async (appId) => {
      calls.push(["listCards", appId]);
      return {
        ok: true,
        data: {
          cards: [
            { id: "c1", name: "Card One", settings: {} },
            { id: "c2", name: "Card Two", settings: {} },
          ],
        },
      };
    },
    appStatus: async (appId) => ({
      ok: true,
      data: { state: routingData.state, active_card: null, app_id: appId },
    }),
    getAppRouting: async (appId) => {
      calls.push(["getAppRouting", appId]);
      return { ok: true, data: routingData };
    },
    updateAppRouting: async (appId, payload) => {
      calls.push(["updateAppRouting", appId, payload]);
      routingData = {
        ...routingData,
        state: {
          ...routingData.state,
          mode: payload.mode,
          active_card_id: payload.active_card_id,
          direct_card_id: payload.direct_card_id,
          failover_enabled: payload.failover_enabled,
        },
        settings: payload.settings,
      };
      return { ok: true, data: routingData };
    },
    updateRoutingQueue: async (appId, queue) => {
      calls.push(["updateRoutingQueue", appId, queue]);
      routingData = { ...routingData, failover_queue: queue, candidates: queue };
      return { ok: true, data: routingData };
    },
    applyAppRouting: async (appId, payload) => {
      calls.push(["applyAppRouting", appId, payload]);
      return {
        ok: true,
        data: {
          ok: true,
          app_id: appId,
          routing: {
            address: "http://127.0.0.1:8790",
            base_url: "http://127.0.0.1:8790/codex/v1",
            model: "gpt-5",
          },
          result: { ok: true },
        },
      };
    },
  };
  const root = makeRoot();
  const page = appPage.createAppPage({
    root,
    client,
    getApps: () => DEFAULT_APPS,
  });
  await page.show("codex", { title: "Codex", description: "" });
  assert.ok(root.innerHTML.includes("Local routing"));
  assert.ok(calls.some((call) => call[0] === "getAppRouting" && call[1] === "codex"));

  root.handlers.submit({
    target: formWith(
      { form: "app-routing" },
      {
        mode: "routing",
        active_card_id: "c1",
        failover_enabled: true,
        max_retries: "2",
        retry_backoff_ms: "100",
        timeout_ms: "30000",
        failure_threshold: "4",
        cooldown_seconds: "20",
        queue: "c1, c2, c1",
      }
    ),
    preventDefault() {},
  });
  await flush(12);
  const updateCall = calls.find((call) => call[0] === "updateAppRouting");
  assert.ok(updateCall);
  assert.equal(updateCall[1], "codex");
  assert.deepEqual(updateCall[2], {
    mode: "routing",
    active_card_id: "c1",
    failover_enabled: true,
    settings: {
      max_retries: 2,
      retry_backoff_ms: 100,
      timeout_ms: 30000,
      failure_threshold: 4,
      cooldown_seconds: 20,
    },
    direct_card_id: "c1",
  });
  const queueCall = calls.find((call) => call[0] === "updateRoutingQueue");
  assert.ok(queueCall);
  assert.deepEqual(queueCall.slice(1), ["codex", ["c1", "c2"]]);
  assert.ok(root.innerHTML.includes("Saved routing settings for Codex."));
  assert.ok(root.innerHTML.includes('name="queue" value="c1, c2"'));
  assert.ok(root.innerHTML.includes('<option value="routing" selected>'));

  clickAction(root, { action: "routing-apply" });
  await flush(8);
  const applyCall = calls.find((call) => call[0] === "applyAppRouting");
  assert.ok(applyCall);
  assert.deepEqual(applyCall.slice(1), ["codex", {}]);
  assert.ok(root.innerHTML.includes("Applied local routing config for Codex"));
  assert.ok(root.innerHTML.includes("http://127.0.0.1:8790/codex/v1"));
});

test("renderer sources parse and bundle includes routing UI", () => {
  for (const file of [
    "shell/api.js",
    "shell/app_page.js",
    "shell/settings_page.js",
  ]) {
    const check = spawnSync(process.execPath, ["--check", path.join(SRC_DIR, file)], {
      encoding: "utf8",
    });
    assert.equal(check.status, 0, `${file}: ${check.stderr}`);
  }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "dss-routing-ui-"));
  try {
    const out = path.join(tmpDir, "app.js");
    const res = spawnSync(
      process.execPath,
      [BUILD_SCRIPT, "--renderer-dir", RENDERER_DIR, "--out", out],
      { encoding: "utf8" }
    );
    assert.equal(res.status, 0, res.stderr || res.stdout);
    const bundle = fs.readFileSync(out, "utf8");
    assert.ok(bundle.includes("renderRoutingPanel"));
    assert.ok(bundle.includes("renderRoutingSection"));
    assert.ok(bundle.includes("updateAppRouting"));
    const syntax = spawnSync(process.execPath, ["--check", out], { encoding: "utf8" });
    assert.equal(syntax.status, 0, syntax.stderr);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

async function main() {
  let passed = 0;
  let failed = 0;
  for (const item of tests) {
    try {
      await item.fn();
      passed += 1;
    } catch (error) {
      failed += 1;
      console.error(`FAIL: ${item.name}`);
      console.error(error && error.stack ? error.stack : error);
      process.exitCode = 1;
    }
  }
  if (!failed) console.log(`renderer routing UI tests: ${passed} passed`);
}

main();
