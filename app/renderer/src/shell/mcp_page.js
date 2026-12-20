"use strict";

// MCP matrix page: server rows, per-app enable switches, add/edit form,
// paste-config parser, unmanaged import panel and sync/test actions.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError, isSessionError } = require("./app_page");

function makeMcpState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    servers: [],
    apps: [],
    templates: [],
    form: null,
    parseOpen: false,
    parseText: "",
    parseError: "",
    parseServers: [],
    scanApps: null,
    scanError: "",
    testResults: {},
    confirmDeleteId: null,
    busy: {},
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

function parseKeyValueText(text, label) {
  const raw = String(text == null ? "" : text).trim();
  if (!raw) return {};
  if (raw.charAt(0) === "{") {
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      throw new Error(`${label} must be valid JSON or KEY=VALUE lines`);
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error(`${label} must be a JSON object`);
    }
    const result = {};
    for (const key of Object.keys(parsed)) {
      const value = parsed[key];
      if (value == null || typeof value === "object") {
        throw new Error(`${label}.${key} must be a string`);
      }
      result[key] = String(value);
    }
    return result;
  }
  const result = {};
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const index = trimmed.indexOf("=");
    if (index <= 0) {
      throw new Error(`${label} lines must look like KEY=VALUE`);
    }
    const key = trimmed.slice(0, index).trim();
    let value = trimmed.slice(index + 1).trim();
    if (!key) throw new Error(`${label} key cannot be empty`);
    if (
      value.length >= 2 &&
      ((value.charAt(0) === '"' && value.charAt(value.length - 1) === '"') ||
        (value.charAt(0) === "'" && value.charAt(value.length - 1) === "'"))
    ) {
      value = value.slice(1, -1);
    }
    result[key] = value;
  }
  return result;
}

function formatArgs(args) {
  return Array.isArray(args) ? args.join("\n") : "";
}

function formatMap(map) {
  const value = map && typeof map === "object" ? map : {};
  return Object.keys(value).length ? JSON.stringify(value, null, 2) : "";
}

