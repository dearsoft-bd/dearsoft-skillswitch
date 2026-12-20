"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const SRC_DIR = path.resolve(__dirname, "../../app/renderer/src");
const appPage = require(path.join(SRC_DIR, "shell", "app_page.js"));
const providerIcons = require(path.join(SRC_DIR, "shell", "provider-icons.js"));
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
      namedItem: (name) => {
        const raw = values ? values[name] : undefined;
        if (raw && typeof raw === "object") {
          return {
            value: raw.value != null ? String(raw.value) : "",
            checked: Boolean(raw.checked),
          };
        }
        return {
          value: raw != null ? String(raw) : "",
          checked: false,
        };
      },
    },
  };
}

function sampleCard(overrides) {
  return Object.assign(
    {
      id: "c1",
      name: "DeepSeek",
      category: "vendor",
      icon: "deepseek",
      kind: "api_key",
      enabled: true,
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
      full_url: true,
      has_credential: true,
      settings: {
        base_url: "https://api.deepseek.com/anthropic",
        default_model: "deepseek-chat",
        models: ["deepseek-chat"],
        model_mapping: { sonnet: "deepseek-chat" },
      },
      endpoints: [
        {
          id: "e1",
          url: "https://api.deepseek.com/anthropic",
          is_default: true,
          position: 0,
          last_latency_ms: 90,
        },
      ],
      model_mappings: [],
    },
    overrides || {}
  );
}

test("provider page renders CC Switch-style mode tabs, compact cards and rich editor fields", () => {
  const state = appPage.makeAppPageState("claude", {
    title: "Claude Code",
    description: "Provider cards and routing for Claude Code.",
  });
  state.connection.connected = true;
  const card = sampleCard();
  state.cards = [card];
  state.status = {
    active_card: card,
    state: { active_card_id: "c1", mode: "routing" },
  };
  state.routing = {
    loaded: true,
    state: { active_card_id: "c1", mode: "routing" },
    settings: {},
    failover_queue: ["c1"],
    candidates: [],
  };
  const html = appPage.renderAppPage(state);
  assert.ok(html.includes('class="mode-tabs"'));
  assert.ok(html.includes('data-action="mode-tab" data-mode="direct"'));
  assert.ok(html.includes('data-action="mode-tab" data-mode="routing"'));
  assert.ok(html.includes('data-action="mode-tab" data-mode="aggregation"'));
  assert.ok(html.includes('class="mode-tab active" role="tab" aria-selected="true" data-action="mode-tab" data-mode="routing"'));
  assert.ok(html.includes("Routing · DeepSeek"));
  assert.ok(html.includes('class="card-more"'));
  assert.ok(html.includes("Connection details"));
  assert.ok(html.includes("provider-glyph-deepseek"));
  assert.ok(html.includes("<svg viewBox=\"0 0 24 24\""));
  assert.ok(html.includes('data-action="switch" data-card="c1" disabled'));
  assert.ok(html.includes('data-action="edit" data-card="c1"'));

  state.modal = { type: "editor" };
  state.editor = {
    mode: "create",
    cardId: null,
    saving: false,
    error: "",
    form: {
      name: "",
      category: "custom",
      upstream_format: "anthropic_messages",
      upstream_stream_mode: "inherit",
      full_url: false,
      connection_mode: "direct",
    },
    original: { models_text: "", model_mapping_text: "", full_url: false },
  };
  const editorHtml = appPage.renderAppPage(state);
  for (const text of [
    "Add custom provider",
    "Website URL",
    "API Key",
    "API Endpoint",
    "Full URL",
    "Model Configuration",
    "Connection Mode",
    "Direct",
    "Model Mapping",
    "name=\"full_url\"",
    "name=\"connection_mode\"",
    "name=\"homepage\"",
    "name=\"notes\"",
  ]) {
    assert.ok(editorHtml.includes(text), `editor missing ${text}`);
  }
});

