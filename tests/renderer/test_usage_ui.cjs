"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const usagePage = require(path.join(SRC_DIR, "shell", "usage_page.js"));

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

const SUMMARY = {
  totals: {
    requests: 12,
    input_tokens: 1000,
    output_tokens: 500,
    cache_read_tokens: 500,
    cache_write_tokens: 0,
    cost_usd: 0.1234,
    avg_latency_ms: 250,
    success_requests: 11,
    error_requests: 1,
  },
  previous: { requests: 4, cost_usd: 0.01 },
  by_source: { gateway: { requests: 10 }, sessions: { requests: 2 } },
};

const TRENDS = {
  points: [
    { date: "2026-03-31", requests: 2, total_tokens: 400, cost_usd: 0.02 },
    { date: "2026-04-01", requests: 5, total_tokens: 900, cost_usd: 0.1 },
  ],
};

const HEATMAP = {
  start_date: "2026-03-31",
  end_date: "2026-04-01",
  max_requests: 5,
  total_requests: 7,
  days: [
    { date: "2026-03-31", requests: 2, input_tokens: 100, output_tokens: 50, cache_read_tokens: 0, cache_write_tokens: 0, cost_usd: 0.02 },
    { date: "2026-04-01", requests: 5, input_tokens: 200, output_tokens: 80, cache_read_tokens: 20, cache_write_tokens: 0, cost_usd: 0.1 },
  ],
};

const LOGS = {
  total: 120,
  limit: 50,
  offset: 0,
  logs: [
    {
      id: 7,
      ts: 1700000000,
      app_id: "claude",
      provider_label: "OpenAI primary",
      model: "gpt-5.2",
      requested_model: "gpt-5.2",
      input_tokens: 1000,
      output_tokens: 500,
      cache_read_tokens: 500,
      cache_write_tokens: 0,
      cost_usd: 0.0123,
      speed_tps: 42.5,
      status_code: 200,
    },
  ],
};

const PROVIDERS = {
  providers: [
    { provider_label: "OpenAI primary", app_id: "claude", card_id: "c1", requests: 10, total_tokens: 3000, cost_usd: 0.1, avg_latency_ms: 220 },
  ],
};

const MODELS = {
  models: [{ model: "gpt-5.2", requests: 10, total_tokens: 3000, cost_usd: 0.1 }],
};

const FILTERS = {
  apps: ["claude", "codex"],
  models: ["gpt-5.2"],
  providers: ["openai"],
  sources: ["gateway"],
  cards: ["c1"],
  ranges: ["24h", "7d", "30d", "90d", "365d", "all"],
};

const PRICING = [
  {
    model_id: "gpt-5.2",
    display_name: "GPT-5.2",
    input_per_m: 1.5,
    output_per_m: 6,
    cache_read_per_m: 0.15,
    cache_write_per_m: 0,
    currency: "USD",
    source: "preset",
  },
];

test("daemon bridge allows usage and pricing routes with correct validation", () => {
  for (const [method, route] of [
    ["GET", "/api/usage/summary?range=7d&app=claude"],
    ["GET", "/api/usage/logs?limit=50&offset=0"],
    ["POST", "/api/usage/sync"],
    ["GET", "/api/pricing?query=gpt"],
    ["POST", "/api/pricing"],
    ["PUT", "/api/pricing/gpt-5.2"],
    ["DELETE", "/api/pricing/gpt-5.2"],
    ["PUT", "/api/pricing/exchange-rates"],
    ["POST", "/api/pricing/import-models-dev"],
    ["POST", "/api/pricing/backfill"],
  ]) {
    const res = validateDaemonRequest(method, route, method === "GET" ? undefined : {});
    assert.equal(res.ok, true, `${method} ${route}: ${res.error}`);
    assert.equal(res.timeoutMs, 10000);
  }
  assert.equal(validateDaemonRequest("GET", "/api/usageevil").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/pricing/../apps").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/usage/summary", {}).ok, false);
});

