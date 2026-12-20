"use strict";

// App page (provider cards) for the Skill Switch shell. Renders pure markup
// from a state object and wires delegated DOM events to the daemon client.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { renderProviderIcon } = require("./provider-icons");

const CATEGORY_OPTIONS = [
  { id: "all", label: "All" },
  { id: "login", label: "Account sign-in" },
  { id: "vendor", label: "Model vendors" },
  { id: "thirdparty", label: "Third-party platforms" },
  { id: "cloud", label: "Cloud providers" },
  { id: "local", label: "Local" },
  { id: "plugin", label: "Plugin configs" },
  { id: "custom", label: "Custom" },
];

const EDITOR_CATEGORY_OPTIONS = CATEGORY_OPTIONS.filter((item) => item.id !== "all");

const CONNECTION_MODE_OPTIONS = [
  { id: "direct", label: "Direct" },
  { id: "model_mapping", label: "Model Mapping" },
];

const ENABLED_OPTIONS = [
  { id: "all", label: "All" },
  { id: "true", label: "Enabled" },
  { id: "false", label: "Disabled" },
];

const FORMAT_OPTIONS = [
  { id: "anthropic_messages", label: "Anthropic Messages" },
  { id: "openai_chat", label: "OpenAI Chat Completions" },
  { id: "openai_responses", label: "OpenAI Responses" },
  { id: "gemini_native", label: "Gemini native" },
];

const STREAM_MODE_OPTIONS = [
  { id: "inherit", label: "Inherit" },
  { id: "force_stream", label: "Force stream" },
  { id: "force_non_stream", label: "Force non-stream" },
];

const QUICK_TOGGLE_FIELDS = [
  { key: "enable_tool_search", label: "Enable tool search" },
  { key: "disable_artifact_tool", label: "Disable artifact tool" },
  { key: "disable_auto_mode_server_checks", label: "Disable auto mode server checks" },
];

const POWERED_FORMATS = [
  "anthropic_messages",
  "openai_chat",
  "openai_responses",
  "gemini_native",
];

const PREF_FIELDS = [
  {
    key: "hide_ai_attribution",
    label: "Hide AI attribution",
    hint: "Removes co-authored-by lines from commits and PRs.",
  },
  {
    key: "disable_auto_upgrade",
    label: "Disable auto-upgrade",
    hint: "Sets DISABLE_AUTOUPDATER=1 for Claude Code.",
  },
  {
    key: "extension_integration",
    label: "VS Code extension integration",
    hint: "Sets primaryApiKey=any in config.json.",
  },
  {
    key: "skip_first_run",
    label: "Skip first-run confirmation",
    hint: "Sets hasCompletedOnboarding=true in ~/.claude.json.",
  },
];

const APP_DEFAULT_FORMAT = {
  claude: "anthropic_messages",
  "claude-desktop": "anthropic_messages",
  codex: "openai_responses",
  grokbuild: "openai_responses",
  gemini: "gemini_native",
  agy: "gemini_native",
};

const ROUTING_APP_IDS = [
  "claude",
  "claude-desktop",
  "codex",
  "gemini",
  "grokbuild",
  "agy",
];

const ROUTING_MODE_OPTIONS = [
  { id: "direct", label: "Direct" },
  { id: "routing", label: "Routing (failover)" },
  { id: "aggregation", label: "Aggregation" },
];

const ERROR_MESSAGES = {
  not_connected: "Connect to the local daemon first.",
  bridge_unavailable: "The desktop bridge is not available in this window.",
  bridge_error: "The desktop bridge failed to answer.",
  daemon_unavailable: "The local daemon is not reachable on 127.0.0.1:8768.",
  daemon_timeout: "The local daemon timed out.",
  needs_routing: "This provider needs the local routing gateway. Enable routing to use it.",
  external_change: "The app config changed on disk. Review it and try again.",
  active_provider_cannot_be_deleted: "Switch away from the active provider before deleting it.",
  card_not_found: "Provider card no longer exists.",
  app_not_found: "Unknown app.",
  preset_not_found: "Preset not found.",
  invalid_credentials: "Invalid daemon profile or secret.",
  invalid_body: "The request body is invalid.",
  route_not_allowed: "This daemon route is not allowed.",
  body_not_allowed: "GET requests cannot include a body.",
  model_required: "Model is required for a model test.",
  vault_unavailable: "The secret vault is not available.",
  profile_and_secret_required: "Profile and secret are required.",
  "invalid credentials": "Invalid daemon profile or secret.",
};

function defaultFormatForApp(appId) {
  return APP_DEFAULT_FORMAT[appId] || "anthropic_messages";
}

function friendlyError(error, detail) {
  const raw = String(error == null ? "" : error);
  let message = ERROR_MESSAGES[raw];
  if (!message) {
    if (raw.indexOf("http_") === 0) message = `Daemon request failed (${raw}).`;
    else if (raw) message = raw.replace(/_/g, " ");
    else message = "Request failed.";
  }
  if (detail) message += ` ${detail}`;
  return message;
}

function isSessionError(error) {
  return (
    error === "not_connected" ||
    error === "missing_bearer" ||
    error === "invalid or expired session" ||
    error === "http_401"
  );
}

function chip(text, cls) {
  const suffix = cls ? ` ${cls}` : "";
  return `<span class="chip${suffix}">${escapeHtml(text)}</span>`;
}

function latencyBand(ms) {
  if (ms == null) return "none";
  if (ms < 300) return "green";
  if (ms < 500) return "yellow";
  if (ms < 800) return "orange";
  return "red";
}

function renderLatency(ms) {
  if (ms == null) return '<span class="latency latency-none">—</span>';
  return `<span class="latency latency-${latencyBand(ms)}">${escapeHtml(ms)} ms</span>`;
}

function readNamedValue(form, name) {
  if (!form) return "";
  let element = null;
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      element = form.elements.namedItem(name);
    }
    if (!element && typeof form.querySelector === "function") {
      element = form.querySelector(`[name="${name}"]`);
    }
  } catch (error) {
    element = null;
  }
  if (!element) return "";
  if (typeof element.value === "string") return element.value;
  return "";
}

function readCheckedForm(form, name) {
  if (!form) return false;
  let element = null;
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      element = form.elements.namedItem(name);
    }
    if (!element && typeof form.querySelector === "function") {
      element = form.querySelector(`[name="${name}"]`);
    }
  } catch (error) {
    element = null;
  }
  return Boolean(element && element.checked);
}

function parseKeyValueLines(text) {
  const result = {};
  const lines = String(text == null ? "" : text).split(/\r?\n/);
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    const index = line.indexOf("=");
    if (index <= 0) continue;
    const key = line.slice(0, index).trim();
    const value = line.slice(index + 1).trim();
    if (key && value) result[key] = value;
  }
  return result;
}

function keyValueToText(mapping) {
  if (!mapping || typeof mapping !== "object" || Array.isArray(mapping)) return "";
  return Object.keys(mapping)
    .map((key) => `${key}=${mapping[key]}`)
    .join("\n");
}

function parseEndpointsText(text) {
  const lines = String(text == null ? "" : text)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (!lines.length) return [];
  const parsed = lines
    .map((line) => {
      if (line.charAt(0) === "*") {
        return { url: line.slice(1).trim(), is_default: true };
      }
      return { url: line, is_default: false };
    })
    .filter((item) => item.url);
  if (!parsed.length) return [];
  if (!parsed.some((item) => item.is_default)) {
    parsed[0].is_default = true;
  } else {
    let seen = false;
    for (const item of parsed) {
      if (item.is_default) {
        if (seen) item.is_default = false;
        else seen = true;
      }
    }
  }
  return parsed;
}

function parseModelsText(text, appId) {
  const result = [];
  const lines = String(text == null ? "" : text).split(/\r?\n/);
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    if (appId === "claude-desktop") {
      const match = line.match(/^(.*?)\s+\[1m\]$/i);
      if (match) {
        const name = match[1].trim();
        if (name) result.push({ name, supports1m: true });
        continue;
      }
    }
    result.push(line);
  }
  return result;
}

function modelsToText(models, appId) {
  if (!Array.isArray(models)) return "";
  return models
    .map((item) => {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") {
        const name = item.name || item.id || item.model || "";
        if (!name) return "";
        if (appId === "claude-desktop" && item.supports1m) {
          return `${name} [1m]`;
        }
        return String(name);
      }
      return "";
    })
    .filter(Boolean)
    .join("\n");
}

function reorderIds(order, draggedId, targetId) {
  const list = Array.isArray(order) ? order.slice() : [];
  const from = list.indexOf(draggedId);
  const to = list.indexOf(targetId);
  if (from < 0 || to < 0 || from === to) return null;
  const moved = list.splice(from, 1)[0];
  list.splice(to, 0, moved);
  return list;
}

function filterCards(cards, filter) {
  const list = Array.isArray(cards) ? cards : [];
  const f = filter || {};
  const tokens = String(f.query || "")
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);
  const category = String(f.category || "all").toLowerCase();
  const enabledFilter = f.enabled || "all";
  return list.filter((card) => {
    if (!card) return false;
    const isEnabled = card.enabled !== false;
    if (enabledFilter === "true" && !isEnabled) return false;
    if (enabledFilter === "false" && isEnabled) return false;
    if (category !== "all" && String(card.category || "").toLowerCase() !== category) {
      return false;
    }
    if (!tokens.length) return true;
    const settings = card.settings || {};
    const models = Array.isArray(settings.models)
      ? settings.models
          .map((item) => {
            if (typeof item === "string") return item;
            if (item && typeof item === "object") return item.name || item.id || item.model || "";
            return "";
          })
          .join(" ")
      : "";
    const haystack = [
      card.id,
      card.name,
      card.notes,
      card.homepage,
      card.category,
      card.preset_id,
      card.icon,
      card.provider_id,
      settings.base_url,
      settings.default_model,
      models,
    ]
      .map((part) => (part == null ? "" : String(part)))
      .join(" ")
      .toLowerCase();
    return tokens.every((token) => haystack.indexOf(token) !== -1);
  });
}

function buildEditorPayload(form, options) {
  const opts = options || {};
  const appId = opts.appId || "";
  const isNew = Boolean(opts.isNew);
  const original = opts.original || {};
  const f = form || {};
  const name = String(f.name == null ? "" : f.name).trim();
  if (!name) return { ok: false, error: "name_required" };
  const category = String(f.category || "").trim() || "custom";
  let upstreamFormat = String(f.upstream_format || "").trim() || defaultFormatForApp(appId);
  if (POWERED_FORMATS.indexOf(upstreamFormat) === -1) {
    upstreamFormat = defaultFormatForApp(appId);
  }
  const payload = {
    name,
    category,
    notes: String(f.notes || ""),
    homepage: String(f.homepage || ""),
    icon: String(f.icon || "").trim() || null,
    upstream_format: upstreamFormat,
    upstream_stream_mode: String(f.upstream_stream_mode || "inherit") || "inherit",
  };
  if (isNew) payload.kind = "api_key";

  const baseUrl = String(f.base_url || "").trim();
  if (baseUrl) payload.base_url = baseUrl;
  else if (!isNew) payload.base_url = null;

  const fullUrl = Boolean(
    f.full_url === true ||
      f.full_url === "on" ||
      f.full_url === "true" ||
      f.full_url === "1"
  );
  if (isNew) {
    if (fullUrl) payload.full_url = true;
  } else if (fullUrl !== Boolean(original.full_url)) {
    payload.full_url = fullUrl;
  }

  const defaultModel = String(f.default_model || "").trim();
  if (defaultModel) payload.default_model = defaultModel;
  else if (!isNew) payload.default_model = null;

  const endpoints = parseEndpointsText(f.endpoints_text);
  if (isNew) {
    if (endpoints.length) payload.endpoints = endpoints;
  } else {
    payload.endpoints = endpoints;
  }

  let mappingText = String(f.model_mapping_text || "").trim();
  if (String(f.connection_mode || "").trim() === "direct") mappingText = "";
  const originalMapping = String(original.model_mapping_text || "").trim();
  if (isNew) {
    if (mappingText) payload.model_mapping = parseKeyValueLines(mappingText);
  } else if (mappingText !== originalMapping) {
    payload.model_mapping = mappingText ? parseKeyValueLines(mappingText) : null;
  }

  const modelsText = String(f.models_text || "").trim();
  const originalModels = String(original.models_text || "").trim();
  if (isNew) {
    const models = parseModelsText(modelsText, appId);
    if (models.length) payload.settings = { models };
  } else if (modelsText !== originalModels) {
    payload.settings = { models: parseModelsText(modelsText, appId) };
  }

  if (appId === "claude") {
    const toggles = {};
    for (const field of QUICK_TOGGLE_FIELDS) {
      const value = f[`qt_${field.key}`];
      if (value === "on") toggles[field.key] = true;
      else if (value === "off") toggles[field.key] = false;
    }
    if (isNew) {
      if (Object.keys(toggles).length) payload.quick_toggles = toggles;
    } else {
      payload.quick_toggles = toggles;
    }
  }

  const apiKey = String(f.api_key || "").trim();
  if (apiKey) payload.api_key = apiKey;
  return { ok: true, payload };
}

function makeAppPageState(appId, info) {
  return {
    appId: appId || "",
    title: info && info.title ? info.title : appId || "",
    description: info && info.description ? info.description : "",
    loading: false,
    error: "",
    notice: "",
    connection: {
      connected: false,
      reachable: false,
      checking: false,
      loggingIn: false,
      profile: "default",
      error: "",
    },
    cards: [],
    status: null,
    filter: { query: "", category: "all", enabled: "all" },
    busy: {},
    testing: {},
    speeds: {},
    confirmDelete: null,
    prefs: null,
    prefsError: "",
    prefsSaving: false,
    presets: {
      loading: false,
      query: "",
      category: "all",
      rows: [],
      rowsByKey: {},
      categories: [],
      family: null,
      selected: null,
      form: { name: "", base_url: "" },
      error: "",
    },
    claudeImport: {
      loaded: false,
      loading: false,
      applying: false,
      preview: null,
      result: null,
      error: "",
    },
    routing: {
      loaded: false,
      error: "",
      state: null,
      settings: null,
      failover_queue: [],
      candidates: [],
      result: null,
    },
    editor: null,
    modal: null,
    quota: {
      templates: [],
      configs: {},
      loaded: false,
      error: "",
      editor: null,
      busy: {},
    },
  };
}

