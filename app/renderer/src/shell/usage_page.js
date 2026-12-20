"use strict";

// Usage page: summary cards, heatmap, trends, logs/providers/models tabs and
// the Pricing tab (model pricing CRUD, exchange rates, models.dev import,
// missing-cost backfill).

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

const RANGE_OPTIONS = [
  { id: "24h", label: "Last 24 hours" },
  { id: "7d", label: "Last 7 days" },
  { id: "30d", label: "Last 30 days" },
  { id: "90d", label: "Last 90 days" },
  { id: "365d", label: "Last 365 days" },
  { id: "all", label: "All history" },
];

function makeUsageState() {
  return {
    loaded: false,
    loading: false,
    syncing: false,
    error: "",
    notice: "",
    range: "30d",
    app: "",
    provider: "",
    model: "",
    filters: { apps: [], models: [], providers: [], sources: [], cards: [] },
    summary: null,
    trends: null,
    heatmap: null,
    logs: null,
    providers: null,
    models: null,
    tab: "logs",
    metric: "tokens",
    selectedDay: null,
    logsOffset: 0,
    logsLimit: 50,
    pricingLoaded: false,
    pricingLoading: false,
    pricingQuery: "",
    pricing: [],
    rates: {},
    pricingEditor: null,
    pricingImport: null,
    confirmDeleteModel: null,
    ratesEditor: null,
  };
}

function readNamedValue(form, name) {
  if (!form) return "";
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      const item = form.elements.namedItem(name);
      if (item && typeof item.value === "string") return item.value;
    }
    if (typeof form.querySelector === "function") {
      const item = form.querySelector(`[name="${name}"]`);
      if (item && typeof item.value === "string") return item.value;
    }
  } catch (error) {
    return "";
  }
  return "";
}

function datasetValue(element, key) {
  if (!element) return "";
  if (element.dataset && element.dataset[key] != null) return element.dataset[key];
  if (typeof element.getAttribute === "function") {
    const attr = "data-" + key.replace(/[A-Z]/g, (match) => `-${match.toLowerCase()}`);
    return element.getAttribute(attr) || "";
  }
  return "";
}

function chip(text, cls) {
  const suffix = cls ? ` ${cls}` : "";
  return `<span class="chip${suffix}">${escapeHtml(text)}</span>`;
}

function formatNumber(value) {
  const number = Number(value || 0);
  if (!Number.isFinite(number)) return "0";
  return number.toLocaleString("en-US");
}

function formatCost(value) {
  const number = Number(value || 0);
  if (!Number.isFinite(number)) return "$0.0000";
  return "$" + number.toFixed(4);
}

function formatTime(ts) {
  const value = Number(ts);
  if (!value || !Number.isFinite(value)) return "";
  try {
    const date = new Date(value * 1000);
    const pad = (part) => String(part).padStart(2, "0");
    return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
  } catch (error) {
    return "";
  }
}

function cacheHitRate(totals) {
  if (!totals) return 0;
  const denom =
    Number(totals.input_tokens || 0) +
    Number(totals.cache_write_tokens || 0) +
    Number(totals.cache_read_tokens || 0);
  if (denom <= 0) return 0;
  return (Number(totals.cache_read_tokens || 0) / denom) * 100;
}

function renderSummary(state) {
  const summary = state.summary;
  const totals = summary && summary.totals ? summary.totals : {};
  const tokens =
    Number(totals.input_tokens || 0) +
    Number(totals.output_tokens || 0) +
    Number(totals.cache_write_tokens || 0) +
    Number(totals.cache_read_tokens || 0);
  const cards = [
    ["Total Cost", formatCost(totals.cost_usd), "cost"],
    ["Total Requests", formatNumber(totals.requests), "requests"],
    ["Tokens Processed", formatNumber(tokens), "tokens"],
    ["Cache Hit Rate", `${cacheHitRate(totals).toFixed(1)}%`, "cache"],
  ]
    .map(
      ([label, value, key]) =>
        `<div class="usage-card" data-card="${key}"><div class="muted">${label}</div><div class="usage-card-value">${escapeHtml(value)}</div></div>`
    )
    .join("\n");
  const more = [
    `Fresh input: ${formatNumber(totals.input_tokens)}`,
    `Output: ${formatNumber(totals.output_tokens)}`,
    `Cache writes: ${formatNumber(totals.cache_write_tokens)}`,
    `Cache hits: ${formatNumber(totals.cache_read_tokens)}`,
    `Avg latency: ${formatNumber(totals.avg_latency_ms)} ms`,
    `Success / errors: ${formatNumber(totals.success_requests)} / ${formatNumber(totals.error_requests)}`,
  ].join(" · ");
  return [
    '<section class="usage-summary" data-role="usage-summary">',
    `  <div class="usage-cards">${cards}</div>`,
    `  <div class="muted usage-more">${escapeHtml(more)}</div>`,
    "</section>",
  ].join("\n");
}

