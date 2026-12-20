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
const { createPageHost } = require(path.join(SRC_DIR, "shell", "pages.js"));
const { parseRoute } = require(path.join(SRC_DIR, "shell", "router.js"));
const { DEFAULT_APPS, PAGES } = require(path.join(SRC_DIR, "shell", "routes.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 5;
  for (let i = 0; i < count; i += 1) {
    chain = chain.then(() => new Promise((resolve) => setImmediate(resolve)));
  }
  return chain;
}

function sampleState() {
  const state = appPage.makeAppPageState("claude", {
    title: "Claude Code",
    description: "Provider cards for Claude.",
  });
  state.connection.connected = true;
  state.cards = [
    {
      id: "c1",
      name: 'Acme <img src=x onerror="alert(1)">',
      category: "vendor",
      notes: "Primary relay",
      homepage: "https://acme.test",
      icon: null,
      provider_id: null,
      preset_id: null,
      kind: "api_key",
      enabled: true,
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
      has_credential: true,
      settings: {
        base_url: "https://api.acme.test",
        default_model: "claude-sonnet-4-5",
        models: ["claude-sonnet-4-5", "claude-haiku-4-5"],
        model_mapping: { sonnet: "claude-sonnet-4-5" },
        quick_toggles: { enable_tool_search: true },
      },
      endpoints: [
        { id: "e1", url: "https://api.acme.test", is_default: true, position: 0, last_latency_ms: 120 },
        { id: "e2", url: "https://backup.acme.test", is_default: false, position: 1, last_latency_ms: 900 },
      ],
      model_mappings: [
        {
          id: "mm1",
          role: "haiku",
          display_name: "Haiku",
          requested_model: "claude-haiku-4-5",
          supports_1m: false,
          extras: {},
          position: 0,
        },
      ],
    },
    {
      id: "c2",
      name: "Beta",
      category: "custom",
      notes: "",
      homepage: "",
      kind: "api_key",
      enabled: false,
      upstream_format: "openai_chat",
      upstream_stream_mode: "inherit",
      has_credential: false,
      settings: { base_url: "https://beta.test" },
      endpoints: [],
      model_mappings: [],
    },
  ];
  state.status = {
    active_card: state.cards[0],
    state: { active_card_id: "c1", mode: "direct" },
    restart_notice: "Restart hint: start a new Claude Code session to use the new provider.",
  };
  state.testing = {
    c1: {
      card_id: "c1",
      mode: "models",
      format: "anthropic_messages",
      ok: true,
      status_code: 200,
      latency_ms: 55,
      model_ids: ["m1", "m2"],
      models: [{ id: "m1" }, { id: "m2" }],
      error: null,
    },
  };
  state.speeds = {
    c1: {
      results: [
        {
          url: "https://api.acme.test",
          ok: true,
          status_code: 200,
          latency_ms: 120,
          band: "green",
          is_default: true,
          stored: true,
          error: null,
        },
        {
          url: "https://backup.acme.test",
          ok: false,
          status_code: 500,
          latency_ms: 900,
          band: "red",
          is_default: false,
          stored: false,
          error: null,
        },
      ],
    },
  };
  state.prefs = {
    hide_ai_attribution: true,
    disable_auto_upgrade: false,
    extension_integration: false,
    skip_first_run: false,
    parse_errors: {},
  };
  return state;
}

test("daemon bridge validates methods, routes and bodies", () => {
  const ok = validateDaemonRequest("GET", "/api/apps/claude/providers?query=x", undefined);
  assert.equal(ok.ok, true);
  assert.equal(ok.method, "GET");
  assert.equal(ok.timeoutMs, 10000);

  const slow = validateDaemonRequest("POST", "/api/apps/claude/providers/c1/test", { mode: "connectivity" });
  assert.equal(slow.ok, true);
  assert.equal(slow.timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/apps/claude/providers/c1/speedtest").timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/apps/claude/providers/c1/fetch-models").timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/presets?app=claude&query=x").ok, true);
  assert.equal(validateDaemonRequest("PUT", "/api/apps/claude/preferences", { hide_ai_attribution: true }).ok, true);
  assert.equal(validateDaemonRequest("DELETE", "/api/icons/icon-1").ok, true);
  assert.equal(validateDaemonRequest("GET", "/api/settings").ok, true);
  assert.equal(validateDaemonRequest("GET", "/api/backups").ok, true);

  const invalidCases = [
    ["PATCH", "/api/apps/claude/providers", undefined],
    ["GET", "http://127.0.0.1:8768/api/apps", undefined],
    ["GET", "/api/other", undefined],
    ["GET", "/api/apps/../etc/passwd", undefined],
    ["GET", "/api/apps/%2e%2e/etc", undefined],
    ["GET", "/api/apps/claude\\providers", undefined],
    ["GET", "/api/apps/claude/providers", { query: "x" }],
    ["POST", "/api/apps/claude/providers", ["array"]],
    ["POST", "/api/apps/claude/providers", "string"],
    ["POST", "/api/apps/claude/providers", { blob: "x".repeat(2 * 1024 * 1024 + 50) }],
  ];
  for (const [method, route, body] of invalidCases) {
    assert.equal(validateDaemonRequest(method, route, body).ok, false, `${method} ${route}`);
  }
});

test("daemon client builds routes and forwards bridge answers", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: { echo: route } };
    },
    daemonStatus: async () => ({ connected: true, reachable: true }),
    providerStoreLogin: async (profile, secret) => ({ ok: true, profile, hasSecret: Boolean(secret) }),
    providerStoreLogout: async () => ({ ok: true }),
  };
  const client = createDaemonClient(bridge);
  const status = await client.status();
  assert.deepEqual(status, { connected: true, reachable: true });
  const login = await client.login("default", "pw");
  assert.equal(login.ok, true);
  await client.listCards("claude");
  await client.createCard("claude", { name: "A" });
  await client.updateCard("claude", "card 1", { name: "B" });
  await client.deleteCard("claude", "card-2");
  await client.switchCard("claude", "card-3");
  await client.switchOfficial("claude");
  await client.appStatus("claude");
  await client.duplicateCard("claude", "card-4");
  await client.reorderCards("claude", ["a", "b"]);
  await client.speedtestCard("claude", "card-5");
  await client.testCard("claude", "card-6", { mode: "connectivity" });
  await client.fetchModels("claude", "card-7");
  await client.editorView("claude", "card-8");
  await client.claudePrefs();
  await client.updateClaudePrefs({ hide_ai_attribution: true });
  await client.queryPresets("claude", "my relay", "vendor");
  await client.createFromPreset("codex", { preset_id: "codex:openai" });

  const routes = calls.map((call) => `${call.method} ${call.route}`);
  assert.deepEqual(routes, [
    "GET /api/apps/claude/providers",
    "POST /api/apps/claude/providers",
    "PUT /api/apps/claude/providers/card%201",
    "DELETE /api/apps/claude/providers/card-2",
    "POST /api/apps/claude/providers/card-3/switch",
    "POST /api/apps/claude/switch-official",
    "GET /api/apps/claude/status",
    "POST /api/apps/claude/providers/card-4/duplicate",
    "POST /api/apps/claude/providers/reorder",
    "POST /api/apps/claude/providers/card-5/speedtest",
    "POST /api/apps/claude/providers/card-6/test",
    "POST /api/apps/claude/providers/card-7/fetch-models",
    "GET /api/apps/claude/providers/card-8/editor-view",
    "GET /api/apps/claude/preferences",
    "PUT /api/apps/claude/preferences",
    "GET /api/presets?app=claude&query=my%20relay&category=vendor",
    "POST /api/apps/codex/providers/from-preset",
  ]);
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
  assert.deepEqual(calls[1].body, { name: "A" });
  assert.deepEqual(calls[4].body, {});
  assert.equal(calls[6].body, undefined);
  assert.deepEqual(calls[8].body, { order: ["a", "b"] });
  assert.deepEqual(calls[14].body, { hide_ai_attribution: true });
  assert.deepEqual(calls[16].body, { preset_id: "codex:openai" });

  const missingClient = createDaemonClient({});
  const missing = await missingClient.listCards("claude");
  assert.equal(missing.ok, false);
  assert.equal(missing.error, "bridge_unavailable");
});