function renderTestResult(result) {
  if (!result) return "";
  const modeLabels = {
    connectivity: "Connectivity",
    models: "Models",
    model: "Model reply",
  };
  const mode = modeLabels[result.mode] || result.mode || "Test";
  const ok = Boolean(result.ok);
  const meta = [];
  if (result.status_code != null) meta.push(`HTTP ${escapeHtml(result.status_code)}`);
  if (result.latency_ms != null) meta.push(`${escapeHtml(result.latency_ms)} ms`);
  if (result.ttft_ms != null) meta.push(`first byte ${escapeHtml(result.ttft_ms)} ms`);
  if (result.model) meta.push(`model ${escapeHtml(result.model)}`);
  if (result.stream) meta.push("stream");
  const ids = Array.isArray(result.model_ids) ? result.model_ids : [];
  const modelsHtml = ids.length
    ? `<div class="model-list">${ids
        .slice(0, 30)
        .map((id) => chip(id, "chip-model"))
        .join("")}${ids.length > 30 ? `<span class="muted">+${ids.length - 30} more</span>` : ""}</div>`
    : "";
  const saveModels = ids.length
    ? `<button class="btn btn-small" type="button" data-action="save-models" data-card="${escapeHtml(result.card_id || "")}">Save models to card</button>`
    : "";
  const reply = result.reply ? `<pre class="reply">${escapeHtml(result.reply)}</pre>` : "";
  const error = result.error
    ? `<p class="result-error">${escapeHtml(result.error)}</p>`
    : "";
  return [
    `<div class="result-panel ${ok ? "result-ok" : "result-failed"}">`,
    `  <div class="result-head"><strong>${escapeHtml(mode)}</strong><span class="status-chip ${ok ? "ok" : "failed"}">${ok ? "OK" : "Failed"}</span>${meta.length ? `<span class="result-meta">${meta.join(" · ")}</span>` : ""}</div>`,
    error ? `  ${error}` : "",
    modelsHtml ? `  ${modelsHtml}` : "",
    saveModels ? `  <div class="result-actions">${saveModels}</div>` : "",
    reply ? `  ${reply}` : "",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderSpeedResult(result) {
  if (!result || !Array.isArray(result.results)) return "";
  const rows = result.results
    .map((item) =>
      [
        "<tr>",
        `<td class="speed-url">${escapeHtml(item.url)}${item.is_default ? ` ${chip("default", "chip-active")}` : ""}</td>`,
        `<td>${item.ok ? "OK" : "Failed"}${item.status_code != null ? ` (${escapeHtml(item.status_code)})` : ""}${item.error ? `<div class="result-error">${escapeHtml(item.error)}</div>` : ""}</td>`,
        `<td>${renderLatency(item.latency_ms)}</td>`,
        "</tr>",
      ].join("")
    )
    .join("");
  return [
    '<div class="result-panel">',
    '<table class="speed-table">',
    "<thead><tr><th>Endpoint</th><th>Result</th><th>Latency</th></tr></thead>",
    `<tbody>${rows}</tbody>`,
    "</table>",
    "</div>",
  ].join("\n");
}

function formatQuotaNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "0";
  return number.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

function formatQuotaPlan(plan) {
  if (!plan || typeof plan !== "object") return "";
  const parts = [];
  if (plan.plan_name) parts.push(plan.plan_name);
  if (plan.remaining != null) {
    parts.push(`remaining ${formatQuotaNumber(plan.remaining)}${plan.unit ? ` ${plan.unit}` : ""}`);
  }
  if (plan.used != null && plan.total != null) {
    parts.push(`used ${formatQuotaNumber(plan.used)} / ${formatQuotaNumber(plan.total)}`);
  } else if (plan.total != null) {
    parts.push(`total ${formatQuotaNumber(plan.total)}`);
  }
  if (plan.extra) parts.push(plan.extra);
  return parts.join(" · ");
}

function quotaResultText(result) {
  if (!result) return "";
  if (result.ok === false) return `Query failed: ${result.error || "error"}`;
  if (result.valid === false) return `Invalid: ${result.invalid_message || "query failed"}`;
  const primary = result.primary || (Array.isArray(result.plans) ? result.plans[0] : null);
  if (primary) return formatQuotaPlan(primary);
  return "No plans returned";
}

function quotaResultFailed(result) {
  return Boolean(result && (result.ok === false || result.valid === false));
}

function cardBaseUrl(card) {
  if (!card) return "";
  const settings = card.settings && typeof card.settings === "object" ? card.settings : {};
  let url = String(settings.base_url || "").trim();
  if (!url && Array.isArray(card.endpoints)) {
    const preferred =
      card.endpoints.find((item) => item && item.is_default) || card.endpoints[0] || null;
    if (preferred) url = String(preferred.url || "").trim();
  }
  return url.replace(/\/+$/, "");
}

function cardQuotaHints(card) {
  if (!card) return [];
  const settings = card.settings && typeof card.settings === "object" ? card.settings : {};
  const snapshot =
    card.preset_snapshot && typeof card.preset_snapshot === "object" ? card.preset_snapshot : {};
  const baseUrls = [settings.base_url, cardBaseUrl(card)]
    .concat(Array.isArray(card.endpoints) ? card.endpoints.map((item) => item && item.url) : [])
    .filter(Boolean)
    .map((item) => String(item));
  const hosts = baseUrls
    .map((url) => {
      const match = /^https?:\/\/([^/]+)/i.exec(url);
      return match ? match[1].toLowerCase() : "";
    })
    .filter(Boolean);
  return [
    card.preset_id,
    card.icon,
    card.name,
    card.provider_id,
    snapshot.key,
    snapshot.id,
    snapshot.name,
    snapshot.icon,
  ]
    .concat(hosts, baseUrls)
    .filter((value) => value != null && String(value).trim())
    .map((value) => String(value).toLowerCase());
}

function suggestQuotaConfig(card, templates) {
  const list = Array.isArray(templates) ? templates : [];
  if (!card || !list.length) return null;
  const baseUrl = cardBaseUrl(card);
  if (card.kind === "official") {
    const official = list.find(
      (item) => item && item.id === "official_subscription" && item.script
    );
    if (official) return { template: official, base_url: baseUrl };
  }
  const hints = cardQuotaHints(card);
  if (!hints.length) return null;
  const candidates = list.filter(
    (item) =>
      item &&
      item.id !== "custom" &&
      item.id !== "official_subscription" &&
      typeof item.script === "string" &&
      item.script.trim()
  );
  for (const template of candidates) {
    const providers = Array.isArray(template.providers) ? template.providers : [];
    const matched = providers.some((provider) => {
      const needle = String(provider || "").trim().toLowerCase();
      if (!needle) return false;
      return hints.some(
        (hint) =>
          hint === needle ||
          hint.indexOf(needle) !== -1 ||
          (hint.length >= 4 && needle.indexOf(hint) !== -1)
      );
    });
    if (matched) return { template, base_url: baseUrl };
  }
  return null;
}

function autoQuotaForm(card, template) {
  return {
    template: template.id,
    enabled: true,
    script: template.script || "",
    base_url: cardBaseUrl(card),
    user_id: "",
    headers_text: "{}",
    api_key: "",
    access_token: "",
    auto_interval_min: "5",
    timeout_s: "10",
    has_api_key: Boolean(card && card.has_credential),
    has_access_token: false,
  };
}

function renderQuotaFooter(card, state) {
  if (!state || !state.quota) return "";
  const quota = state.quota;
  const config = quota.configs ? quota.configs[card.id] : null;
  const busyKey = `${card.id}:quota-refresh`;
  const refreshing = Boolean(quota.busy && quota.busy[busyKey]);
  let statusHtml;
  if (!config) {
    statusHtml = '<span class="muted">Quota query not configured</span>';
  } else {
    const result = config.last_result || null;
    const text = result
      ? quotaResultText(result)
      : config.enabled
        ? "Enabled · not checked yet"
        : "Disabled";
    statusHtml = [
      config.enabled ? chip("Quota on", "chip-active") : chip("Quota off", "chip-muted"),
      `<span class="${quotaResultFailed(result) ? "result-error" : "quota-value"}">${escapeHtml(text)}</span>`,
    ].join(" ");
  }
  const actions = [
    `<button class="btn btn-small" type="button" data-action="quota-open" data-card="${escapeHtml(card.id)}">${config ? "Edit quota" : "Configure quota"}</button>`,
    config && config.enabled
      ? `<button class="btn btn-small" type="button" data-action="quota-refresh" data-card="${escapeHtml(card.id)}"${refreshing ? " disabled" : ""}>${refreshing ? "Refreshing…" : "Refresh quota"}</button>`
      : "",
  ]
    .filter(Boolean)
    .join("");
  return [
    `<div class="quota-footer" data-role="quota-footer" data-card-id="${escapeHtml(card.id)}">`,
    '  <span class="quota-label">Quota</span>',
    `  <span class="quota-status">${statusHtml}</span>`,
    `  <span class="provider-actions quota-actions">${actions}</span>`,
    "</div>",
  ].join("\n");
}

function renderQuotaModal(state) {
  const quota = state && state.quota ? state.quota : null;
  const editor = quota ? quota.editor : null;
  if (!editor) return "";
  const form = editor.form || {};
  const templates = Array.isArray(quota.templates) ? quota.templates : [];
  const options = templates
    .map(
      (item) =>
        `<option value="${escapeHtml(item.id)}"${item.id === form.template ? " selected" : ""}>${escapeHtml(item.name || item.id)}${item.category ? ` (${escapeHtml(item.category)})` : ""}</option>`
    )
    .join("");
  const card = (state.cards || []).find((item) => item.id === editor.cardId);
  const title = card ? card.name || card.id : editor.cardId;
  const result = editor.testResult || null;
  let resultHtml = "";
  if (editor.testing) {
    resultHtml = '<div class="muted" data-role="quota-test-result">Testing quota query…</div>';
  } else if (result) {
    const plans = Array.isArray(result.plans) ? result.plans : [];
    const failed = quotaResultFailed(result);
    resultHtml = [
      `<div class="quota-test-result${failed ? " result-failed" : " result-ok"}" data-role="quota-test-result">`,
      `  <div><strong>Test result:</strong> ${escapeHtml(quotaResultText(result))}</div>`,
      plans.length > 1
        ? `  <ul class="quota-plan-list">${plans
            .map((plan) => `<li>${escapeHtml(formatQuotaPlan(plan))}</li>`)
            .join("")}</ul>`
        : "",
      "</div>",
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<div class="modal-backdrop" data-modal="quota">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Quota query configuration">',
    `    <div class="modal-head"><h3>Quota query — ${escapeHtml(title)}</h3><button type="button" class="btn btn-icon" data-action="quota-close" aria-label="Close">×</button></div>`,
    editor.notice
      ? `    <div class="banner banner-info" data-role="quota-auto-notice">${escapeHtml(editor.notice)}</div>`
      : "",
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    '    <form data-form="quota-config" class="editor-form">',
    '      <div class="form-grid">',
    `        <label>Template<select name="template">${options}</select></label>`,
    `        <label>Auto refresh (minutes, 0 = off)<input name="auto_interval_min" value="${escapeHtml(form.auto_interval_min != null ? form.auto_interval_min : "0")}" /></label>`,
    `        <label>Timeout (seconds)<input name="timeout_s" value="${escapeHtml(form.timeout_s != null ? form.timeout_s : "10")}" /></label>`,
    `        <label>Base URL override<input name="base_url" value="${escapeHtml(form.base_url || "")}" placeholder="https://api.example.com" /></label>`,
    `        <label>User ID<input name="user_id" value="${escapeHtml(form.user_id || "")}" /></label>`,
    `        <label>API key (vault only)<input name="api_key" type="password" autocomplete="off" value="" placeholder="${form.has_api_key ? "Stored – leave blank to keep" : "Optional"}" /></label>`,
    `        <label>Access token (vault only)<input name="access_token" type="password" autocomplete="off" value="" placeholder="${form.has_access_token ? "Stored – leave blank to keep" : "Optional"}" /></label>`,
    "      </div>",
    `      <label class="checkbox-row"><input type="checkbox" name="enabled"${form.enabled ? " checked" : ""} /> Enable quota query for this card</label>`,
    '      <label>Headers (JSON object)<textarea name="headers" rows="2">' + escapeHtml(form.headers_text || "{}") + "</textarea></label>",
    '      <label>Script (optional — template default is used when empty)<textarea name="script" rows="8">' + escapeHtml(form.script || "") + "</textarea></label>",
    resultHtml ? `      ${resultHtml}` : "",
    '      <div class="provider-actions">',
    `        <button type="submit" class="btn btn-primary"${editor.saving ? " disabled" : ""}>${editor.saving ? "Saving…" : form.enabled ? "Save & query" : "Save quota"}</button>`,
    `        <button type="button" class="btn" data-action="quota-test" data-card="${escapeHtml(editor.cardId)}"${editor.testing ? " disabled" : ""}>${editor.testing ? "Testing…" : "Test query"}</button>`,
    editor.hasConfig
      ? `        <button type="button" class="btn btn-danger" data-action="quota-delete" data-card="${escapeHtml(editor.cardId)}">Delete config</button>`
      : "",
    '        <button type="button" class="btn" data-action="quota-close">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderCard(card, state, index, total) {
  const id = card.id;
  const activeId = state.status && state.status.state ? state.status.state.active_card_id : null;
  const isActive = activeId === id;
  const activeMode =
    state.status && state.status.state && state.status.state.mode
      ? state.status.state.mode
      : "direct";
  const activeModeLabel =
    activeMode === "routing" ? "Routing" : activeMode === "aggregation" ? "Aggregation" : "Direct";
  const settings = card.settings || {};
  const busy = state.busy || {};
  const isBusy = (key) => Boolean(busy[`${id}:${key}`]);
  const disabledAttr = (key) => (isBusy(key) ? " disabled" : "");
  const endpoints = Array.isArray(card.endpoints) ? card.endpoints : [];
  const endpointsHtml = endpoints.length
    ? `<ul class="endpoint-list">${endpoints
        .map(
          (endpoint) =>
            `<li>${escapeHtml(endpoint.url)}${endpoint.is_default ? ` ${chip("default", "chip-muted")}` : ""} ${renderLatency(endpoint.last_latency_ms)}</li>`
        )
        .join("")}</ul>`
    : '<span class="muted">No endpoints configured</span>';
  const mappings = [];
  const mapping = settings.model_mapping;
  if (mapping && typeof mapping === "object" && !Array.isArray(mapping)) {
    for (const role of Object.keys(mapping)) {
      mappings.push(`${role} → ${mapping[role]}`);
    }
  }
  if (Array.isArray(card.model_mappings)) {
    for (const row of card.model_mappings) {
      if (!row) continue;
      const label = `${row.role || "role"} → ${row.requested_model || row.display_name || ""}`;
      if (mappings.indexOf(label) === -1) mappings.push(label);
    }
  }
  const mappingHtml = mappings.length
    ? mappings.map((item) => `<span class="chip chip-map">${escapeHtml(item)}</span>`).join("")
    : '<span class="muted">Not set</span>';
  const testResult = state.testing ? state.testing[id] : null;
  const speedResult = state.speeds ? state.speeds[id] : null;
  const deleteLabel = state.confirmDelete === id ? "Confirm delete" : "Delete";
  return [
    `<article class="provider-card${isActive ? " active" : ""}" data-card-id="${escapeHtml(id)}" draggable="true">`,
    '  <div class="provider-card-head">',
    '    <div class="provider-card-leading">',
    '      <span class="drag-handle" title="Drag to reorder" aria-hidden="true">⋮⋮</span>',
    `      ${renderProviderIcon(card.icon || card.preset_id || card.name, card.name)}`,
    '      <div class="provider-card-title">',
    `        <h3>${escapeHtml(card.name || id)}${isActive ? ` ${chip(activeModeLabel, "chip-active")}` : ""} ${chip(card.category || "custom")}${card.enabled === false ? ` ${chip("Disabled", "chip-muted")}` : ""}</h3>`,
    `        <p class="provider-url">${escapeHtml(settings.base_url || "No base URL")}</p>`,
    card.homepage ? `        <button class="provider-link" type="button" data-action="open-url" data-url="${escapeHtml(card.homepage)}">${escapeHtml(card.homepage)}</button>` : "",
    "      </div>",
    "    </div>",
    '    <div class="provider-card-top-actions">',
    `      <button class="btn btn-small${isActive ? "" : " btn-primary"}" type="button" data-action="switch" data-card="${escapeHtml(id)}"${isActive || isBusy("switch") ? " disabled" : ""}>${isActive ? "Active" : "Switch"}</button>`,
    `      <button class="btn btn-small" type="button" data-action="edit" data-card="${escapeHtml(id)}" aria-label="Edit provider">Edit</button>`,
    "    </div>",
    "  </div>",
    card.notes ? `  <p class="provider-notes">${escapeHtml(card.notes)}</p>` : "",
    '  <details class="provider-details">',
    "    <summary>Connection details</summary>",
    '    <dl class="provider-meta">',
    `      <div><dt>Default model</dt><dd>${escapeHtml(settings.default_model || "Not set")}</dd></div>`,
    `      <div><dt>Credential</dt><dd>${card.has_credential ? "Stored in vault" : "Not set"}</dd></div>`,
    `      <div><dt>Endpoints</dt><dd>${endpointsHtml}</dd></div>`,
    `      <div><dt>Model mapping</dt><dd>${mappingHtml}</dd></div>`,
    "    </dl>",
    "  </details>",
    `  <details class="card-more"${state.confirmDelete === id ? " open" : ""}>`,
    '    <summary class="btn btn-small card-more-toggle" aria-label="More actions">⋯ More actions</summary>',
    '    <div class="provider-actions card-more-actions">',
    `      <button class="btn btn-small" type="button" data-action="preview-config" data-card="${escapeHtml(id)}"${disabledAttr("preview-config")}>Config preview</button>`,
    `      <button class="btn btn-small" type="button" data-action="test" data-card="${escapeHtml(id)}"${disabledAttr("test")}>Test</button>`,
    `      <button class="btn btn-small" type="button" data-action="test-model" data-card="${escapeHtml(id)}"${disabledAttr("test-model")}>Model test</button>`,
    `      <button class="btn btn-small" type="button" data-action="test-model-stream" data-card="${escapeHtml(id)}"${disabledAttr("test-model-stream")}>Model + stream</button>`,
    `      <button class="btn btn-small" type="button" data-action="fetch-models" data-card="${escapeHtml(id)}"${disabledAttr("fetch-models")}>Fetch models</button>`,
    `      <button class="btn btn-small" type="button" data-action="speedtest" data-card="${escapeHtml(id)}"${disabledAttr("speedtest")}>Speed test</button>`,
    `      <button class="btn btn-small" type="button" data-action="duplicate" data-card="${escapeHtml(id)}"${disabledAttr("duplicate")}>Duplicate</button>`,
    `      <button class="btn btn-small" type="button" data-action="move-up" data-card="${escapeHtml(id)}"${index === 0 ? " disabled" : ""} aria-label="Move up">↑</button>`,
    `      <button class="btn btn-small" type="button" data-action="move-down" data-card="${escapeHtml(id)}"${index === total - 1 ? " disabled" : ""} aria-label="Move down">↓</button>`,
    `      <button class="btn btn-small btn-danger" type="button" data-action="delete" data-card="${escapeHtml(id)}">${escapeHtml(deleteLabel)}</button>`,
    "    </div>",
    "  </details>",
    renderQuotaFooter(card, state),
    testResult ? renderTestResult(testResult) : "",
    speedResult ? renderSpeedResult(speedResult) : "",
    "</article>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderPrefsPanel(state) {
  const prefs = state.prefs;
  if (!prefs) {
    if (state.prefsError) {
      return `<div class="banner banner-error">${escapeHtml(state.prefsError)}</div>`;
    }
    return "";
  }
  const rows = PREF_FIELDS.map(
    (field) =>
      `<label class="pref-row"><input type="checkbox" data-pref="${field.key}"${prefs[field.key] ? " checked" : ""}${state.prefsSaving ? " disabled" : ""} /><span><strong>${escapeHtml(field.label)}</strong><small>${escapeHtml(field.hint)}</small></span></label>`
  ).join("\n");
  const parseErrors = prefs.parse_errors && Object.keys(prefs.parse_errors).length
    ? `<div class="banner banner-error">Could not parse: ${escapeHtml(Object.keys(prefs.parse_errors).join(", "))}</div>`
    : "";
  return [
    '<section class="prefs-panel">',
    '  <div class="prefs-head"><h3>Claude Code quick toggles</h3><span class="muted">Global preferences written to Claude Code config files.</span></div>',
    `  <div class="prefs-grid">${rows}</div>`,
    parseErrors ? `  ${parseErrors}` : "",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function importItemRow(item) {
  if (!item) return "";
  if (item.action === "skip") {
    return `<li class="import-row skip"><strong>${escapeHtml(item.name || item.source_card_id || "Provider")}</strong> ${chip("skip", "chip-muted")} <span class="muted">${escapeHtml(item.reason || "skipped")}</span></li>`;
  }
  const modeLabel = item.mode === "mapping" ? "model mapping" : "direct";
  const extras = [];
  if (item.base_url) extras.push(item.base_url);
  if (item.upstream_format) extras.push(item.upstream_format);
  if (item.has_credential) extras.push("credential copied");
  const modelCount = Array.isArray(item.models) ? item.models.length : 0;
  const mappingCount = Array.isArray(item.mappings) ? item.mappings.length : 0;
  if (modelCount) extras.push(`${modelCount} models`);
  if (mappingCount) extras.push(`${mappingCount} mappings`);
  return `<li class="import-row"><strong>${escapeHtml(item.name || item.source_card_id || "Provider")}</strong> ${chip(modeLabel, modeLabel === "direct" ? "chip-active" : "")} <span class="muted">${escapeHtml(extras.join(" · "))}</span></li>`;
}

function renderClaudeImportPanel(state) {
  const imp = state.claudeImport || {};
  let body;
  if (imp.loading) {
    body = '<p class="muted">Scanning Claude Code providers…</p>';
  } else if (imp.error) {
    body = `<div class="banner banner-error">${escapeHtml(imp.error)}</div>`;
  } else if (imp.result) {
    const createdCount = Array.isArray(imp.result.created) ? imp.result.created.length : 0;
    const skippedCount = Array.isArray(imp.result.skipped) ? imp.result.skipped.length : 0;
    const official = imp.result.official || {};
    const items = Array.isArray(imp.result.items) ? imp.result.items : [];
    body = [
      `<div class="banner banner-ok">Import complete: ${escapeHtml(createdCount)} provider(s) created, ${escapeHtml(skippedCount)} skipped${official.action === "create" ? ", Claude Desktop Official created." : ", official card already present."}</div>`,
      items.length ? `<ul class="import-list">${items.map(importItemRow).join("")}</ul>` : "",
      '<div class="provider-actions"><button class="btn" type="button" data-action="import-reset">Done</button></div>',
    ]
      .filter(Boolean)
      .join("\n");
  } else if (imp.preview) {
    const preview = imp.preview;
    const items = Array.isArray(preview.items) ? preview.items : [];
    const official = preview.official || {};
    body = [
      `<p class="muted">${escapeHtml(preview.create_count || 0)} provider(s) can be imported from Claude Code, ${escapeHtml(preview.skip_count || 0)} skipped.${official.action === "create" ? " Claude Desktop Official will be created automatically." : ""}</p>`,
      items.length
        ? `<ul class="import-list">${items.map(importItemRow).join("")}</ul>`
        : '<p class="muted">No Claude Code providers found.</p>',
      '<div class="provider-actions">',
      `  <button class="btn" type="button" data-action="import-preview"${imp.loading ? " disabled" : ""}>Refresh preview</button>`,
      `  <button class="btn btn-primary" type="button" data-action="import-apply"${imp.applying ? " disabled" : ""}>${imp.applying ? "Importing…" : "Import now"}</button>`,
      "</div>",
    ].join("\n");
  } else {
    body = [
      '<p class="muted">Copy compatible provider cards from Claude Code into Claude Desktop. Keys stay in the vault; direct providers are written as models, mapping providers use the local gateway.</p>',
      `<div class="provider-actions"><button class="btn" type="button" data-action="import-preview"${imp.loading ? " disabled" : ""}>Preview import</button></div>`,
    ].join("\n");
  }
  return [
    '<section class="prefs-panel import-panel">',
    '  <div class="prefs-head"><h3>Import from Claude Code</h3><span class="muted">One-way copy into Claude Desktop providers.</span></div>',
    `  ${body}`,
    "</section>",
  ].join("\n");
}

function renderPresetModal(state) {
  const p = state.presets || {};
  const fallbackCategories = CATEGORY_OPTIONS.filter((item) => item.id !== "custom");
  const categories =
    Array.isArray(p.categories) && p.categories.length
      ? p.categories
      : fallbackCategories.map((item) => ({ id: item.id, label: item.label, count: null }));
  let body;
  if (p.selected) {
    const preset = p.selected;
    const form = p.form || {};
    const name = form.name != null ? form.name : preset.name || "";
    const notes = form.notes != null ? form.notes : preset.notes || "";
    const homepage =
      form.homepage != null
        ? form.homepage
        : preset.website_url || preset.website || "";
    const endpoint = form.base_url != null ? form.base_url : preset.base_url || "";
    const mappingText = form.model_mapping_text != null ? form.model_mapping_text : "";
    const connectionMode =
      form.connection_mode != null
        ? form.connection_mode
        : preset.needs_routing
          ? "model_mapping"
          : "direct";
    const connectionOptions = CONNECTION_MODE_OPTIONS.map(
      (item) =>
        `<option value="${escapeHtml(item.id)}"${item.id === connectionMode ? " selected" : ""}>${escapeHtml(item.label)}</option>`
    ).join("");
    body = [
      '<div class="preset-step">',
      '<div class="preset-selected-head">',
      `  ${renderProviderIcon(preset.icon || preset.key || preset.name, preset.name, "preset-avatar")}`,
      '  <div>',
      `    <h4>${escapeHtml(preset.name)} ${chip(preset.group || "vendor")}${preset.needs_routing ? ` ${chip("Needs routing")}` : ""}</h4>`,
      `    <p class="muted">${escapeHtml(preset.base_url || "No default base URL")} · ${escapeHtml(preset.upstream_format || "")}${preset.default_model ? ` · ${escapeHtml(preset.default_model)}` : ""}</p>`,
      "  </div>",
      "</div>",
      preset.notes ? `  <p class="muted">${escapeHtml(preset.notes)}</p>` : "",
      '<form data-form="preset-add" class="editor-form cc-editor-form">',
      '  <div class="form-grid form-grid-2">',
      `    <label>Name *<input name="name" value="${escapeHtml(name)}" maxlength="120" /></label>`,
      `    <label>Notes<input name="notes" value="${escapeHtml(notes)}" maxlength="2000" /></label>`,
      "  </div>",
      `  <label>Website URL<input name="homepage" value="${escapeHtml(homepage)}" placeholder="https://example.com" /></label>`,
      '  <label>API Key *<input name="api_key" type="password" autocomplete="off" placeholder="Optional – can be added later" /></label>',
      `  <label>API Endpoint *<input name="base_url" value="${escapeHtml(endpoint)}" placeholder="Provider-compatible service endpoint, avoid trailing slash" /></label>`,
      `  <label class="toggle-row"><input type="checkbox" name="full_url"${form.full_url ? " checked" : ""} /><span><strong>Full URL</strong><small>Use the endpoint exactly as entered instead of appending the provider path.</small></span></label>`,
      '  <div class="editor-section model-config-section">',
      '    <div class="editor-section-head">',
      '      <div><strong>Model Configuration</strong><small>If your provider offers native Claude models, you can use Direct. For third-party models such as DeepSeek or Kimi, use Model Mapping.</small></div>',
      `      <label class="inline-select">Connection Mode<select name="connection_mode">${connectionOptions}</select></label>`,
      "    </div>",
      `    <label>Model Mapping (role=model per line)<textarea name="model_mapping_text" rows="3" placeholder="sonnet=claude-sonnet-4-5&#10;haiku=claude-haiku-4-5">${escapeHtml(mappingText)}</textarea></label>`,
      "  </div>",
      p.error ? `  <div class="banner banner-error">${escapeHtml(p.error)}</div>` : "",
      '  <div class="modal-actions">',
      '    <button type="button" class="btn" data-action="preset-back">Back</button>',
      `    <button type="submit" class="btn btn-primary"${p.loading ? " disabled" : ""}>Add provider</button>`,
      "  </div>",
      "</form>",
      "</div>",
    ]
      .filter(Boolean)
      .join("\n");
  } else if (p.family) {
    const versions = Array.isArray(p.family.versions) ? p.family.versions : [];
    const firstVersion = versions[0] || {};
    body = [
      '<div class="preset-step">',
      '<div class="preset-selected-head">',
      `  ${renderProviderIcon(firstVersion.icon || p.family.key || p.family.name, p.family.name, "preset-avatar")}`,
      `  <div><h4>${escapeHtml(p.family.name)}</h4><p class="muted">${escapeHtml(p.family.domain || "")} · Choose a version</p></div>`,
      "</div>",
      '  <div class="preset-grid preset-grid-versions">',
      versions
        .map(
          (version) =>
            `<button type="button" class="preset-card" data-action="preset-pick" data-preset="${escapeHtml(version.id)}">${renderProviderIcon(version.icon || version.name, version.name, "preset-avatar")}<span class="preset-card-body"><strong>${escapeHtml(version.version_label || version.name)}</strong><small>${escapeHtml(version.base_url || "")}${version.plan ? ` · ${escapeHtml(version.plan)}` : ""}${version.region ? ` · ${escapeHtml(version.region)}` : ""}</small></span></button>`
        )
        .join("\n"),
      "  </div>",
      '  <div class="modal-actions"><button type="button" class="btn" data-action="preset-back">Back</button></div>',
      "</div>",
    ].join("\n");
  } else {
    const rows = Array.isArray(p.rows) ? p.rows : [];
    const rowsHtml = rows.length
      ? rows
          .map((row) => {
            const firstVersion =
              row.versions && row.versions[0] ? row.versions[0] : row.preset || null;
            const iconSource =
              (firstVersion && firstVersion.icon) || row.key || row.name;
            if (row.version_count > 1) {
              return `<button type="button" class="preset-card" data-action="preset-family" data-key="${escapeHtml(row.key)}">${renderProviderIcon(iconSource, row.name, "preset-avatar")}<span class="preset-card-body"><strong>${escapeHtml(row.name)}</strong><small>${escapeHtml(row.domain || "")}</small><span class="preset-card-meta">${escapeHtml(row.version_count)} versions</span></span></button>`;
            }
            const version =
              row.versions && row.versions[0] ? row.versions[0] : row.preset;
            if (!version) return "";
            return `<button type="button" class="preset-card" data-action="preset-pick" data-preset="${escapeHtml(version.id)}">${renderProviderIcon(version.icon || iconSource || version.name, version.name || row.name, "preset-avatar")}<span class="preset-card-body"><strong>${escapeHtml(version.name || row.name)}</strong><small>${escapeHtml(version.domain || row.domain || "")}</small>${version.needs_routing ? '<span class="preset-card-badge">Needs routing</span>' : ""}</span></button>`;
          })
          .filter(Boolean)
          .join("\n")
      : '<p class="muted">No presets match this search.</p>';
    body = [
      '<div class="preset-step">',
      '<div class="preset-picker-layout">',
      '  <aside class="preset-categories" aria-label="Provider categories">',
      categories
        .map(
          (item) =>
            `    <button type="button" class="preset-category${item.id === p.category ? " active" : ""}" data-action="preset-category" data-category="${escapeHtml(item.id)}"><span>${escapeHtml(item.label)}</span>${item.count != null ? `<span class="preset-category-count">${escapeHtml(item.count)}</span>` : ""}</button>`
        )
        .join("\n"),
      "  </aside>",
      '  <div class="preset-picker-main">',
      `    <input class="search preset-search" data-preset-query placeholder="Search name or URL, e.g. kimi, zhipu, openrouter" value="${escapeHtml(p.query || "")}" />`,
      p.loading ? '    <p class="muted">Loading presets…</p>' : "",
      p.error ? `    <div class="banner banner-error">${escapeHtml(p.error)}</div>` : "",
      '    <div class="preset-grid">',
      `      <button type="button" class="preset-card preset-custom-card" data-action="open-custom-editor">${renderProviderIcon("custom", "Custom Configuration", "preset-avatar")}<span class="preset-card-body"><strong>Custom Configuration</strong><small>Fill in the request URL and API key ...</small></span></button>`,
      rowsHtml,
      "    </div>",
      "  </div>",
      "</div>",
      '  <div class="modal-actions"><button type="button" class="btn" data-action="close-modal">Close</button></div>',
      "</div>",
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<div class="modal-backdrop" data-modal="preset">',
    '  <div class="modal modal-wide cc-modal" role="dialog" aria-modal="true" aria-label="Add provider from preset">',
    '    <div class="modal-head"><div><span class="modal-kicker">Providers</span><h3>Add Provider</h3></div><button type="button" class="btn btn-icon" data-action="close-modal" aria-label="Close">×</button></div>',
    `    ${body}`,
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderEditorModal(state) {
  const editor = state.editor;
  if (!editor) return "";
  const form = editor.form || {};
  const isNew = editor.mode === "create";
  const card = isNew ? null : (state.cards || []).find((item) => item && item.id === editor.cardId) || null;
  const activeId =
    state.status && state.status.state ? state.status.state.active_card_id : null;
  const inUse = Boolean(card && activeId && card.id === activeId);
  const categoryOptions = EDITOR_CATEGORY_OPTIONS.slice();
  if (form.category && !categoryOptions.some((item) => item.id === form.category)) {
    categoryOptions.unshift({ id: form.category, label: form.category });
  }
  const selectOptions = (options, selected) =>
    options
      .map(
        (item) =>
          `<option value="${escapeHtml(item.id)}"${item.id === selected ? " selected" : ""}>${escapeHtml(item.label)}</option>`
      )
      .join("");
  const connectionMode =
    form.connection_mode != null
      ? form.connection_mode
      : form.model_mapping_text && String(form.model_mapping_text).trim()
        ? "model_mapping"
        : "direct";
  const qtOptions = [
    { id: "inherit", label: "Inherit / off" },
    { id: "on", label: "On" },
    { id: "off", label: "Off" },
  ];
  const qtSelect = (key, label) =>
    `<label>${escapeHtml(label)}<select name="qt_${key}">${selectOptions(qtOptions, form[`qt_${key}`] || "inherit")}</select></label>`;
  const quick =
    state.appId === "claude"
      ? `<fieldset class="editor-fieldset"><legend>Claude Code provider toggles</legend><div class="form-grid">${QUICK_TOGGLE_FIELDS.map((field) => qtSelect(field.key, field.label)).join("")}</div></fieldset>`
      : "";
  const subtitle = [state.title, card && card.name ? card.name : ""].filter(Boolean).join(" · ");
  return [
    '<div class="modal-backdrop" data-modal="editor">',
    '  <div class="modal modal-wide cc-modal" role="dialog" aria-modal="true" aria-label="Provider editor">',
    `    <div class="modal-head"><div><span class="modal-kicker">${isNew ? "Custom provider" : "Edit provider"}${subtitle ? ` · ${escapeHtml(subtitle)}` : ""}</span><h3>${isNew ? "Add custom provider" : "Edit provider"}</h3></div><button type="button" class="btn btn-icon" data-action="close-modal" aria-label="Close">×</button></div>`,
    inUse
      ? '    <div class="banner banner-info">This is the provider in use. Saving takes effect right away; the next request uses the new settings.</div>'
      : "",
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    '    <form data-form="editor" class="editor-form cc-editor-form">',
    '      <div class="form-grid form-grid-2">',
    `        <label>Name *<input name="name" value="${escapeHtml(form.name || "")}" maxlength="120" required /></label>`,
    `        <label>Notes<input name="notes" value="${escapeHtml(form.notes || "")}" maxlength="2000" placeholder="e.g. Company dedicated account" /></label>`,
    "      </div>",
    `      <label>Website URL<input name="homepage" value="${escapeHtml(form.homepage || "")}" placeholder="https://example.com" /></label>`,
    `      <label>API Key *<input name="api_key" type="password" autocomplete="off" placeholder="${isNew ? "Optional" : "Leave blank to keep current key"}" /></label>`,
    `      <label>API Endpoint *<input name="base_url" value="${escapeHtml(form.base_url || "")}" placeholder="Fill in the provider-compatible service endpoint, avoid trailing slash" /></label>`,
    `      <label class="toggle-row"><input type="checkbox" name="full_url"${form.full_url ? " checked" : ""} /><span><strong>Full URL</strong><small>Use the endpoint exactly as entered instead of appending the provider path.</small></span></label>`,
    '      <div class="editor-section model-config-section">',
    '        <div class="editor-section-head">',
    '          <div><strong>Model Configuration</strong><small>If your provider offers native Claude models, you can use Direct. For third-party models such as DeepSeek or Kimi, use Model Mapping.</small></div>',
    `          <label class="inline-select">Connection Mode<select name="connection_mode">${selectOptions(CONNECTION_MODE_OPTIONS, connectionMode)}</select></label>`,
    "        </div>",
    '        <div class="form-grid">',
    `          <label>Default model<input name="default_model" value="${escapeHtml(form.default_model || "")}" placeholder="claude-sonnet-4-5" /></label>`,
    `          <label>Upstream format<select name="upstream_format">${selectOptions(FORMAT_OPTIONS, form.upstream_format || defaultFormatForApp(state.appId))}</select></label>`,
    `          <label>Stream mode<select name="upstream_stream_mode">${selectOptions(STREAM_MODE_OPTIONS, form.upstream_stream_mode || "inherit")}</select></label>`,
    "        </div>",
    `        <label>Model mapping (one role=model per line)<textarea name="model_mapping_text" rows="3" placeholder="sonnet=claude-sonnet-4-5&#10;haiku=claude-haiku-4-5">${escapeHtml(form.model_mapping_text || "")}</textarea></label>`,
    `        <label>Models (one per line${state.appId === "claude-desktop" ? "; append [1m] for 1M context" : ""})<textarea name="models_text" rows="3">${escapeHtml(form.models_text || "")}</textarea></label>`,
    "      </div>",
    '      <details class="editor-advanced">',
    "        <summary>Advanced options</summary>",
    '        <div class="form-grid">',
    `          <label>Category<select name="category">${selectOptions(categoryOptions, form.category || "custom")}</select></label>`,
    `          <label>Icon<input name="icon" value="${escapeHtml(form.icon || "")}" placeholder="custom:&lt;id&gt; or icon name" /></label>`,
    "        </div>",
    `        <label>Endpoints (one URL per line, prefix * for default)<textarea name="endpoints_text" rows="3" placeholder="* https://api.example.com">${escapeHtml(form.endpoints_text || "")}</textarea></label>`,
    quick ? `        ${quick}` : "",
    "      </details>",
    '      <div class="modal-actions">',
    '        <button type="button" class="btn" data-action="close-modal">Cancel</button>',
    `        <button type="submit" class="btn btn-primary"${editor.saving ? " disabled" : ""}>${editor.saving ? "Saving…" : isNew ? "Add provider" : "Save"}</button>`,
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderConfigModal(modal) {
  let body;
  if (modal.loading) {
    body = '<p class="muted">Loading config preview…</p>';
  } else if (modal.error) {
    body = `<div class="banner banner-error">${escapeHtml(modal.error)}</div>`;
  } else {
    const view = modal.view || {};
    const files = Array.isArray(view.files) ? view.files : [];
    body = [
      view.path ? `<p class="muted">Primary file: <code>${escapeHtml(view.path)}</code></p>` : "",
      files.length
        ? files
            .map((file) =>
              [
                '<div class="config-file">',
                `  <div class="config-file-head"><strong>${escapeHtml(file.label || "file")}</strong> ${chip(file.exists ? "exists" : "new")} ${file.changed === false ? chip("unchanged", "chip-muted") : chip("changes", "chip-active")}</div>`,
                `  <div class="muted config-path">${escapeHtml(file.path || "")}</div>`,
                `  <pre class="config-preview">${escapeHtml(file.after == null ? "(file will be removed)" : file.after)}</pre>`,
                "</div>",
              ].join("\n")
            )
            .join("\n")
        : '<p class="muted">No config changes.</p>',
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<div class="modal-backdrop" data-modal="config">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Config preview">',
    '    <div class="modal-head"><h3>Config preview</h3><button type="button" class="btn btn-icon" data-action="close-modal" aria-label="Close">×</button></div>',
    `    ${body}`,
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderRoutingPanel(state) {
  const r = state.routing || {};
  if (!r.loaded && !r.error) return "";
  const st = r.state || (state.status && state.status.state) || {};
  const settings = r.settings || {};
  const cards = Array.isArray(state.cards) ? state.cards : [];
  const queue = Array.isArray(r.failover_queue) ? r.failover_queue : [];
  const mode = st.mode || "direct";
  const active = st.active_card_id || st.direct_card_id || "";
  const busySave = state.busy && state.busy["routing:save"];
  const busyApply = state.busy && state.busy["routing:apply"];
  const modeOptions = ROUTING_MODE_OPTIONS.map(
    (item) =>
      `<option value="${escapeHtml(item.id)}"${item.id === mode ? " selected" : ""}>${escapeHtml(item.label)}</option>`
  ).join("");
  const activeOptions = [
    `<option value=""${active ? "" : " selected"}>None (official / direct)</option>`,
  ]
    .concat(
      cards.map(
        (card) =>
          `<option value="${escapeHtml(card.id)}"${card.id === active ? " selected" : ""}>${escapeHtml(card.name || card.id)}</option>`
      )
    )
    .join("");
  const numValue = (key, fallback) =>
    settings[key] != null ? settings[key] : fallback;
  const result = r.result || null;
  const applied = result && result.routing ? result.routing : null;
  const resultHtml = applied
    ? [
        '<div class="result-panel result-ok">',
        `  <div class="result-head"><strong>Client routing applied</strong><span class="status-chip ok">OK</span></div>`,
        `  <p class="muted">${escapeHtml(applied.base_url || "")}${applied.model ? ` · model ${escapeHtml(applied.model)}` : ""}</p>`,
        "</div>",
      ].join("\n")
    : "";
  return [
    `<details class="routing-settings"${r.error ? " open" : ""}>`,
    `  <summary>Routing settings ${chip(mode, "chip-active")}${r.error ? ` ${chip("error", "chip-error")}` : ""}</summary>`,
    '  <section class="routing-panel">',
    '    <div class="prefs-head"><h3>Local routing</h3><span class="muted">Send this app through the local gateway with failover, retries and format conversion.</span></div>',
    r.error ? `    <div class="banner banner-error">${escapeHtml(r.error)}</div>` : "",
    '    <div class="routing-status">',
    `      <span>${chip(mode, "chip-active")}</span>`,
    `      <span class="muted">Failover queue: ${escapeHtml(queue.length)} card(s)</span>`,
    `      <span class="muted">Candidates: ${escapeHtml((r.candidates || []).length)}</span>`,
    "    </div>",
    '    <form data-form="app-routing" class="editor-form">',
    '      <div class="form-grid">',
    `        <label>Mode<select name="mode">${modeOptions}</select></label>`,
    `        <label>Active card<select name="active_card_id">${activeOptions}</select></label>`,
    `        <label>Max retries<input name="max_retries" type="number" min="0" max="5" value="${escapeHtml(numValue("max_retries", 1))}" /></label>`,
    `        <label>Retry backoff (ms)<input name="retry_backoff_ms" type="number" min="0" max="10000" value="${escapeHtml(numValue("retry_backoff_ms", 250))}" /></label>`,
    `        <label>Timeout (ms)<input name="timeout_ms" type="number" min="1000" max="600000" value="${escapeHtml(numValue("timeout_ms", 60000))}" /></label>`,
    `        <label>Failure threshold<input name="failure_threshold" type="number" min="1" max="20" value="${escapeHtml(numValue("failure_threshold", 3))}" /></label>`,
    `        <label>Cooldown (s)<input name="cooldown_seconds" type="number" min="1" max="3600" value="${escapeHtml(numValue("cooldown_seconds", 30))}" /></label>`,
    "      </div>",
    `      <label class="pref-row"><input type="checkbox" name="failover_enabled"${st.failover_enabled ? " checked" : ""} /><span><strong>Enable failover queue in routing mode</strong></span></label>`,
    `      <label>Failover queue (card ids, priority order)<input name="queue" value="${escapeHtml(queue.join(", "))}" placeholder="card-1, card-2" /></label>`,
    `      <div class="provider-actions"><button type="submit" class="btn btn-primary"${busySave ? " disabled" : ""}>${busySave ? "Saving…" : "Save routing"}</button><button type="button" class="btn" data-action="routing-apply"${busyApply ? " disabled" : ""}>${busyApply ? "Applying…" : "Apply to client config"}</button></div>`,
    "    </form>",
    resultHtml,
    "  </section>",
    "</details>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderModeTabs(state) {
  if (!state || ROUTING_APP_IDS.indexOf(state.appId) === -1) return "";
  const st =
    (state.routing && state.routing.state) ||
    (state.status && state.status.state) ||
    {};
  const mode = st.mode || "direct";
  const activeId = st.active_card_id || st.direct_card_id || "";
  const cards = Array.isArray(state.cards) ? state.cards : [];
  const activeCard = cards.find((card) => card && card.id === activeId) || null;
  const summary =
    mode === "direct"
      ? activeCard
        ? `Direct · ${activeCard.name}`
        : "Direct"
      : mode === "aggregation"
        ? activeCard
          ? `Aggregation · ${activeCard.name}`
          : "Aggregation"
        : activeCard
          ? `Routing · ${activeCard.name}`
          : "Routing";
  const busy = Boolean(state.busy && state.busy["routing:mode"]);
  return [
    '<div class="mode-tabs-row">',
    '  <div class="mode-tabs" role="tablist" aria-label="Provider mode">',
    ROUTING_MODE_OPTIONS.map(
      (item) =>
        `    <button type="button" class="mode-tab${item.id === mode ? " active" : ""}" role="tab" aria-selected="${item.id === mode ? "true" : "false"}" data-action="mode-tab" data-mode="${escapeHtml(item.id)}"${busy ? " disabled" : ""}><span class="mode-dot" aria-hidden="true"></span>${escapeHtml(item.id === "routing" ? "Routing" : item.label)}</button>`
    ).join("\n"),
    "  </div>",
    `  <span class="mode-summary muted">${escapeHtml(summary)}</span>`,
    "</div>",
  ].join("\n");
}

function renderAppPage(state) {
  const s = state;
  const visible = filterCards(s.cards, s.filter);
  const connected = Boolean(s.connection && s.connection.connected);
  const status = s.status || {};
  const activeCard = status.active_card || null;
  const activeLabel = activeCard
    ? `Active: ${activeCard.name}`
    : status.state && status.state.active_card_id
      ? "Active provider"
      : "Official login active";
  const headerActions = connected
    ? [
        `<button class="btn" type="button" data-action="official"${s.busy && s.busy["app:official"] ? " disabled" : ""}>Official login</button>`,
        '<button class="btn btn-primary" type="button" data-action="open-presets"> + Add Provider</button>',
      ].join("")
    : "";
  let content = "";
  if (!connected) {
    const connection = s.connection || {};
    const statusText = connection.checking
      ? "checking…"
      : connection.reachable
        ? "reachable"
        : "not reachable yet – signing in will start it";
    content = [
      '<div class="connect-panel">',
      "  <h3>Connect to the local daemon</h3>",
      '  <p class="muted">Provider cards, switching, tests and presets run through the local DearSoft daemon on 127.0.0.1:8768. Sign in once with a local profile and secret — first time any passphrase creates that profile; it is saved with OS keychain encryption and reconnects automatically next time.</p>',
      `  <p class="muted">Daemon status: ${escapeHtml(statusText)}</p>`,
      connection.error ? `  <div class="banner banner-error">${escapeHtml(connection.error)}</div>` : "",
      '  <form data-form="login" class="connect-form">',
      `    <label>Profile<input name="profile" value="${escapeHtml(connection.profile || "default")}" maxlength="64" /></label>`,
      '    <label>Secret<input name="secret" type="password" autocomplete="off" maxlength="4096" required /></label>',
      `    <button type="submit" class="btn btn-primary"${connection.loggingIn ? " disabled" : ""}>${connection.loggingIn ? "Connecting…" : "Connect"}</button>`,
      "  </form>",
      "</div>",
    ]
      .filter(Boolean)
      .join("\n");
  } else {
    const cardsHtml = visible.length
      ? `<div class="cards-grid">${visible
          .map((card) => renderCard(card, s, s.cards.indexOf(card), s.cards.length))
          .join("\n")}</div>`
      : s.loading
        ? '<p class="muted">Loading providers…</p>'
        : [
            '<div class="empty-state">',
            "  <p>No provider cards yet for this app.</p>",
            '  <div class="provider-actions"><button class="btn btn-primary" type="button" data-action="open-presets">Add provider from preset</button><button class="btn" type="button" data-action="open-custom-editor">Add custom provider</button></div>',
            "</div>",
          ].join("\n");
    const categoryOptions = CATEGORY_OPTIONS.map(
      (item) =>
        `<option value="${escapeHtml(item.id)}"${(s.filter.category || "all") === item.id ? " selected" : ""}>${escapeHtml(item.label)}</option>`
    ).join("");
    const enabledOptions = ENABLED_OPTIONS.map(
      (item) =>
        `<option value="${escapeHtml(item.id)}"${(s.filter.enabled || "all") === item.id ? " selected" : ""}>${escapeHtml(item.label)}</option>`
    ).join("");
    content = [
      renderModeTabs(s),
      '<div class="app-toolbar">',
      `  <input class="search" data-filter="query" placeholder="Search providers…" value="${escapeHtml(s.filter.query || "")}" />`,
      `  <select data-filter="category">${categoryOptions}</select>`,
      `  <select data-filter="enabled">${enabledOptions}</select>`,
      `  <span class="toolbar-count">${visible.length} / ${s.cards.length}</span>`,
      '  <button class="btn" type="button" data-action="refresh">Refresh</button>',
      '  <button class="btn" type="button" data-action="logout">Disconnect</button>',
      "</div>",
      s.appId === "claude" ? renderPrefsPanel(s) : "",
      s.appId === "claude-desktop" ? renderClaudeImportPanel(s) : "",
      ROUTING_APP_IDS.indexOf(s.appId) !== -1 ? renderRoutingPanel(s) : "",
      cardsHtml,
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    `<section class="app-page" data-page="app:${escapeHtml(s.appId)}">`,
    '  <header class="app-page-head">',
    "    <div>",
    '      <span class="page-eyebrow">App</span>',
    `      <h2>${escapeHtml(s.title || s.appId)}</h2>`,
    `      <p>${escapeHtml(s.description || "")}</p>`,
    "    </div>",
    '    <div class="app-head-side">',
    connected ? `      <span class="status-pill">${escapeHtml(activeLabel)}</span>` : "",
    `      <div class="app-head-actions">${headerActions}</div>`,
    "    </div>",
    "  </header>",
    s.notice ? `  <div class="banner banner-ok">${escapeHtml(s.notice)}</div>` : "",
    s.error ? `  <div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    connected && status.restart_notice
      ? `  <div class="banner banner-info">${escapeHtml(status.restart_notice)}</div>`
      : "",
    '  <div class="app-content">',
    content,
    "  </div>",
    s.modal && s.modal.type === "preset" ? renderPresetModal(s) : "",
    s.modal && s.modal.type === "editor" ? renderEditorModal(s) : "",
    s.modal && s.modal.type === "config" ? renderConfigModal(s.modal) : "",
    s.quota && s.quota.editor ? renderQuotaModal(s) : "",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function editorFormFromCard(card, appId) {
  const settings = card.settings || {};
  const toggles = settings.quick_toggles || {};
  const mapping = settings.model_mapping || {};
  const hasMapping =
    mapping && typeof mapping === "object" && Object.keys(mapping).length > 0;
  const qtValue = (key) =>
    toggles[key] === true ? "on" : toggles[key] === false ? "off" : "inherit";
  return {
    name: card.name || "",
    category: card.category || "custom",
    base_url: settings.base_url || "",
    full_url: Boolean(card.full_url),
    connection_mode: hasMapping ? "model_mapping" : "direct",
    default_model: settings.default_model || "",
    upstream_format: card.upstream_format || defaultFormatForApp(appId),
    upstream_stream_mode: card.upstream_stream_mode || "inherit",
    notes: card.notes || "",
    homepage: card.homepage || "",
    icon: card.icon || "",
    api_key: "",
    endpoints_text: (Array.isArray(card.endpoints) ? card.endpoints : [])
      .map((endpoint) => (endpoint.is_default ? "* " : "") + endpoint.url)
      .join("\n"),
    models_text: modelsToText(settings.models, appId),
    model_mapping_text: keyValueToText(settings.model_mapping),
    qt_enable_tool_search: qtValue("enable_tool_search"),
    qt_disable_artifact_tool: qtValue("disable_artifact_tool"),
    qt_disable_auto_mode_server_checks: qtValue("disable_auto_mode_server_checks"),
  };
}

function makeNewEditorForm(appId) {
  return {
    name: "",
    category: "custom",
    base_url: "",
    full_url: false,
    connection_mode: "direct",
    default_model: "",
    upstream_format: defaultFormatForApp(appId),
    upstream_stream_mode: "inherit",
    notes: "",
    homepage: "",
    icon: "",
    api_key: "",
    endpoints_text: "",
    models_text: "",
    model_mapping_text: "",
    qt_enable_tool_search: "inherit",
    qt_disable_artifact_tool: "inherit",
    qt_disable_auto_mode_server_checks: "inherit",
  };
}

function collectEditorForm(formEl) {
  const form = {};
  const fields = [
    "name",
    "category",
    "base_url",
    "default_model",
    "upstream_format",
    "upstream_stream_mode",
    "notes",
    "homepage",
    "icon",
    "api_key",
    "endpoints_text",
    "models_text",
    "model_mapping_text",
    "connection_mode",
    "qt_enable_tool_search",
    "qt_disable_artifact_tool",
    "qt_disable_auto_mode_server_checks",
  ];
  for (const field of fields) {
    form[field] = readNamedValue(formEl, field);
  }
  form.full_url = readCheckedForm(formEl, "full_url");
  return form;
}

function createAppPage(options) {
  const opts = options || {};
  const root = opts.root || null;
  const client = opts.client || createDaemonClient(opts.bridge);
  const getApps = opts.getApps || (() => []);
  let state = makeAppPageState("", null);
  let active = false;
  let attached = false;
  let presetTimer = null;
  let loadToken = 0;
  let draggedCardId = null;

  function appInfo(appId) {
    try {
      const apps = getApps();
      if (Array.isArray(apps)) {
        const found = apps.find((item) => item && item.id === appId);
        if (found) {
          return { title: found.label || appId, description: found.description || "" };
        }
      }
    } catch (error) {
      /* fall through */
    }
    return { title: appId, description: "" };
  }

  function render(renderOptions) {
    if (!root) return;
    const ro = renderOptions || {};
    const focusSelector = ro.focus || null;
    let selStart = null;
    let selEnd = null;
    if (
      focusSelector &&
      typeof document !== "undefined" &&
      document.activeElement &&
      typeof document.activeElement.selectionStart === "number"
    ) {
      selStart = document.activeElement.selectionStart;
      selEnd = document.activeElement.selectionEnd;
    }
    root.innerHTML = renderAppPage(state);
    if (focusSelector && typeof root.querySelector === "function") {
      const el = root.querySelector(focusSelector);
      if (el && typeof el.focus === "function") {
        el.focus();
        if (selStart != null && typeof el.setSelectionRange === "function") {
          try {
            el.setSelectionRange(selStart, selEnd);
          } catch (error) {
            /* ignore */
          }
        }
      }
    }
  }

  function handleSessionLoss(error) {
    if (!isSessionError(error)) return false;
    state.connection.connected = false;
    state.connection.reachable = false;
    state.connection.error = friendlyError(error);
    state.loading = false;
    state.busy = {};
    state.modal = null;
    state.editor = null;
    return true;
  }

  function handleActionError(result) {
    const error = result && result.error ? result.error : "request_failed";
    if (!handleSessionLoss(error)) {
      state.error = friendlyError(error, result && result.detail);
    }
  }

  function findCard(cardId) {
    return (state.cards || []).find((card) => card.id === cardId) || null;
  }

  function quotaFormFromConfig(config, cardId) {
    const c =
      config || {
        card_id: cardId,
        template: "custom",
        enabled: false,
        script: "",
        params: {},
        auto_interval_min: 0,
        timeout_s: 10,
      };
    const params = c.params && typeof c.params === "object" ? c.params : {};
    return {
      template: c.template || "custom",
      enabled: Boolean(c.enabled),
      script: c.script || "",
      base_url: params.base_url || "",
      user_id: params.user_id || "",
      headers_text: JSON.stringify(
        params.headers && typeof params.headers === "object" ? params.headers : {},
        null,
        2
      ),
      api_key: "",
      access_token: "",
      auto_interval_min: String(c.auto_interval_min != null ? c.auto_interval_min : 0),
      timeout_s: String(c.timeout_s != null ? c.timeout_s : 10),
      has_api_key: Boolean(params.has_api_key),
      has_access_token: Boolean(params.has_access_token),
    };
  }

  function parseQuotaInteger(raw, fallback) {
    const text = String(raw == null ? "" : raw).trim();
    if (text === "") return fallback;
    if (!/^\d+$/.test(text)) return null;
    const value = parseInt(text, 10);
    return Number.isFinite(value) ? value : null;
  }

  function quotaPayloadFromForm(form) {
    const f = form || {};
    const headersText = String(f.headers_text == null ? "{}" : f.headers_text).trim();
    let headers = {};
    if (headersText) {
      let parsed;
      try {
        parsed = JSON.parse(headersText);
      } catch (error) {
        return { ok: false, error: "Headers must be valid JSON." };
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        return { ok: false, error: "Headers must be a JSON object." };
      }
      headers = parsed;
    }
    const auto = parseQuotaInteger(f.auto_interval_min, 0);
    if (auto === null) {
      return { ok: false, error: "Auto refresh must be an integer between 0 and 1440." };
    }
    const timeout = parseQuotaInteger(f.timeout_s, 10);
    if (timeout === null) {
      return { ok: false, error: "Timeout must be an integer between 1 and 120 seconds." };
    }
    const params = {
      base_url: String(f.base_url || "").trim(),
      user_id: String(f.user_id || "").trim(),
      headers,
    };
    const apiKey = String(f.api_key || "").trim();
    const accessToken = String(f.access_token || "").trim();
    if (apiKey) params.api_key = apiKey;
    if (accessToken) params.access_token = accessToken;
    return {
      ok: true,
      payload: {
        enabled: Boolean(f.enabled),
        template: String(f.template || "custom"),
        script: String(f.script || ""),
        params,
        auto_interval_min: auto,
        timeout_s: timeout,
      },
    };
  }

  function collectQuotaForm(formEl) {
    const form = {
      template: readNamedValue(formEl, "template") || "custom",
      enabled: readCheckedForm(formEl, "enabled"),
      script: readNamedValue(formEl, "script"),
      base_url: readNamedValue(formEl, "base_url"),
      user_id: readNamedValue(formEl, "user_id"),
      headers_text: readNamedValue(formEl, "headers") || "{}",
      api_key: readNamedValue(formEl, "api_key"),
      access_token: readNamedValue(formEl, "access_token"),
      auto_interval_min: readNamedValue(formEl, "auto_interval_min") || "0",
      timeout_s: readNamedValue(formEl, "timeout_s") || "10",
    };
    const built = quotaPayloadFromForm(form);
    return { ok: built.ok, error: built.error, payload: built.payload, form };
  }

  function openQuotaEditor(cardId) {
    if (!state.quota) state.quota = { templates: [], configs: {}, loaded: false, error: "", editor: null, busy: {} };
    const config = state.quota.configs ? state.quota.configs[cardId] : null;
    const card = findCard(cardId);
    let form;
    let notice = "";
    if (config) {
      form = quotaFormFromConfig(config, cardId);
      const blankCustom =
        form.template === "custom" && !String(form.script || "").trim();
      if (blankCustom) {
        const suggestion = suggestQuotaConfig(card, state.quota.templates);
        if (suggestion) {
          form = autoQuotaForm(card, suggestion.template);
          notice = `Auto-configured ${suggestion.template.name} usage query from provider settings.`;
        }
      }
    } else {
      const suggestion = suggestQuotaConfig(card, state.quota.templates);
      if (suggestion) {
        form = autoQuotaForm(card, suggestion.template);
        notice = `Auto-configured ${suggestion.template.name} usage query from provider settings.`;
      } else {
        form = quotaFormFromConfig(null, cardId);
        if (card) {
          const base = cardBaseUrl(card);
          if (base) form.base_url = base;
        }
      }
    }
    state.quota.editor = {
      cardId,
      hasConfig: Boolean(config),
      form,
      notice,
      error: "",
      saving: false,
      testing: false,
      testResult: config && config.last_result ? config.last_result : null,
    };
    render();
  }

  function applyQuotaTemplateSelection(templateId) {
    const editor = state.quota && state.quota.editor;
    if (!editor) return;
    const templates = Array.isArray(state.quota.templates) ? state.quota.templates : [];
    const template = templates.find((item) => item && item.id === templateId) || null;
    editor.form.template = templateId || "custom";
    if (template) {
      editor.form.script = template.script || "";
      if (template.script) editor.form.enabled = true;
      if (!editor.form.base_url) {
        const card = findCard(editor.cardId);
        const base = cardBaseUrl(card);
        if (base) editor.form.base_url = base;
      }
    }
  }

  async function submitQuota(formEl) {
    const editor = state.quota && state.quota.editor;
    if (!editor) return;
    const built = collectQuotaForm(formEl);
    editor.form = Object.assign({}, editor.form, built.form, {
      has_api_key: editor.form.has_api_key,
      has_access_token: editor.form.has_access_token,
    });
    editor.error = "";
    if (!built.ok) {
      editor.error = built.error;
      render();
      return;
    }
    editor.saving = true;
    render();
    const res = await client.updateQuotaConfig(editor.cardId, built.payload);
    if (!state.quota || state.quota.editor !== editor) return;
    if (!res || !res.ok) {
      editor.saving = false;
      if (!handleSessionLoss(res && res.error)) {
        editor.error = friendlyError(
          res && res.error ? res.error : "request_failed",
          res && res.detail
        );
      }
      render();
      return;
    }
    const config = res.data && res.data.config ? res.data.config : null;
    if (config) state.quota.configs[editor.cardId] = config;
    let notice = "Saved quota query configuration.";
    if (built.payload.enabled && config) {
      let refreshRes = null;
      if (typeof client.refreshQuotaConfig === "function") {
        refreshRes = await client.refreshQuotaConfig(editor.cardId);
      }
      if (!state.quota || state.quota.editor !== editor) return;
      if (refreshRes && refreshRes.ok) {
        const data = refreshRes.data || {};
        if (data.config) state.quota.configs[editor.cardId] = data.config;
        const result = data.result || null;
        if (result && result.ok === false) {
          notice = `Saved quota query configuration. Query failed: ${friendlyError(result.error || "quota_query_failed")}`;
        } else if (result && result.valid === false) {
          notice = `Saved quota query configuration. Invalid: ${result.invalid_message || "query failed"}`;
        } else {
          const primary =
            result && (result.primary || (Array.isArray(result.plans) ? result.plans[0] : null));
          if (primary) {
            notice = `Saved quota query configuration. Quota: ${formatQuotaPlan(primary)}`;
          }
        }
      } else if (refreshRes && refreshRes.error && isSessionError(refreshRes.error)) {
        editor.saving = false;
        handleSessionLoss(refreshRes.error);
        render();
        return;
      }
    }
    editor.saving = false;
    state.quota.editor = null;
    state.notice = notice;
    render();
  }

  async function testQuotaEditor(cardId) {
    const quota = state.quota;
    const editor = quota && quota.editor;
    if (!editor) return;
    let current = editor.form;
    if (root && typeof root.querySelector === "function") {
      try {
        const formEl = root.querySelector('[data-form="quota-config"]');
        if (formEl) {
          const collected = collectQuotaForm(formEl);
          current = Object.assign({}, current, collected.form);
        }
      } catch (error) {
        /* fall back to state values */
      }
    }
    editor.form = current;
    editor.error = "";
    const built = quotaPayloadFromForm(current);
    if (!built.ok) {
      editor.error = built.error;
      render();
      return;
    }
    editor.testing = true;
    editor.testResult = null;
    render();
    const res = await client.testQuotaConfig(cardId, built.payload);
    if (!quota || quota.editor !== editor) return;
    editor.testing = false;
    if (!res || !res.ok) {
      if (!handleSessionLoss(res && res.error)) {
        editor.error = friendlyError(res && res.error ? res.error : "request_failed");
      }
      render();
      return;
    }
    editor.testResult = res.data || null;
    render();
  }

  async function deleteQuotaConfig(cardId) {
    const res = await client.deleteQuotaConfig(cardId);
    if (!res || !res.ok) {
      handleActionError(res || {});
      render();
      return;
    }
    if (state.quota) {
      delete state.quota.configs[cardId];
      state.quota.editor = null;
    }
    state.notice = "Deleted quota query configuration.";
    render();
  }

  async function refreshQuota(cardId) {
    if (!state.quota) return;
    const key = `${cardId}:quota-refresh`;
    state.quota.busy[key] = true;
    state.error = "";
    state.notice = "";
    render();
    const res = await client.refreshQuotaConfig(cardId);
    delete state.quota.busy[key];
    if (!res || !res.ok) {
      handleActionError(res || {});
      render();
      return;
    }
    const data = res.data || {};
    if (data.config) state.quota.configs[cardId] = data.config;
    const result = data.result || null;
    if (result && result.ok === false) {
      state.error = friendlyError(result.error || "quota_query_failed");
    } else if (result && result.valid === false) {
      state.notice = `Quota refresh returned invalid: ${result.invalid_message || "query failed"}`;
    } else {
      const primary = result && (result.primary || (Array.isArray(result.plans) ? result.plans[0] : null));
      state.notice = primary ? `Quota refreshed: ${formatQuotaPlan(primary)}` : "Quota refreshed.";
    }
    render();
  }

  function findPresetById(presetId) {
    const p = state.presets || {};
    const rows = Array.isArray(p.rows) ? p.rows : [];
    for (const row of rows) {
      if (Array.isArray(row.versions)) {
        for (const version of row.versions) {
          if (version && version.id === presetId) return version;
        }
      }
      if (row.preset && row.preset.id === presetId) return row.preset;
    }
    if (p.family && Array.isArray(p.family.versions)) {
      for (const version of p.family.versions) {
        if (version && version.id === presetId) return version;
      }
    }
    return null;
  }

  async function loadAllData() {
    const token = ++loadToken;
    const appId = state.appId;
    state.loading = true;
    state.error = "";
    render();
    const routingPromise =
      typeof client.getAppRouting === "function" &&
      ROUTING_APP_IDS.indexOf(appId) !== -1
        ? client.getAppRouting(appId)
        : Promise.resolve({ ok: true, data: null });
    const [cardsRes, statusRes, routingRes] = await Promise.all([
      client.listCards(appId),
      client.appStatus(appId),
      routingPromise,
    ]);
    if (token !== loadToken || !active || appId !== state.appId) return false;
    state.loading = false;
    if (!cardsRes.ok || !statusRes.ok) {
      const error = !cardsRes.ok ? cardsRes.error : statusRes.error;
      if (!handleSessionLoss(error)) state.error = friendlyError(error);
      render();
      return false;
    }
    state.cards =
      cardsRes.data && Array.isArray(cardsRes.data.cards) ? cardsRes.data.cards : [];
    state.status = statusRes.data || null;
    if (routingRes && routingRes.ok && routingRes.data) {
      state.routing.loaded = true;
      state.routing.error = "";
      state.routing.state = routingRes.data.state || null;
      state.routing.settings = routingRes.data.settings || {};
      state.routing.failover_queue = Array.isArray(routingRes.data.failover_queue)
        ? routingRes.data.failover_queue
        : [];
      state.routing.candidates = Array.isArray(routingRes.data.candidates)
        ? routingRes.data.candidates
        : [];
    } else if (routingRes && !routingRes.ok) {
      state.routing.loaded = true;
      state.routing.error = friendlyError(routingRes.error, routingRes.detail);
    }
    if (
      typeof client.listQuotaConfigs === "function" &&
      typeof client.listQuotaTemplates === "function"
    ) {
      let quotaResults;
      try {
        quotaResults = await Promise.all([client.listQuotaConfigs(), client.listQuotaTemplates()]);
      } catch (error) {
        quotaResults = [null, null];
      }
      if (token !== loadToken || !active) return false;
      const configsRes = quotaResults[0];
      const templatesRes = quotaResults[1];
      if (configsRes && configsRes.ok) {
        const map = {};
        const list =
          configsRes.data && Array.isArray(configsRes.data.configs) ? configsRes.data.configs : [];
        for (const config of list) {
          if (config && config.card_id) map[config.card_id] = config;
        }
        state.quota.configs = map;
        state.quota.error = "";
      } else if (configsRes && !configsRes.ok) {
        state.quota.error = friendlyError(configsRes.error);
      }
      if (templatesRes && templatesRes.ok) {
        state.quota.templates =
          templatesRes.data && Array.isArray(templatesRes.data.templates)
            ? templatesRes.data.templates
            : [];
      }
      state.quota.loaded = true;
    }
    if (appId === "claude") {
      const prefsRes = await client.claudePrefs();
      if (token !== loadToken || !active) return false;
      if (prefsRes.ok) {
        state.prefs = prefsRes.data || null;
        state.prefsError = "";
      } else {
        state.prefsError = friendlyError(prefsRes.error);
      }
    } else {
      state.prefs = null;
      state.prefsError = "";
    }
    render();
    return true;
  }

  async function reloadQuietly() {
    const savedError = state.error;
    const savedNotice = state.notice;
    await loadAllData();
    state.error = savedError;
    state.notice = savedNotice;
    render();
  }

  async function show(appId, info) {
    if (!root) return;
    active = true;
    if (appId !== state.appId) {
      state = makeAppPageState(appId, info || appInfo(appId));
      presetTimer = null;
      loadToken += 1;
    } else if (info) {
      state.title = info.title || state.title;
      state.description = info.description || state.description;
    }
    state.notice = "";
    state.error = "";
    state.connection.checking = true;
    render();
    let conn = { connected: false, reachable: false };
    try {
      conn = await client.status();
    } catch (error) {
      conn = { connected: false, reachable: false };
    }
    if (!active) return;
    state.connection.checking = false;
    state.connection.reachable = Boolean(conn && conn.reachable);
    state.connection.connected = Boolean(conn && conn.connected);
    if (!state.connection.connected) {
      state.connection.error = "";
      render();
      return;
    }
    await loadAllData();
  }

  function hide() {
    active = false;
  }

  async function login(profile, secret) {
    state.connection.loggingIn = true;
    state.connection.error = "";
    state.connection.profile = profile || "default";
    render();
    const res = await client.login(profile || "default", secret);
    state.connection.loggingIn = false;
    if (!res || !res.ok) {
      state.connection.error = friendlyError(res && res.error ? res.error : "login_failed");
      render();
      return;
    }
    state.connection.connected = true;
    state.connection.reachable = true;
    await loadAllData();
  }

  async function logout() {
    await client.logout();
    state.connection.connected = false;
    state.connection.reachable = false;
    state.connection.error = "";
    state.cards = [];
    state.status = null;
    state.prefs = null;
    state.filter = { query: "", category: "all", enabled: "all" };
    state.notice = "Disconnected from the local daemon.";
    state.error = "";
    render();
  }

  async function switchCard(cardId) {
    const card = findCard(cardId);
    if (!card) return;
    const key = `${cardId}:switch`;
    state.busy[key] = true;
    state.error = "";
    state.notice = "";
    render();
    const res = await client.switchCard(state.appId, cardId, {});
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.notice = `Switched ${state.title} to "${card.name}".`;
    await loadAllData();
  }

  async function switchOfficial() {
    state.busy["app:official"] = true;
    state.error = "";
    state.notice = "";
    render();
    const res = await client.switchOfficial(state.appId, {});
    delete state.busy["app:official"];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.notice = "Restored official login for this app.";
    await loadAllData();
  }

  async function runCardTest(cardId, payload, busyKey) {
    const key = `${cardId}:${busyKey}`;
    state.busy[key] = true;
    state.error = "";
    render();
    let res;
    if (busyKey === "fetch-models") {
      res = await client.fetchModels(state.appId, cardId, payload || {});
    } else {
      res = await client.testCard(state.appId, cardId, payload || {});
    }
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    const result =
      res.data && typeof res.data === "object"
        ? res.data
        : { ok: false, error: "invalid_response" };
    if (!result.card_id) result.card_id = cardId;
    state.testing[cardId] = result;
    render();
  }

  async function runSpeedtest(cardId) {
    const key = `${cardId}:speedtest`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.speedtestCard(state.appId, cardId, {});
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.speeds[cardId] = res.data || null;
    await reloadQuietly();
  }

  async function saveModels(cardId) {
    const result = state.testing[cardId];
    const ids =
      result && Array.isArray(result.model_ids)
        ? result.model_ids
            .filter((item) => typeof item === "string" && item)
            .slice(0, 100)
        : [];
    if (!ids.length) return;
    const key = `${cardId}:save-models`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.updateCard(state.appId, cardId, {
      settings: { models: ids },
    });
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.notice = `Saved ${ids.length} models to the provider card.`;
    await loadAllData();
  }

  async function duplicateCard(cardId) {
    const card = findCard(cardId);
    if (!card) return;
    const key = `${cardId}:duplicate`;
    state.busy[key] = true;
    state.error = "";
    state.notice = "";
    render();
    const res = await client.duplicateCard(state.appId, cardId, {});
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    const created = res.data && res.data.card ? res.data.card : null;
    state.notice = created
      ? `Duplicated provider "${card.name}" as "${created.name}".`
      : `Duplicated provider "${card.name}".`;
    await loadAllData();
  }

  async function applyCardOrder(order) {
    const previous = state.cards;
    const byId = {};
    for (const card of previous) byId[card.id] = card;
    const nextCards = order.map((id) => byId[id]).filter(Boolean);
    if (nextCards.length !== previous.length) return;
    state.cards = nextCards;
    state.error = "";
    render();
    const res = await client.reorderCards(state.appId, order);
    if (!res.ok) {
      state.cards = previous;
      handleActionError(res);
      render();
      return;
    }
    if (res.data && Array.isArray(res.data.cards)) state.cards = res.data.cards;
    render();
  }

  async function moveCard(cardId, delta) {
    const order = state.cards.map((card) => card.id);
    const index = order.indexOf(cardId);
    const target = index + delta;
    if (index < 0 || target < 0 || target >= order.length) return;
    const next = order.slice();
    next[index] = order[target];
    next[target] = order[index];
    await applyCardOrder(next);
  }

  function collectRoutingForm(formEl) {
    const mode = readNamedValue(formEl, "mode") || "direct";
    const activeRaw = (readNamedValue(formEl, "active_card_id") || "").trim();
    const active = activeRaw || null;
    const failover_enabled = readCheckedForm(formEl, "failover_enabled");
    const number = (name, fallback) => {
      const value = parseInt(readNamedValue(formEl, name), 10);
      return Number.isFinite(value) ? value : fallback;
    };
    const settings = {
      max_retries: number("max_retries", 1),
      retry_backoff_ms: number("retry_backoff_ms", 250),
      timeout_ms: number("timeout_ms", 60000),
      failure_threshold: number("failure_threshold", 3),
      cooldown_seconds: number("cooldown_seconds", 30),
    };
    const queue = [];
    for (const part of String(readNamedValue(formEl, "queue") || "").split(",")) {
      const id = part.trim();
      if (id && queue.indexOf(id) === -1) queue.push(id);
    }
    const payload = { mode, active_card_id: active, failover_enabled, settings };
    const existing = state.routing.state || {};
    if (mode === "direct" && active) payload.direct_card_id = active;
    else if (existing.direct_card_id) payload.direct_card_id = existing.direct_card_id;
    return { payload, queue };
  }

  async function saveRouting(formEl) {
    if (state.busy["routing:save"]) return;
    const appId = state.appId;
    const { payload, queue } = collectRoutingForm(formEl);
    state.busy["routing:save"] = true;
    state.routing.error = "";
    state.error = "";
    state.notice = "";
    render();
    let res = await client.updateAppRouting(appId, payload);
    if (res && res.ok && typeof client.updateRoutingQueue === "function") {
      res = await client.updateRoutingQueue(appId, queue);
    }
    delete state.busy["routing:save"];
    if (!res || !res.ok) {
      if (!handleSessionLoss(res && res.error)) {
        state.routing.error = friendlyError(
          res && res.error ? res.error : "request_failed",
          res && res.detail
        );
      }
      render();
      return;
    }
    const data = res.data || {};
    if (data.state) state.routing.state = data.state;
    if (data.settings) state.routing.settings = data.settings;
    state.routing.failover_queue = Array.isArray(data.failover_queue)
      ? data.failover_queue
      : queue;
    if (Array.isArray(data.candidates)) state.routing.candidates = data.candidates;
    state.routing.loaded = true;
    state.routing.error = "";
    state.notice = `Saved routing settings for ${state.title}.`;
    await loadAllData();
  }

  async function setRoutingMode(mode) {
    const valid = ROUTING_MODE_OPTIONS.some((item) => item.id === mode);
    if (!valid) return;
    const existing = state.routing.state || {};
    if ((existing.mode || "direct") === mode) return;
    if (state.busy["routing:mode"]) return;
    if (typeof client.updateAppRouting !== "function") {
      state.error = friendlyError("bridge_unavailable");
      render();
      return;
    }
    const settings = state.routing.settings || {};
    const numberOr = (value, fallback) => (value != null ? value : fallback);
    const active = existing.active_card_id || existing.direct_card_id || null;
    const payload = {
      mode,
      active_card_id: active,
      failover_enabled: Boolean(existing.failover_enabled),
      settings: {
        max_retries: numberOr(settings.max_retries, 1),
        retry_backoff_ms: numberOr(settings.retry_backoff_ms, 250),
        timeout_ms: numberOr(settings.timeout_ms, 60000),
        failure_threshold: numberOr(settings.failure_threshold, 3),
        cooldown_seconds: numberOr(settings.cooldown_seconds, 30),
      },
    };
    if (mode === "direct" && active) payload.direct_card_id = active;
    else if (existing.direct_card_id) payload.direct_card_id = existing.direct_card_id;
    state.busy["routing:mode"] = true;
    state.routing.error = "";
    state.error = "";
    state.notice = "";
    render();
    const res = await client.updateAppRouting(state.appId, payload);
    delete state.busy["routing:mode"];
    if (!res || !res.ok) {
      if (!handleSessionLoss(res && res.error)) {
        state.routing.error = friendlyError(
          res && res.error ? res.error : "request_failed",
          res && res.detail
        );
      }
      render();
      return;
    }
    state.notice = `Set ${state.title} mode to ${mode}.`;
    await loadAllData();
  }

  async function applyRouting() {
    if (state.busy["routing:apply"]) return;
    const appId = state.appId;
    state.busy["routing:apply"] = true;
    state.routing.error = "";
    state.error = "";
    state.notice = "";
    render();
    const res = await client.applyAppRouting(appId, {});
    delete state.busy["routing:apply"];
    if (!res || !res.ok) {
      if (!handleSessionLoss(res && res.error)) {
        state.routing.error = friendlyError(
          res && res.error ? res.error : "request_failed",
          res && res.detail
        );
      }
      render();
      return;
    }
    const data = res.data || {};
    state.routing.result = data;
    state.notice = data.ok
      ? `Applied local routing config for ${state.title}${data.routing && data.routing.base_url ? ` (${data.routing.base_url})` : ""}.`
      : "Routing apply did not complete.";
    render();
  }

  async function deleteCard(cardId) {
    const card = findCard(cardId);
    if (!card) return;
    const key = `${cardId}:delete`;
    state.busy[key] = true;
    state.error = "";
    state.notice = "";
    render();
    const res = await client.deleteCard(state.appId, cardId);
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.notice = `Deleted provider "${card.name}".`;
    await loadAllData();
  }

  async function togglePref(pref, checked) {
    state.prefsSaving = true;
    state.error = "";
    render();
    const res = await client.updateClaudePrefs({ [pref]: Boolean(checked) });
    state.prefsSaving = false;
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.notice = "Claude Code preference updated.";
    const prefsRes = await client.claudePrefs();
    if (prefsRes.ok) {
      state.prefs = prefsRes.data || null;
      state.prefsError = "";
    }
    render();
  }

  async function loadClaudeImportPreview() {
    const imp = state.claudeImport;
    imp.loaded = true;
    imp.loading = true;
    imp.error = "";
    imp.result = null;
    render();
    const res = await client.claudeImportPreview();
    if (state.claudeImport !== imp) return;
    imp.loading = false;
    if (!res.ok) {
      if (!handleSessionLoss(res.error)) imp.error = friendlyError(res.error);
      render();
      return;
    }
    imp.preview = res.data || null;
    render();
  }

  async function applyClaudeImport() {
    const imp = state.claudeImport;
    imp.applying = true;
    imp.error = "";
    render();
    const res = await client.claudeImportApply();
    if (state.claudeImport !== imp) return;
    imp.applying = false;
    if (!res.ok) {
      if (!handleSessionLoss(res.error)) imp.error = friendlyError(res.error);
      render();
      return;
    }
    imp.result = res.data || null;
    imp.preview = null;
    await loadAllData();
  }

  async function openConfigPreview(cardId) {
    state.modal = { type: "config", loading: true, error: "", view: null, cardId };
    render();
    const res = await client.editorView(state.appId, cardId);
    if (!state.modal || state.modal.type !== "config") return;
    state.modal.loading = false;
    if (!res.ok) {
      state.modal.error = friendlyError(res.error);
    } else {
      state.modal.view = res.data || null;
    }
    render();
  }

  function openPresets() {
    state.modal = { type: "preset" };
    state.presets = {
      loading: false,
      query: "",
      category: "all",
      rows: [],
      rowsByKey: {},
      categories: [],
      family: null,
      selected: null,
      form: { name: "", base_url: "" },
      error: "",
    };
    render();
    runSafely(() => loadPresets({ focus: true }));
  }

  async function loadPresets(renderOptions) {
    const p = state.presets;
    p.loading = true;
    p.error = "";
    render(renderOptions);
    const res = await client.queryPresets(state.appId, p.query, p.category);
    if (!state.modal || state.modal.type !== "preset" || state.presets !== p) return;
    p.loading = false;
    if (!res.ok) {
      if (!handleSessionLoss(res.error)) p.error = friendlyError(res.error);
      render(renderOptions);
      return;
    }
    p.rows = res.data && Array.isArray(res.data.rows) ? res.data.rows : [];
    p.categories = res.data && Array.isArray(res.data.categories) ? res.data.categories : [];
    p.rowsByKey = {};
    for (const row of p.rows) p.rowsByKey[row.key] = row;
    render(renderOptions);
  }

  function schedulePresetSearch() {
    if (presetTimer) clearTimeout(presetTimer);
    presetTimer = setTimeout(() => {
      presetTimer = null;
      runSafely(() => loadPresets({ focus: true }));
    }, 220);
  }

  function openEditor(cardId) {
    const card = findCard(cardId);
    if (!card) return;
    const form = editorFormFromCard(card, state.appId);
    state.modal = { type: "editor" };
    state.editor = {
      mode: "edit",
      cardId,
      saving: false,
      error: "",
      form,
      original: {
        models_text: form.models_text,
        model_mapping_text: form.model_mapping_text,
        full_url: Boolean(form.full_url),
      },
    };
    render();
  }

  function openCustomEditor() {
    state.modal = { type: "editor" };
    state.editor = {
      mode: "create",
      cardId: null,
      saving: false,
      error: "",
      form: makeNewEditorForm(state.appId),
      original: { models_text: "", model_mapping_text: "", full_url: false },
    };
    render();
  }

  async function submitEditor(formEl) {
    const editor = state.editor;
    if (!editor) return;
    const form = collectEditorForm(formEl);
    editor.form = form;
    editor.error = "";
    const built = buildEditorPayload(form, {
      appId: state.appId,
      isNew: editor.mode === "create",
      original: editor.original,
    });
    if (!built.ok) {
      editor.error =
        built.error === "name_required"
          ? "Provider name is required."
          : friendlyError(built.error);
      render();
      return;
    }
    editor.saving = true;
    render();
    const res =
      editor.mode === "create"
        ? await client.createCard(state.appId, built.payload)
        : await client.updateCard(state.appId, editor.cardId, built.payload);
    if (!state.editor) return;
    state.editor.saving = false;
    if (!res.ok) {
      if (handleSessionLoss(res.error)) {
        render();
        return;
      }
      state.editor.error = friendlyError(res.error);
      render();
      return;
    }
    const created = res.data && res.data.card ? res.data.card : null;
    state.modal = null;
    state.editor = null;
    state.notice =
      editor.mode === "create"
        ? `Added provider${created && created.name ? ` "${created.name}"` : ""}.`
        : `Saved provider "${form.name}".`;
    await loadAllData();
  }

  async function submitPresetAdd(formEl) {
    const p = state.presets;
    if (!p || !p.selected) return;
    const name = readNamedValue(formEl, "name").trim();
    const apiKey = readNamedValue(formEl, "api_key").trim();
    const baseUrl = readNamedValue(formEl, "base_url").trim();
    const notes = readNamedValue(formEl, "notes").trim();
    const homepage = readNamedValue(formEl, "homepage").trim();
    const fullUrl = readCheckedForm(formEl, "full_url");
    const connectionMode = readNamedValue(formEl, "connection_mode").trim();
    const mappingText = readNamedValue(formEl, "model_mapping_text").trim();
    p.form = {
      name,
      base_url: baseUrl,
      api_key: "",
      notes,
      homepage,
      full_url: fullUrl,
      connection_mode: connectionMode,
      model_mapping_text: mappingText,
    };
    p.error = "";
    const payload = { preset_id: p.selected.id };
    if (name) payload.name = name;
    if (apiKey) payload.api_key = apiKey;
    const overrides = {};
    if (baseUrl && baseUrl !== (p.selected.base_url || "")) {
      overrides.base_url = baseUrl;
    }
    if (notes && notes !== (p.selected.notes || "")) overrides.notes = notes;
    if (
      homepage &&
      homepage !== (p.selected.website_url || p.selected.website || "")
    ) {
      overrides.homepage = homepage;
    }
    if (fullUrl) overrides.full_url = true;
    if (connectionMode !== "direct" && mappingText) {
      overrides.model_mapping = parseKeyValueLines(mappingText);
    }
    if (Object.keys(overrides).length) payload.overrides = overrides;
    p.loading = true;
    render();
    const res = await client.createFromPreset(state.appId, payload);
    if (!state.presets) return;
    state.presets.loading = false;
    if (!res.ok) {
      if (handleSessionLoss(res.error)) {
        render();
        return;
      }
      state.presets.error = friendlyError(res.error);
      render();
      return;
    }
    const created = res.data && res.data.card ? res.data.card : null;
    state.modal = null;
    state.notice = `Added provider${created && created.name ? ` "${created.name}"` : ` "${name || p.selected.name}"`} from preset.`;
    await loadAllData();
  }

  function runSafely(task) {
    Promise.resolve()
      .then(task)
      .catch((error) => {
        state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
        state.loading = false;
        state.busy = {};
        render();
      });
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

  function handleClick(event) {
    if (!active) return;
    const target = event && event.target;
    const btn = target && typeof target.closest === "function" ? target.closest("[data-action]") : null;
    if (!btn) return;
    if (root && typeof root.contains === "function" && !root.contains(btn)) return;
    const action = datasetValue(btn, "action");
    const cardId = datasetValue(btn, "card");
    if (!action) return;
    if (action !== "delete" && action !== "refresh" && action !== "close-modal") {
      state.confirmDelete = null;
    }
    switch (action) {
      case "refresh":
        runSafely(() => loadAllData());
        break;
      case "logout":
        runSafely(() => logout());
        break;
      case "official":
        runSafely(() => switchOfficial());
        break;
      case "open-presets":
        openPresets();
        break;
      case "open-custom-editor":
        openCustomEditor();
        break;
      case "import-preview":
        runSafely(() => loadClaudeImportPreview());
        break;
      case "import-apply":
        runSafely(() => applyClaudeImport());
        break;
      case "import-reset":
        state.claudeImport = {
          loaded: false,
          loading: false,
          applying: false,
          preview: null,
          result: null,
          error: "",
        };
        render();
        break;
      case "close-modal":
        state.modal = null;
        state.editor = null;
        state.confirmDelete = null;
        render();
        break;
      case "open-url": {
        const url = datasetValue(btn, "url");
        const bridge = typeof window !== "undefined" && window.skillSwitch ? window.skillSwitch : null;
        if (bridge && typeof bridge.openUrl === "function" && /^https?:\/\//i.test(url)) {
          runSafely(() => bridge.openUrl(url));
        }
        break;
      }
      case "switch":
        runSafely(() => switchCard(cardId));
        break;
      case "edit":
        openEditor(cardId);
        break;
      case "preview-config":
        runSafely(() => openConfigPreview(cardId));
        break;
      case "duplicate":
        runSafely(() => duplicateCard(cardId));
        break;
      case "move-up":
        runSafely(() => moveCard(cardId, -1));
        break;
      case "move-down":
        runSafely(() => moveCard(cardId, 1));
        break;
      case "test":
        runSafely(() => runCardTest(cardId, { mode: "connectivity" }, "test"));
        break;
      case "test-model":
        runSafely(() =>
          runCardTest(cardId, { mode: "model", stream: false, prompt: "Reply with OK." }, "test-model")
        );
        break;
      case "test-model-stream":
        runSafely(() =>
          runCardTest(cardId, { mode: "model", stream: true, prompt: "Reply with OK." }, "test-model-stream")
        );
        break;
      case "fetch-models":
        runSafely(() => runCardTest(cardId, {}, "fetch-models"));
        break;
      case "save-models":
        runSafely(() => saveModels(cardId));
        break;
      case "speedtest":
        runSafely(() => runSpeedtest(cardId));
        break;
      case "mode-tab":
        runSafely(() => setRoutingMode(datasetValue(btn, "mode")));
        break;
      case "routing-apply":
        runSafely(() => applyRouting());
        break;
      case "quota-open":
        openQuotaEditor(cardId);
        break;
      case "quota-close":
        if (state.quota) state.quota.editor = null;
        render();
        break;
      case "quota-test":
        runSafely(() => testQuotaEditor(cardId));
        break;
      case "quota-delete":
        runSafely(() => deleteQuotaConfig(cardId));
        break;
      case "quota-refresh":
        runSafely(() => refreshQuota(cardId));
        break;
      case "delete":
        if (state.confirmDelete === cardId) {
          state.confirmDelete = null;
          runSafely(() => deleteCard(cardId));
        } else {
          state.confirmDelete = cardId;
          state.notice = "Click Confirm delete to remove this provider card.";
          render();
        }
        break;
      case "preset-family": {
        const key = datasetValue(btn, "key");
        const row = state.presets.rowsByKey ? state.presets.rowsByKey[key] : null;
        if (row) {
          state.presets.family = row;
          state.presets.selected = null;
          state.presets.error = "";
          render();
        }
        break;
      }
      case "preset-pick": {
        const presetId = datasetValue(btn, "preset");
        const preset = findPresetById(presetId);
        if (preset) {
          state.presets.selected = preset;
          state.presets.family = null;
          state.presets.error = "";
          state.presets.form = {
            name: preset.name || "",
            notes: preset.notes || "",
            homepage: preset.website_url || preset.website || "",
            base_url: preset.base_url || "",
            full_url: Boolean(preset.full_url),
            connection_mode: preset.needs_routing ? "model_mapping" : "direct",
            model_mapping_text: "",
            api_key: "",
          };
          render();
        }
        break;
      }
      case "preset-back":
        if (state.presets.selected) {
          state.presets.selected = null;
          state.presets.error = "";
        } else {
          state.presets.family = null;
        }
        render();
        break;
      case "preset-category":
        state.presets.category = datasetValue(btn, "category") || "all";
        state.presets.family = null;
        state.presets.selected = null;
        state.presets.error = "";
        runSafely(() => loadPresets({ focus: true }));
        break;
      default:
        break;
    }
  }

  function handleDragStart(event) {
    if (!active) return;
    const target = event && event.target;
    const article =
      target && typeof target.closest === "function" ? target.closest("[data-card-id]") : null;
    if (!article) return;
    const id = datasetValue(article, "cardId");
    if (!id) return;
    draggedCardId = id;
    if (event.dataTransfer) {
      try {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", id);
      } catch (error) {
        /* ignore */
      }
    }
  }

  function handleDragOver(event) {
    if (!active || !draggedCardId) return;
    const target = event && event.target;
    const article =
      target && typeof target.closest === "function" ? target.closest("[data-card-id]") : null;
    if (!article) return;
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (event.dataTransfer) {
      try {
        event.dataTransfer.dropEffect = "move";
      } catch (error) {
        /* ignore */
      }
    }
  }

  function handleDrop(event) {
    if (!active || !draggedCardId) return;
    if (typeof event.preventDefault === "function") event.preventDefault();
    const target = event && event.target;
    const article =
      target && typeof target.closest === "function" ? target.closest("[data-card-id]") : null;
    const dropId = article ? datasetValue(article, "cardId") : "";
    const dragged = draggedCardId;
    draggedCardId = null;
    if (!dropId || dropId === dragged) return;
    const order = state.cards.map((card) => card.id);
    const next = reorderIds(order, dragged, dropId);
    if (!next) return;
    runSafely(() => applyCardOrder(next));
  }

  function handleDragEnd() {
    draggedCardId = null;
  }

  function syncQuotaFieldFromTarget(target) {
    const quota = state.quota;
    const editor = quota && quota.editor;
    if (!editor || !target || !target.name) return false;
    const form =
      typeof target.closest === "function" ? target.closest('[data-form="quota-config"]') : null;
    if (!form) return false;
    const name = target.name;
    const key = name === "headers" ? "headers_text" : name;
    if (target.type === "checkbox") editor.form[key] = Boolean(target.checked);
    else editor.form[key] = target.value == null ? "" : String(target.value);
    return true;
  }

  function handleInput(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target || !target.dataset) return;
    const quotaField = syncQuotaFieldFromTarget(target);
    if (target.dataset.filter === "query") {
      state.filter.query = target.value || "";
      render({ focus: '[data-filter="query"]' });
      return;
    }
    if (quotaField) return;
    if (target.dataset.presetQuery !== undefined) {
      state.presets.query = target.value || "";
      state.presets.family = null;
      state.presets.selected = null;
      render({ focus: "[data-preset-query]" });
      schedulePresetSearch();
    }
  }

  function handleChange(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target || !target.dataset) return;
    const quotaField = syncQuotaFieldFromTarget(target);
    if (quotaField) {
      if (target.name === "template") {
        applyQuotaTemplateSelection(target.value);
        render();
      } else if (target.name === "enabled") {
        render();
      }
      return;
    }
    if (target.dataset.filter === "category") {
      state.filter.category = target.value || "all";
      render();
      return;
    }
    if (target.dataset.filter === "enabled") {
      state.filter.enabled = target.value || "all";
      render();
      return;
    }
    if (target.dataset.pref) {
      const pref = target.dataset.pref;
      const checked = Boolean(target.checked);
      runSafely(() => togglePref(pref, checked));
    }
  }

  function handleSubmit(event) {
    if (!active) return;
    const form = event && event.target;
    if (!form) return;
    const formType = form.dataset ? form.dataset.form : "";
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (formType === "login") {
      const profile = readNamedValue(form, "profile").trim() || "default";
      const secret = readNamedValue(form, "secret");
      if (!secret) {
        state.connection.error = "Enter the local daemon secret.";
        render({ focus: '[name="secret"]' });
        return;
      }
      runSafely(() => login(profile, secret));
      return;
    }
    if (formType === "editor") {
      runSafely(() => submitEditor(form));
      return;
    }
    if (formType === "preset-add") {
      runSafely(() => submitPresetAdd(form));
      return;
    }
    if (formType === "app-routing") {
      runSafely(() => saveRouting(form));
      return;
    }
    if (formType === "quota-config") {
      runSafely(() => submitQuota(form));
    }
  }

  function attach() {
    if (!root || attached || typeof root.addEventListener !== "function") return;
    root.addEventListener("click", handleClick);
    root.addEventListener("input", handleInput);
    root.addEventListener("change", handleChange);
    root.addEventListener("submit", handleSubmit);
    root.addEventListener("dragstart", handleDragStart);
    root.addEventListener("dragover", handleDragOver);
    root.addEventListener("drop", handleDrop);
    root.addEventListener("dragend", handleDragEnd);
    attached = true;
  }

  function destroy() {
    if (root && attached && typeof root.removeEventListener === "function") {
      root.removeEventListener("click", handleClick);
      root.removeEventListener("input", handleInput);
      root.removeEventListener("change", handleChange);
      root.removeEventListener("submit", handleSubmit);
      root.removeEventListener("dragstart", handleDragStart);
      root.removeEventListener("dragover", handleDragOver);
      root.removeEventListener("drop", handleDrop);
      root.removeEventListener("dragend", handleDragEnd);
    }
    attached = false;
    if (presetTimer) {
      clearTimeout(presetTimer);
      presetTimer = null;
    }
  }

  attach();

  return {
    show,
    hide,
    destroy,
    render,
    handleClick,
    handleInput,
    handleChange,
    handleSubmit,
    getState: () => state,
    client,
  };
}

module.exports = {
  CATEGORY_OPTIONS,
  FORMAT_OPTIONS,
  makeAppPageState,
  defaultFormatForApp,
  friendlyError,
  isSessionError,
  reorderIds,
  filterCards,
  parseEndpointsText,
  parseKeyValueLines,
  parseModelsText,
  modelsToText,
  buildEditorPayload,
  renderAppPage,
  renderCard,
  renderTestResult,
  renderSpeedResult,
  renderClaudeImportPanel,
  renderRoutingPanel,
  renderPresetModal,
  renderEditorModal,
  renderConfigModal,
  renderQuotaModal,
  renderQuotaFooter,
  quotaResultText,
  formatQuotaPlan,
  suggestQuotaConfig,
  cardBaseUrl,
  createAppPage,
};