test("daemon client maps usage and pricing methods to expected routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.usageSummary({ range: "7d", app: "claude", provider: "openai", model: "gpt", limit: 5 });
  assert.equal(calls.pop().route, "/api/usage/summary?range=7d&app=claude&model=gpt&provider=openai");
  await client.usageTrends({ range: "30d", app: "codex" });
  assert.equal(calls.pop().route, "/api/usage/trends?range=30d&app=codex");
  await client.usageHeatmap({ range: "90d" });
  assert.equal(calls.pop().route, "/api/usage/heatmap?range=90d");
  await client.usageLogs({ range: "30d", app: "claude", limit: 50, offset: 50, status: "error" });
  assert.equal(calls.pop().route, "/api/usage/logs?range=30d&app=claude&status=error&limit=50&offset=50");
  await client.usageProviders({ provider: "openai" });
  assert.equal(calls.pop().route, "/api/usage/providers?provider=openai");
  await client.usageModels({ model: "gpt-5.2" });
  assert.equal(calls.pop().route, "/api/usage/models?model=gpt-5.2");
  await client.usageFilters();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/usage/filters", body: undefined });
  await client.syncUsage();
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/usage/sync", body: {} });
  await client.listPricing("gpt 5");
  assert.equal(calls.pop().route, "/api/pricing?query=gpt%205");
  await client.createPricing({ model_id: "x" });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/pricing", body: { model_id: "x" } });
  await client.updatePricing("gpt-5.2", { input_per_m: 1 });
  assert.deepEqual(calls.pop(), { method: "PUT", route: "/api/pricing/gpt-5.2", body: { input_per_m: 1 } });
  await client.deletePricing("gpt-5.2");
  assert.deepEqual(calls.pop(), { method: "DELETE", route: "/api/pricing/gpt-5.2", body: undefined });
  await client.updateExchangeRates({ CNY: 0.15 });
  assert.deepEqual(calls.pop(), { method: "PUT", route: "/api/pricing/exchange-rates", body: { rates: { CNY: 0.15 } } });
  await client.importPricingModelsDev({ query: "gpt" });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/pricing/import-models-dev", body: { query: "gpt" } });
  await client.backfillPricingCosts({});
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/pricing/backfill", body: {} });
});