function renderHeatmap(state) {
  const heatmap = state.heatmap;
  if (!heatmap) return "";
  const days = Array.isArray(heatmap.days) ? heatmap.days : [];
  const max = Math.max(1, Number(heatmap.max_requests || 0));
  const cells = days
    .map((day) => {
      const requests = Number(day.requests || 0);
      let level = 0;
      if (requests > 0) {
        const ratio = requests / max;
        level = ratio <= 0.25 ? 1 : ratio <= 0.5 ? 2 : ratio <= 0.75 ? 3 : 4;
      }
      const selected = state.selectedDay === day.date ? " selected" : "";
      return `<button type="button" class="heatmap-cell level-${level}${selected}" data-action="usage-day" data-date="${escapeHtml(day.date)}" title="${escapeHtml(day.date)} · ${requests} requests"></button>`;
    })
    .join("");
  let selectedPanel = "";
  if (state.selectedDay) {
    const day = days.find((item) => item.date === state.selectedDay);
    if (day) {
      const tokens =
        Number(day.input_tokens || 0) +
        Number(day.output_tokens || 0) +
        Number(day.cache_read_tokens || 0) +
        Number(day.cache_write_tokens || 0);
      selectedPanel = [
        `<div class="settings-section heatmap-day" data-role="usage-day-panel" data-date="${escapeHtml(day.date)}">`,
        `  <div class="prefs-head"><h3>${escapeHtml(day.date)}</h3><span class="muted">${formatNumber(day.requests)} requests · ${formatNumber(tokens)} tokens · ${escapeHtml(formatCost(day.cost_usd))}</span></div>`,
        "</div>",
      ].join("\n");
    }
  }
  return [
    '<section class="settings-section usage-heatmap" data-role="usage-heatmap">',
    `  <div class="prefs-head"><h3>Usage heatmap</h3><span class="muted">${escapeHtml(heatmap.start_date || "")} → ${escapeHtml(heatmap.end_date || "")} · ${formatNumber(heatmap.total_requests)} requests</span></div>`,
    `  <div class="heatmap-grid">${cells}</div>`,
    selectedPanel,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderTrends(state) {
  const trends = state.trends;
  if (!trends) return "";
  const points = Array.isArray(trends.points) ? trends.points : [];
  const metric = state.metric || "tokens";
  const valueFor = (point) => {
    if (metric === "requests") return Number(point.requests || 0);
    if (metric === "cost") return Number(point.cost_usd || 0);
    return Number(point.total_tokens || 0);
  };
  const max = Math.max(1, ...points.map((point) => valueFor(point)));
  const rows = points.length
    ? points
        .map((point) => {
          const value = valueFor(point);
          const width = Math.max(1, Math.round((value / max) * 100));
          const label =
            metric === "cost"
              ? formatCost(value)
              : formatNumber(value);
          return [
            '<div class="usage-trend-row">',
            `  <span class="muted usage-trend-date">${escapeHtml(point.date)}</span>`,
            `  <span class="usage-trend-bar-wrap"><span class="usage-trend-bar" style="width:${width}%"></span></span>`,
            `  <span class="usage-trend-value">${escapeHtml(label)}</span>`,
            "</div>",
          ].join("");
        })
        .join("\n")
    : '<div class="muted">No trend data for this range.</div>';
  const metricButton = (id, label) =>
    `<button type="button" class="btn btn-small${metric === id ? " btn-primary" : ""}" data-action="usage-metric" data-metric="${id}">${label}</button>`;
  return [
    '<section class="settings-section usage-trends" data-role="usage-trends">',
    '  <div class="prefs-head"><h3>Usage trends</h3><div class="provider-actions">',
    `    ${metricButton("tokens", "Tokens")}${metricButton("requests", "Requests")}${metricButton("cost", "Cost")}`,
    "  </div></div>",
    rows,
    "</section>",
  ].join("\n");
}

function renderLogsTab(state) {
  const logs = state.logs;
  const rowsData = logs && Array.isArray(logs.logs) ? logs.logs : [];
  if (!rowsData.length) {
    return '<div class="page-empty"><p>No requests recorded for this filter.</p></div>';
  }
  const rows = rowsData
    .map((log) => [
      `<tr data-log-id="${escapeHtml(log.id)}">`,
      `  <td>${escapeHtml(formatTime(log.ts))}</td>`,
      `  <td>${escapeHtml(log.app_id || "")}</td>`,
      `  <td>${escapeHtml(log.provider_label || "")}</td>`,
      `  <td>${escapeHtml(log.model || log.requested_model || "")}</td>`,
      `  <td>${formatNumber(log.input_tokens)}</td>`,
      `  <td>${formatNumber(log.output_tokens)}</td>`,
      `  <td>${formatNumber(log.cache_read_tokens)}</td>`,
      `  <td>${escapeHtml(formatCost(log.cost_usd))}</td>`,
      `  <td>${log.speed_tps != null ? escapeHtml(Number(log.speed_tps).toFixed(1)) + " t/s" : ""}</td>`,
      `  <td>${escapeHtml(log.status_code != null ? log.status_code : "")}</td>`,
      "</tr>",
    ].join("\n"))
    .join("\n");
  const offset = Number(logs.offset || 0);
  const limit = Number(logs.limit || state.logsLimit || 50);
  const total = Number(logs.total || rowsData.length);
  const prevDisabled = offset <= 0 ? " disabled" : "";
  const nextDisabled = offset + limit >= total ? " disabled" : "";
  return [
    '<div class="usage-table-wrap" data-role="usage-logs">',
    '<table class="usage-table"><thead><tr><th>Time</th><th>App</th><th>Provider</th><th>Model</th><th>Input</th><th>Output</th><th>Cache</th><th>Cost</th><th>Speed</th><th>Status</th></tr></thead>',
    `<tbody>${rows}</tbody></table></div>`,
    '<div class="usage-pager">',
    `  <span class="muted">Showing ${offset + 1}–${Math.min(offset + limit, total)} of ${total}</span>`,
    `  <button type="button" class="btn btn-small" data-action="usage-logs-prev"${prevDisabled}>Previous</button>`,
    `  <button type="button" class="btn btn-small" data-action="usage-logs-next"${nextDisabled}>Next</button>`,
    "</div>",
  ].join("\n");
}

function renderProvidersTab(state) {
  const rowsData = state.providers && Array.isArray(state.providers.providers) ? state.providers.providers : [];
  if (!rowsData.length) return '<div class="page-empty"><p>No provider usage yet.</p></div>';
  const rows = rowsData
    .map((row) => [
      "<tr>",
      `  <td>${escapeHtml(row.provider_label || "")}</td>`,
      `  <td>${escapeHtml(row.app_id || "")}</td>`,
      `  <td>${escapeHtml(row.card_id || "")}</td>`,
      `  <td>${formatNumber(row.requests)}</td>`,
      `  <td>${formatNumber(row.total_tokens)}</td>`,
      `  <td>${escapeHtml(formatCost(row.cost_usd))}</td>`,
      `  <td>${formatNumber(row.avg_latency_ms)} ms</td>`,
      "</tr>",
    ].join("\n"))
    .join("\n");
  return [
    '<div class="usage-table-wrap" data-role="usage-providers">',
    '<table class="usage-table"><thead><tr><th>Provider</th><th>App</th><th>Card</th><th>Requests</th><th>Tokens</th><th>Cost</th><th>Avg latency</th></tr></thead>',
    `<tbody>${rows}</tbody></table></div>`,
  ].join("\n");
}

function renderModelsTab(state) {
  const rowsData = state.models && Array.isArray(state.models.models) ? state.models.models : [];
  if (!rowsData.length) return '<div class="page-empty"><p>No model usage yet.</p></div>';
  const rows = rowsData
    .map((row) => [
      "<tr>",
      `  <td>${escapeHtml(row.model || "")}</td>`,
      `  <td>${formatNumber(row.requests)}</td>`,
      `  <td>${formatNumber(row.total_tokens)}</td>`,
      `  <td>${escapeHtml(formatCost(row.cost_usd))}</td>`,
      "</tr>",
    ].join("\n"))
    .join("\n");
  return [
    '<div class="usage-table-wrap" data-role="usage-models">',
    '<table class="usage-table"><thead><tr><th>Model</th><th>Requests</th><th>Tokens</th><th>Cost</th></tr></thead>',
    `<tbody>${rows}</tbody></table></div>`,
  ].join("\n");
}

function renderPricingTab(state) {
  if (state.pricingLoading && !state.pricingLoaded) {
    return '<div class="page-empty"><p>Loading pricing…</p></div>';
  }
  const rowsData = Array.isArray(state.pricing) ? state.pricing : [];
  const rows = rowsData
    .map((row) => {
      const confirming = state.confirmDeleteModel === row.model_id;
      return [
        `<tr data-pricing-model="${escapeHtml(row.model_id)}">`,
        `  <td><code>${escapeHtml(row.model_id)}</code></td>`,
        `  <td>${escapeHtml(row.display_name || "")}</td>`,
        `  <td>${escapeHtml(row.input_per_m)}</td>`,
        `  <td>${escapeHtml(row.output_per_m)}</td>`,
        `  <td>${escapeHtml(row.cache_read_per_m)}</td>`,
        `  <td>${escapeHtml(row.cache_write_per_m)}</td>`,
        `  <td>${escapeHtml(row.currency || "USD")}</td>`,
        `  <td>${chip(row.source || "manual", row.source === "preset" ? "chip-muted" : "chip-active")}</td>`,
        '  <td class="usage-row-actions">',
        `    <button type="button" class="btn btn-small" data-action="pricing-edit" data-model-id="${escapeHtml(row.model_id)}">Edit</button>`,
        `    <button type="button" class="btn btn-small btn-danger" data-action="pricing-delete" data-model-id="${escapeHtml(row.model_id)}">${confirming ? "Confirm delete" : "Delete"}</button>`,
        "  </td>",
        "</tr>",
      ].join("\n");
    })
    .join("\n");
  const ratesText = Object.keys(state.rates || {})
    .map((key) => `${key}=${state.rates[key]}`)
    .join(" · ");
  return [
    '<section class="pricing-panel" data-role="usage-pricing">',
    '  <div class="provider-actions pricing-toolbar">',
    '    <button type="button" class="btn btn-primary btn-small" data-action="pricing-new">Add Pricing</button>',
    '    <button type="button" class="btn btn-small" data-action="pricing-import-open">Import from models.dev</button>',
    '    <button type="button" class="btn btn-small" data-action="pricing-backfill">Backfill missing costs</button>',
    '    <button type="button" class="btn btn-small" data-action="pricing-rates-open">Exchange rates</button>',
    "  </div>",
    '  <form data-form="pricing-search" class="pricing-search-form">',
    `    <label>Search pricing <input name="query" value="${escapeHtml(state.pricingQuery || "")}" placeholder="model id or name" /></label>`,
    '    <button type="submit" class="btn btn-small">Apply</button>',
    "  </form>",
    `  <div class="muted pricing-rates-line">Exchange rates: ${escapeHtml(ratesText || "—")}</div>`,
    rowsData.length
      ? [
          '<div class="usage-table-wrap">',
          '<table class="usage-table pricing-table"><thead><tr><th>Model ID</th><th>Display name</th><th>Input /M</th><th>Output /M</th><th>Cache read /M</th><th>Cache write /M</th><th>Currency</th><th>Source</th><th>Actions</th></tr></thead>',
          `<tbody>${rows}</tbody></table></div>`,
        ].join("\n")
      : '<div class="page-empty"><p>No pricing entries match this query.</p></div>',
    "</section>",
  ].join("\n");
}

function renderPricingEditor(state) {
  const editor = state.pricingEditor;
  if (!editor) return "";
  const isEdit = editor.mode === "edit";
  return [
    '<div class="modal-backdrop" data-modal="pricing">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Pricing editor">',
    `    <div class="modal-head"><h3>${isEdit ? "Edit pricing" : "Add pricing"}</h3><button type="button" class="btn btn-icon" data-action="pricing-cancel-edit" aria-label="Close">×</button></div>`,
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    `    <form data-form="pricing-editor" data-mode="${escapeHtml(editor.mode)}" class="editor-form">`,
    '      <div class="form-grid">',
    isEdit
      ? `        <label>Model ID<input name="model_id" value="${escapeHtml(editor.model_id)}" readonly /></label>`
      : `        <label>Model ID<input name="model_id" value="${escapeHtml(editor.model_id || "")}" placeholder="normalized model id" /></label>`,
    `        <label>Display name<input name="display_name" value="${escapeHtml(editor.display_name || "")}" /></label>`,
    "      </div>",
    '      <div class="form-grid">',
    `        <label>Input price /M<input name="input_per_m" value="${escapeHtml(editor.input_per_m)}" /></label>`,
    `        <label>Output price /M<input name="output_per_m" value="${escapeHtml(editor.output_per_m)}" /></label>`,
    `        <label>Cache read /M<input name="cache_read_per_m" value="${escapeHtml(editor.cache_read_per_m)}" /></label>`,
    `        <label>Cache write /M<input name="cache_write_per_m" value="${escapeHtml(editor.cache_write_per_m)}" /></label>`,
    "      </div>",
    `      <label>Currency<input name="currency" value="${escapeHtml(editor.currency || "USD")}" maxlength="3" /></label>`,
    '      <div class="provider-actions">',
    '        <button type="submit" class="btn btn-primary">Save pricing</button>',
    '        <button type="button" class="btn" data-action="pricing-cancel-edit">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderPricingImport(state) {
  const dialog = state.pricingImport;
  if (!dialog) return "";
  return [
    '<div class="modal-backdrop" data-modal="pricing-import">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Import models.dev pricing">',
    '    <div class="modal-head"><h3>Import from models.dev</h3><button type="button" class="btn btn-icon" data-action="pricing-import-cancel" aria-label="Close">×</button></div>',
    dialog.error ? `    <div class="banner banner-error">${escapeHtml(dialog.error)}</div>` : "",
    '    <form data-form="pricing-import" class="editor-form">',
    '      <label>Search filter<input name="query" value="' + escapeHtml(dialog.query || "") + '" placeholder="optional id/name filter" /></label>',
    '      <label>Selected model IDs (one per line or comma-separated; empty imports all matches)<textarea name="models" rows="6">' + escapeHtml(dialog.models || "") + "</textarea></label>",
    '      <div class="provider-actions">',
    '        <button type="submit" class="btn btn-primary">Import</button>',
    '        <button type="button" class="btn" data-action="pricing-import-cancel">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderRatesEditor(state) {
  const editor = state.ratesEditor;
  if (!editor) return "";
  return [
    '<div class="modal-backdrop" data-modal="pricing-rates">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Exchange rates">',
    '    <div class="modal-head"><h3>Exchange rates to USD</h3><button type="button" class="btn btn-icon" data-action="pricing-rates-cancel" aria-label="Close">×</button></div>',
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    '    <form data-form="pricing-rates" class="editor-form">',
    '      <label>Rates JSON<input name="rates" value="' + escapeHtml(editor.rates || "{}") + '" /></label>',
    '      <div class="provider-actions">',
    '        <button type="submit" class="btn btn-primary">Save rates</button>',
    '        <button type="button" class="btn" data-action="pricing-rates-cancel">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderSessionsTabContent(state) {
  if (state.tab === "providers") return renderProvidersTab(state);
  if (state.tab === "models") return renderModelsTab(state);
  if (state.tab === "pricing") return renderPricingTab(state);
  return renderLogsTab(state);
}

function renderUsagePage(state) {
  const s = state || makeUsageState();
  const rangeOptions = RANGE_OPTIONS.map(
    (option) =>
      `<option value="${option.id}"${s.range === option.id ? " selected" : ""}>${option.label}</option>`
  ).join("");
  const optionList = (items, selected) =>
    ['<option value="">All</option>']
      .concat(
        (items || []).map(
          (item) =>
            `<option value="${escapeHtml(item)}"${item === selected ? " selected" : ""}>${escapeHtml(item)}</option>`
        )
      )
      .join("");
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Analytics</span>',
    "    <h2>Usage</h2>",
    "    <p>Request cost, tokens, heatmap, logs and provider/model breakdowns from local routing and session logs.</p>",
    "  </div>",
    '  <span class="page-badge">M4</span>',
    "</header>",
    '<div class="provider-actions usage-toolbar">',
    `  <button type="button" class="btn btn-primary" data-action="usage-sync"${s.syncing ? " disabled" : ""}>${s.syncing ? "Syncing…" : "Sync Now"}</button>`,
    '  <button type="button" class="btn" data-action="usage-reload">Refresh</button>',
    "</div>",
    '<form data-form="usage-filter" class="usage-filter">',
    `  <label>Range<select name="range">${rangeOptions}</select></label>`,
    `  <label>App<select name="app">${optionList(s.filters.apps, s.app)}</select></label>`,
    `  <label>Provider<select name="provider">${optionList(s.filters.providers, s.provider)}</select></label>`,
    `  <label>Model<select name="model">${optionList(s.filters.models, s.model)}</select></label>`,
    '  <button type="submit" class="btn">Apply</button>',
    "</form>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  const tabButton = (id, label) =>
    `<button type="button" class="btn btn-small${s.tab === id ? " btn-primary" : ""}" data-action="usage-tab" data-tab="${id}">${label}</button>`;
  let body;
  if (!s.loaded && s.loading) {
    body = '<div class="page-empty"><p>Loading usage…</p></div>';
  } else {
    body = [
      renderSummary(s),
      renderHeatmap(s),
      renderTrends(s),
      '<div class="provider-actions usage-tabs">',
      `  ${tabButton("logs", "Request Logs")}${tabButton("providers", "Providers")}${tabButton("models", "Models")}${tabButton("pricing", "Pricing")}`,
      "</div>",
      renderSessionsTabContent(s),
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<section class="usage-page" data-page="usage">',
    header,
    banners,
    body,
    renderPricingEditor(s),
    renderPricingImport(s),
    renderRatesEditor(s),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createUsagePage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeUsageState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderUsagePage(state);
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  function usageOptions(extra) {
    return Object.assign(
      {
        range: state.range || "30d",
        app: state.app || undefined,
        provider: state.provider || undefined,
        model: state.model || undefined,
      },
      extra || {}
    );
  }

  async function loadUsage() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const base = usageOptions();
    const logOpts = usageOptions({ limit: state.logsLimit, offset: state.logsOffset });
    const results = await Promise.all([
      client.usageSummary(base),
      client.usageTrends(base),
      client.usageHeatmap(base),
      client.usageLogs(logOpts),
      client.usageProviders(base),
      client.usageModels(base),
      client.usageFilters(),
    ]);
    state.loading = false;
    const names = ["summary", "trends", "heatmap", "logs", "providers", "models", "filters"];
    for (let i = 0; i < results.length; i += 1) {
      const res = results[i];
      if (!res || !res.ok) {
        state.error = friendlyError(res && res.error);
        state.loaded = false;
        render();
        return;
      }
    }
    state.summary = results[0].data || null;
    state.trends = results[1].data || null;
    state.heatmap = results[2].data || null;
    state.logs = results[3].data || null;
    state.providers = results[4].data || null;
    state.models = results[5].data || null;
    const filterData = results[6].data || {};
    state.filters = {
      apps: Array.isArray(filterData.apps) ? filterData.apps : [],
      models: Array.isArray(filterData.models) ? filterData.models : [],
      providers: Array.isArray(filterData.providers) ? filterData.providers : [],
      sources: Array.isArray(filterData.sources) ? filterData.sources : [],
      cards: Array.isArray(filterData.cards) ? filterData.cards : [],
      ranges: Array.isArray(filterData.ranges) ? filterData.ranges : [],
    };
    state.loaded = true;
    render();
  }

  async function loadPricing() {
    state.pricingLoading = true;
    state.error = "";
    render();
    const res = await client.listPricing(state.pricingQuery || "");
    state.pricingLoading = false;
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    const data = res.data || {};
    state.pricing = Array.isArray(data.pricing) ? data.pricing : [];
    state.rates = data.exchange_rates && typeof data.exchange_rates === "object" ? data.exchange_rates : state.rates;
    state.pricingLoaded = true;
    render();
  }

  function openPricingEditor(row) {
    state.pricingEditor = {
      mode: row ? "edit" : "create",
      model_id: row ? row.model_id : "",
      display_name: row ? row.display_name || "" : "",
      input_per_m: row ? String(row.input_per_m) : "0",
      output_per_m: row ? String(row.output_per_m) : "0",
      cache_read_per_m: row ? String(row.cache_read_per_m) : "0",
      cache_write_per_m: row ? String(row.cache_write_per_m) : "0",
      currency: row ? row.currency || "USD" : "USD",
      error: "",
    };
    render();
  }

  function handleClick(event) {
    if (!active) return;
    const target = event && event.target;
    const btn =
      target && typeof target.closest === "function" ? target.closest("[data-action]") : null;
    if (!btn) return;
    if (root && typeof root.contains === "function" && !root.contains(btn)) return;
    const action = datasetValue(btn, "action");
    if (!action) return;
    if (action !== "pricing-delete") state.confirmDeleteModel = null;
    switch (action) {
      case "usage-sync":
        runAction(async () => {
          state.syncing = true;
          state.notice = "";
          render();
          const res = await client.syncUsage();
          state.syncing = false;
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          const data = res.data || {};
          state.notice = `Sync complete · ${data.inserted || 0} new request(s).`;
          await loadUsage();
        });
        break;
      case "usage-reload":
        runAction(() => loadUsage());
        break;
      case "usage-metric":
        state.metric = datasetValue(btn, "metric") || "tokens";
        render();
        break;
      case "usage-day": {
        const date = datasetValue(btn, "date");
        state.selectedDay = state.selectedDay === date ? null : date;
        render();
        break;
      }
      case "usage-tab": {
        state.tab = datasetValue(btn, "tab") || "logs";
        if (state.tab === "pricing" && !state.pricingLoaded) {
          runAction(() => loadPricing());
        } else {
          render();
        }
        break;
      }
      case "usage-logs-prev":
        if (state.logsOffset > 0) {
          state.logsOffset = Math.max(0, state.logsOffset - state.logsLimit);
          runAction(() => loadUsage());
        }
        break;
      case "usage-logs-next":
        state.logsOffset += state.logsLimit;
        runAction(() => loadUsage());
        break;
      case "pricing-new":
        openPricingEditor(null);
        break;
      case "pricing-edit": {
        const modelId = datasetValue(btn, "modelId");
        const row = (state.pricing || []).find((item) => item.model_id === modelId);
        if (row) openPricingEditor(row);
        break;
      }
      case "pricing-cancel-edit":
        state.pricingEditor = null;
        render();
        break;
      case "pricing-delete": {
        const modelId = datasetValue(btn, "modelId");
        if (state.confirmDeleteModel !== modelId) {
          state.confirmDeleteModel = modelId;
          state.notice = "Click Confirm delete to remove this pricing entry.";
          render();
          break;
        }
        state.confirmDeleteModel = null;
        runAction(async () => {
          const res = await client.deletePricing(modelId);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = `Deleted pricing for ${modelId}.`;
          await loadPricing();
        });
        break;
      }
      case "pricing-import-open":
        state.pricingImport = { query: "", models: "", error: "" };
        render();
        break;
      case "pricing-import-cancel":
        state.pricingImport = null;
        render();
        break;
      case "pricing-backfill":
        runAction(async () => {
          const res = await client.backfillPricingCosts({});
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          const data = res.data || {};
          state.notice = `Backfilled ${data.updated || 0} request cost(s) · ${formatCost(data.total_usd)}.`;
          render();
        });
        break;
      case "pricing-rates-open":
        state.ratesEditor = {
          rates: JSON.stringify(state.rates || {}, null, 2),
          error: "",
        };
        render();
        break;
      case "pricing-rates-cancel":
        state.ratesEditor = null;
        render();
        break;
      default:
        break;
    }
  }

  function handleSubmit(event) {
    if (!active) return;
    const formEl = event && event.target;
    if (!formEl) return;
    const formName = datasetValue(formEl, "form");
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (formName === "usage-filter") {
      state.range = readNamedValue(formEl, "range") || "30d";
      state.app = readNamedValue(formEl, "app");
      state.provider = readNamedValue(formEl, "provider");
      state.model = readNamedValue(formEl, "model");
      state.logsOffset = 0;
      state.selectedDay = null;
      state.notice = "";
      runAction(() => loadUsage());
      return;
    }
    if (formName === "pricing-search") {
      state.pricingQuery = readNamedValue(formEl, "query").trim();
      runAction(() => loadPricing());
      return;
    }
    if (formName === "pricing-editor") {
      const editor = state.pricingEditor;
      if (!editor) return;
      const mode = datasetValue(formEl, "mode") || editor.mode;
      const payload = {
        display_name: readNamedValue(formEl, "display_name").trim(),
        input_per_m: Number(readNamedValue(formEl, "input_per_m")),
        output_per_m: Number(readNamedValue(formEl, "output_per_m")),
        cache_read_per_m: Number(readNamedValue(formEl, "cache_read_per_m")),
        cache_write_per_m: Number(readNamedValue(formEl, "cache_write_per_m")),
        currency: readNamedValue(formEl, "currency").trim().toUpperCase() || "USD",
      };
      for (const field of [
        "input_per_m",
        "output_per_m",
        "cache_read_per_m",
        "cache_write_per_m",
      ]) {
        if (!Number.isFinite(payload[field]) || payload[field] < 0) {
          editor.error = "Prices must be non-negative numbers.";
          render();
          return;
        }
      }
      if (!/^[A-Za-z]{3}$/.test(payload.currency)) {
        editor.error = "Currency must be a 3-letter code.";
        render();
        return;
      }
      let modelId = "";
      if (mode === "create") {
        modelId = readNamedValue(formEl, "model_id").trim();
        if (!modelId) {
          editor.error = "Model ID is required.";
          render();
          return;
        }
        payload.model_id = modelId;
      }
      editor.error = "";
      runAction(async () => {
        const res =
          mode === "edit"
            ? await client.updatePricing(editor.model_id, payload)
            : await client.createPricing(payload);
        if (!res || !res.ok) {
          editor.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.pricingEditor = null;
        state.notice =
          mode === "edit" ? "Pricing updated." : "Pricing added.";
        await loadPricing();
      });
      return;
    }
    if (formName === "pricing-import") {
      const dialog = state.pricingImport;
      if (!dialog) return;
      const query = readNamedValue(formEl, "query").trim();
      const rawModels = readNamedValue(formEl, "models");
      const selected = rawModels
        .split(/[\n,]+/)
        .map((item) => item.trim())
        .filter(Boolean);
      const payload = {};
      if (query) payload.query = query;
      if (selected.length) payload.models = selected;
      dialog.error = "";
      runAction(async () => {
        const res = await client.importPricingModelsDev(payload);
        if (!res || !res.ok) {
          dialog.error = friendlyError(res && res.error);
          render();
          return;
        }
        const data = res.data || {};
        state.pricingImport = null;
        state.notice = `Imported ${data.imported || 0} model price(s) from models.dev.`;
        await loadPricing();
      });
      return;
    }
    if (formName === "pricing-rates") {
      const editor = state.ratesEditor;
      if (!editor) return;
      let parsed;
      try {
        parsed = JSON.parse(readNamedValue(formEl, "rates"));
      } catch (error) {
        editor.error = "Rates must be valid JSON.";
        render();
        return;
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        editor.error = "Rates must be a JSON object.";
        render();
        return;
      }
      editor.error = "";
      runAction(async () => {
        const res = await client.updateExchangeRates(parsed);
        if (!res || !res.ok) {
          editor.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.rates = (res.data && res.data.rates) || parsed;
        state.ratesEditor = null;
        state.notice = "Exchange rates updated.";
        render();
      });
    }
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("submit", handleSubmit);
      mounted = true;
    }
    if (!state.loaded) return loadUsage();
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleSubmit };
}

module.exports = {
  createUsagePage,
  makeUsageState,
  renderUsagePage,
};
