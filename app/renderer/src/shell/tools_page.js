"use strict";

// CLI Tools page (M5g): tool detection table with versions, duplicate
// binaries, install/upgrade/uninstall via whitelisted argv actions (two-click
// confirm), Node.js check and environment conflict diagnostics.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

function makeToolsState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    tools: [],
    node: null,
    summary: null,
    env: { entries: [], conflicts: [], conflict_count: 0, unset_commands: [] },
    filter: "",
    busy: {},
    confirm: null,
    actionResult: null,
    wsl: {
      loaded: false,
      loading: false,
      available: false,
      reason: "",
      distros: [],
      selected: "",
      tools: [],
      busy: {},
      confirm: null,
      error: "",
      result: null,
    },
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

function renderEnvSection(state) {
  const env = state.env || {};
  const conflicts = Array.isArray(env.conflicts) ? env.conflicts : [];
  const entries = Array.isArray(env.entries) ? env.entries : [];
  const conflictHtml = conflicts.length
    ? conflicts
        .map(
          (item) => [
            `<div class="env-conflict" data-conflict-id="${escapeHtml(item.id)}">`,
            `  <div class="env-conflict-head">${chip(item.severity || "medium", item.severity === "high" ? "chip-warn" : "chip-muted")}<strong>${escapeHtml(item.app || "")}</strong><span class="muted">${escapeHtml((item.variables || []).join(", "))}</span></div>`,
            `  <div class="env-conflict-msg">${escapeHtml(item.message || "")}</div>`,
            `  <div class="muted env-conflict-resolution">Resolution: <code>${escapeHtml(item.resolution || "")}</code></div>`,
            "</div>",
          ].join("\n")
        )
        .join("\n")
    : '<p class="muted">No environment conflicts detected.</p>';
  const entryRows = entries.length
    ? entries
        .map(
          (item) => [
            "<tr>",
            `  <td><code>${escapeHtml(item.variable)}</code></td>`,
            `  <td>${escapeHtml(item.app || "")}</td>`,
            `  <td>${chip(item.severity || "low", item.severity === "high" ? "chip-warn" : "chip-muted")}</td>`,
            `  <td>${escapeHtml(item.value || "")}${item.masked ? " " + chip("masked", "chip-muted") : ""}</td>`,
            `  <td>${escapeHtml(item.impact || "")}</td>`,
            "</tr>",
          ].join("\n")
        )
        .join("\n")
    : "";
  const table = entries.length
    ? [
        '<div class="usage-table-wrap">',
        '<table class="usage-table env-table"><thead><tr><th>Variable</th><th>App</th><th>Severity</th><th>Value</th><th>Impact</th></tr></thead>',
        `<tbody>${entryRows}</tbody></table></div>`,
      ].join("\n")
    : "";
  return [
    '<section class="settings-section tools-env" data-role="env-conflicts">',
    `  <div class="prefs-head"><h3>Environment conflicts</h3><span class="muted">${escapeHtml(env.conflict_count || 0)} conflict(s) · ${entries.length} variable(s) inspected</span></div>`,
    `  <div class="env-conflict-list">${conflictHtml}</div>`,
    table,
    "</section>",
  ].join("\n");
}