test("Usage page renders summary, heatmap, trends, tabs and pricing modals", () => {
  const state = usagePage.makeUsageState();
  state.loaded = true;
  state.summary = SUMMARY;
  state.trends = TRENDS;
  state.heatmap = HEATMAP;
  state.logs = LOGS;
  state.providers = PROVIDERS;
  state.models = MODELS;
  state.filters = FILTERS;
  state.selectedDay = "2026-04-01";

  let html = usagePage.renderUsagePage(state);
  assert.ok(html.includes('data-page="usage"'));
  assert.ok(html.includes('data-action="usage-sync"'));
  assert.ok(html.includes('data-action="usage-reload"'));
  assert.ok(html.includes('data-form="usage-filter"'));
  assert.ok(html.includes("OpenAI primary"));
  assert.ok(html.includes('option value="codex"'));
  assert.ok(html.includes('data-role="usage-summary"'));
  assert.ok(html.includes("$0.1234"));
  assert.ok(html.includes("Tokens Processed"));
  assert.ok(html.includes("2,000"));
  assert.ok(html.includes("33.3%"));
  assert.ok(html.includes("Avg latency: 250 ms"));
  assert.ok(html.includes('data-role="usage-heatmap"'));
  assert.ok(html.includes('data-action="usage-day" data-date="2026-03-31"'));
  assert.ok(html.includes('data-date="2026-04-01"'));
  assert.ok(html.includes("heatmap-cell level-4 selected"));
  assert.ok(html.includes('data-role="usage-day-panel"'));
  assert.ok(html.includes("5 requests · 300 tokens · $0.1000"));
  assert.ok(html.includes('data-role="usage-trends"'));
  assert.ok(html.includes("2026-03-31"));
  assert.ok(html.includes("2026-04-01"));
  assert.ok(html.includes('data-action="usage-metric" data-metric="cost"'));
  assert.ok(html.includes('data-action="usage-tab" data-tab="logs"'));
  assert.ok(html.includes('data-action="usage-tab" data-tab="pricing"'));
  assert.ok(html.includes('data-role="usage-logs"'));
  assert.ok(html.includes('data-log-id="7"'));
  assert.ok(html.includes("42.5 t/s"));
  assert.ok(html.includes("Showing 1–50 of 120"));
  assert.ok(html.includes('data-action="usage-logs-next"'));

  state.metric = "cost";
  html = usagePage.renderUsagePage(state);
  assert.ok(html.includes('class="btn btn-small btn-primary" data-action="usage-metric" data-metric="cost"'));
  assert.ok(html.includes("$0.1000"));

  state.tab = "providers";
  html = usagePage.renderUsagePage(state);
  assert.ok(html.includes('data-role="usage-providers"'));
  assert.ok(html.includes("220 ms"));

  state.tab = "models";
  html = usagePage.renderUsagePage(state);
  assert.ok(html.includes('data-role="usage-models"'));
  assert.ok(html.includes("3,000"));

  state.tab = "pricing";
  state.pricingLoaded = true;
  state.pricing = JSON.parse(JSON.stringify(PRICING));
  state.rates = { USD: 1, CNY: 0.14 };
  state.confirmDeleteModel = "gpt-5.2";
  html = usagePage.renderUsagePage(state);
  assert.ok(html.includes('data-role="usage-pricing"'));
  assert.ok(html.includes('data-action="pricing-new"'));
  assert.ok(html.includes('data-action="pricing-import-open"'));
  assert.ok(html.includes('data-action="pricing-backfill"'));
  assert.ok(html.includes('data-action="pricing-rates-open"'));
  assert.ok(html.includes('data-form="pricing-search"'));
  assert.ok(html.includes("USD=1 · CNY=0.14"));
  assert.ok(html.includes('data-pricing-model="gpt-5.2"'));
  assert.ok(html.includes("Confirm delete"));

  state.pricingEditor = {
    mode: "edit",
    model_id: "gpt-5.2",
    display_name: "GPT-5.2 <b>",
    input_per_m: "1.5",
    output_per_m: "6",
    cache_read_per_m: "0.15",
    cache_write_per_m: "0",
    currency: "USD",
    error: "Bad price",
  };
  state.pricingImport = { query: "gpt", models: "gpt-5.2", error: "" };
  state.ratesEditor = { rates: '{"CNY":0.14}', error: "" };
  html = usagePage.renderUsagePage(state);
  assert.ok(html.includes('data-modal="pricing"'));
  assert.ok(html.includes('data-form="pricing-editor" data-mode="edit"'));
  assert.ok(html.includes("GPT-5.2 &lt;b&gt;"));
  assert.ok(html.includes("Bad price"));
  assert.ok(html.includes('data-modal="pricing-import"'));
  assert.ok(html.includes('data-form="pricing-import"'));
  assert.ok(html.includes('data-modal="pricing-rates"'));
  assert.ok(html.includes('data-form="pricing-rates"'));
});