test("editor payload preserves Full URL and Connection Mode semantics", () => {
  const base = {
    name: "Relay",
    category: "custom",
    base_url: "https://relay.test",
    upstream_format: "anthropic_messages",
    upstream_stream_mode: "inherit",
    model_mapping_text: "sonnet=m1",
  };
  const created = appPage.buildEditorPayload(
    Object.assign({}, base, { full_url: "on", connection_mode: "direct" }),
    { appId: "claude", isNew: true, original: {} }
  );
  assert.equal(created.ok, true);
  assert.equal(created.payload.full_url, true);
  assert.equal("model_mapping" in created.payload, false);

  const createdOff = appPage.buildEditorPayload(
    Object.assign({}, base, { full_url: false, connection_mode: "model_mapping" }),
    { appId: "claude", isNew: true, original: {} }
  );
  assert.equal("full_url" in createdOff.payload, false);
  assert.deepEqual(createdOff.payload.model_mapping, { sonnet: "m1" });

  const turnedOff = appPage.buildEditorPayload(
    Object.assign({}, base, { full_url: false, connection_mode: "model_mapping" }),
    {
      appId: "claude",
      isNew: false,
      original: {
        models_text: "",
        model_mapping_text: "sonnet=m1",
        full_url: true,
      },
    }
  );
  assert.equal(turnedOff.payload.full_url, false);

  const turnedOn = appPage.buildEditorPayload(
    Object.assign({}, base, { full_url: true, connection_mode: "model_mapping" }),
    {
      appId: "claude",
      isNew: false,
      original: {
        models_text: "",
        model_mapping_text: "sonnet=m1",
        full_url: false,
      },
    }
  );
  assert.equal(turnedOn.payload.full_url, true);

  const directClears = appPage.buildEditorPayload(
    Object.assign({}, base, { full_url: false, connection_mode: "direct" }),
    {
      appId: "claude",
      isNew: false,
      original: {
        models_text: "",
        model_mapping_text: "sonnet=m1",
        full_url: false,
      },
    }
  );
  assert.equal(directClears.payload.model_mapping, null);
});

test("preset picker renders category sidebar, counts, custom card and grid cards", () => {
  const state = appPage.makeAppPageState("claude", { title: "Claude Code", description: "" });
  state.connection.connected = true;
  state.modal = { type: "preset" };
  state.presets = {
    loading: false,
    query: "",
    category: "all",
    categories: [
      { id: "all", label: "All", count: 112 },
      { id: "login", label: "Account sign-in", count: 4 },
      { id: "vendor", label: "Model vendors", count: 18 },
    ],
    error: "",
    family: null,
    selected: null,
    form: {},
    rows: [
      {
        key: "family:deepseek",
        name: "DeepSeek",
        group: "vendor",
        domain: "platform.deepseek.com",
        version_count: 2,
        versions: [
          { id: "claude:deepseek-global", name: "DeepSeek", version_label: "Global", icon: "deepseek" },
          { id: "claude:deepseek-cn", name: "DeepSeek", version_label: "China", icon: "deepseek" },
        ],
        preset: null,
      },
      {
        key: "claude:kimi",
        name: "Kimi",
        group: "vendor",
        domain: "platform.kimi.com",
        version_count: 1,
        versions: [
          {
            id: "claude:kimi",
            name: "Kimi",
            domain: "platform.kimi.com",
            icon: "kimi",
            needs_routing: true,
          },
        ],
        preset: null,
      },
    ],
  };
  const html = appPage.renderAppPage(state);
  assert.ok(html.includes("Add Provider"));
  assert.ok(html.includes("Model vendors"));
  assert.ok(html.includes("Account sign-in"));
  assert.ok(html.includes(">112<"));
  assert.ok(html.includes(">18<"));
  assert.ok(html.includes("Custom Configuration"));
  assert.ok(html.includes('data-action="open-custom-editor"'));
  assert.ok(html.includes('class="preset-grid"'));
  assert.ok(html.includes('data-action="preset-family"'));
  assert.ok(html.includes('data-action="preset-pick" data-preset="claude:kimi"'));
  assert.ok(html.includes("Needs routing"));
  assert.ok(html.includes("2 versions"));
  assert.ok(html.includes("data-preset-query"));
  assert.ok(html.includes("provider-glyph-custom"));
  assert.ok(html.includes("provider-glyph-deepseek"));
  assert.ok(html.includes("provider-glyph-kimi"));

  state.presets.selected = state.presets.rows[1].versions[0];
  state.presets.form = {
    name: "Kimi Main",
    notes: "Team account",
    homepage: "https://platform.kimi.com",
    base_url: "https://api.kimi.com/coding",
    full_url: true,
    connection_mode: "model_mapping",
    model_mapping_text: "sonnet=kimi-k2",
  };
  const formHtml = appPage.renderAppPage(state);
  for (const text of [
    'data-form="preset-add"',
    ">Notes",
    "Website URL",
    "API Endpoint",
    "Full URL",
    "Model Configuration",
    "Connection Mode",
    'name="full_url" checked',
    'value="Kimi Main"',
    'value="Team account"',
    'value="https://platform.kimi.com"',
    "Add provider",
  ]) {
    assert.ok(formHtml.includes(text), `preset form missing ${text}`);
  }
});

