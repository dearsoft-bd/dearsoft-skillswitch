"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const appPage = require(path.join(SRC_DIR, "shell", "app_page.js"));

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

const TEMPLATES = [
  { id: "custom", name: "Custom", category: "custom" },
  { id: "general", name: "General", category: "custom" },
  { id: "deepseek_balance", name: "DeepSeek Balance", category: "balance", providers: ["deepseek"] },
  {
    id: "dearsoft_ai",
    name: "DearSoft AI",
    category: "balance",
    providers: ["dearsoft-ai", "dearsoftai", "ai.dearsoft.bd"],
    script: "({request:{url:'{{baseUrl}}/usage'},extractor:function(){return {remaining:1}}})",
  },
  {
    id: "official_subscription",
    name: "Official Subscription",
    category: "official_subscription",
    providers: ["claude", "codex"],
    script: "({request:{url:'{{baseUrl}}/usage'},extractor:function(){return {remaining:1}}})",
  },
];

const PLAN = {
  plan_name: "Pro",
  remaining: 12.5,
  unit: "USD",
  used: 3,
  total: 20,
  extra: "",
};

const SUCCESS_RESULT = {
  ok: true,
  valid: true,
  invalid_message: "",
  plans: [PLAN],
  primary: PLAN,
  checked_at: 1700000000,
  http_status: 200,
};

function makeCard(id, name) {
  return {
    id,
    name,
    category: "vendor",
    notes: "",
    homepage: "",
    kind: "api_key",
    enabled: true,
    upstream_format: "openai_chat",
    upstream_stream_mode: "inherit",
    has_credential: true,
    settings: { base_url: "https://api.example.com", default_model: "gpt-5.2" },
    endpoints: [],
    model_mappings: [],
  };
}

test("daemon bridge allows quota routes with slow test/refresh timeouts", () => {
  const cases = [
    ["GET", "/api/quota/templates", 10000],
    ["GET", "/api/quota/configs", 10000],
    ["GET", "/api/quota/card-1/config", 10000],
    ["PUT", "/api/quota/card-1/config", 10000],
    ["DELETE", "/api/quota/card-1/config", 10000],
    ["POST", "/api/quota/card-1/test", 30000],
    ["POST", "/api/quota/card-1/refresh", 30000],
  ];
  for (const [method, route, timeoutMs] of cases) {
    const res = validateDaemonRequest(method, route, method === "GET" || method === "DELETE" ? undefined : {});
    assert.equal(res.ok, true, `${method} ${route}: ${res.error}`);
    assert.equal(res.timeoutMs, timeoutMs, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/quotaevil").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/quota/../apps").ok, false);
});

test("daemon client maps quota methods to expected routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listQuotaTemplates();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/quota/templates", body: undefined });
  await client.listQuotaConfigs();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/quota/configs", body: undefined });
  await client.getQuotaConfig("card:1");
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/quota/card%3A1/config", body: undefined });
  await client.updateQuotaConfig("card:1", { enabled: true });
  assert.deepEqual(calls.pop(), { method: "PUT", route: "/api/quota/card%3A1/config", body: { enabled: true } });
  await client.deleteQuotaConfig("card:1");
  assert.deepEqual(calls.pop(), { method: "DELETE", route: "/api/quota/card%3A1/config", body: undefined });
  await client.testQuotaConfig("card:1", { template: "general" });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/quota/card%3A1/test", body: { template: "general" } });
  await client.refreshQuotaConfig("card:1");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/quota/card%3A1/refresh", body: {} });
});