test("app page markup renders cards, results, prefs and modals", () => {
  const state = sampleState();
  const html = appPage.renderAppPage(state);
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img"));
  assert.ok(html.includes("Active: Acme"));
  assert.ok(html.includes('data-action="official"'));
  assert.ok(html.includes('data-action="open-presets"'));
  assert.ok(html.includes('data-action="test-model"'));
  assert.ok(html.includes('data-action="test-model-stream"'));
  assert.ok(html.includes('data-action="speedtest"'));
  assert.ok(html.includes('data-action="fetch-models"'));
  assert.ok(html.includes('data-action="delete"'));
  assert.ok(html.includes('data-action="switch" data-card="c1" disabled'));
  assert.ok(html.includes("latency-green"));
  assert.ok(html.includes("latency-red"));
  assert.ok(html.includes("Save models to card"));
  assert.ok(html.includes("Claude Code quick toggles"));
  assert.ok(html.includes('data-pref="hide_ai_attribution"'));
  assert.ok(html.includes("Provider cards for Claude."));
  assert.ok(html.includes("Restart hint: start a new Claude Code session"));
  assert.ok(html.includes('draggable="true"'));
  assert.ok(html.includes('data-action="open-url"'));
  assert.ok(html.includes("https://acme.test"));
  assert.ok(html.includes("Beta"));
  assert.ok(html.includes("Stored in vault"));
  assert.ok(html.includes("Not set"));

  state.connection.connected = false;
  state.connection.reachable = true;
  const gate = appPage.renderAppPage(state);
  assert.ok(gate.includes('data-form="login"'));
  assert.ok(gate.includes("Daemon status: reachable"));
  assert.ok(!gate.includes("cards-grid"));
  state.connection.connected = true;

  state.modal = { type: "editor" };
  state.editor = {
    mode: "create",
    saving: false,
    error: "",
    form: {
      name: "",
      category: "custom",
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
    },
    original: { models_text: "", model_mapping_text: "" },
  };
  const editorHtml = appPage.renderAppPage(state);
  assert.ok(editorHtml.includes('data-form="editor"'));
  assert.ok(editorHtml.includes("Add custom provider"));
  assert.ok(editorHtml.includes('name="qt_enable_tool_search"'));
  assert.ok(editorHtml.includes('data-modal="editor"'));

  state.editor = null;
  state.modal = { type: "preset" };
  state.presets = {
    loading: false,
    query: "",
    category: "all",
    categories: [],
    error: "",
    family: null,
    selected: null,
    form: {},
    rows: [
      {
        key: "family:acme",
        name: "Acme AI",
        group: "vendor",
        domain: "acme.test",
        version_count: 2,
        versions: [
          { id: "claude:acme-global", name: "Acme AI", version_label: "Global", base_url: "https://global.acme.test" },
          { id: "claude:acme-cn", name: "Acme AI", version_label: "China", base_url: "https://cn.acme.test" },
        ],
        preset: null,
      },
      {
        key: "claude:single",
        name: "Single",
        group: "vendor",
        domain: "single.test",
        version_count: 1,
        versions: [
          {
            id: "claude:single",
            name: "Single",
            group: "vendor",
            domain: "single.test",
            base_url: "https://single.test",
            upstream_format: "anthropic_messages",
            needs_routing: false,
          },
        ],
        preset: null,
      },
    ],
  };
  let presetHtml = appPage.renderAppPage(state);
  assert.ok(presetHtml.includes('data-action="preset-family"'));
  assert.ok(presetHtml.includes('data-key="family:acme"'));
  assert.ok(presetHtml.includes('data-preset="claude:single"'));
  assert.ok(presetHtml.includes("data-preset-query"));

  state.presets.family = state.presets.rows[0];
  presetHtml = appPage.renderAppPage(state);
  assert.ok(presetHtml.includes('data-preset="claude:acme-global"'));
  assert.ok(presetHtml.includes('data-preset="claude:acme-cn"'));
  assert.ok(presetHtml.includes("China"));
  assert.ok(presetHtml.includes("data-action=\"preset-back\""));

  state.presets.selected = state.presets.rows[0].versions[1];
  state.presets.form = { name: "Acme China", base_url: "https://cn.acme.test" };
  presetHtml = appPage.renderAppPage(state);
  assert.ok(presetHtml.includes('data-form="preset-add"'));
  assert.ok(presetHtml.includes('value="Acme China"'));
  assert.ok(presetHtml.includes("Add provider"));

  state.presets = null;
  state.modal = {
    type: "config",
    loading: false,
    error: "",
    view: {
      path: "/home/user/.claude/settings.json",
      files: [
        {
          label: "settings.json",
          path: "/home/user/.claude/settings.json",
          exists: true,
          changed: true,
          after: '{"env": {"ANTHROPIC_API_KEY": "<redacted>"}}',
        },
      ],
    },
  };
  const configHtml = appPage.renderAppPage(state);
  assert.ok(configHtml.includes('data-modal="config"'));
  assert.ok(configHtml.includes("config-preview"));
  assert.ok(configHtml.includes("settings.json"));
});