test("provider controller switches mode, adds preset with CC fields and opens custom editor", async () => {
  let mode = "direct";
  const calls = [];
  const card = sampleCard();
  const presetData = {
    rows: [
      {
        key: "claude:deepseek-global",
        name: "DeepSeek",
        group: "vendor",
        domain: "platform.deepseek.com",
        version_count: 1,
        versions: [
          {
            id: "claude:deepseek-global",
            name: "DeepSeek",
            notes: "DeepSeek notes",
            website_url: "https://platform.deepseek.com",
            base_url: "https://api.deepseek.com/anthropic",
            upstream_format: "anthropic_messages",
            needs_routing: true,
          },
        ],
        preset: null,
      },
    ],
    categories: [
      { id: "all", label: "All", count: 1 },
      { id: "vendor", label: "Model vendors", count: 1 },
    ],
  };
  const client = {
    status: async () => ({ connected: true, reachable: true }),
    login: async () => ({ ok: true }),
    logout: async () => ({ ok: true }),
    listCards: async () => ({ ok: true, data: { cards: [card] } }),
    appStatus: async () => ({
      ok: true,
      data: {
        active_card: card,
        state: { active_card_id: "c1", mode },
      },
    }),
    getAppRouting: async () => ({
      ok: true,
      data: {
        state: { active_card_id: "c1", mode },
        settings: {
          max_retries: 2,
          retry_backoff_ms: 500,
          timeout_ms: 45000,
          failure_threshold: 4,
          cooldown_seconds: 20,
        },
        failover_queue: ["c1"],
        candidates: ["c1"],
      },
    }),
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
    queryPresets: async (appId, query, category) => {
      calls.push(["queryPresets", appId, query, category]);
      return { ok: true, data: presetData };
    },
    createFromPreset: async (appId, payload) => {
      calls.push(["createFromPreset", appId, payload]);
      return { ok: true, data: { ok: true, card: { id: "new", name: payload.name } } };
    },
    updateAppRouting: async (appId, payload) => {
      calls.push(["updateAppRouting", appId, payload]);
      mode = payload.mode;
      return { ok: true, data: { ok: true } };
    },
    updateCard: async (appId, cardId, payload) => {
      calls.push(["updateCard", appId, cardId, payload]);
      return { ok: true, data: { ok: true, card: Object.assign({}, card, payload) } };
    },
  };
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => DEFAULT_APPS });
  await page.show("claude", { title: "Claude Code", description: "" });
  assert.ok(root.innerHTML.includes('data-action="mode-tab" data-mode="routing"'));

  clickAction(root, { action: "mode-tab", mode: "routing" });
  await flush();
  const routingCall = calls.find((call) => call[0] === "updateAppRouting");
  assert.ok(routingCall);
  assert.equal(routingCall[2].mode, "routing");
  assert.equal(routingCall[2].active_card_id, "c1");
  assert.deepEqual(routingCall[2].settings, {
    max_retries: 2,
    retry_backoff_ms: 500,
    timeout_ms: 45000,
    failure_threshold: 4,
    cooldown_seconds: 20,
  });
  assert.ok(root.innerHTML.includes("Set Claude Code mode to routing"));

  clickAction(root, { action: "open-presets" });
  await flush();
  assert.ok(root.innerHTML.includes("Custom Configuration"));
  assert.ok(root.innerHTML.includes('data-action="preset-pick" data-preset="claude:deepseek-global"'));

  clickAction(root, { action: "preset-pick", preset: "claude:deepseek-global" });
  assert.ok(root.innerHTML.includes('data-form="preset-add"'));
  assert.ok(root.innerHTML.includes('value="DeepSeek"'));

  const presetForm = formWith(
    { form: "preset-add" },
    {
      name: "DeepSeek Main",
      notes: "Team account",
      homepage: "https://platform.deepseek.com/docs",
      base_url: "https://api.deepseek.com/anthropic/v1",
      api_key: "sk-deepseek",
      connection_mode: "model_mapping",
      model_mapping_text: "sonnet=deepseek-chat\nhaiku=deepseek-reasoner",
      full_url: { checked: true },
    }
  );
  root.handlers.submit({ target: presetForm, preventDefault() {} });
  await flush();
  const presetCall = calls.find((call) => call[0] === "createFromPreset");
  assert.ok(presetCall);
  assert.equal(presetCall[2].preset_id, "claude:deepseek-global");
  assert.equal(presetCall[2].api_key, "sk-deepseek");
  assert.equal(presetCall[2].name, "DeepSeek Main");
  assert.deepEqual(presetCall[2].overrides, {
    base_url: "https://api.deepseek.com/anthropic/v1",
    notes: "Team account",
    homepage: "https://platform.deepseek.com/docs",
    full_url: true,
    model_mapping: { sonnet: "deepseek-chat", haiku: "deepseek-reasoner" },
  });

  clickAction(root, { action: "open-presets" });
  await flush();
  clickAction(root, { action: "open-custom-editor" });
  assert.ok(root.innerHTML.includes("Add custom provider"));
  clickAction(root, { action: "close-modal" });
  clickAction(root, { action: "edit", card: "c1" });
  const editHtml = root.innerHTML;
  assert.ok(editHtml.includes("This is the provider in use"));
  assert.ok(editHtml.includes("Edit provider"));
  assert.ok(editHtml.includes('name="full_url" checked'));
  assert.ok(editHtml.includes('<option value="model_mapping" selected>Model Mapping</option>'));
});