test("Usage controller loads, filters, pages logs, syncs and manages pricing", async () => {
  const calls = [];
  const pricing = JSON.parse(JSON.stringify(PRICING));
  let rates = { USD: 1, CNY: 0.14 };
  const client = {
    usageSummary: async (opts) => {
      calls.push({ name: "usageSummary", args: [opts] });
      return { ok: true, data: JSON.parse(JSON.stringify(SUMMARY)) };
    },
    usageTrends: async (opts) => {
      calls.push({ name: "usageTrends", args: [opts] });
      return { ok: true, data: JSON.parse(JSON.stringify(TRENDS)) };
    },
    usageHeatmap: async (opts) => {
      calls.push({ name: "usageHeatmap", args: [opts] });
      return { ok: true, data: JSON.parse(JSON.stringify(HEATMAP)) };
    },
    usageLogs: async (opts) => {
      calls.push({ name: "usageLogs", args: [opts] });
      return {
        ok: true,
        data: {
          logs: JSON.parse(JSON.stringify(LOGS.logs)),
          total: 120,
          limit: opts.limit,
          offset: opts.offset,
        },
      };
    },
    usageProviders: async (opts) => {
      calls.push({ name: "usageProviders", args: [opts] });
      return { ok: true, data: JSON.parse(JSON.stringify(PROVIDERS)) };
    },
    usageModels: async (opts) => {
      calls.push({ name: "usageModels", args: [opts] });
      return { ok: true, data: JSON.parse(JSON.stringify(MODELS)) };
    },
    usageFilters: async () => {
      calls.push({ name: "usageFilters", args: [] });
      return { ok: true, data: JSON.parse(JSON.stringify(FILTERS)) };
    },
    syncUsage: async (payload) => {
      calls.push({ name: "syncUsage", args: [payload] });
      return { ok: true, data: { ok: true, inserted: 3 } };
    },
    listPricing: async (query) => {
      calls.push({ name: "listPricing", args: [query] });
      return { ok: true, data: { pricing: JSON.parse(JSON.stringify(pricing)), exchange_rates: { ...rates } } };
    },
    createPricing: async (payload) => {
      calls.push({ name: "createPricing", args: [payload] });
      pricing.push({ ...payload, source: "manual" });
      return { ok: true, data: { pricing: { ...payload, source: "manual" } } };
    },
    updatePricing: async (modelId, payload) => {
      calls.push({ name: "updatePricing", args: [modelId, payload] });
      const row = pricing.find((item) => item.model_id === modelId);
      if (row) Object.assign(row, payload);
      return { ok: true, data: { pricing: row } };
    },
    deletePricing: async (modelId) => {
      calls.push({ name: "deletePricing", args: [modelId] });
      const index = pricing.findIndex((item) => item.model_id === modelId);
      if (index >= 0) pricing.splice(index, 1);
      return { ok: true, data: { deleted: modelId } };
    },
    importPricingModelsDev: async (payload) => {
      calls.push({ name: "importPricingModelsDev", args: [payload] });
      pricing.push({
        model_id: "gpt-a",
        display_name: "GPT A",
        input_per_m: 1,
        output_per_m: 2,
        cache_read_per_m: 0,
        cache_write_per_m: 0,
        currency: "USD",
        source: "models.dev",
      });
      return { ok: true, data: { imported: 2 } };
    },
    backfillPricingCosts: async (payload) => {
      calls.push({ name: "backfillPricingCosts", args: [payload] });
      return { ok: true, data: { updated: 4, total_usd: 0.1234 } };
    },
    updateExchangeRates: async (nextRates) => {
      calls.push({ name: "updateExchangeRates", args: [nextRates] });
      rates = { ...nextRates };
      return { ok: true, data: { rates } };
    },
  };
  const root = makeRoot();
  const page = usagePage.createUsagePage({ root, client });
  await page.show();
  await flush();
  assert.deepEqual(
    ["usageSummary", "usageTrends", "usageHeatmap", "usageLogs", "usageProviders", "usageModels", "usageFilters"],
    calls.map((call) => call.name).sort((a, b) =>
      ["usageSummary", "usageTrends", "usageHeatmap", "usageLogs", "usageProviders", "usageModels", "usageFilters"].indexOf(a) -
      ["usageSummary", "usageTrends", "usageHeatmap", "usageLogs", "usageProviders", "usageModels", "usageFilters"].indexOf(b)
    )
  );
  assert.ok(root.innerHTML.includes("gpt-5.2"));
  assert.ok(root.innerHTML.includes("Showing 1–50 of 120"));

  root.handlers.submit({
    target: formWith({ form: "usage-filter" }, { range: "7d", app: "codex", provider: "openai", model: "" }),
    preventDefault() {},
  });
  await flush();
  const filtered = calls.filter((call) => call.name === "usageSummary").pop().args[0];
  assert.equal(filtered.range, "7d");
  assert.equal(filtered.app, "codex");
  assert.equal(filtered.provider, "openai");
  assert.equal(filtered.model, undefined);

  clickAction(root, { action: "usage-metric", metric: "requests" });
  assert.ok(root.innerHTML.includes('data-metric="requests"'));
  clickAction(root, { action: "usage-day", date: "2026-03-31" });
  assert.ok(root.innerHTML.includes('data-role="usage-day-panel"'));
  assert.ok(root.innerHTML.includes("2 requests · 150 tokens · $0.0200"));
  clickAction(root, { action: "usage-day", date: "2026-03-31" });
  assert.ok(!root.innerHTML.includes('data-role="usage-day-panel"'));

  clickAction(root, { action: "usage-logs-next" });
  await flush();
  assert.equal(calls.filter((call) => call.name === "usageLogs").pop().args[0].offset, 50);
  assert.ok(root.innerHTML.includes("Showing 51–100 of 120"));
  clickAction(root, { action: "usage-logs-prev" });
  await flush();
  assert.equal(calls.filter((call) => call.name === "usageLogs").pop().args[0].offset, 0);

  clickAction(root, { action: "usage-sync" });
  await flush();
  assert.equal(calls.filter((call) => call.name === "syncUsage").length, 1);
  assert.ok(root.innerHTML.includes("Sync complete · 3 new request(s)."));

  clickAction(root, { action: "usage-tab", tab: "pricing" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "listPricing").pop().args, [""]);
  assert.ok(root.innerHTML.includes('data-role="usage-pricing"'));
  assert.ok(root.innerHTML.includes('data-pricing-model="gpt-5.2"'));

  root.handlers.submit({
    target: formWith({ form: "pricing-search" }, { query: "claude" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "listPricing").pop().args, ["claude"]);
  assert.ok(root.innerHTML.includes('value="claude"'));

  clickAction(root, { action: "pricing-new" });
  assert.ok(root.innerHTML.includes('data-form="pricing-editor" data-mode="create"'));
  const beforeCreate = calls.filter((call) => call.name === "createPricing").length;
  root.handlers.submit({
    target: formWith({ form: "pricing-editor", mode: "create" }, {
      model_id: "",
      display_name: "Bad",
      input_per_m: "1",
      output_per_m: "2",
      cache_read_per_m: "0",
      cache_write_per_m: "0",
      currency: "USD",
    }),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.filter((call) => call.name === "createPricing").length, beforeCreate);
  assert.ok(root.innerHTML.includes("Model ID is required."));
  root.handlers.submit({
    target: formWith({ form: "pricing-editor", mode: "create" }, {
      model_id: "claude-new",
      display_name: "Claude New",
      input_per_m: "3",
      output_per_m: "15",
      cache_read_per_m: "0.3",
      cache_write_per_m: "0",
      currency: "usd",
    }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "createPricing").pop().args, [
    {
      model_id: "claude-new",
      display_name: "Claude New",
      input_per_m: 3,
      output_per_m: 15,
      cache_read_per_m: 0.3,
      cache_write_per_m: 0,
      currency: "USD",
    },
  ]);
  assert.ok(root.innerHTML.includes("Pricing added."));
  assert.ok(root.innerHTML.includes('data-pricing-model="claude-new"'));
  assert.ok(!root.innerHTML.includes('data-form="pricing-editor"'));

  clickAction(root, { action: "pricing-edit", modelId: "gpt-5.2" });
  assert.ok(root.innerHTML.includes('data-form="pricing-editor" data-mode="edit"'));
  root.handlers.submit({
    target: formWith({ form: "pricing-editor", mode: "edit" }, {
      model_id: "gpt-5.2",
      display_name: "GPT 5.2 Updated",
      input_per_m: "2",
      output_per_m: "8",
      cache_read_per_m: "0.2",
      cache_write_per_m: "0",
      currency: "USD",
    }),
    preventDefault() {},
  });
  await flush();
  const updateCall = calls.filter((call) => call.name === "updatePricing").pop();
  assert.deepEqual(updateCall.args, [
    "gpt-5.2",
    {
      display_name: "GPT 5.2 Updated",
      input_per_m: 2,
      output_per_m: 8,
      cache_read_per_m: 0.2,
      cache_write_per_m: 0,
      currency: "USD",
    },
  ]);
  assert.ok(root.innerHTML.includes("Pricing updated."));
  assert.ok(root.innerHTML.includes("GPT 5.2 Updated"));

  clickAction(root, { action: "pricing-delete", modelId: "gpt-5.2" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  assert.equal(calls.filter((call) => call.name === "deletePricing").length, 0);
  clickAction(root, { action: "pricing-delete", modelId: "gpt-5.2" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "deletePricing").pop().args, ["gpt-5.2"]);
  assert.ok(root.innerHTML.includes("Deleted pricing for gpt-5.2."));
  assert.ok(!root.innerHTML.includes('data-pricing-model="gpt-5.2"'));

  clickAction(root, { action: "pricing-import-open" });
  assert.ok(root.innerHTML.includes('data-modal="pricing-import"'));
  root.handlers.submit({
    target: formWith({ form: "pricing-import" }, { query: "gpt", models: "gpt-a,\ngpt-b" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "importPricingModelsDev").pop().args, [
    { query: "gpt", models: ["gpt-a", "gpt-b"] },
  ]);
  assert.ok(root.innerHTML.includes("Imported 2 model price(s) from models.dev."));
  assert.ok(root.innerHTML.includes('data-pricing-model="gpt-a"'));

  clickAction(root, { action: "pricing-backfill" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "backfillPricingCosts").pop().args, [{}]);
  assert.ok(root.innerHTML.includes("Backfilled 4 request cost(s) · $0.1234."));

  clickAction(root, { action: "pricing-rates-open" });
  assert.ok(root.innerHTML.includes('data-modal="pricing-rates"'));
  const beforeRates = calls.filter((call) => call.name === "updateExchangeRates").length;
  root.handlers.submit({
    target: formWith({ form: "pricing-rates" }, { rates: "{" }),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.filter((call) => call.name === "updateExchangeRates").length, beforeRates);
  assert.ok(root.innerHTML.includes("Rates must be valid JSON."));
  root.handlers.submit({
    target: formWith({ form: "pricing-rates" }, { rates: '{"USD":1,"CNY":0.15}' }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "updateExchangeRates").pop().args, [
    { USD: 1, CNY: 0.15 },
  ]);
  assert.ok(root.innerHTML.includes("Exchange rates updated."));
  assert.ok(root.innerHTML.includes("CNY=0.15"));
});

test("Usage page shows load error and syntax checks pass", async () => {
  const root = makeRoot();
  const fail = async () => ({ ok: false, error: "missing_bearer" });
  const client = {
    usageSummary: fail,
    usageTrends: fail,
    usageHeatmap: fail,
    usageLogs: fail,
    usageProviders: fail,
    usageModels: fail,
    usageFilters: fail,
    listPricing: fail,
  };
  const page = usagePage.createUsagePage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));

  for (const file of [
    path.join(SRC_DIR, "shell", "usage_page.js"),
    path.join(SRC_DIR, "shell", "routes.js"),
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
    console.log(`renderer usage UI tests: ${passed} passed`);
  }
})();