test("Quota footer and modal render configured, disabled, failed and test states", () => {
  const state = appPage.makeAppPageState("quotaapp", { title: "Quota App" });
  state.connection.connected = true;
  const card = makeCard("c1", "OpenAI");
  const card2 = makeCard("c2", "Broken");
  state.cards = [card, card2];
  state.status = { state: { active_card_id: "c1" }, active_card: card };
  state.quota.templates = JSON.parse(JSON.stringify(TEMPLATES));
  state.quota.configs = {
    c1: {
      card_id: "c1",
      enabled: true,
      template: "general",
      last_result: SUCCESS_RESULT,
    },
  };

  let html = appPage.renderCard(card, state, 0, 2);
  assert.ok(html.includes('data-role="quota-footer" data-card-id="c1"'));
  assert.ok(html.includes("Quota on"));
  assert.ok(html.includes("Pro · remaining 12.5 USD · used 3 / 20"));
  assert.ok(html.includes('data-action="quota-open" data-card="c1"'));
  assert.ok(html.includes("Edit quota"));
  assert.ok(html.includes('data-action="quota-refresh" data-card="c1"'));
  assert.ok(html.includes("Refresh quota"));

  let html2 = appPage.renderCard(card2, state, 1, 2);
  assert.ok(html2.includes("Quota query not configured"));
  assert.ok(html2.includes("Configure quota"));
  assert.ok(!html2.includes('data-action="quota-refresh"'));

  state.quota.configs.c2 = {
    card_id: "c2",
    enabled: true,
    template: "general",
    last_result: { ok: true, valid: false, invalid_message: "token expired", plans: [] },
  };
  html2 = appPage.renderCard(card2, state, 1, 2);
  assert.ok(html2.includes("Quota on"));
  assert.ok(html2.includes("Invalid: token expired"));
  assert.ok(html2.includes("result-error"));

  state.quota.configs.c2 = {
    card_id: "c2",
    enabled: false,
    template: "custom",
    last_result: null,
  };
  html2 = appPage.renderCard(card2, state, 1, 2);
  assert.ok(html2.includes("Quota off"));
  assert.ok(html2.includes("Disabled"));
  assert.ok(!html2.includes('data-action="quota-refresh"'));

  state.quota.configs.c2 = {
    card_id: "c2",
    enabled: true,
    template: "general",
    last_result: { ok: false, error: "http_500", valid: false, plans: [] },
  };
  html2 = appPage.renderCard(card2, state, 1, 2);
  assert.ok(html2.includes("Query failed: http_500"));

  state.quota.editor = {
    cardId: "c1",
    hasConfig: true,
    form: {
      template: "general",
      enabled: true,
      script: "({request:{url:'{{baseUrl}}'},extractor:function(){return {remaining:1}}})",
      base_url: "https://api.example.com",
      user_id: "user-7",
      headers_text: '{\n  "X-Test": "1"\n}',
      has_api_key: true,
      has_access_token: false,
      auto_interval_min: "5",
      timeout_s: "15",
    },
    error: "Quota error banner",
    saving: false,
    testing: false,
    testResult: {
      ok: true,
      valid: true,
      plans: [PLAN, { plan_name: "Backup", remaining: 2, unit: "USD", used: 0, total: 2 }],
      primary: PLAN,
    },
  };
  const pageHtml = appPage.renderAppPage(state);
  assert.ok(pageHtml.includes('data-modal="quota"'));
  assert.ok(pageHtml.includes('data-form="quota-config"'));
  assert.ok(pageHtml.includes("Quota query — OpenAI"));
  assert.ok(pageHtml.includes('option value="general" selected'));
  assert.ok(pageHtml.includes("Quota error banner"));
  assert.ok(pageHtml.includes('value="https://api.example.com"'));
  assert.ok(pageHtml.includes('value="user-7"'));
  assert.ok(pageHtml.includes("Stored – leave blank to keep"));
  assert.ok(pageHtml.includes('name="enabled" checked'));
  assert.ok(pageHtml.includes("&quot;X-Test&quot;: &quot;1&quot;"));
  assert.ok(pageHtml.includes("{{baseUrl}}"));
  assert.ok(pageHtml.includes('data-action="quota-test" data-card="c1"'));
  assert.ok(pageHtml.includes('data-action="quota-delete" data-card="c1"'));
  assert.ok(pageHtml.includes('data-action="quota-close"'));
  assert.ok(pageHtml.includes('data-role="quota-test-result"'));
  assert.ok(pageHtml.includes("Pro · remaining 12.5 USD · used 3 / 20"));
  assert.ok(pageHtml.includes("Backup · remaining 2 USD · used 0 / 2"));

  const testState = appPage.makeAppPageState("quotaapp", { title: "Quota App" });
  assert.equal(appPage.quotaResultText(SUCCESS_RESULT), "Pro · remaining 12.5 USD · used 3 / 20");
  assert.equal(appPage.quotaResultText({ ok: true, valid: true, plans: [], primary: null }), "No plans returned");
  assert.equal(appPage.renderQuotaModal(testState), "");
});