test("provider badge icons render SVG tiles for all built-in keys and fallbacks", () => {
  for (const key of Object.keys(providerIcons.ICON_STYLES)) {
    const html = providerIcons.renderProviderIcon(key, key);
    assert.ok(html.includes("data-icon="), `${key} data-icon`);
    assert.ok(html.includes(`provider-glyph-${key}`), `${key} class`);
    if (key === "dearsoftai") {
      assert.ok(html.includes("provider-logo"));
      assert.ok(html.includes('src="assets/dearsoft-ai.svg"'));
    } else {
      assert.ok(html.includes("<svg"), `${key} svg`);
    }
  }
  const dsLogo = providerIcons.renderProviderIcon("dearsoft-ai", "DearSoft AI");
  assert.ok(dsLogo.includes("provider-glyph-dearsoftai"));
  assert.ok(dsLogo.includes("provider-logo"));
  assert.ok(dsLogo.includes('src="assets/dearsoft-ai.svg"'));
  const deepseek = providerIcons.renderProviderIcon("deepseek", "DeepSeek");
  assert.ok(deepseek.includes("provider-glyph-deepseek"));
  assert.ok(deepseek.includes("#4D6BFE"));
  assert.ok(deepseek.includes("<path"));
  const moon = providerIcons.renderProviderIcon("moonshot", "Moonshot");
  assert.ok(moon.includes("provider-glyph-kimi"));
  const fallback = providerIcons.renderProviderIcon("acme-relay", "Acme Relay");
  assert.ok(fallback.includes("provider-glyph-acmerelay"));
  assert.ok(fallback.includes("<text"));
  assert.ok(fallback.includes("AR"));
  const escaped = providerIcons.renderProviderIcon("<bad>", 'A & "B"');
  assert.ok(!escaped.includes("<bad>"));
  assert.ok(escaped.includes("A&amp;"));
  const css = fs.readFileSync(path.resolve(__dirname, "../../app/renderer/shell.css"), "utf8");
  assert.ok(css.includes("--card-hover: #dfe6f5"));
  assert.ok(css.includes(".provider-glyph.provider-logo"));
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
  if (!failed) console.log(`provider UI parity tests: ${passed} passed`);
}

main();
