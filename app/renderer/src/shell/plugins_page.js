"use strict";

// Plugins page: lists and manages plugins through each app's official CLI.
// Actions run argv-only CLI commands in the daemon; this page only collects
// the target plugin and renders list/action output.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

function makePluginsState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    apps: [],
    cli: [],
    installTargets: {},
    confirmUninstall: null,
    busy: {},
    result: null,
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

function cliInfo(state, appId) {
  return (state.cli || []).find((item) => item.app_id === appId) || null;
}

function appCliInstalled(state, app) {
  if (app && typeof app.cli_installed === "boolean") return app.cli_installed;
  const info = cliInfo(state, app && app.app_id);
  return Boolean(info && info.installed);
}

function appBinary(state, app) {
  const info = cliInfo(state, app.app_id);
  return (info && info.binary) || app.binary || app.app_id;
}

function appPath(state, app) {
  const info = cliInfo(state, app.app_id);
  return (info && info.path) || "";
}

function renderResultPanel(state) {
  const result = state.result;
  if (!result) return "";
  const ok = Boolean(result.ok);
  const lines = [];
  if (result.returncode != null) lines.push(`returncode: ${result.returncode}`);
  if (result.stdout) lines.push(result.stdout);
  if (result.stderr) lines.push(result.stderr);
  if (result.error && !ok) lines.push(`error: ${result.error}`);
  return [
    '<section class="settings-section plugin-result" data-role="plugin-result">',
    `  <div class="prefs-head"><h3>Last action — ${escapeHtml(result.action || "")} ${escapeHtml(result.target || "")}</h3>${ok ? chip("succeeded", "chip-active") : chip("failed", "chip-error")}<button type="button" class="btn btn-small" data-action="plugin-dismiss-result">Dismiss</button></div>`,
    `  <div class="muted">${escapeHtml(result.app_id || "")}</div>`,
    lines.length ? `  <pre class="config-preview">${escapeHtml(lines.join("\n"))}</pre>` : "",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderPluginRow(state, app, plugin) {
  const appId = app.app_id;
  const target = plugin.id || plugin.name;
  const confirmKey = `${appId}:${target}`;
  const confirming = state.confirmUninstall === confirmKey;
  const busyToggle = state.busy[`plugin:${appId}:toggle:${target}`] ? " disabled" : "";
  const busyUninstall = state.busy[`plugin:${appId}:uninstall:${target}`] ? " disabled" : "";
  const enabled = Boolean(plugin.enabled);
  return [
    `<div class="plugin-row" data-plugin-id="${escapeHtml(target)}" data-plugin-app="${escapeHtml(appId)}">`,
    '  <div class="plugin-info">',
    `    <div class="plugin-head"><strong>${escapeHtml(plugin.name || target)}</strong>${plugin.version ? " " + chip(plugin.version, "chip-muted") : ""} ${enabled ? chip("enabled", "chip-active") : chip("disabled", "chip-muted")}${plugin.source ? " " + chip(plugin.source, "chip-muted") : ""}</div>`,
    `    <div class="muted">${escapeHtml(target)}${plugin.status ? " · " + escapeHtml(plugin.status) : ""}</div>`,
    plugin.description ? `    <div class="muted plugin-preview">${escapeHtml(plugin.description)}</div>` : "",
    "  </div>",
    '  <div class="provider-actions">',
    `    <button type="button" class="btn btn-small" data-action="plugin-toggle" data-app-id="${escapeHtml(appId)}" data-target="${escapeHtml(target)}" data-enabled="${enabled ? "true" : "false"}"${busyToggle}>${enabled ? "Disable" : "Enable"}</button>`,
    `    <button type="button" class="btn btn-small btn-danger" data-action="plugin-uninstall" data-app-id="${escapeHtml(appId)}" data-target="${escapeHtml(target)}"${busyUninstall}>${confirming ? "Confirm uninstall" : "Uninstall"}</button>`,
    "  </div>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderPluginApp(state, app) {
  const appId = app.app_id;
  const installed = appCliInstalled(state, app);
  const binary = appBinary(state, app);
  const binaryPath = appPath(state, app);
  const plugins = Array.isArray(app.plugins) ? app.plugins : [];
  const loading = state.busy[`plugin:${appId}:install`] ? " disabled" : "";
  const rows = plugins.length
    ? plugins.map((plugin) => renderPluginRow(state, app, plugin)).join("\n")
    : installed && app.ok !== false
      ? '<div class="muted">No plugins reported by this CLI.</div>'
      : "";
  const cliError =
    app.ok === false && app.error && app.error !== "cli_not_found"
      ? `  <div class="banner banner-error">${escapeHtml(app.error)}</div>`
      : "";
  const missing = !installed
    ? `  <div class="banner banner-info">CLI <code>${escapeHtml(binary)}</code> was not found on PATH. Install it first to manage plugins.</div>`
    : "";
  const targetValue = (state.installTargets && state.installTargets[appId]) || "";
  return [
    `<section class="plugin-app" data-plugin-app="${escapeHtml(appId)}">`,
    `  <div class="prefs-head"><h3>${escapeHtml(app.label || appId)}</h3><span class="muted">${escapeHtml(binary)}${binaryPath ? " · " + escapeHtml(binaryPath) : ""}</span>${installed ? chip("CLI installed", "chip-active") : chip("CLI not found", "chip-muted")}</div>`,
    missing,
    cliError,
    rows ? `  <div class="plugin-list">${rows}</div>` : "",
    `  <form data-form="plugin-install" data-app-id="${escapeHtml(appId)}" class="plugin-install-form">`,
    `    <label>Install plugin via CLI <input name="target" value="${escapeHtml(targetValue)}" placeholder="plugin id, name, or source" maxlength="300" /></label>`,
    `    <button type="submit" class="btn btn-primary btn-small"${loading || !installed ? " disabled" : ""}>Install</button>`,
    "  </form>",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderPluginsPage(state) {
  const s = state || makePluginsState();
  const apps = Array.isArray(s.apps) ? s.apps : [];
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Extension</span>',
    "    <h2>Plugins</h2>",
    "    <p>List, install, enable and disable app plugins through each app's official CLI.</p>",
    "  </div>",
    '  <span class="page-badge">M3</span>',
    "</header>",
    '<div class="provider-actions plugins-toolbar">',
    '  <button type="button" class="btn" data-action="plugin-refresh">Refresh</button>',
    "</div>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  let body;
  if (!s.loaded && s.loading) {
    body = '<div class="page-empty"><p>Loading plugins…</p></div>';
  } else if (!apps.length) {
    body = '<div class="page-empty"><p>No plugin-capable apps were reported by the daemon.</p></div>';
  } else {
    body = `<div class="plugin-apps">${apps.map((app) => renderPluginApp(s, app)).join("\n")}</div>`;
  }
  return [
    '<section class="plugins-page" data-page="plugins">',
    header,
    banners,
    renderResultPanel(s),
    body,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createPluginsPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makePluginsState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderPluginsPage(state);
  }

  async function load() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const res = await client.listPlugins();
    state.loading = false;
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      state.loaded = false;
      render();
      return;
    }
    const data = res.data || {};
    state.apps = Array.isArray(data.apps) ? data.apps : [];
    state.cli = Array.isArray(data.cli) ? data.cli : [];
    state.loaded = true;
    render();
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  async function runPluginAction(appId, action, target) {
    const key = `plugin:${appId}:${action === "uninstall" ? "uninstall" : "toggle"}:${target}`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.runPluginAction(appId, action, target);
    delete state.busy[key];
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    const data = res.data || {};
    await load();
    state.result = data;
    if (data.ok) {
      state.notice = `${action} ${target} succeeded.`;
      state.error = "";
    } else {
      state.notice = "";
      state.error = `${action} ${target} failed${data.error ? ": " + data.error : ""}.`;
    }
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
    const appId = datasetValue(btn, "appId");
    const pluginTarget = datasetValue(btn, "target");
    if (action !== "plugin-uninstall") state.confirmUninstall = null;
    switch (action) {
      case "plugin-refresh":
        runAction(() => load());
        break;
      case "plugin-dismiss-result":
        state.result = null;
        render();
        break;
      case "plugin-toggle": {
        const enabled = datasetValue(btn, "enabled") === "true";
        const cliAction = enabled ? "disable" : "enable";
        runAction(() => runPluginAction(appId, cliAction, pluginTarget));
        break;
      }
      case "plugin-uninstall": {
        const key = `${appId}:${pluginTarget}`;
        if (state.confirmUninstall === key) {
          state.confirmUninstall = null;
          runAction(() => runPluginAction(appId, "uninstall", pluginTarget));
        } else {
          state.confirmUninstall = key;
          state.notice = "Click Confirm uninstall to remove this plugin.";
          render();
        }
        break;
      }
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
    if (formName !== "plugin-install") return;
    const appId = datasetValue(formEl, "appId");
    const target = readNamedValue(formEl, "target").trim();
    if (!appId) return;
    if (!target) {
      state.error = "Plugin id or name is required.";
      render();
      return;
    }
    state.installTargets[appId] = target;
    runAction(async () => {
      await runPluginAction(appId, "install", target);
      state.installTargets[appId] = "";
      render();
    });
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("submit", handleSubmit);
      mounted = true;
    }
    if (!state.loaded) return load();
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleSubmit };
}

module.exports = {
  createPluginsPage,
  makePluginsState,
  renderPluginsPage,
};