test("Quota card controller configures, tests, refreshes and deletes", async () => {
  const calls = [];
  const card = makeCard("c1", "OpenAI");
  let configs = [];
  let testResult = SUCCESS_RESULT;
  let refreshResult = SUCCESS_RESULT;
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const client = {
    status: async () => ({ connected: true, reachable: true }),
    listCards: async () => {
      calls.push({ name: "listCards", args: [] });
      return { ok: true, data: { cards: [clone(card)] } };
    },
    appStatus: async () => ({
      ok: true,
      data: { state: { active_card_id: "c1" }, active_card: clone(card) },
    }),
    listQuotaConfigs: async () => {
      calls.push({ name: "listQuotaConfigs", args: [] });
      return { ok: true, data: { configs: clone(configs) } };
    },
    listQuotaTemplates: async () => {
      calls.push({ name: "listQuotaTemplates", args: [] });
      return { ok: true, data: { templates: clone(TEMPLATES) } };
    },
    updateQuotaConfig: async (cardId, payload) => {
      calls.push({ name: "updateQuotaConfig", args: [cardId, payload] });
      const existing = configs.find((item) => item.card_id === cardId) || {};
      const params = payload.params || {};
      const config = {
        card_id: cardId,
        enabled: payload.enabled,
        template: payload.template,
        script: payload.script,
        params: {
          base_url: params.base_url || "",
          user_id: params.user_id || "",
          headers: params.headers || {},
          has_api_key: Boolean(params.api_key || (existing.params && existing.params.has_api_key)),
          has_access_token: Boolean(
            params.access_token || (existing.params && existing.params.has_access_token)
          ),
        },
        auto_interval_min: payload.auto_interval_min,
        timeout_s: payload.timeout_s,
        last_result: existing.last_result || null,
        last_checked_at: existing.last_checked_at || null,
      };
      configs = configs.filter((item) => item.card_id !== cardId);
      configs.push(config);
      return { ok: true, data: { ok: true, config: clone(config) } };
    },
    testQuotaConfig: async (cardId, payload) => {
      calls.push({ name: "testQuotaConfig", args: [cardId, payload] });
      return { ok: true, data: clone(testResult) };
    },
    refreshQuotaConfig: async (cardId) => {
      calls.push({ name: "refreshQuotaConfig", args: [cardId] });
      const config = configs.find((item) => item.card_id === cardId);
      config.last_result = clone(refreshResult);
      config.last_checked_at = 1700000100;
      return {
        ok: true,
        data: { ok: true, result: clone(refreshResult), config: clone(config) },
      };
    },
    deleteQuotaConfig: async (cardId) => {
      calls.push({ name: "deleteQuotaConfig", args: [cardId] });
      configs = configs.filter((item) => item.card_id !== cardId);
      return { ok: true, data: { ok: true, card_id: cardId } };
    },
  };
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => [] });
  await page.show("quotaapp", { title: "Quota App", description: "Quota test" });
  await flush();
  assert.ok(calls.some((call) => call.name === "listQuotaConfigs"));
  assert.ok(calls.some((call) => call.name === "listQuotaTemplates"));
  assert.ok(root.innerHTML.includes('data-role="quota-footer" data-card-id="c1"'));
  assert.ok(root.innerHTML.includes("Quota query not configured"));

  clickAction(root, { action: "quota-open", card: "c1" });
  assert.ok(root.innerHTML.includes('data-modal="quota"'));
  assert.ok(root.innerHTML.includes('data-form="quota-config"'));
  assert.ok(root.innerHTML.includes("General (custom)"));
  const editor = page.getState().quota.editor;
  assert.ok(editor);
  assert.equal(editor.hasConfig, false);

  const beforeBad = calls.filter((call) => call.name === "updateQuotaConfig").length;
  root.handlers.submit({
    target: formWith(
      { form: "quota-config" },
      {
        template: "general",
        enabled: true,
        script: "",
        base_url: "https://api.example.com",
        user_id: "user-7",
        headers: "not json",
        api_key: "sk-secret-123",
        access_token: "",
        auto_interval_min: "5",
        timeout_s: "15",
      }
    ),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.filter((call) => call.name === "updateQuotaConfig").length, beforeBad);
  assert.ok(root.innerHTML.includes("Headers must be valid JSON."));

  root.handlers.submit({
    target: formWith(
      { form: "quota-config" },
      {
        template: "general",
        enabled: true,
        script: "",
        base_url: "https://api.example.com",
        user_id: "user-7",
        headers: '{"X-Test":"1"}',
        api_key: "sk-secret-123",
        access_token: "",
        auto_interval_min: "5",
        timeout_s: "15",
      }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "updateQuotaConfig").pop().args, [
    "c1",
    {
      enabled: true,
      template: "general",
      script: "",
      params: {
        base_url: "https://api.example.com",
        user_id: "user-7",
        headers: { "X-Test": "1" },
        api_key: "sk-secret-123",
      },
      auto_interval_min: 5,
      timeout_s: 15,
    },
  ]);
  assert.ok(calls.filter((call) => call.name === "refreshQuotaConfig").some((call) => call.args[0] === "c1"));
  assert.ok(root.innerHTML.includes("Saved quota query configuration. Quota:"));
  assert.ok(!root.innerHTML.includes('data-modal="quota"'));
  assert.ok(root.innerHTML.includes("Quota on"));
  assert.ok(root.innerHTML.includes("Pro · remaining 12.5 USD · used 3 / 20"));
  assert.ok(root.innerHTML.includes('data-action="quota-refresh" data-card="c1"'));
  assert.ok(!root.innerHTML.includes("sk-secret-123"));

  clickAction(root, { action: "quota-open", card: "c1" });
  assert.ok(root.innerHTML.includes("Stored – leave blank to keep"));
  assert.ok(root.innerHTML.includes('value="https://api.example.com"'));
  assert.ok(root.innerHTML.includes('value="user-7"'));
  assert.ok(root.innerHTML.includes("&quot;X-Test&quot;: &quot;1&quot;"));
  const editor2 = page.getState().quota.editor;
  assert.equal(editor2.hasConfig, true);

  const quotaFormSentinel = { sentinel: true };
  page.handleInput({
    target: {
      name: "headers",
      type: "text",
      value: '{"X-Test":"2"}',
      dataset: {},
      closest: (selector) => (selector === '[data-form="quota-config"]' ? quotaFormSentinel : null),
    },
  });
  assert.equal(editor2.form.headers_text, '{"X-Test":"2"}');
  clickAction(root, { action: "quota-test", card: "c1" });
  await flush();
  const tested = calls.filter((call) => call.name === "testQuotaConfig").pop();
  assert.deepEqual(tested.args, [
    "c1",
    {
      enabled: true,
      template: "general",
      script: "",
      params: {
        base_url: "https://api.example.com",
        user_id: "user-7",
        headers: { "X-Test": "2" },
      },
      auto_interval_min: 5,
      timeout_s: 15,
    },
  ]);
  assert.ok(root.innerHTML.includes('data-role="quota-test-result"'));
  assert.ok(root.innerHTML.includes("Pro · remaining 12.5 USD · used 3 / 20"));

  testResult = { ok: false, error: "http_500", valid: false, invalid_message: "", plans: [], primary: null };
  clickAction(root, { action: "quota-test", card: "c1" });
  await flush();
  assert.ok(root.innerHTML.includes("Query failed: http_500"));

  clickAction(root, { action: "quota-close" });
  assert.ok(!root.innerHTML.includes('data-modal="quota"'));

  clickAction(root, { action: "quota-refresh", card: "c1" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "refreshQuotaConfig").pop().args, ["c1"]);
  assert.ok(root.innerHTML.includes("Quota refreshed: Pro · remaining 12.5 USD · used 3 / 20"));
  assert.ok(root.innerHTML.includes("Pro · remaining 12.5 USD · used 3 / 20"));

  refreshResult = { ok: false, error: "http_500", valid: false, invalid_message: "", plans: [], primary: null };
  clickAction(root, { action: "quota-refresh", card: "c1" });
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("Query failed: http_500"));

  clickAction(root, { action: "quota-open", card: "c1" });
  clickAction(root, { action: "quota-delete", card: "c1" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "deleteQuotaConfig").pop().args, ["c1"]);
  assert.ok(root.innerHTML.includes("Deleted quota query configuration."));
  assert.ok(root.innerHTML.includes("Quota query not configured"));
  assert.ok(!root.innerHTML.includes('data-modal="quota"'));
});