test("filters and editor payloads", () => {
  const state = sampleState();
  assert.equal(appPage.filterCards(state.cards, { query: "acme", category: "all", enabled: "all" }).length, 1);
  assert.equal(appPage.filterCards(state.cards, { query: "sonnet", category: "all", enabled: "all" }).length, 1);
  assert.equal(appPage.filterCards(state.cards, { query: "", category: "custom", enabled: "all" }).length, 1);
  assert.equal(appPage.filterCards(state.cards, { query: "", category: "all", enabled: "true" }).length, 1);
  assert.equal(appPage.filterCards(state.cards, { query: "", category: "all", enabled: "false" })[0].id, "c2");

  assert.deepEqual(appPage.parseEndpointsText("https://a.test\n* https://b.test\n\nhttps://c.test"), [
    { url: "https://a.test", is_default: false },
    { url: "https://b.test", is_default: true },
    { url: "https://c.test", is_default: false },
  ]);
  assert.deepEqual(appPage.parseEndpointsText("  "), []);
  assert.deepEqual(appPage.parseKeyValueLines("sonnet=claude-sonnet-4-5\n\nbad\nhaiku = h"), {
    sonnet: "claude-sonnet-4-5",
    haiku: "h",
  });
  assert.deepEqual(appPage.parseModelsText("m1\nm2 [1M]", "claude-desktop"), [
    "m1",
    { name: "m2", supports1m: true },
  ]);
  assert.deepEqual(appPage.parseModelsText("m1\nm2 [1m]", "claude"), ["m1", "m2 [1m]"]);
  assert.equal(appPage.modelsToText(["m1", { name: "m2", supports1m: true }], "claude-desktop"), "m1\nm2 [1m]");

  const created = appPage.buildEditorPayload(
    {
      name: " My Relay ",
      category: "custom",
      base_url: "https://relay.test",
      default_model: "m1",
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
      notes: "note",
      homepage: "",
      icon: "",
      api_key: "sk-secret",
      endpoints_text: "* https://relay.test\nhttps://relay2.test",
      models_text: "m1\nm2",
      model_mapping_text: "sonnet=m1",
      qt_enable_tool_search: "on",
      qt_disable_artifact_tool: "inherit",
      qt_disable_auto_mode_server_checks: "off",
    },
    { appId: "claude", isNew: true, original: {} }
  );
  assert.equal(created.ok, true);
  assert.equal(created.payload.name, "My Relay");
  assert.equal(created.payload.kind, "api_key");
  assert.equal(created.payload.base_url, "https://relay.test");
  assert.deepEqual(created.payload.endpoints, [
    { url: "https://relay.test", is_default: true },
    { url: "https://relay2.test", is_default: false },
  ]);
  assert.deepEqual(created.payload.settings, { models: ["m1", "m2"] });
  assert.deepEqual(created.payload.model_mapping, { sonnet: "m1" });
  assert.deepEqual(created.payload.quick_toggles, {
    enable_tool_search: true,
    disable_auto_mode_server_checks: false,
  });
  assert.equal(created.payload.api_key, "sk-secret");
  assert.equal(created.payload.icon, null);

  const minimal = appPage.buildEditorPayload(
    { name: "", category: "custom" },
    { appId: "codex", isNew: true, original: {} }
  );
  assert.deepEqual(minimal, { ok: false, error: "name_required" });

  const unchanged = appPage.buildEditorPayload(
    {
      name: "Acme",
      category: "vendor",
      base_url: "https://api.acme.test",
      default_model: "claude-sonnet-4-5",
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
      notes: "",
      homepage: "",
      icon: "",
      api_key: "",
      endpoints_text: "* https://api.acme.test",
      models_text: "m1\nm2",
      model_mapping_text: "sonnet=claude-sonnet-4-5",
      qt_enable_tool_search: "inherit",
      qt_disable_artifact_tool: "inherit",
      qt_disable_auto_mode_server_checks: "inherit",
    },
    {
      appId: "claude",
      isNew: false,
      original: { models_text: "m1\nm2", model_mapping_text: "sonnet=claude-sonnet-4-5" },
    }
  );
  assert.equal(unchanged.ok, true);
  assert.equal("settings" in unchanged.payload, false);
  assert.equal("model_mapping" in unchanged.payload, false);
  assert.equal("api_key" in unchanged.payload, false);
  assert.deepEqual(unchanged.payload.quick_toggles, {});
  assert.deepEqual(unchanged.payload.endpoints, [{ url: "https://api.acme.test", is_default: true }]);

  const cleared = appPage.buildEditorPayload(
    {
      name: "Acme",
      category: "vendor",
      base_url: "",
      default_model: "",
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
      icon: "",
      endpoints_text: "",
      models_text: "",
      model_mapping_text: "",
      qt_enable_tool_search: "inherit",
      qt_disable_artifact_tool: "inherit",
      qt_disable_auto_mode_server_checks: "inherit",
    },
    {
      appId: "claude",
      isNew: false,
      original: { models_text: "m1", model_mapping_text: "sonnet=m1" },
    }
  );
  assert.equal(cleared.payload.base_url, null);
  assert.equal(cleared.payload.default_model, null);
  assert.equal(cleared.payload.model_mapping, null);
  assert.deepEqual(cleared.payload.settings, { models: [] });
  assert.deepEqual(cleared.payload.endpoints, []);
});