function parseArgsText(text) {
  return String(text == null ? "" : text)
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function parseTagsText(text) {
  return String(text == null ? "" : text)
    .split(",")
    .map((item) => item.trim())
    .filter((item, index, list) => item && list.indexOf(item) === index);
}

function renderMcpForm(state) {
  const form = state.form;
  if (!form) return "";
  const templates = Array.isArray(state.templates) ? state.templates : [];
  const templateOptions = ['<option value="">Custom server</option>']
    .concat(
      templates.map(
        (template) =>
          `<option value="${escapeHtml(template.id)}"${template.id === form.template_id ? " selected" : ""}>${escapeHtml(template.title || template.name || template.id)}</option>`
      )
    )
    .join("");
  const transportOptions = ["stdio", "http", "sse"]
    .map(
      (value) =>
        `<option value="${value}"${value === (form.transport || "stdio") ? " selected" : ""}>${value}</option>`
    )
    .join("");
  const isEdit = form.mode === "edit";
  return [
    '<div class="modal-backdrop" data-modal="mcp">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="MCP server editor">',
    `    <div class="modal-head"><h3>${isEdit ? "Edit MCP server" : "Add MCP server"}</h3><button type="button" class="btn btn-icon" data-action="mcp-cancel-form" aria-label="Close">×</button></div>`,
    form.error ? `    <div class="banner banner-error">${escapeHtml(form.error)}</div>` : "",
    '    <form data-form="mcp-server" class="editor-form">',
    '      <div class="form-grid">',
    isEdit
      ? ""
      : `      <label>Template<select name="template_id" data-field="template_id">${templateOptions}</select></label>`,
    `      <label>Name<input name="name" value="${escapeHtml(form.name || "")}" maxlength="64" required placeholder="fetch" /></label>`,
    `      <label>Transport<select name="transport">${transportOptions}</select></label>`,
    `      <label>Command<input name="command" value="${escapeHtml(form.command || "")}" placeholder="uvx" /></label>`,
    `      <label>URL<input name="url" value="${escapeHtml(form.url || "")}" placeholder="https://mcp.example/sse" /></label>`,
    "      </div>",
    `      <label>Arguments (one per line)<textarea name="args" rows="3">${escapeHtml(form.argsText || "")}</textarea></label>`,
    '      <div class="form-grid">',
    `      <label>Environment (JSON or KEY=VALUE; secrets stored in vault)<textarea name="env" rows="4">${escapeHtml(form.envText || "")}</textarea></label>`,
    `      <label>Headers (JSON or KEY=VALUE; secrets stored in vault)<textarea name="headers" rows="4">${escapeHtml(form.headersText || "")}</textarea></label>`,
    "      </div>",
    `      <label>Description<input name="description" value="${escapeHtml(form.description || "")}" maxlength="2000" /></label>`,
    '      <div class="form-grid">',
    `      <label>Tags (comma separated)<input name="tags" value="${escapeHtml(form.tagsText || "")}" /></label>`,
    `      <label>Homepage<input name="homepage" value="${escapeHtml(form.homepage || "")}" /></label>`,
    `      <label>Docs URL<input name="docs_url" value="${escapeHtml(form.docs_url || "")}" /></label>`,
    "      </div>",
    isEdit && ((form.envSecretKeys || []).length || (form.headerSecretKeys || []).length)
      ? `      <p class="muted">Stored secret keys are preserved when left unchanged: ${escapeHtml((form.envSecretKeys || []).concat(form.headerSecretKeys || []).join(", "))}</p>`
      : "",
    '      <div class="provider-actions">',
    `        <button type="submit" class="btn btn-primary"${state.busy["mcp:save"] ? " disabled" : ""}>Save server</button>`,
    '        <button type="button" class="btn" data-action="mcp-cancel-form">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderParsePanel(state) {
  if (!state.parseOpen) return "";
  const servers = Array.isArray(state.parseServers) ? state.parseServers : [];
  const rows = servers
    .map(
      (server, index) =>
        `<div class="backup-row"><div class="backup-info"><strong>${escapeHtml(server.name || `server-${index + 1}`)}</strong> <span class="muted">${escapeHtml(server.transport || "stdio")} ${escapeHtml(server.command || server.url || "")}</span></div><div class="provider-actions"><button type="button" class="btn btn-small btn-primary" data-action="mcp-create-parsed" data-index="${index}">Use this server</button></div></div>`
    )
    .join("\n");
  return [
    '<section class="settings-section">',
    '  <div class="prefs-head"><h3>Paste MCP config</h3><span class="muted">Accepts Claude/JSON mcpServers, OpenCode mcp, or Codex/Grok TOML mcp_servers tables.</span></div>',
    state.parseError ? `  <div class="banner banner-error">${escapeHtml(state.parseError)}</div>` : "",
    '  <form data-form="mcp-parse">',
    `    <textarea name="config" rows="6" placeholder='{"mcpServers":{"fetch":{"command":"uvx","args":["mcp-server-fetch"]}}}'>${escapeHtml(state.parseText || "")}</textarea>`,
    '    <div class="provider-actions"><button type="submit" class="btn btn-primary">Parse config</button><button type="button" class="btn" data-action="mcp-parse-close">Close</button></div>',
    "  </form>",
    rows ? `<div class="backup-list">${rows}</div>` : "",
    "</section>",
  ].join("\n");
}

function renderScanPanel(state) {
  if (!state.scanApps) return "";
  const apps = Array.isArray(state.scanApps) ? state.scanApps : [];
  const rows = apps
    .map((scan) => {
      const unmanaged = Array.isArray(scan.unmanaged) ? scan.unmanaged : [];
      const items = unmanaged
        .map(
          (item) =>
            `<div class="backup-row"><div class="backup-info"><strong>${escapeHtml(item.name)}</strong> <span class="muted">${escapeHtml((item.config && (item.config.command || item.config.url)) || "")}</span></div><div class="provider-actions"><button type="button" class="btn btn-small" data-action="mcp-import" data-app-id="${escapeHtml(scan.app_id)}" data-name="${escapeHtml(item.name)}">Import</button><button type="button" class="btn btn-small btn-primary" data-action="mcp-import" data-app-id="${escapeHtml(scan.app_id)}">Import all</button></div></div>`
        )
        .join("\n");
      return [
        `<div class="app-dir-row" data-scan-app="${escapeHtml(scan.app_id)}">`,
        `  <div class="app-dir-head"><strong>${escapeHtml(scan.label || scan.app_id)}</strong>${scan.error ? ` ${chip("scan error", "chip-muted")}` : ""}<span class="muted">${escapeHtml(scan.path || "")}</span></div>`,
        scan.error
          ? `  <div class="banner banner-error">${escapeHtml(scan.error)}</div>`
          : items || '  <p class="muted">No unmanaged MCP servers found.</p>',
        "</div>",
      ].join("\n");
    })
    .join("\n");
  return [
    '<section class="settings-section">',
    '  <div class="prefs-head"><h3>Discover unmanaged MCP servers</h3><span class="muted">Import servers already configured directly in app config files.</span><button type="button" class="btn btn-small" data-action="mcp-scan-close">Close</button></div>',
    state.scanError ? `  <div class="banner banner-error">${escapeHtml(state.scanError)}</div>` : "",
    rows || '<p class="muted">No app configs scanned yet.</p>',
    "</section>",
  ].join("\n");
}

function chip(text, cls) {
  const suffix = cls ? ` ${cls}` : "";
  return `<span class="chip${suffix}">${escapeHtml(text)}</span>`;
}

function renderMcpMatrix(state) {
  const apps = Array.isArray(state.apps) ? state.apps : [];
  const servers = Array.isArray(state.servers) ? state.servers : [];
  if (!servers.length) {
    return '<div class="page-empty"><p>No MCP servers yet. Add one manually, pick a template, paste a config, or import from an app.</p></div>';
  }
  const appHeaders = apps
    .map((app) => `<th title="${escapeHtml(app.label || app.id)}">${escapeHtml(app.label || app.id)}</th>`)
    .join("");
  const rows = servers
    .map((server) => {
      const bindings = server.bindings || {};
      const cells = apps
        .map((app) => {
          const binding = bindings[app.id] || {};
          const busy = state.busy[`mcp:binding:${server.id}:${app.id}`] ? " disabled" : "";
          const error = binding.sync_error
            ? ` title="${escapeHtml(binding.sync_error)}"`
            : "";
          return `<td class="mcp-cell"><input type="checkbox" data-action="mcp-toggle-binding" data-change="mcp-toggle-binding" data-server-id="${escapeHtml(server.id)}" data-app-id="${escapeHtml(app.id)}"${binding.enabled ? " checked" : ""} data-app="${escapeHtml(app.id)}"${busy}${error} aria-label="Enable ${escapeHtml(server.name)} for ${escapeHtml(app.label || app.id)}" />${binding.sync_error ? ' <span class="chip chip-muted" title="' + escapeHtml(binding.sync_error) + '">!</span>' : ""}</td>`;
        })
        .join("");
      const test = state.testResults[server.id];
      const testLine = test
        ? `<div class="muted">${test.ok ? "Test OK" : "Test failed"}: ${escapeHtml(test.detail || "")}</div>`
        : "";
      const confirmDelete = state.confirmDeleteId === server.id;
      const busy = (key) => (state.busy[`mcp:${server.id}:${key}`] ? " disabled" : "");
      const location =
        server.transport === "stdio"
          ? [server.command || ""].concat(server.args || []).join(" ")
          : server.url || "";
      const secretNote =
        (server.env_secret_keys || []).length || (server.header_secret_keys || []).length
          ? ` ${chip("vault secrets", "chip-muted")}`
          : "";
      return [
        `<tr data-mcp-server="${escapeHtml(server.id)}" data-mcp-row="${escapeHtml(server.name)}">`,
        `  <td><strong>${escapeHtml(server.name)}</strong> ${chip(server.transport || "stdio")}${secretNote}${server.description ? `<div class="muted">${escapeHtml(server.description)}</div>` : ""}<div class="muted config-path">${escapeHtml(location)}</div>${testLine}</td>`,
        `  ${cells}`,
        `  <td class="provider-actions"><button type="button" class="btn btn-small" data-action="mcp-edit" data-server-id="${escapeHtml(server.id)}">Edit</button><button type="button" class="btn btn-small" data-action="mcp-test" data-server-id="${escapeHtml(server.id)}"${busy("test")}>Test</button><button type="button" class="btn btn-small" data-action="mcp-sync-one" data-server-id="${escapeHtml(server.id)}"${busy("sync")}>Sync</button><button type="button" class="btn btn-small btn-danger" data-action="mcp-delete" data-server-id="${escapeHtml(server.id)}"${busy("delete")}>${confirmDelete ? "Confirm delete" : "Delete"}</button></td>`,
        "</tr>",
      ].join("\n");
    })
    .join("\n");
  return [
    '<div class="mcp-matrix-wrap">',
    '<table class="mcp-matrix" data-role="mcp-matrix">',
    `  <thead><tr><th>Server</th>${appHeaders}<th>Actions</th></tr></thead>`,
    `  <tbody>${rows}</tbody>`,
    "</table>",
    "</div>",
  ].join("\n");
}

function renderMcpPage(state) {
  const s = state || makeMcpState();
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Extension</span>',
    "    <h2>MCP servers</h2>",
    "    <p>Manage MCP servers once and enable them per app. Secrets stay in the vault.</p>",
    "  </div>",
    '  <span class="page-badge">M3</span>',
    "</header>",
    '<div class="provider-actions mcp-toolbar">',
    '  <button type="button" class="btn" data-action="mcp-refresh">Refresh</button>',
    '  <button type="button" class="btn" data-action="mcp-sync-all">Sync all</button>',
    '  <button type="button" class="btn" data-action="mcp-scan">Discover & import</button>',
    '  <button type="button" class="btn" data-action="mcp-parse-toggle">Paste config</button>',
    '  <button type="button" class="btn btn-primary" data-action="mcp-new">Add server</button>',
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
    body = '<div class="page-empty"><p>Loading MCP servers…</p></div>';
  } else if (!s.loaded && !s.loading && !s.error) {
    body = '<div class="page-empty"><p>Connecting to the local daemon…</p></div>';
  } else {
    body = renderMcpMatrix(s);
  }
  return [
    '<section class="mcp-page" data-page="mcp">',
    header,
    banners,
    renderParsePanel(s),
    renderScanPanel(s),
    body,
    renderMcpForm(s),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createMcpPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeMcpState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderMcpPage(state);
  }

  function handleFailure(res, target) {
    const key = target || "error";
    if (isSessionError(res && res.error)) {
      state.error = friendlyError(res.error);
    } else {
      state[key] = friendlyError(res && res.error ? res.error : "unexpected_error");
    }
    render();
  }

  async function load() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const res = await client.listMcp();
    state.loading = false;
    if (!res || !res.ok) {
      state.loaded = false;
      handleFailure(res);
      return;
    }
    const data = res.data || {};
    state.servers = Array.isArray(data.servers) ? data.servers : [];
    state.apps = Array.isArray(data.apps) ? data.apps : [];
    state.templates = Array.isArray(data.templates) ? data.templates : [];
    state.loaded = true;
    render();
  }

  function openForm(mode, server) {
    const source = server || {};
    state.form = {
      mode,
      id: source.id || null,
      template_id: "",
      name: source.name || "",
      transport: source.transport || "stdio",
      command: source.command || "",
      argsText: formatArgs(source.args),
      envText: formatMap(source.env),
      url: source.url || "",
      headersText: formatMap(source.headers),
      description: source.description || "",
      tagsText: Array.isArray(source.tags) ? source.tags.join(", ") : "",
      homepage: source.homepage || "",
      docs_url: source.docs_url || "",
      envSecretKeys: source.env_secret_keys || [],
      headerSecretKeys: source.header_secret_keys || [],
      error: "",
    };
    render();
  }

  function applyTemplate(templateId) {
    if (!state.form) return;
    state.form.template_id = templateId;
    const template = state.templates.find((item) => item.id === templateId);
    if (!template) return;
    state.form.name = template.name || state.form.name;
    state.form.transport = template.transport || "stdio";
    state.form.command = template.command || "";
    state.form.argsText = formatArgs(template.args);
    state.form.description = template.description || "";
  }

  async function saveForm(formEl) {
    if (!state.form) return;
    const payload = {
      name: readNamedValue(formEl, "name").trim(),
      transport: readNamedValue(formEl, "transport") || "stdio",
      command: readNamedValue(formEl, "command").trim(),
      args: parseArgsText(readNamedValue(formEl, "args")),
      url: readNamedValue(formEl, "url").trim(),
      description: readNamedValue(formEl, "description").trim(),
      tags: parseTagsText(readNamedValue(formEl, "tags")),
      homepage: readNamedValue(formEl, "homepage").trim(),
      docs_url: readNamedValue(formEl, "docs_url").trim(),
    };
    try {
      payload.env = parseKeyValueText(readNamedValue(formEl, "env"), "Environment");
      payload.headers = parseKeyValueText(readNamedValue(formEl, "headers"), "Headers");
    } catch (error) {
      state.form.error = error.message;
      render();
      return;
    }
    if (!payload.name) {
      state.form.error = "Name is required.";
      render();
      return;
    }
    state.busy["mcp:save"] = true;
    state.form.error = "";
    render();
    const isEdit = state.form.mode === "edit" && state.form.id;
    const res = isEdit
      ? await client.updateMcpServer(state.form.id, payload)
      : await client.createMcpServer(payload);
    delete state.busy["mcp:save"];
    if (!res || !res.ok) {
      if (isSessionError(res && res.error)) {
        state.form = null;
        handleFailure(res);
        return;
      }
      state.form.error = friendlyError(res && res.error);
      render();
      return;
    }
    state.form = null;
    const sync = res.data && res.data.sync;
    state.notice = isEdit
      ? "MCP server updated."
      : "MCP server created.";
    if (sync && sync.ok === false) {
      state.notice += " Some app syncs failed; check the matrix for details.";
    }
    await load();
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  function handleClick(event) {
    if (!active) return;
    const target = event && event.target;
    const btn =
      target && typeof target.closest === "function" ? target.closest("[data-action]") : null;
    if (!btn) return;
    if (root && typeof root.contains === "function" && !root.contains(btn)) return;
    const action = datasetValue(btn, "action");
    if (!action || action === "mcp-toggle-binding") return;
    const serverId = datasetValue(btn, "serverId");
    if (action !== "mcp-delete") state.confirmDeleteId = null;
    switch (action) {
      case "mcp-refresh":
        runAction(() => load());
        break;
      case "mcp-new":
        openForm("create", null);
        break;
      case "mcp-edit": {
        const server = state.servers.find((item) => item.id === serverId);
        if (server) openForm("edit", server);
        break;
      }
      case "mcp-cancel-form":
        state.form = null;
        render();
        break;
      case "mcp-delete":
        if (state.confirmDeleteId === serverId) {
          state.confirmDeleteId = null;
          runAction(async () => {
            state.busy[`mcp:${serverId}:delete`] = true;
            render();
            const res = await client.deleteMcpServer(serverId);
            delete state.busy[`mcp:${serverId}:delete`];
            if (!res || !res.ok) {
              handleFailure(res);
              return;
            }
            state.notice = "MCP server deleted.";
            await load();
          });
        } else {
          state.confirmDeleteId = serverId;
          state.notice = "Click Confirm delete to remove this server from every app.";
          render();
        }
        break;
      case "mcp-test":
        runAction(async () => {
          state.busy[`mcp:${serverId}:test`] = true;
          render();
          const res = await client.testMcpServer(serverId, {});
          delete state.busy[`mcp:${serverId}:test`];
          if (!res || !res.ok) {
            handleFailure(res);
            return;
          }
          state.testResults[serverId] = res.data || { ok: false, detail: "no result" };
          render();
        });
        break;
      case "mcp-sync-one":
        runAction(async () => {
          state.busy[`mcp:${serverId}:sync`] = true;
          render();
          const res = await client.syncMcpServer(serverId);
          delete state.busy[`mcp:${serverId}:sync`];
          if (!res || !res.ok) {
            handleFailure(res);
            return;
          }
          state.notice = res.data && res.data.ok ? "Server synced." : "Sync completed with errors.";
          await load();
        });
        break;
      case "mcp-sync-all":
        runAction(async () => {
          const res = await client.syncAllMcp();
          if (!res || !res.ok) {
            handleFailure(res);
            return;
          }
          state.notice =
            res.data && res.data.ok ? "All MCP configs synced." : "Sync completed with some errors.";
          await load();
        });
        break;
      case "mcp-parse-toggle":
        state.parseOpen = !state.parseOpen;
        render();
        break;
      case "mcp-parse-close":
        state.parseOpen = false;
        state.parseError = "";
        render();
        break;
      case "mcp-create-parsed": {
        const index = Number(datasetValue(btn, "index"));
        const server = state.parseServers[index];
        if (server) {
          state.parseOpen = false;
          openForm("create", server);
        }
        break;
      }
      case "mcp-scan":
        runAction(async () => {
          state.scanError = "";
          const res = await client.scanMcp();
          if (!res || !res.ok) {
            state.scanError = friendlyError(res && res.error);
            state.scanApps = state.scanApps || [];
            render();
            return;
          }
          state.scanApps = res.data && Array.isArray(res.data.apps) ? res.data.apps : [];
          render();
        });
        break;
      case "mcp-scan-close":
        state.scanApps = null;
        state.scanError = "";
        render();
        break;
      case "mcp-import": {
        const appId = datasetValue(btn, "appId") || datasetValue(btn, "app");
        const name = datasetValue(btn, "name");
        if (!appId) break;
        runAction(async () => {
          const res = await client.importMcp(appId, name ? [name] : undefined);
          if (!res || !res.ok) {
            state.scanError = friendlyError(res && res.error);
            render();
            return;
          }
          const created = res.data && Array.isArray(res.data.created) ? res.data.created : [];
          state.notice = `Imported ${created.length} MCP server(s) from ${appId}.`;
          const scanRes = await client.scanMcp();
          if (scanRes && scanRes.ok && scanRes.data && Array.isArray(scanRes.data.apps)) {
            state.scanApps = scanRes.data.apps;
          }
          await load();
        });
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
    if (formName === "mcp-server") {
      runAction(() => saveForm(formEl));
    } else if (formName === "mcp-parse") {
      runAction(async () => {
        state.parseText = readNamedValue(formEl, "config");
        state.parseError = "";
        const res = await client.parseMcpConfig(state.parseText);
        if (!res || !res.ok) {
          state.parseServers = [];
          state.parseError = friendlyError(res && res.error);
          render();
          return;
        }
        state.parseServers = res.data && Array.isArray(res.data.servers) ? res.data.servers : [];
        render();
      });
    }
  }

  function handleChange(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target) return;
    const action = datasetValue(target, "action");
    if (action === "mcp-toggle-binding") {
      const serverId = datasetValue(target, "serverId");
      const appId = datasetValue(target, "appId") || datasetValue(target, "app");
      const enabled = typeof target.checked === "boolean" ? target.checked : false;
      if (!serverId || !appId) return;
      runAction(async () => {
        const key = `mcp:binding:${serverId}:${appId}`;
        state.busy[key] = true;
        render();
        const res = await client.updateMcpBindings(serverId, { [appId]: enabled });
        delete state.busy[key];
        if (!res || !res.ok) {
          handleFailure(res);
          return;
        }
        state.notice = res.data && res.data.sync && res.data.sync.ok === false
          ? "Binding saved; see sync errors in the matrix."
          : "Binding updated.";
        await load();
      });
      return;
    }
    if (datasetValue(target, "field") === "template_id") {
      applyTemplate(target.value || "");
      render();
    }
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("submit", handleSubmit);
      root.addEventListener("change", handleChange);
      mounted = true;
    }
    if (!state.loaded) return load();
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleSubmit, handleChange };
}

module.exports = {
  createMcpPage,
  makeMcpState,
  parseKeyValueText,
  renderMcpPage,
};