test("Quota auto-suggest matches DearSoft AI and official cards", () => {
  const dsCard = makeCard("ds", "DearSoft AI");
  dsCard.icon = "dearsoft-ai";
  dsCard.preset_id = "claude-desktop:dearsoft-ai";
  dsCard.settings.base_url = "https://ai.dearsoft.bd/api/v1/";
  const suggestion = appPage.suggestQuotaConfig(dsCard, TEMPLATES);
  assert.ok(suggestion);
  assert.equal(suggestion.template.id, "dearsoft_ai");
  assert.equal(suggestion.base_url, "https://ai.dearsoft.bd/api/v1");
  const officialCard = Object.assign({}, makeCard("off", "Claude Official"), { kind: "official" });
  const officialSuggestion = appPage.suggestQuotaConfig(officialCard, TEMPLATES);
  assert.ok(officialSuggestion);
  assert.equal(officialSuggestion.template.id, "official_subscription");
  const unknown = makeCard("u", "OpenAI");
  assert.equal(appPage.suggestQuotaConfig(unknown, TEMPLATES), null);
});

test("Quota modal auto-configures DearSoft AI card from provider defaults", async () => {
  const card = makeCard("ds", "DearSoft AI");
  card.icon = "dearsoft-ai";
  card.preset_id = "claude-desktop:dearsoft-ai";
  card.settings.base_url = "https://ai.dearsoft.bd/api/v1";
  const client = {
    status: async () => ({ connected: true, reachable: true }),
    listCards: async () => ({ ok: true, data: { cards: [card] } }),
    appStatus: async () => ({ ok: true, data: { state: { active_card_id: "ds" }, active_card: card } }),
    listQuotaConfigs: async () => ({ ok: true, data: { configs: [] } }),
    listQuotaTemplates: async () => ({ ok: true, data: { templates: JSON.parse(JSON.stringify(TEMPLATES)) } }),
  };
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => [] });
  await page.show("quotaapp", { title: "Quota App", description: "Quota test" });
  await flush();
  clickAction(root, { action: "quota-open", card: "ds" });
  const editor = page.getState().quota.editor;
  assert.ok(editor);
  assert.equal(editor.form.template, "dearsoft_ai");
  assert.equal(editor.form.enabled, true);
  assert.ok(editor.form.script.includes("{{baseUrl}}/usage"));
  assert.equal(editor.form.base_url, "https://ai.dearsoft.bd/api/v1");
  assert.ok(root.innerHTML.includes('data-role="quota-auto-notice"'));
  assert.ok(root.innerHTML.includes("Auto-configured DearSoft AI usage query"));
  assert.ok(root.innerHTML.includes("Save & query"));
});