function makeFakeClient(overrides) {
  const opts = overrides || {};
  const calls = [];
  const cards = opts.cards || [];
  const client = {
    calls,
    status: async () => opts.status || { connected: true, reachable: true },
    login: async (profile, secret) => {
      calls.push(["login", profile, secret]);
      return opts.loginResult || { ok: true };
    },
    logout: async () => ({ ok: true }),
    listCards: async (appId) => {
      calls.push(["listCards", appId]);
      return {
        ok: true,
        data: { cards: opts.currentCards ? opts.currentCards() : cards },
      };
    },
    appStatus: async (appId) => {
      calls.push(["appStatus", appId]);
      return {
        ok: true,
        data: opts.appStatus || { active_card: null, state: { active_card_id: null } },
      };
    },
    claudePrefs: async () => ({
      ok: true,
      data: {
        hide_ai_attribution: false,
        disable_auto_upgrade: false,
        extension_integration: false,
        skip_first_run: false,
        parse_errors: {},
      },
    }),
    switchCard: async (appId, cardId) => {
      calls.push(["switchCard", appId, cardId]);
      return { ok: true, data: { ok: true } };
    },
    switchOfficial: async () => ({ ok: true, data: { ok: true } }),
    updateClaudePrefs: async (changes) => {
      calls.push(["updateClaudePrefs", changes]);
      return { ok: true, data: {} };
    },
    queryPresets: async (appId, query, category) => {
      calls.push(["queryPresets", appId, query, category]);
      return {
        ok: true,
        data: opts.presetData || { rows: [], categories: [] },
      };
    },
    createFromPreset: async (appId, payload) => {
      calls.push(["createFromPreset", appId, payload]);
      return { ok: true, data: { ok: true, card: { id: "new-card", name: payload.name || "Preset" } } };
    },
    createCard: async (appId, payload) => {
      calls.push(["createCard", appId, payload]);
      return { ok: true, data: { ok: true, card: { id: "created", name: payload.name } } };
    },
    updateCard: async (appId, cardId, payload) => {
      calls.push(["updateCard", appId, cardId, payload]);
      return { ok: true, data: { ok: true, card: { id: cardId, name: payload.name || "x" } } };
    },
    deleteCard: async (appId, cardId) => {
      calls.push(["deleteCard", appId, cardId]);
      return { ok: true, data: { ok: true } };
    },
    duplicateCard: async () => ({ ok: true, data: { ok: true, card: { id: "dup", name: "Dup" } } }),
    reorderCards: async (appId, order) => {
      calls.push(["reorderCards", appId, order]);
      return { ok: true, data: { ok: true } };
    },
    speedtestCard: async () => ({ ok: true, data: { results: [] } }),
    testCard: async (appId, cardId, payload) => {
      calls.push(["testCard", appId, cardId, payload]);
      return {
        ok: true,
        data: {
          card_id: cardId,
          mode: payload.mode,
          ok: true,
          status_code: 200,
          latency_ms: 10,
          model_ids: [],
        },
      };
    },
    fetchModels: async (appId, cardId) => {
      calls.push(["fetchModels", appId, cardId]);
      return {
        ok: true,
        data: {
          card_id: cardId,
          mode: "models",
          ok: true,
          status_code: 200,
          latency_ms: 15,
          model_ids: ["m1"],
        },
      };
    },
    editorView: async () => ({ ok: true, data: { path: "/tmp/settings.json", files: [] } }),
  };
  return Object.assign(client, opts.client || {});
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

test("app page controller loads, switches, edits and creates providers", async () => {
  const card = sampleState().cards[0];
  const current = [card];
  const client = makeFakeClient({ cards: current, currentCards: () => current });
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => DEFAULT_APPS });
  await page.show("claude", { title: "Claude Code", description: "Provider cards" });
  assert.ok(root.innerHTML.includes("Acme"));
  assert.ok(root.innerHTML.includes("Claude Code quick toggles"));
  assert.equal(page.getState().connection.connected, true);
  assert.equal(typeof root.handlers.click, "function");
  assert.equal(typeof root.handlers.submit, "function");

  clickAction(root, { action: "switch", card: "c1" });
  await flush();
  assert.ok(client.calls.some((call) => call[0] === "switchCard" && call[2] === "c1"));
  assert.ok(root.innerHTML.includes("Switched Claude Code to"));

  clickAction(root, { action: "test", card: "c1" });
  await flush();
  const testCall = client.calls.find((call) => call[0] === "testCard");
  assert.ok(testCall);
  assert.deepEqual(testCall[3], { mode: "connectivity" });
  assert.ok(root.innerHTML.includes("result-panel"));

  clickAction(root, { action: "test-model-stream", card: "c1" });
  await flush();
  const streamCall = client.calls.filter((call) => call[0] === "testCard").pop();
  assert.deepEqual(streamCall[3], { mode: "model", stream: true, prompt: "Reply with OK." });

  clickAction(root, { action: "edit", card: "c1" });
  assert.ok(root.innerHTML.includes("Edit provider"));
  assert.ok(root.innerHTML.includes('data-form="editor"'));
  assert.ok(root.innerHTML.includes('value="acme"') === false);

  clickAction(root, { action: "close-modal" });
  assert.ok(!root.innerHTML.includes('data-form="editor"'));

  clickAction(root, { action: "open-custom-editor" });
  assert.ok(root.innerHTML.includes("Add custom provider"));
  const values = {
    name: "Custom Relay",
    category: "custom",
    base_url: "https://custom.test",
    default_model: "m1",
    upstream_format: "anthropic_messages",
    upstream_stream_mode: "inherit",
    notes: "",
    homepage: "",
    icon: "",
    api_key: "",
    endpoints_text: "* https://custom.test",
    models_text: "m1",
    model_mapping_text: "sonnet=m1",
    qt_enable_tool_search: "inherit",
    qt_disable_artifact_tool: "inherit",
    qt_disable_auto_mode_server_checks: "inherit",
  };
  const editorForm = {
    dataset: { form: "editor" },
    elements: {
      namedItem: (name) => ({ value: values[name] != null ? values[name] : "" }),
    },
  };
  root.handlers.submit({ target: editorForm, preventDefault() {} });
  await flush();
  const createCall = client.calls.find((call) => call[0] === "createCard");
  assert.ok(createCall);
  assert.equal(createCall[2].name, "Custom Relay");
  assert.equal(createCall[2].base_url, "https://custom.test");
  assert.deepEqual(createCall[2].settings, { models: ["m1"] });
  assert.equal(createCall[2].api_key, undefined);
  assert.ok(root.innerHTML.includes("Added provider"));
});