function renderNodeSection(state) {
  const node = state.node || {};
  const ok = Boolean(node.ok);
  return [
    '<section class="settings-section tools-node" data-role="node-status">',
    '  <div class="prefs-head"><h3>Node.js runtime</h3>',
    `    ${chip(ok ? "Node OK" : node.installed ? "Node too old" : "Node missing", ok ? "chip-active" : "chip-warn")}`,
    "  </div>",
    node.installed
      ? `  <div class="muted">${escapeHtml(node.path || "")} · ${escapeHtml(node.version || "")} (minimum ${escapeHtml(node.minimum || "18.0.0")})</div>`
      : `  <div class="muted">Node.js ${escapeHtml(node.minimum || "18.0.0")}+ is required for gateway, renderer build and npm-based tool actions.</div>`,
    !ok && node.installed
      ? `  <div class="banner banner-error">Node.js ${escapeHtml(node.version || "")} is older than the required ${escapeHtml(node.minimum || "18.0.0")}.</div>`
      : "",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderToolRow(state, tool) {
  const id = tool.id;
  const busy = Boolean(state.busy && state.busy[id]);
  const installed = Boolean(tool.installed);
  const canInstall = Boolean(tool.install_supported);
  const confirmKey = (action) => `${id}:${action}`;
  const button = (action, label, disabled) => {
    const confirming = state.confirm === confirmKey(action);
    return `<button type="button" class="btn btn-small${action === "uninstall" ? " btn-danger" : ""}" data-action="tool-action" data-tool-id="${escapeHtml(id)}" data-tool-action="${action}"${disabled || busy ? " disabled" : ""}>${confirming ? `Confirm ${action}` : label}</button>`;
  };
  const actions = [];
  if (canInstall) {
    actions.push(button("install", installed ? "Reinstall" : "Install", false));
    if (installed) {
      actions.push(button("upgrade", "Upgrade", false));
      actions.push(button("uninstall", "Uninstall", id === "node" || id === "npm"));
    }
  }
  const duplicates = Array.isArray(tool.duplicate_locations) ? tool.duplicate_locations : [];
  return [
    `<tr data-tool-id="${escapeHtml(id)}">`,
    `  <td><strong>${escapeHtml(tool.label || id)}</strong><div class="muted">${escapeHtml(tool.binary || "")}</div></td>`,
    `  <td>${installed ? chip("Installed", "chip-active") : chip("Missing", "chip-muted")}</td>`,
    `  <td>${escapeHtml(tool.path || "—")}<div class="muted">${escapeHtml(tool.version || "")}${tool.version_ok ? "" : installed ? " (version check failed)" : ""}</div></td>`,
    `  <td>${tool.duplicate_warning ? chip("Duplicate", "chip-warn") + `<div class="muted">${escapeHtml(duplicates.join(" · "))}</div>` : chip("OK", "chip-muted")}</td>`,
    `  <td>${canInstall ? escapeHtml(tool.install_hint || "") : `<span class="muted">${escapeHtml(tool.install_hint || "")}</span>`}</td>`,
    `  <td class="usage-row-actions">${actions.join("") || '<span class="muted">—</span>'}</td>`,
    "</tr>",
  ].join("\n");
}

function renderToolResult(state) {
  const result = state.actionResult;
  if (!result) return "";
  const data = result.result || {};
  const ok = Boolean(data.ok);
  return [
    `<div class="result-panel ${ok ? "result-ok" : "result-failed"}" data-role="tool-action-result">`,
    `  <div class="result-head"><strong>${escapeHtml(result.action)} ${escapeHtml(result.toolId)}</strong><span class="status-chip ${ok ? "ok" : "failed"}">${ok ? "OK" : `Exit ${escapeHtml(data.returncode != null ? data.returncode : "?")}`}</span></div>`,
    data.argv ? `  <div class="muted tool-action-argv"><code>${escapeHtml(data.argv.join(" "))}</code></div>` : "",
    data.error ? `  <p class="result-error">${escapeHtml(data.error)}</p>` : "",
    data.stdout ? `  <pre class="reply">${escapeHtml(data.stdout)}</pre>` : "",
    data.stderr ? `  <pre class="reply result-error">${escapeHtml(data.stderr)}</pre>` : "",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function wslReasonText(reason) {
  if (reason === "not_windows") {
    return "WSL tool management is only available on Windows.";
  }
  if (reason === "wsl_not_found") {
    return "wsl.exe was not found on this Windows machine. Install WSL to manage tools inside Linux distributions.";
  }
  if (reason === "invalid_distro") {
    return "The distribution name is not valid.";
  }
  if (reason === "unknown_distro") {
    return "The selected WSL distribution is no longer available.";
  }
  return reason ? `WSL is not available: ${reason}` : "WSL is not available.";
}

function renderWslResult(state) {
  const result = state.wsl && state.wsl.result;
  if (!result) return "";
  const data = result.result || {};
  const ok = Boolean(data.ok);
  return [
    `<div class="result-panel ${ok ? "result-ok" : "result-failed"}" data-role="wsl-action-result">`,
    `  <div class="result-head"><strong>WSL ${escapeHtml(result.distro || "")} · ${escapeHtml(result.action || "")} ${escapeHtml(result.toolId || "")}</strong><span class="status-chip ${ok ? "ok" : "failed"}">${ok ? "OK" : `Exit ${escapeHtml(data.returncode != null ? data.returncode : "?")}`}</span></div>`,
    data.argv ? `  <div class="muted tool-action-argv"><code>${escapeHtml(data.argv.join(" "))}</code></div>` : "",
    data.error ? `  <p class="result-error">${escapeHtml(data.error)}</p>` : "",
    data.stdout ? `  <pre class="reply">${escapeHtml(data.stdout)}</pre>` : "",
    data.stderr ? `  <pre class="reply result-error">${escapeHtml(data.stderr)}</pre>` : "",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderWslSection(state) {
  const s = state || makeToolsState();
  const w = s.wsl || {};
  const distros = Array.isArray(w.distros) ? w.distros : [];
  const tools = Array.isArray(w.tools) ? w.tools : [];
  const selected = w.selected || "";
  const distroButtons = distros
    .map(
      (item) =>
        `<button type="button" class="btn btn-small${selected === item.name ? " btn-primary" : ""}" data-action="wsl-select" data-distro="${escapeHtml(item.name)}">${escapeHtml(item.name)}${item.default ? " (default)" : ""}</button>`
    )
    .join("");
  let body = '<p class="muted">Click Refresh WSL to detect Windows WSL distributions and tools.</p>';
  if (w.loading) {
    body = '<p class="muted">Detecting WSL distributions…</p>';
  } else if (w.loaded && !w.available) {
    body = `<p class="muted">${escapeHtml(wslReasonText(w.reason))}</p>`;
  } else if (w.loaded && w.available && !distros.length) {
    body = '<p class="muted">No WSL distributions found.</p>';
  } else if (w.loaded && w.available) {
    const rows = tools.length
      ? tools
          .map((tool) => {
            const busyKey = `wsl:${selected}:${tool.id}`;
            const busy = Boolean(w.busy && w.busy[busyKey]);
            const confirmKey = (action) => `${selected}:${tool.id}:${action}`;
            const button = (action, label, disabled) => {
              const confirming = w.confirm === confirmKey(action);
              return `<button type="button" class="btn btn-small${action === "uninstall" ? " btn-danger" : ""}" data-action="wsl-tool-action" data-distro="${escapeHtml(selected)}" data-tool-id="${escapeHtml(tool.id)}" data-tool-action="${action}"${disabled || busy ? " disabled" : ""}>${confirming ? `Confirm ${action}` : label}</button>`;
            };
            const actions = [];
            if (tool.install_supported) {
              actions.push(button("install", tool.installed ? "Reinstall" : "Install", false));
              if (tool.installed) {
                actions.push(button("upgrade", "Upgrade", false));
                actions.push(button("uninstall", "Uninstall", tool.id === "node" || tool.id === "npm"));
              }
            }
            return [
              `<tr data-wsl-tool-id="${escapeHtml(tool.id)}">`,
              `  <td><strong>${escapeHtml(tool.label || tool.id)}</strong><div class="muted">${escapeHtml(tool.binary || "")}</div></td>`,
              `  <td>${tool.installed ? chip("Installed", "chip-active") : chip("Missing", "chip-muted")}</td>`,
              `  <td>${escapeHtml(tool.path || "—")}</td>`,
              `  <td class="usage-row-actions">${actions.join("") || '<span class="muted">—</span>'}</td>`,
              "</tr>",
            ].join("\n");
          })
          .join("\n")
      : `<tr><td colspan="4" class="muted">${selected ? (w.loading ? "Checking tools…" : "No tools data yet.") : "Select a distribution to inspect its tools."}</td></tr>`;
    body = [
      `<div class="provider-actions">${distroButtons}</div>`,
      '<div class="usage-table-wrap">',
      '<table class="usage-table tools-table"><thead><tr><th>Tool</th><th>Status</th><th>Path in WSL</th><th>Actions</th></tr></thead>',
      `<tbody>${rows}</tbody></table></div>`,
    ].join("\n");
  }
  return [
    '<section class="settings-section tools-wsl" data-role="wsl-tools">',
    `  <div class="prefs-head"><h3>WSL tools (Windows)</h3><span class="muted">${w.available ? `${distros.length} distribution(s)` : "Detect CLI tools inside WSL; actions run argv-only wsl.exe npm commands."}</span></div>`,
    `  <div class="provider-actions"><button type="button" class="btn btn-small" data-action="wsl-refresh"${w.loading ? " disabled" : ""}>${w.loading ? "Checking…" : "Refresh WSL"}</button></div>`,
    w.error ? `  <div class="banner banner-error">${escapeHtml(w.error)}</div>` : "",
    `  <div>${body}</div>`,
    renderWslResult(s),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderToolsPage(state) {
  const s = state || makeToolsState();
  const tools = Array.isArray(s.tools) ? s.tools : [];
  const query = String(s.filter || "").trim().toLowerCase();
  const visible = query
    ? tools.filter((tool) =>
        [tool.id, tool.label, tool.binary, tool.path, tool.package]
          .map((part) => (part == null ? "" : String(part)))
          .join(" ")
          .toLowerCase()
          .includes(query)
      )
    : tools;
  const summary = s.summary || {};
  const rows = visible.length
    ? visible.map((tool) => renderToolRow(s, tool)).join("\n")
    : '<tr><td colspan="6" class="muted">No tools match this search.</td></tr>';
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">System</span>',
    "    <h2>CLI Tools</h2>",
    "    <p>Detect app CLIs, versions, duplicate binaries and Node.js; manage npm-installed tools and inspect environment overrides.</p>",
    "  </div>",
    '  <span class="page-badge">M5</span>',
    "</header>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  let body;
  if (!s.loaded && s.loading) {
    body = '<div class="page-empty"><p>Scanning CLI tools…</p></div>';
  } else {
    body = [
      '<div class="provider-actions tools-toolbar">',
      '  <button type="button" class="btn btn-primary btn-small" data-action="tools-refresh">Refresh tools</button>',
      `  <span class="muted">Installed ${escapeHtml(summary.installed != null ? summary.installed : 0)} / ${escapeHtml(summary.total != null ? summary.total : tools.length)} · missing ${escapeHtml(summary.missing != null ? summary.missing : 0)} · duplicate warnings ${escapeHtml(summary.duplicate_warnings != null ? summary.duplicate_warnings : 0)}</span>`,
      "</div>",
      '<form data-form="tools-filter" class="tools-filter-form">',
      `  <label>Search tools <input name="query" value="${escapeHtml(s.filter || "")}" placeholder="name, binary or package" /></label>`,
      '  <button type="submit" class="btn btn-small">Apply</button>',
      "</form>",
      renderToolResult(s),
      renderNodeSection(s),
      renderWslSection(s),
      '<section class="settings-section tools-list-section" data-role="tools-list">',
      '  <div class="prefs-head"><h3>Installed CLIs</h3><span class="muted">Actions run whitelisted npm argv only; shell is never used.</span></div>',
      '<div class="usage-table-wrap">',
      '<table class="usage-table tools-table"><thead><tr><th>Tool</th><th>Status</th><th>Path / version</th><th>Duplicates</th><th>Install</th><th>Actions</th></tr></thead>',
      `<tbody>${rows}</tbody></table></div>`,
      "</section>",
      renderEnvSection(s),
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<section class="tools-page" data-page="tools">',
    header,
    banners,
    body,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createToolsPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeToolsState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderToolsPage(state);
  }

  async function runSafely(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  async function load(options2) {
    const opts = options2 || {};
    state.loading = true;
    if (!opts.preserveMessages) state.error = "";
    if (!state.loaded) render();
    const wslPromise =
      typeof client.wslDistros === "function"
        ? client.wslDistros()
        : Promise.resolve({ ok: true, data: null });
    const [toolsRes, envRes, wslRes] = await Promise.all([
      client.listTools(),
      client.toolsEnv(),
      wslPromise,
    ]);
    state.loading = false;
    if (!toolsRes || !toolsRes.ok) {
      state.error = friendlyError(toolsRes && toolsRes.error);
      state.loaded = false;
      render();
      return;
    }
    if (!envRes || !envRes.ok) {
      state.error = friendlyError(envRes && envRes.error);
      state.loaded = false;
      render();
      return;
    }
    const data = toolsRes.data || {};
    state.tools = Array.isArray(data.tools) ? data.tools : [];
    state.node = data.node || null;
    state.summary = data.summary || null;
    state.env = envRes.data || { entries: [], conflicts: [], conflict_count: 0, unset_commands: [] };
    if (wslRes && wslRes.ok && wslRes.data) {
      const wslData = wslRes.data;
      state.wsl.loaded = true;
      state.wsl.available = Boolean(wslData.available);
      state.wsl.reason = wslData.reason || "";
      state.wsl.distros = Array.isArray(wslData.distros) ? wslData.distros : [];
      if (
        state.wsl.selected &&
        !state.wsl.distros.some((item) => item && item.name === state.wsl.selected)
      ) {
        state.wsl.selected = "";
        state.wsl.tools = [];
      }
      state.wsl.error = "";
    } else if (wslRes && !wslRes.ok) {
      state.wsl.loaded = true;
      state.wsl.error = friendlyError(wslRes.error);
    }
    state.loaded = true;
    render();
  }

  async function loadWslDistros() {
    state.wsl.loading = true;
    state.wsl.error = "";
    render();
    let res;
    try {
      res =
        typeof client.wslDistros === "function"
          ? await client.wslDistros()
          : { ok: false, error: "unsupported" };
    } catch (error) {
      res = { ok: false, error: "unexpected_error" };
    }
    state.wsl.loading = false;
    state.wsl.loaded = true;
    if (!res || !res.ok) {
      state.wsl.error = friendlyError(res && res.error ? res.error : "request_failed");
      render();
      return;
    }
    const data = res.data || {};
    state.wsl.available = Boolean(data.available);
    state.wsl.reason = data.reason || "";
    state.wsl.distros = Array.isArray(data.distros) ? data.distros : [];
    if (
      state.wsl.selected &&
      !state.wsl.distros.some((item) => item && item.name === state.wsl.selected)
    ) {
      state.wsl.selected = "";
      state.wsl.tools = [];
    }
    state.wsl.error = "";
    render();
  }

  async function selectWslDistro(distro) {
    const name = String(distro || "").trim();
    if (!name) return;
    state.wsl.selected = name;
    state.wsl.tools = [];
    state.wsl.loading = true;
    state.wsl.error = "";
    state.wsl.result = null;
    render();
    let res;
    try {
      res =
        typeof client.wslTools === "function"
          ? await client.wslTools(name)
          : { ok: false, error: "unsupported" };
    } catch (error) {
      res = { ok: false, error: "unexpected_error" };
    }
    state.wsl.loading = false;
    if (!res || !res.ok) {
      state.wsl.error = friendlyError(res && res.error ? res.error : "request_failed");
      render();
      return;
    }
    const data = res.data || {};
    if (data.ok === false) {
      state.wsl.error = data.detail || data.error || "WSL tool check failed.";
      state.wsl.tools = [];
    } else {
      state.wsl.tools = Array.isArray(data.tools) ? data.tools : [];
      state.wsl.error = "";
    }
    render();
  }

  async function runWslAction(distro, toolId, action) {
    const busyKey = `wsl:${distro}:${toolId}`;
    state.wsl.busy[busyKey] = true;
    state.wsl.error = "";
    state.notice = "";
    render();
    let res;
    try {
      res =
        typeof client.runWslToolAction === "function"
          ? await client.runWslToolAction(distro, {
              tool_id: toolId,
              action,
              confirm: true,
            })
          : { ok: false, error: "unsupported" };
    } catch (error) {
      res = { ok: false, error: "unexpected_error" };
    }
    delete state.wsl.busy[busyKey];
    if (!res || !res.ok) {
      state.wsl.error = friendlyError(res && res.error ? res.error : "request_failed");
      render();
      return;
    }
    const result = res.data || {};
    state.wsl.result = { distro, toolId, action, result };
    if (result.ok) {
      state.notice = `WSL ${action} completed for ${toolId} in ${distro}.`;
      await selectWslDistro(distro);
    } else {
      state.notice = `WSL ${action} failed for ${toolId} (exit ${result.returncode != null ? result.returncode : "?"}).`;
      render();
    }
  }

  async function runToolAction(toolId, action) {
    const key = toolId;
    state.busy[key] = true;
    state.error = "";
    state.notice = "";
    render();
    const res = await client.runToolAction(toolId, { action, confirm: true });
    delete state.busy[key];
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    const result = res.data || {};
    state.actionResult = { toolId, action, result };
    if (result.ok) {
      state.notice = `${action} completed for ${toolId}.`;
      await load({ preserveMessages: true });
    } else {
      state.notice = `${action} failed for ${toolId} (exit ${result.returncode != null ? result.returncode : "?"}).`;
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
    if (!action) return;
    if (action !== "tool-action") state.confirm = null;
    if (action !== "wsl-tool-action") state.wsl.confirm = null;
    switch (action) {
      case "tools-refresh":
        state.actionResult = null;
        state.confirm = null;
        runSafely(() => load());
        break;
      case "wsl-refresh":
        state.wsl.result = null;
        state.wsl.confirm = null;
        runSafely(() => loadWslDistros());
        break;
      case "wsl-select": {
        const distro = datasetValue(btn, "distro");
        if (distro) runSafely(() => selectWslDistro(distro));
        break;
      }
      case "wsl-tool-action": {
        const distro = datasetValue(btn, "distro");
        const toolId = datasetValue(btn, "toolId");
        const toolAction = datasetValue(btn, "toolAction");
        const key = `${distro}:${toolId}:${toolAction}`;
        if (state.wsl.confirm !== key) {
          state.wsl.confirm = key;
          state.notice = `Click Confirm ${toolAction} to continue for ${toolId} in WSL ${distro}.`;
          render();
          break;
        }
        state.wsl.confirm = null;
        runSafely(() => runWslAction(distro, toolId, toolAction));
        break;
      }
      case "tool-action": {
        const toolId = datasetValue(btn, "toolId");
        const toolAction = datasetValue(btn, "toolAction");
        const key = `${toolId}:${toolAction}`;
        if (state.confirm !== key) {
          state.confirm = key;
          state.notice = `Click Confirm ${toolAction} to continue for ${toolId}.`;
          render();
          break;
        }
        state.confirm = null;
        runSafely(() => runToolAction(toolId, toolAction));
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
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (datasetValue(formEl, "form") === "tools-filter") {
      state.filter = readNamedValue(formEl, "query").trim();
      render();
    }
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
  createToolsPage,
  makeToolsState,
  renderToolsPage,
  renderWslSection,
};