test("Quota modal upgrades a saved blank custom config to the matched template", async () => {
  const card = makeCard("ds", "DearSoft AI");
  card.icon = "dearsoft-ai";
  card.settings.base_url = "https://api.dearsoft.bd/v1";
  const saved = {
    card_id: "ds",
    enabled: false,
    template: "custom",
    script: "",
    params: { base_url: "https://api.dearsoft.bd/v1", user_id: "", headers: {}, has_api_key: true, has_access_token: false },
    auto_interval_min: 0,
    timeout_s: 10,
    last_result: null,
  };
  const client = {
    status: async () => ({ connected: true, reachable: true }),
    listCards: async () => ({ ok: true, data: { cards: [card] } }),
    appStatus: async () => ({ ok: true, data: { state: { active_card_id: "ds" }, active_card: card } }),
    listQuotaConfigs: async () => ({ ok: true, data: { configs: [saved] } }),
    listQuotaTemplates: async () => ({ ok: true, data: { templates: JSON.parse(JSON.stringify(TEMPLATES)) } }),
  };
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => [] });
  await page.show("quotaapp", { title: "Quota App", description: "Quota test" });
  await flush();
  clickAction(root, { action: "quota-open", card: "ds" });
  const editor = page.getState().quota.editor;
  assert.ok(editor);
  assert.equal(editor.form.template, "dearsoft_ai");
  assert.equal(editor.form.enabled, true);
  assert.ok(editor.form.script.includes("{{baseUrl}}/usage"));
  assert.ok(root.innerHTML.includes("Auto-configured DearSoft AI usage query"));
});

test("Quota UI syntax checks pass", () => {
  for (const file of [
    path.join(SRC_DIR, "shell", "app_page.js"),
    path.join(SRC_DIR, "shell", "api.js"),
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
    console.log(`renderer quota UI tests: ${passed} passed`);
  }
})();