test("app page controller runs the preset picker and from-preset flow", async () => {
  const presetData = {
    rows: [
      {
        key: "family:acme",
        name: "Acme AI",
        group: "vendor",
        domain: "acme.test",
        version_count: 2,
        versions: [
          {
            id: "claude:acme-global",
            name: "Acme AI",
            version_label: "Global",
            base_url: "https://global.acme.test",
          },
          {
            id: "claude:acme-cn",
            name: "Acme AI",
            version_label: "China",
            base_url: "https://cn.acme.test",
          },
        ],
        preset: null,
      },
      {
        key: "claude:single",
        name: "Single",
        group: "vendor",
        domain: "single.test",
        version_count: 1,
        versions: [
          {
            id: "claude:single",
            name: "Single",
            group: "vendor",
            domain: "single.test",
            base_url: "https://single.test",
            upstream_format: "anthropic_messages",
            needs_routing: false,
          },
        ],
        preset: null,
      },
    ],
    categories: [
      { id: "all", label: "All", count: 2 },
      { id: "vendor", label: "Vendor", count: 2 },
    ],
  };
  const client = makeFakeClient({ presetData });
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => DEFAULT_APPS });
  await page.show("claude", { title: "Claude Code", description: "" });

  clickAction(root, { action: "open-presets" });
  await flush();
  assert.ok(client.calls.some((call) => call[0] === "queryPresets"));
  assert.ok(root.innerHTML.includes('data-action="preset-family"'));
  assert.ok(root.innerHTML.includes('data-preset="claude:single"'));

  clickAction(root, { action: "preset-family", key: "family:acme" });
  assert.ok(root.innerHTML.includes('data-preset="claude:acme-global"'));
  assert.ok(root.innerHTML.includes('data-preset="claude:acme-cn"'));
  assert.ok(root.innerHTML.includes("China"));

  clickAction(root, { action: "preset-pick", preset: "claude:acme-cn" });
  assert.ok(root.innerHTML.includes('data-form="preset-add"'));

  const presetForm = {
    dataset: { form: "preset-add" },
    elements: {
      namedItem: (name) => ({
        value:
          name === "name"
            ? "Acme China"
            : name === "api_key"
              ? "sk-live"
              : name === "base_url"
                ? "https://override.acme.test"
                : "",
      }),
    },
  };
  root.handlers.submit({ target: presetForm, preventDefault() {} });
  await flush();
  const presetCall = client.calls.find((call) => call[0] === "createFromPreset");
  assert.ok(presetCall);
  assert.equal(presetCall[2].preset_id, "claude:acme-cn");
  assert.equal(presetCall[2].api_key, "sk-live");
  assert.equal(presetCall[2].name, "Acme China");
  assert.deepEqual(presetCall[2].overrides, { base_url: "https://override.acme.test" });
  assert.ok(root.innerHTML.includes("from preset"));
});

test("app page controller offers daemon login when disconnected", async () => {
  let connected = false;
  let client2 = null;
  client2 = makeFakeClient({
    cards: [],
    client: {
      status: async () => ({ connected, reachable: connected }),
      login: async (profile, secret) => {
        client2.calls.push(["login", profile, secret]);
        connected = true;
        return { ok: true };
      },
    },
  });
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client: client2, getApps: () => DEFAULT_APPS });
  await page.show("claude", { title: "Claude Code", description: "" });
  assert.ok(root.innerHTML.includes('data-form="login"'));
  assert.ok(root.innerHTML.includes("Connect to the local daemon"));

  const loginForm = {
    dataset: { form: "login" },
    elements: {
      namedItem: (name) => ({
        value: name === "profile" ? "default" : name === "secret" ? "secret" : "",
      }),
    },
  };
  root.handlers.submit({ target: loginForm, preventDefault() {} });
  await flush();
  assert.ok(
    client2.calls.some(
      (call) => call[0] === "login" && call[1] === "default" && call[2] === "secret"
    )
  );
  assert.ok(root.innerHTML.includes("No provider cards yet for this app."));
});

test("card reorder helper and drag-drop call the reorder endpoint", async () => {
  assert.deepEqual(appPage.reorderIds(["a", "b", "c"], "c", "a"), ["c", "a", "b"]);
  assert.deepEqual(appPage.reorderIds(["a", "b", "c"], "a", "c"), ["b", "c", "a"]);
  assert.equal(appPage.reorderIds(["a", "b"], "a", "a"), null);
  assert.equal(appPage.reorderIds(["a", "b"], "x", "a"), null);

  const makeCard = (id, name) => ({
    id,
    name,
    category: "custom",
    notes: "",
    homepage: "",
    enabled: true,
    upstream_format: "anthropic_messages",
    upstream_stream_mode: "inherit",
    has_credential: false,
    settings: { base_url: "https://" + id + ".test" },
    endpoints: [],
    model_mappings: [],
  });
  const cards = [makeCard("c1", "One"), makeCard("c2", "Two")];
  const client = makeFakeClient({ cards, currentCards: () => cards });
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => DEFAULT_APPS });
  await page.show("claude", { title: "Claude Code", description: "" });
  assert.equal(typeof root.handlers.dragstart, "function");
  assert.equal(typeof root.handlers.drop, "function");

  const dataTransfer = { setData() {} };
  const article = (cardId) => ({
    dataset: { cardId },
    getAttribute: () => "",
  });
  root.handlers.dragstart({
    target: { closest: (selector) => (selector === "[data-card-id]" ? article("c2") : null) },
    dataTransfer,
  });
  let prevented = false;
  root.handlers.dragover({
    target: { closest: (selector) => (selector === "[data-card-id]" ? article("c1") : null) },
    dataTransfer,
    preventDefault: () => {
      prevented = true;
    },
  });
  assert.equal(prevented, true);
  root.handlers.drop({
    target: { closest: (selector) => (selector === "[data-card-id]" ? article("c1") : null) },
    dataTransfer,
    preventDefault() {},
  });
  await flush();
  const reorderCall = client.calls.find((call) => call[0] === "reorderCards");
  assert.ok(reorderCall);
  assert.deepEqual(reorderCall[2], ["c2", "c1"]);
  assert.equal(page.getState().cards[0].id, "c2");
});

test("page host delegates app routes to the app page controller", () => {
  function makeEl() {
    return {
      hidden: false,
      innerHTML: "",
      listeners: {},
      classList: { toggle() {} },
      addEventListener(type, fn) {
        this.listeners[type] = fn;
      },
      removeEventListener(type) {
        delete this.listeners[type];
      },
    };
  }
  const dashboardEl = makeEl();
  const pageEl = makeEl();
  let created = null;
  let shown = null;
  let hidden = 0;
  const host = createPageHost({
    dashboardEl,
    pageEl,
    onNavigate: () => {},
    getPages: () => PAGES,
    getApps: () => DEFAULT_APPS,
    createAppPage: (opts) => {
      created = opts;
      return {
        show: (appId, info) => {
          shown = { appId, info };
          return Promise.resolve();
        },
        hide: () => {
          hidden += 1;
        },
      };
    },
  });
  const info = host.show(parseRoute("#/app/claude"));
  assert.equal(info.kind, "app");
  assert.equal(created.root, pageEl);
  assert.equal(shown.appId, "claude");
  assert.equal(dashboardEl.hidden, true);
  assert.equal(pageEl.hidden, false);
  host.show(parseRoute("#/mcp"));
  assert.ok(hidden >= 1);
  assert.ok(pageEl.innerHTML.includes("MCP"));
  host.show(parseRoute("#/dashboard"));
  assert.equal(dashboardEl.hidden, false);
  assert.equal(pageEl.hidden, true);
});

test("renderer sources parse and bundle includes app page modules", () => {
  for (const file of [
    "shell/api.js",
    "shell/app_page.js",
    "shell/pages.js",
    "shell/app.js",
    "shell/routes.js",
    "shell/router.js",
    "shell/sidebar.js",
  ]) {
    const check = spawnSync(process.execPath, ["--check", path.join(SRC_DIR, file)], {
      encoding: "utf8",
    });
    assert.equal(check.status, 0, `${file}: ${check.stderr}`);
  }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "dss-app-page-"));
  try {
    const out = path.join(tmpDir, "app.js");
    const res = spawnSync(
      process.execPath,
      [BUILD_SCRIPT, "--renderer-dir", RENDERER_DIR, "--out", out],
      { encoding: "utf8" }
    );
    assert.equal(res.status, 0, res.stderr || res.stdout);
    const bundle = fs.readFileSync(out, "utf8");
    assert.ok(bundle.includes('"shell/api.js"'));
    assert.ok(bundle.includes('"shell/app_page.js"'));
    assert.ok(bundle.includes("createDaemonClient"));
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
  if (!failed) console.log(`renderer app page tests: ${passed} passed`);
}

main();
