"use strict";

const els = {
  apps: document.getElementById("apps"),
  summary: document.getElementById("summary"),
  activity: document.getElementById("activityList"),
  engineCommand: document.getElementById("engineCommand"),
  engineDot: document.getElementById("engineDot"),
  engineCount: document.getElementById("engineCount"),
  autoUpdate: document.getElementById("autoUpdate"),
  syncNow: document.getElementById("syncNow"),
  connectEngine: document.getElementById("connectEngine"),
  tokenGate: document.getElementById("tokenGate"),
  permissions: document.getElementById("permissions"),
  permissionList: document.getElementById("permissionList"),
  providerList: document.getElementById("providerList"),
  providerStoreProfile: document.getElementById("providerStoreProfile"),
  providerStoreSecret: document.getElementById("providerStoreSecret"),
  providerStoreConnect: document.getElementById("providerStoreConnect"),
  providerStoreDisconnect: document.getElementById("providerStoreDisconnect"),
  providerStoreStatus: document.getElementById("providerStoreStatus"),
  providerStoreAuth: document.getElementById("providerStoreAuth"),
  providerAccessNote: document.getElementById("providerAccessNote"),
  mainNav: document.getElementById("mainNav"),
  managedProviderTools: document.getElementById("managedProviderTools"),
  providerStoreMessage: document.getElementById("providerStoreMessage"),
  providerProfileForm: document.getElementById("providerProfileForm"),
  managedProviderList: document.getElementById("managedProviderList"),
  providerExport: document.getElementById("providerExport"),
  providerImport: document.getElementById("providerImport"),
  providerFormReset: document.getElementById("providerFormReset"),
  configurationProfileName: document.getElementById("configurationProfileName"),
  configurationProfileSave: document.getElementById("configurationProfileSave"),
  configurationProfileExport: document.getElementById("configurationProfileExport"),
  configurationProfileImport: document.getElementById("configurationProfileImport"),
  configurationProfileList: document.getElementById("configurationProfileList"),
  quickSwitchProvider: document.getElementById("quickSwitchProvider"),
  quickSwitchModel: document.getElementById("quickSwitchModel"),
  quickSwitchModels: document.getElementById("quickSwitchModels"),
  quickSwitchActivate: document.getElementById("quickSwitchActivate"),
  quickSwitchClear: document.getElementById("quickSwitchClear"),
  activeProviderStatus: document.getElementById("activeProviderStatus"),
  usageRefresh: document.getElementById("usageRefresh"),
  usageSummary: document.getElementById("usageSummary"),
  usageProviderBreakdown: document.getElementById("usageProviderBreakdown"),
  routingModeStatus: document.getElementById("routingModeStatus"),
  connectionModeTools: document.getElementById("connectionModeTools"),
  connectionModeDescription: document.getElementById("connectionModeDescription"),
  routingQueuePanel: document.getElementById("routingQueuePanel"),
  routingQueue: document.getElementById("routingQueue"),
  aggregationRosterPanel: document.getElementById("aggregationRosterPanel"),
  aggregationRoster: document.getElementById("aggregationRoster"),
  gatewayUrl: document.getElementById("gatewayUrl"),
  gatewayToken: document.getElementById("gatewayToken"),
  copyGatewayConfig: document.getElementById("copyGatewayConfig"),
  ghStatus: document.getElementById("ghStatus"),
  ghGuide: document.getElementById("ghGuide"),
  ghToken: document.getElementById("ghToken"),
  ghConnect: document.getElementById("ghConnect"),
  ghDetectCli: document.getElementById("ghDetectCli"),
  ghDisconnect: document.getElementById("ghDisconnect"),
  ghOpen: document.getElementById("ghOpen"),
  importUrl: document.getElementById("importUrl"),
  importSkill: document.getElementById("importSkill"),
  importFolder: document.getElementById("importFolder"),
  autoDetect: document.getElementById("autoDetect"),
  detectResult: document.getElementById("detectResult"),
  detectRoots: document.getElementById("detectRoots"),
  scanNow: document.getElementById("scanNow"),
  addDetectFolder: document.getElementById("addDetectFolder"),
  selfCheck: document.getElementById("selfCheck"),
  importResult: document.getElementById("importResult"),
  restoreAll: document.getElementById("restoreAll"),
  uninstall: document.getElementById("uninstall"),
  skillsDir: document.getElementById("skillsDir"),
  autoStart: document.getElementById("autoStart"),
  autoHeal: document.getElementById("autoHeal"),
  enforceAll: document.getElementById("enforceAll"),
  openSkills: document.getElementById("openSkills"),
  platform: document.getElementById("platform"),
  version: document.getElementById("version"),
};

const STATE_LABEL = {
  guarded: "Guarded",
  drift: "Needs fix",
  not_configured: "Ready to connect",
  not_installed: "Not installed",
  unreadable: "Unreadable",
};

let busy = false;
let managedProviders = [];
let configurationProfiles = [];
let activeProvider = null;
let routingConfig = { mode: "routing", queue: [], aggregation: [] };
let providerStoreConnected = false;
let pendingProviderNav = null;

const PROVIDER_NAV = {
  routing: { target: "providerRouting", label: "Provider routing" },
  profiles: { target: "configurationSnapshots", label: "Configuration profiles" },
  usage: { target: "usage", label: "Usage" },
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function shortPath(p, platform) {
  if (!p) return "—";
  const home = platform === "win32" ? /^C:\\Users\\[^\\]+/i : /^\/home\/[^/]+/;
  return p.replace(home, "~");
}

function renderSummary(apps) {
  const guarded = apps.filter((a) => a.state === "guarded").length;
  const drift = apps.filter((a) => a.state === "drift" || a.state === "unreadable").length;
  els.summary.innerHTML = `
    <span class="chip"><span class="dot guarded"></span><strong>${guarded}</strong> guarded</span>
    <span class="chip"><span class="dot drift"></span><strong>${drift}</strong> needing attention</span>
    <span class="chip"><span class="dot grey"></span><strong>${apps.length}</strong> tools tracked</span>
  `;
}

const DRIFT_REASON = {
  mcp_not_first: "dearsoft-skills MCP is not first",
  mcp_or_skills_dir_drift: "MCP order or skills path drifted",
  skills_dir_mismatch: "DEARSOFT_SKILLS_DIR points elsewhere",
  missing_auto_skill_rule: "Auto-skill instruction rule missing",
  vscode_profile_settings_drift: "VS Code profile skill locations missing",
  skills_not_synced: "Skills folder not synced",
};

function renderApps(snapshot) {
  els.apps.innerHTML = snapshot.apps
    .map((app) => {
      const state = app.state;
      const canFix = state === "drift" || state === "unreadable" || state === "not_configured";
      const actions = [];
      if (canFix) actions.push(`<button class="primary" data-fix="${esc(app.id)}">${state === "not_configured" ? "Connect" : "Fix now"}</button>`);
      if (app.backup) actions.push(`<button data-restore="${esc(app.id)}" title="Restore the newest backup">Restore</button>`);
      if (app.exists) actions.push(`<button class="ghost" data-open="${esc(app.id)}" title="Show config file">Open</button>`);
      const statusHint =
        state === "guarded" && app.autoSkillsActive
          ? " · Auto-skills active"
          : state === "drift" && app.driftReason
            ? ` · ${DRIFT_REASON[app.driftReason] || app.driftReason}`
            : "";
      return `
        <article class="card" data-app="${esc(app.id)}">
          <span class="state-dot ${esc(state)}"></span>
          <div class="card-main">
            <div class="card-title">
              <h3>${esc(app.label)}</h3>
              <span class="pill ${esc(state)}">${esc(STATE_LABEL[state] || state)}</span>
            </div>
            <div class="card-sub" title="${esc(app.path)}">${esc(shortPath(app.path, snapshot.platform))}${esc(statusHint)}</div>
          </div>
          <div class="card-actions">${actions.join("")}</div>
        </article>`;
    })
    .join("");
}

function renderActivity(activity) {
  if (!activity || !activity.length) {
    els.activity.innerHTML = '<li class="empty">No activity yet.</li>';
    return;
  }
  els.activity.innerHTML = activity
    .slice(0, 40)
    .map((ev) => {
      const time = new Date(ev.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      const ok = ev.ok !== false && ev.type !== "auto_heal_toggle";
      const verb =
        ev.type === "enforce" ? (ev.ok ? `Guarded ${ev.app}` : `Could not guard ${ev.app}`)
        : ev.type === "rollback" ? (ev.ok ? `Restored ${ev.app}` : `Restore failed for ${ev.app}`)
        : ev.type === "auto_heal" ? (ev.ok ? `Auto-healed ${ev.app}` : `Auto-heal failed for ${ev.app}`)
        : ev.type === "sync" ? (ev.ok ? "Skills updated" : `Update failed (${ev.detail})`)
        : ev.type === "engine_connect" ? `Engine connected · ${ev.detail}`
        : ev.type === "engine_probe" ? (ev.ok ? `Engine ready · ${ev.detail}` : `Engine: ${ev.detail}`)
        : ev.type === "setting" ? ev.detail
        : ev.type === "token_request" ? `${ev.app} requested token permission`
        : ev.type === "token_decision" ? (ev.ok ? `Token permission approved (${ev.app})` : `Token permission denied (${ev.app})`)
        : ev.type === "token_gate" ? `Token gate ${ev.detail}`
        : ev.type === "provider_test" ? (ev.ok ? `Provider working - ${ev.detail}` : `Provider failed - ${ev.detail}`)
        : ev.type === "provider_key" ? ev.detail
        : ev.type === "github" ? `GitHub ${ev.detail}`
        : ev.type === "skill_import" ? (ev.ok ? "Skill imported from URL" : "Skill import failed")
        : ev.type === "github_update" ? (ev.ok === null ? `GitHub: ${ev.detail}` : ev.ok ? `GitHub update: ${ev.detail}` : `GitHub update failed: ${ev.detail}`)
        : ev.type === "auto_detect" ? `Auto-detect: ${ev.detail}`
        : ev.type === "self_check" ? `Self-check: ${ev.detail}`
        : ev.type === "auto_heal_toggle" ? `Auto-heal ${ev.detail}`
        : `${ev.type} ${ev.app || ""}`;
      return `<li class="${ok ? "ok" : "bad"}"><span class="t">${esc(time)}</span><span class="msg">${esc(verb)}</span></li>`;
    })
    .join("");
}

function renderPermissions(permissions) {
  const pending = (permissions && permissions.pending) || [];
  els.permissions.classList.toggle("hidden", !pending.length);
  if (!pending.length) {
    els.permissionList.innerHTML = "";
    return;
  }
  els.permissionList.innerHTML = pending
    .map((p) => `
      <div class="permission-row">
        <div>
          <div class="who">${esc(p.app)} wants to spend tokens</div>
          <div class="why">${esc(p.reason || "No reason given")}</div>
          <div class="meta">${esc(p.id)}${p.est_tokens ? ` · ~${esc(p.est_tokens)} tokens` : ""}</div>
        </div>
        <div class="permission-actions">
          <button class="approve" data-approve="${esc(p.id)}">Approve</button>
          <button class="deny" data-deny="${esc(p.id)}">Deny</button>
        </div>
      </div>`)
    .join("");
}

const PROVIDER_STATE = {};

function renderGithub(state) {
  if (!state) return;
  const source = state.source || {};
  const last = source.last && source.last.at
    ? `last update ${new Date(source.last.at).toLocaleString()} — ${source.last.ok ? "ok" : source.last.detail}`
    : "no update yet";
  const sourceLine = source.repo
    ? `<div class="gh-source">Skills source: <a href="#" data-url="https://github.com/${esc(source.repo)}">${esc(source.repo)}</a> · ${esc(last)}</div>`
    : "";
  const cmds = state.authCommands || {
    install: "sudo apt install gh",
    login: "gh auth login --web -h github.com -s repo,read:org",
    status: "gh auth status",
  };
  els.ghStatus.innerHTML = (state.connected
    ? `Connected as <strong>${esc(state.login)}</strong> · ${state.method === "gh" ? "GitHub CLI" : "token"} · <a href="#" data-url="${esc(state.profileUrl)}">profile</a>`
    : `Not connected. Sign in from Terminal using the command below, or paste a personal access token.`) + sourceLine;

  if (els.ghGuide) {
    const cliBadge = state.ghInstalled
      ? state.ghCliLogin
        ? `<span class="gh-badge ok">gh CLI signed in (${esc(state.ghCliLogin)})</span>`
        : `<span class="gh-badge warn">gh CLI found · sign in via terminal</span>`
      : `<span class="gh-badge warn">gh CLI not installed</span>`;
    els.ghGuide.innerHTML = `
      <div class="gh-guide-head">
        <strong>Terminal GitHub Auth Instructions</strong>
        ${cliBadge}
      </div>
      <div class="gh-guide-steps">
        ${state.ghInstalled ? "" : `
        <div class="gh-cmd-row">
          <span class="gh-cmd-label">1. Install gh CLI</span>
          <code class="gh-cmd-code">${esc(cmds.install)}</code>
          <button class="ghost small" data-copy="${esc(cmds.install)}">Copy</button>
        </div>`}
        <div class="gh-cmd-row">
          <span class="gh-cmd-label">${state.ghInstalled ? "1. Terminal login" : "2. Terminal login"}</span>
          <code class="gh-cmd-code">${esc(cmds.login)}</code>
          <button class="ghost small" data-copy="${esc(cmds.login)}">Copy</button>
        </div>
        <div class="gh-cmd-row">
          <span class="gh-cmd-label">${state.ghInstalled ? "2. Verify status" : "3. Verify status"}</span>
          <code class="gh-cmd-code">${esc(cmds.status)}</code>
          <button class="ghost small" data-copy="${esc(cmds.status)}">Copy</button>
        </div>
      </div>`;
  }
}

function renderProviders(providers) {
  els.providerList.innerHTML = providers
    .map((p) => {
      const state = PROVIDER_STATE[p.id];
      const pill = state
        ? `<span class="pill ${state.ok ? "guarded" : "drift"}">${state.ok ? "Working" : "Check"}</span>`
        : `<span class="pill not_configured">Not tested</span>`;
      const sub = p.kind === "cli" ? "Detected from installed CLI" : p.baseUrl;
      const keyInput = p.kind === "http"
        ? `<input type="password" placeholder="${p.hasKey ? "key saved - enter to replace" : "API key"}" data-keyfor="${esc(p.id)}" />
           <button data-savekey="${esc(p.id)}">Save key</button>`
        : "";
      return `
        <div class="provider-row" data-provider="${esc(p.id)}">
          <div>
            <div class="who">${esc(p.label)} ${pill}</div>
            <div class="meta">${esc(sub)}</div>
          </div>
          <div class="provider-actions">
            ${keyInput}
            <button class="primary" data-ptest="${esc(p.id)}">Test</button>
            <button class="ghost" data-pdocs="${esc(p.id)}">Docs</button>
          </div>
          <div class="provider-result ${state ? (state.ok ? "ok" : "bad") : ""}" data-result="${esc(p.id)}"></div>
        </div>`;
    })
    .join("");
  for (const p of providers) {
    const state = PROVIDER_STATE[p.id];
    const box = els.providerList.querySelector(`[data-result="${p.id}"]`);
    if (box && state) box.textContent = state.text;
  }
}

async function loadProviders() {
  const providers = await window.skillSwitch.providers();
  renderProviders(providers);
}

function providerStoreMessage(message, isError = false) {
  els.providerStoreMessage.textContent = message || "";
  els.providerStoreMessage.className = isError ? "bad" : "ok";
}

function renderManagedProviders(providers) {
  managedProviders = Array.isArray(providers) ? providers : [];
  els.managedProviderList.innerHTML = managedProviders.length ? managedProviders.map((p) => `
    <article class="managed-provider" data-managed-provider="${esc(p.id)}">
      <div class="managed-provider-main">
        <div class="managed-provider-title"><strong>${esc(p.display_name)}</strong>${activeProvider?.id === p.id ? '<span class="pill guarded">Active</span>' : ""}<span class="pill ${p.enabled ? "guarded" : "not_configured"}">${p.enabled ? "Enabled" : "Disabled"}</span></div>
        <div class="managed-provider-meta">${esc(p.base_url)} · ${esc(p.default_model || "No default model")} · ${esc(p.tier)} · priority ${esc(p.priority)}</div>
        <div class="managed-provider-meta">${p.models?.length ? `${p.models.length} saved models` : "Model list not configured"} · ${p.has_api_key ? "API key saved" : "No API key"}</div>
      </div>
      <div class="managed-provider-actions"><button class="ghost" data-profile-test="${esc(p.id)}">Test</button><button class="ghost" data-profile-duplicate="${esc(p.id)}">Duplicate</button><button class="ghost" data-profile-edit="${esc(p.id)}">Edit</button><button class="danger-btn" data-profile-delete="${esc(p.id)}">Delete</button></div>
      <div class="managed-provider-result" data-profile-result="${esc(p.id)}" role="status"></div>
    </article>`).join("") : '<p class="empty">No provider profiles yet. Add one above.</p>';
}

function renderQuickSwitch(providers) {
  const enabled = providers.filter((provider) => provider.enabled);
  const currentSelection = els.quickSwitchProvider.value;
  els.quickSwitchProvider.innerHTML = '<option value="">Choose a provider</option>' + enabled
    .map((provider) => `<option value="${esc(provider.id)}">${esc(provider.display_name)}</option>`).join("");
  const selectedId = enabled.some((provider) => provider.id === activeProvider?.id)
    ? activeProvider.id
    : enabled.some((provider) => provider.id === currentSelection) ? currentSelection : "";
  els.quickSwitchProvider.value = selectedId;
  const selected = enabled.find((provider) => provider.id === selectedId);
  els.quickSwitchModels.innerHTML = (selected?.models || []).map((model) => `<option value="${esc(model)}"></option>`).join("");
  if (activeProvider && selectedId === activeProvider.id) {
    els.quickSwitchModel.value = activeProvider.default_model || "";
    els.activeProviderStatus.textContent = `Active: ${activeProvider.display_name} · ${activeProvider.default_model || "model not set"}`;
  } else if (selected && !els.quickSwitchModel.value) {
    els.quickSwitchModel.value = selected.default_model || "";
    els.activeProviderStatus.textContent = "Choose a model, then switch provider.";
  } else if (!activeProvider) {
    els.activeProviderStatus.textContent = "Automatic fallback is active";
  }
}

function renderProviderUsage(usage) {
  if (!usage || !els.usageSummary) return;
  els.usageSummary.innerHTML = `
    <div class="usage-stat"><strong>${esc(usage.provider_calls_30d ?? 0)}</strong>provider calls · last 30 days</div>
    <div class="usage-stat"><strong>${esc(usage.provider_calls ?? 0)}</strong>provider calls · all time</div>
    <div class="usage-stat"><strong>${esc(usage.zero_token_hits ?? 0)}</strong>zero-token skill matches</div>
    <div class="usage-stat"><strong>${esc(usage.tokens_saved ?? 0)}</strong>estimated tokens saved</div>`;
  els.usageProviderBreakdown.innerHTML = (usage.provider_breakdown || []).length
    ? usage.provider_breakdown.map((item) => `<span class="usage-provider-item">${esc(item.provider_id)}: <strong>${esc(item.requests)}</strong> calls</span>`).join("")
    : '<span class="empty">No provider calls recorded yet.</span>';
}

function renderConfigurationProfiles(profiles) {
  configurationProfiles = Array.isArray(profiles) ? profiles : [];
  els.configurationProfileList.innerHTML = configurationProfiles.length ? configurationProfiles.map((p) => {
    const providerLabel = `${esc(p.provider_count)} provider profile${p.provider_count === 1 ? "" : "s"}`;
    const modeLabel = p.connection_mode ? `${esc(p.connection_mode)} mode · ` : "";
    return `
    <article class="configuration-profile" data-configuration-profile="${esc(p.id)}">
      <div><strong>${esc(p.display_name)}</strong><span class="snapshot-meta">${providerLabel} · ${modeLabel}saved ${new Date(p.updated_at * 1000).toLocaleString()}</span></div>
      <div class="configuration-profile-actions">
        ${p.active ? '<span class="pill guarded">Active</span>' : `<button class="primary" data-config-activate="${esc(p.id)}">Restore setup</button>`}
        <button class="ghost" data-config-delete="${esc(p.id)}">Delete snapshot</button>
      </div>
    </article>`;
  }).join("") : '<p class="empty">No saved configuration snapshots yet.</p>';
}

function renderRoutingConfig(providers) {
  const enabled = providers.filter((provider) => provider.enabled);
  const ids = new Set(enabled.map((provider) => provider.id));
  routingConfig.queue = (routingConfig.queue || []).filter((id) => ids.has(id));
  enabled.forEach((provider) => { if (!routingConfig.queue.includes(provider.id)) routingConfig.queue.push(provider.id); });
  routingConfig.aggregation = (routingConfig.aggregation || []).filter((id) => ids.has(id));
  const descriptions = {
    direct: "Use the selected provider only. No provider failover is attempted.",
    routing: "Try providers in queue order. If one fails, continue to the next eligible provider.",
    aggregation: "Route a selected model to its provider with dearsoft/<provider-id>/<model-id>.",
  };
  const mode = descriptions[routingConfig.mode] ? routingConfig.mode : "routing";
  routingConfig.mode = mode;
  els.gatewayToken.value = routingConfig.gateway_token || "";
  els.routingModeStatus.textContent = mode[0].toUpperCase() + mode.slice(1) + " mode";
  els.connectionModeDescription.textContent = descriptions[mode];
  els.connectionModeTools.querySelectorAll("[data-connection-mode]").forEach((button) => {
    const selected = button.dataset.connectionMode === mode;
    button.setAttribute("aria-selected", String(selected));
    button.classList.toggle("selected", selected);
  });
  els.routingQueuePanel.hidden = mode !== "routing";
  els.aggregationRosterPanel.hidden = mode !== "aggregation";
  els.routingQueue.innerHTML = routingConfig.queue.length ? routingConfig.queue.map((id, index) => {
    const provider = enabled.find((item) => item.id === id);
    if (!provider) return "";
    return '<article class="routing-queue-item"><span class="queue-rank">P' + (index + 1) +
      '</span><div><strong>' + esc(provider.display_name) + '</strong><span>' +
      esc(provider.default_model || "No default model") + " · " + esc(provider.tier) +
      '</span></div><span class="queue-health ' + (provider.has_api_key ? "ready" : "needs-key") + '">' +
      (provider.has_api_key ? "Configured" : "Needs API key") +
      '</span><div class="queue-actions"><button type="button" class="ghost small" data-queue-move="up" data-queue-id="' +
      esc(id) + '" aria-label="Move provider up" ' + (index === 0 ? "disabled" : "") +
      '>↑</button><button type="button" class="ghost small" data-queue-move="down" data-queue-id="' +
      esc(id) + '" aria-label="Move provider down" ' + (index === routingConfig.queue.length - 1 ? "disabled" : "") +
      '>↓</button></div></article>';
  }).join("") : '<p class="empty">Add and enable a provider profile to build the failover queue.</p>';
  els.aggregationRoster.innerHTML = enabled.length ? enabled.map((provider) =>
    '<label class="aggregation-provider"><input type="checkbox" data-aggregation-provider="' + esc(provider.id) + '" ' +
    (routingConfig.aggregation.includes(provider.id) ? "checked" : "") + ' /><span><strong>' +
    esc(provider.display_name) + '</strong><small>' +
    ((provider.models || []).map(esc).join(", ") || "No models configured") + '</small></span></label>'
  ).join("") : '<p class="empty">Add an enabled provider profile to aggregate its models.</p>';
}

async function persistRoutingConfig() {
  const result = await window.skillSwitch.saveRoutingConfig(routingConfig);
  if (!result.ok) {
    providerStoreMessage("Could not save connection mode: " + result.error, true);
    return false;
  }
  routingConfig = result.data;
  await loadManagedProviders();
  providerStoreMessage("Connection mode and provider order saved.");
  return true;
}

async function loadManagedProviders() {
  const result = await window.skillSwitch.providerProfiles();
  if (!result.ok) {
    if (result.error === "not_connected") setProviderStoreConnected(false);
    else if (result.error === "invalid or expired session") setProviderStoreConnected(false, "Session expired. Connect again.");
    else providerStoreMessage(`Could not load profiles: ${result.error}`, true);
    return;
  }
  setProviderStoreConnected(true);
  const [activeResult, usageResult, routingResult] = await Promise.all([
    window.skillSwitch.activeProvider(),
    window.skillSwitch.providerUsage(),
    window.skillSwitch.routingConfig(),
  ]);
  activeProvider = activeResult.ok ? activeResult.data : null;
  if (routingResult.ok) routingConfig = routingResult.data;
  renderManagedProviders(result.data);
  renderQuickSwitch(result.data);
  renderRoutingConfig(result.data);
  if (usageResult.ok) renderProviderUsage(usageResult.data);
  const snapshots = await window.skillSwitch.configurationProfiles();
  if (snapshots.ok) renderConfigurationProfiles(snapshots.data);
  else providerStoreMessage(`Could not load configuration snapshots: ${snapshots.error}`, true);
}

els.connectionModeTools.addEventListener("click", async (event) => {
  const modeButton = event.target.closest("[data-connection-mode]");
  if (modeButton) {
    const nextMode = modeButton.dataset.connectionMode;
    if (nextMode === "aggregation" && !(routingConfig.aggregation || []).length) {
      const enabledIds = managedProviders.filter((provider) => provider.enabled).map((provider) => provider.id);
      if (!enabledIds.length) {
        providerStoreMessage("Add and enable a provider profile before using Aggregation mode.", true);
        return;
      }
      routingConfig.aggregation = enabledIds;
    }
    routingConfig.mode = nextMode;
    await persistRoutingConfig();
    return;
  }
  const moveButton = event.target.closest("[data-queue-move]");
  if (!moveButton) return;
  const index = routingConfig.queue.indexOf(moveButton.dataset.queueId);
  const next = index + (moveButton.dataset.queueMove === "up" ? -1 : 1);
  if (index < 0 || next < 0 || next >= routingConfig.queue.length) return;
  [routingConfig.queue[index], routingConfig.queue[next]] = [routingConfig.queue[next], routingConfig.queue[index]];
  await persistRoutingConfig();
});

els.connectionModeTools.addEventListener("change", async (event) => {
  const checkbox = event.target.closest("[data-aggregation-provider]");
  if (!checkbox) return;
  const id = checkbox.dataset.aggregationProvider;
  const updated = checkbox.checked
    ? [...new Set([...routingConfig.aggregation, id])]
    : routingConfig.aggregation.filter((item) => item !== id);
  if (routingConfig.mode === "aggregation" && !updated.length) {
    checkbox.checked = true;
    providerStoreMessage("Aggregation needs at least one provider.", true);
    return;
  }
  routingConfig.aggregation = updated;
  await persistRoutingConfig();
});

els.copyGatewayConfig.addEventListener("click", async () => {
  const text = "OPENAI_BASE_URL=" + els.gatewayUrl.value + "\nOPENAI_API_KEY=" + els.gatewayToken.value +
    "\nANTHROPIC_BASE_URL=" + els.gatewayUrl.value + "\nANTHROPIC_AUTH_TOKEN=" + els.gatewayToken.value;
  const copied = await window.skillSwitch.copyText(text);
  providerStoreMessage(copied ? "Gateway URL and access key copied." : "Could not copy gateway settings.", !copied);
});

function setProviderStoreConnected(connected, message) {
  providerStoreConnected = Boolean(connected);
  els.managedProviderTools.hidden = !providerStoreConnected;
  if (!providerStoreConnected) els.gatewayToken.value = "";
  els.providerAccessNote.hidden = providerStoreConnected;
  if (!providerStoreConnected) {
    els.providerAccessNote.textContent = "Connect the local profile above to open Provider routing, Configuration profiles, and Usage.";
  }
  els.providerStoreDisconnect.hidden = !providerStoreConnected;
  els.providerStoreConnect.disabled = providerStoreConnected;
  els.providerStoreStatus.textContent = message || (providerStoreConnected ? "Connected to the local provider store" : "Not connected");
  els.providerStoreStatus.className = `store-status ${providerStoreConnected ? "connected" : ""}`;
  if (els.mainNav) {
    els.mainNav.querySelectorAll("[data-provider-nav]").forEach((link) => {
      link.classList.toggle("locked", !providerStoreConnected);
      if (providerStoreConnected) link.removeAttribute("aria-disabled");
      else link.setAttribute("aria-disabled", "true");
    });
  }
}

function prefersReducedMotion() {
  return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}

function scrollToElement(element) {
  if (!element) return;
  element.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
}

function setActiveNav(view) {
  if (!els.mainNav) return;
  els.mainNav.querySelectorAll("a").forEach((link) => {
    const active = link.dataset.nav === view || link.dataset.providerNav === view;
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

function showProviderSection(view, updateHash = true) {
  const targetInfo = PROVIDER_NAV[view];
  if (!targetInfo) return false;
  if (!providerStoreConnected) {
    pendingProviderNav = view;
    els.providerAccessNote.hidden = false;
    els.providerAccessNote.textContent = `Connect the local profile above to open ${targetInfo.label}.`;
    setActiveNav(view);
    scrollToElement(els.providerStoreAuth);
    if (els.providerStoreSecret) els.providerStoreSecret.focus({ preventScroll: true });
    return false;
  }
  const target = document.getElementById(targetInfo.target);
  if (!target) return false;
  if (updateHash) history.replaceState(null, "", `#${targetInfo.target}`);
  setActiveNav(view);
  scrollToElement(target);
  return true;
}

function applyInitialNav() {
  const hash = window.location.hash.replace(/^#/, "");
  if (!hash) return;
  const match = Object.entries(PROVIDER_NAV).find(([, info]) => info.target === hash);
  if (match) {
    showProviderSection(match[0], false);
  } else if (hash === "dashboard") {
    setActiveNav("dashboard");
  }
}

function resetProviderForm() {
  els.providerProfileForm.reset();
  els.providerProfileForm.elements.editing_id.value = "";
  els.providerProfileForm.elements.idInput.readOnly = false;
  els.providerProfileForm.elements.enabled.checked = true;
  els.providerProfileForm.elements.priority.value = "100";
}

function describeTest(res) {
  if (res.ok && res.version) return `Working - v${res.version} at ${res.command} (${res.latencyMs} ms)`;
  if (res.ok && res.models != null) return `Working - HTTP ${res.status}, ${res.models} models, ${res.latencyMs} ms`;
  if (res.ok) return `Working - HTTP ${res.status}, ${res.latencyMs} ms`;
  if (res.error === "auth_required") return `Reachable, but needs a valid API key (HTTP ${res.status})`;
  if (res.error === "not_installed") return "CLI not found on PATH";
  return `Failed - ${res.error || "unknown"}`;
}

function render(snapshot) {
  renderSummary(snapshot.apps);
  renderApps(snapshot);
  renderActivity(snapshot.activity || []);
  const eng = snapshot.engine;
  els.engineCommand.textContent = shortPath(eng.command, snapshot.platform) || "not found";
  els.engineCommand.style.color = eng.connected ? "" : "var(--red)";
  els.engineDot.className = `dot ${eng.connected ? "guarded" : "red"}`;
  const sourceLabel = eng.source === "bundled" ? "Bundled engine" : eng.source === "custom" ? "Custom engine" : eng.source === "system" ? "System engine" : "";
  els.engineCount.textContent = eng.connected
    ? `${Number(eng.skillsCount).toLocaleString()} skills${sourceLabel ? ` · ${sourceLabel}` : ""}`
    : eng.error
      ? `(${eng.error})`
      : "";
  els.connectEngine.textContent = eng.connected ? "Change engine" : "Connect engine";
  els.skillsDir.textContent = shortPath(eng.skillsDir, snapshot.platform);
  if (els.autoStart) els.autoStart.checked = Boolean(snapshot.autoStart);
  els.autoHeal.checked = Boolean(snapshot.autoHeal);
  els.autoUpdate.checked = Boolean(snapshot.autoUpdate);
  els.tokenGate.checked = Boolean(snapshot.permissions && snapshot.permissions.enabled);
  const detect = snapshot.autoDetect || {};
  els.autoDetect.checked = detect.on !== false;
  if (Array.isArray(detect.roots) && detect.roots.length) {
    els.detectRoots.textContent = `Watches ${detect.roots.map((r) => shortPath(r, snapshot.platform)).join(", ")}`;
  }
  if (detect.last && detect.last.detail) {
    els.detectResult.textContent = detect.last.detail;
    els.detectResult.className = `detect-result ${detect.last.ok === false ? "bad" : ""}`;
  }
  if (snapshot.selfCheck && snapshot.selfCheck.detail) {
    els.selfCheck.title = snapshot.selfCheck.detail;
    els.selfCheck.classList.toggle("ok", Boolean(snapshot.selfCheck.ok));
  }
  renderPermissions(snapshot.permissions);
  els.platform.textContent = `${snapshot.platform} · ${navigator.userAgent.includes("Windows") ? "Windows 11 build" : "Ubuntu build"}`;
}

async function refresh() {
  const snapshot = await window.skillSwitch.snapshot();
  render(snapshot);
  return snapshot;
}

function setBusy(on) {
  busy = on;
  document.body.classList.toggle("busy", on);
  els.enforceAll.disabled = on;
}

async function runFix(appId) {
  setBusy(true);
  try {
    await window.skillSwitch.enforce(appId);
    await refresh();
  } finally {
    setBusy(false);
  }
}

document.addEventListener("click", async (event) => {
  const anchor = event.target.closest("a[data-url]");
  if (anchor) {
    event.preventDefault();
    window.skillSwitch.openUrl(anchor.dataset.url);
    return;
  }
  const target = event.target.closest("button");
  if (!target || busy) return;
  const { fix, restore, open, approve, deny, ptest, pdocs, savekey, copy, profileTest, profileEdit, profileDuplicate, profileDelete, configActivate, configDelete } = target.dataset;
  if (copy) {
    await window.skillSwitch.copyText(copy);
    const previous = target.textContent;
    target.textContent = "Copied";
    setTimeout(() => { target.textContent = previous; }, 1200);
    return;
  }
  if (profileTest) {
    target.disabled = true;
    const result = await window.skillSwitch.testProviderProfile(profileTest);
    const detail = result.ok
      ? `${result.data.status}${result.data.latency_ms != null ? ` · ${result.data.latency_ms} ms` : ""}${result.data.models?.length ? ` · ${result.data.models.length} discovered models${result.data.models_saved ? ` · ${result.data.models_saved} saved` : ""}` : ""}${result.data.code ? ` · HTTP ${result.data.code}` : ""}`
      : result.error;
    const box = els.managedProviderList.querySelector(`[data-profile-result="${profileTest}"]`);
    if (box) {
      box.textContent = detail || "Connection test failed";
      box.className = `managed-provider-result ${result.ok && result.data.status === "ready" ? "ok" : "bad"}`;
    }
    target.disabled = false;
    if (result.ok && result.data.models_saved) await loadManagedProviders();
    return;
  }
  if (profileEdit) {
    const provider = managedProviders.find((item) => item.id === profileEdit);
    if (!provider) return;
    const form = els.providerProfileForm.elements;
    form.editing_id.value = provider.id;
    form.idInput.value = provider.id;
    form.idInput.readOnly = true;
    form.display_name.value = provider.display_name;
    form.base_url.value = provider.base_url;
    form.protocol.value = provider.protocol;
    form.tier.value = provider.tier;
    form.default_model.value = provider.default_model || "";
    form.models.value = (provider.models || []).join(", ");
    form.enabled_apps.value = (provider.enabled_apps || []).join(", ");
    form.api_key.value = "";
    form.daily_budget_usd.value = provider.daily_budget_usd ?? 0;
    form.monthly_budget_usd.value = provider.monthly_budget_usd ?? 0;
    form.priority.value = provider.priority ?? 100;
    form.enabled.checked = Boolean(provider.enabled);
    els.providerProfileForm.scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  if (profileDuplicate) {
    const provider = managedProviders.find((item) => item.id === profileDuplicate);
    if (!provider) return;
    const id = `${provider.id.slice(0, 45)}-copy-${Date.now().toString(36)}`;
    const profile = {
      id,
      display_name: `${provider.display_name} copy`.slice(0, 100),
      protocol: provider.protocol,
      tier: provider.tier,
      base_url: provider.base_url,
      default_model: provider.default_model,
      models: provider.models || [],
      enabled_apps: provider.enabled_apps || [],
      timeout_seconds: provider.timeout_seconds,
      daily_budget_usd: provider.daily_budget_usd,
      monthly_budget_usd: provider.monthly_budget_usd,
      priority: provider.priority,
      enabled: provider.enabled,
    };
    const result = await window.skillSwitch.saveProviderProfile(profile);
    if (!result.ok) providerStoreMessage(`Could not duplicate profile: ${result.error}`, true);
    else {
      providerStoreMessage("Profile duplicated without copying its API key. Enter a key on the copy if needed.");
      await loadManagedProviders();
    }
    return;
  }
  if (profileDelete) {
    const provider = managedProviders.find((item) => item.id === profileDelete);
    if (!provider || !window.confirm(`Delete provider profile “${provider.display_name}” and its saved API key?`)) return;
    const result = await window.skillSwitch.deleteProviderProfile(profileDelete);
    if (!result.ok) providerStoreMessage(`Could not delete profile: ${result.error}`, true);
    else {
      providerStoreMessage("Provider profile deleted.");
      await loadManagedProviders();
    }
    return;
  }
  if (configActivate) {
    const snapshot = configurationProfiles.find((item) => item.id === configActivate);
    if (!snapshot || !window.confirm(`Restore “${snapshot.display_name}”? This switches the enabled provider and model set.`)) return;
    target.disabled = true;
    const result = await window.skillSwitch.activateConfigurationProfile(configActivate);
    if (!result.ok) providerStoreMessage(`Could not restore snapshot: ${result.error}`, true);
    else {
      providerStoreMessage(`Restored “${snapshot.display_name}”.`);
      await loadManagedProviders();
    }
    return;
  }
  if (configDelete) {
    const snapshot = configurationProfiles.find((item) => item.id === configDelete);
    if (!snapshot || !window.confirm(`Delete the “${snapshot.display_name}” snapshot? Current provider settings will stay as they are.`)) return;
    const result = await window.skillSwitch.deleteConfigurationProfile(configDelete);
    if (!result.ok) providerStoreMessage(`Could not delete snapshot: ${result.error}`, true);
    else {
      providerStoreMessage("Configuration snapshot deleted.");
      await loadManagedProviders();
    }
    return;
  }
  if (ptest) {
    const input = els.providerList.querySelector(`[data-keyfor="${ptest}"]`);
    target.disabled = true;
    const res = await window.skillSwitch.testProvider(ptest, input ? input.value : undefined);
    PROVIDER_STATE[ptest] = { ok: Boolean(res.ok), text: describeTest(res) };
    const box = els.providerList.querySelector(`[data-result="${ptest}"]`);
    if (box) {
      box.textContent = PROVIDER_STATE[ptest].text;
      box.className = `provider-result ${res.ok ? "ok" : "bad"}`;
    }
    target.disabled = false;
    await refresh();
    return;
  }
  if (pdocs) return window.skillSwitch.openProvider(pdocs);
  if (savekey) {
    const input = els.providerList.querySelector(`[data-keyfor="${savekey}"]`);
    if (!input || !input.value.trim()) return;
    const result = await window.skillSwitch.setProviderKey(savekey, input.value.trim());
    input.value = "";
    if (!result.ok) {
      const box = els.providerList.querySelector(`[data-result="${savekey}"]`);
      if (box) {
        box.textContent = result.error === "secure_storage_unavailable"
          ? "OS secure storage is unavailable. The key was not saved."
          : `Key was not saved: ${result.error}`;
        box.className = "provider-result bad";
      }
      return;
    }
    await loadProviders();
    return;
  }
  if (approve || deny) {
    setBusy(true);
    try {
      const snapshot = await window.skillSwitch.decideToken(approve || deny, Boolean(approve));
      render(snapshot);
    } finally {
      setBusy(false);
    }
    return;
  }
  if (fix) return runFix(fix);
  if (restore) {
    setBusy(true);
    try {
      await window.skillSwitch.rollback(restore);
      await refresh();
    } finally {
      setBusy(false);
    }
  }
  if (open) window.skillSwitch.openConfig(open);
});

if (els.mainNav) {
  els.mainNav.addEventListener("click", (event) => {
    const link = event.target.closest("a");
    if (!link) return;
    if (link.dataset.providerNav) {
      event.preventDefault();
      showProviderSection(link.dataset.providerNav);
      return;
    }
    if (link.dataset.nav === "dashboard") {
      event.preventDefault();
      pendingProviderNav = null;
      history.replaceState(null, "", "#dashboard");
      setActiveNav("dashboard");
      scrollToElement(document.getElementById("dashboard"));
    }
  });
}

els.providerStoreConnect.addEventListener("click", async () => {
  els.providerStoreConnect.disabled = true;
  els.providerStoreStatus.textContent = "Connecting…";
  const result = await window.skillSwitch.providerStoreLogin(els.providerStoreProfile.value, els.providerStoreSecret.value);
  els.providerStoreSecret.value = "";
  if (!result.ok) {
    setProviderStoreConnected(false, `Could not connect: ${result.error}`);
    els.providerStoreConnect.disabled = false;
    return;
  }
  setProviderStoreConnected(true, `Connected as ${result.profile}`);
  providerStoreMessage("");
  await loadManagedProviders();
  if (pendingProviderNav) {
    const view = pendingProviderNav;
    pendingProviderNav = null;
    showProviderSection(view);
  }
});

els.providerStoreDisconnect.addEventListener("click", async () => {
  await window.skillSwitch.providerStoreLogout();
  pendingProviderNav = null;
  activeProvider = null;
  renderManagedProviders([]);
  renderConfigurationProfiles([]);
  renderQuickSwitch([]);
  setProviderStoreConnected(false);
});

els.quickSwitchProvider.addEventListener("change", () => {
  const provider = managedProviders.find((item) => item.id === els.quickSwitchProvider.value);
  els.quickSwitchModels.innerHTML = (provider?.models || []).map((model) => `<option value="${esc(model)}"></option>`).join("");
  els.quickSwitchModel.value = provider?.default_model || "";
});

els.quickSwitchActivate.addEventListener("click", async () => {
  const providerId = els.quickSwitchProvider.value;
  const provider = managedProviders.find((item) => item.id === providerId);
  const model = els.quickSwitchModel.value.trim() || provider?.default_model || "";
  if (!providerId || !model) {
    providerStoreMessage("Choose a provider and model before switching.", true);
    return;
  }
  els.quickSwitchActivate.disabled = true;
  try {
    const result = await window.skillSwitch.activateProvider(providerId, model);
    if (!result.ok) providerStoreMessage(`Provider switch failed: ${result.error}`, true);
    else {
      providerStoreMessage(`Active provider: ${provider.display_name} · ${model}`);
      await loadManagedProviders();
    }
  } finally {
    els.quickSwitchActivate.disabled = false;
  }
});

els.quickSwitchClear.addEventListener("click", async () => {
  const result = await window.skillSwitch.clearActiveProvider();
  if (!result.ok) providerStoreMessage(`Could not return to automatic fallback: ${result.error}`, true);
  else {
    providerStoreMessage("Automatic provider fallback is active.");
    activeProvider = null;
    await loadManagedProviders();
  }
});

els.usageRefresh.addEventListener("click", async () => {
  els.usageRefresh.disabled = true;
  const result = await window.skillSwitch.providerUsage();
  if (result.ok) renderProviderUsage(result.data);
  else providerStoreMessage(`Could not refresh usage: ${result.error}`, true);
  els.usageRefresh.disabled = false;
});

els.configurationProfileSave.addEventListener("click", async () => {
  const name = els.configurationProfileName.value.trim();
  if (!name) {
    providerStoreMessage("Enter a name for this configuration snapshot.", true);
    els.configurationProfileName.focus();
    return;
  }
  els.configurationProfileSave.disabled = true;
  const result = await window.skillSwitch.createConfigurationProfile(name);
  els.configurationProfileSave.disabled = false;
  if (!result.ok) providerStoreMessage(`Could not save snapshot: ${result.error}`, true);
  else {
    els.configurationProfileName.value = "";
    providerStoreMessage(`Saved “${name}”.`);
    await loadManagedProviders();
  }
});

els.configurationProfileExport.addEventListener("click", async () => {
  const result = await window.skillSwitch.exportConfigurationProfiles();
  if (result.ok) providerStoreMessage(`Exported configuration snapshots to ${shortPath(result.filePath)}. No API keys were included.`);
  else if (result.error !== "canceled") providerStoreMessage(`Export failed: ${result.error}`, true);
});

els.configurationProfileImport.addEventListener("click", async () => {
  const result = await window.skillSwitch.importConfigurationProfiles();
  if (result.ok) {
    providerStoreMessage(`Imported ${result.data.imported} configuration snapshots. Credentials were not included.`);
    await loadManagedProviders();
  } else if (result.error !== "canceled") providerStoreMessage(`Import failed: ${result.error}`, true);
});

els.providerProfileForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = els.providerProfileForm.elements;
  const profile = {
    id: form.idInput.value.trim(),
    display_name: form.display_name.value.trim(),
    base_url: form.base_url.value.trim(),
    protocol: form.protocol.value,
    tier: form.tier.value,
    default_model: form.default_model.value.trim() || null,
    models: form.models.value.split(",").map((value) => value.trim()).filter(Boolean),
    enabled_apps: form.enabled_apps.value.split(",").map((value) => value.trim()).filter(Boolean),
    daily_budget_usd: Number(form.daily_budget_usd.value),
    monthly_budget_usd: Number(form.monthly_budget_usd.value),
    priority: Number(form.priority.value),
    enabled: form.enabled.checked,
  };
  const apiKey = form.api_key.value.trim();
  if (apiKey) profile.api_key = apiKey;
  const save = els.providerProfileForm.querySelector('[type="submit"]');
  save.disabled = true;
  providerStoreMessage("Saving provider profile…");
  try {
    const result = await window.skillSwitch.saveProviderProfile(profile);
    form.api_key.value = "";
    if (!result.ok) {
      providerStoreMessage(`Could not save profile: ${result.error}`, true);
      return;
    }
    providerStoreMessage("Provider profile saved.");
    resetProviderForm();
    await loadManagedProviders();
  } finally {
    save.disabled = false;
  }
});

els.providerFormReset.addEventListener("click", resetProviderForm);

els.providerExport.addEventListener("click", async () => {
  const result = await window.skillSwitch.exportProviderProfiles();
  if (result.ok) providerStoreMessage(`Exported profiles to ${shortPath(result.filePath)}`);
  else if (result.error !== "canceled") providerStoreMessage(`Export failed: ${result.error}`, true);
});

els.providerImport.addEventListener("click", async () => {
  const result = await window.skillSwitch.importProviderProfiles();
  if (result.ok) {
    providerStoreMessage(`Imported ${result.data.imported} provider profiles. API keys were not included in the file.`);
    await loadManagedProviders();
  } else if (result.error !== "canceled") providerStoreMessage(`Import failed: ${result.error}`, true);
});

els.enforceAll.addEventListener("click", async () => {
  setBusy(true);
  try {
    await window.skillSwitch.enforce(null);
    await refresh();
  } finally {
    setBusy(false);
  }
});

els.autoDetect.addEventListener("change", async () => {
  await window.skillSwitch.setAutoDetect(els.autoDetect.checked);
  els.detectResult.textContent = els.autoDetect.checked ? "watching for new skills" : "auto-detect off";
  els.detectResult.className = "detect-result";
});

els.scanNow.addEventListener("click", async () => {
  els.scanNow.disabled = true;
  els.detectResult.textContent = "scanning…";
  try {
    const res = await window.skillSwitch.detectNow();
    els.detectResult.textContent = res.detail || "done";
    els.detectResult.className = `detect-result ${res.ok === false ? "bad" : ""}`;
    await refresh();
  } finally {
    els.scanNow.disabled = false;
  }
});

els.addDetectFolder.addEventListener("click", async () => {
  els.addDetectFolder.disabled = true;
  try {
    const res = await window.skillSwitch.addDetectFolder();
    if (res && !res.canceled) {
      els.detectResult.textContent = res.detail || "folder added";
      els.detectResult.className = `detect-result ${res.ok === false ? "bad" : ""}`;
      await refresh();
    }
  } finally {
    els.addDetectFolder.disabled = false;
  }
});

els.selfCheck.addEventListener("click", async () => {
  els.selfCheck.disabled = true;
  els.detectResult.textContent = "checking for blockers…";
  try {
    const res = await window.skillSwitch.selfCheck();
    els.detectResult.textContent = res.detail || "done";
    els.detectResult.className = `detect-result ${res.ok === false ? "bad" : ""}`;
    els.selfCheck.title = res.detail || "";
    await refresh();
  } finally {
    els.selfCheck.disabled = false;
  }
});

if (els.autoStart) {
  els.autoStart.addEventListener("change", async () => {
    const snapshot = await window.skillSwitch.setAutoStart(els.autoStart.checked);
    render(snapshot);
  });
}

els.autoHeal.addEventListener("change", async () => {
  const snapshot = await window.skillSwitch.setAutoHeal(els.autoHeal.checked);
  render(snapshot);
});

els.openSkills.addEventListener("click", () => window.skillSwitch.openSkillsDir());

els.tokenGate.addEventListener("change", async () => {
  const snapshot = await window.skillSwitch.setTokenGate(els.tokenGate.checked);
  render(snapshot);
});

els.autoUpdate.addEventListener("change", async () => {
  const snapshot = await window.skillSwitch.setAutoUpdate(els.autoUpdate.checked);
  render(snapshot);
});

els.restoreAll.addEventListener("click", async () => {
  if (!window.confirm("Restore every AI config from its newest SkillSwitch backup?")) return;
  setBusy(true);
  try {
    const results = await window.skillSwitch.restoreAll();
    const done = results.filter((r) => r.ok).length;
    window.alert(`Restored ${done} of ${results.length} tools.`);
    await refresh();
  } finally {
    setBusy(false);
  }
});

els.uninstall.addEventListener("click", async () => {
  if (!window.confirm("Restore configs and uninstall DearSoft Skill Switch?")) return;
  const res = await window.skillSwitch.uninstall();
  if (res.ok) return;
  window.alert(`Uninstall manually:\n\n${res.detail}\n\nTip: run "Restore all configs" first so your AI tools keep their original settings.`);
});

els.syncNow.addEventListener("click", async () => {
  setBusy(true);
  els.syncNow.textContent = "Updating…";
  try {
    const res = await window.skillSwitch.updateSkills();
    els.importResult.textContent = res.ok ? res.detail : `Update failed: ${res.detail}`;
    els.importResult.className = `import-result ${res.ok ? "ok" : "bad"}`;
    const state = await window.skillSwitch.githubState();
    renderGithub(state);
    await refresh();
  } finally {
    els.syncNow.textContent = "Update from GitHub";
    setBusy(false);
  }
});

els.connectEngine.addEventListener("click", async () => {
  const res = await window.skillSwitch.connectEngine();
  if (res && res.ok) await refresh();
  else if (res && !res.canceled) {
    els.engineCount.textContent = `(${res.error || "not a skills engine"})`;
  }
});

window.skillSwitch.onEvent(() => refresh());
window.skillSwitch.onPermission(() => refresh());
window.skillSwitch.version().then((v) => (els.version.textContent = `v${v}`));
els.ghConnect.addEventListener("click", async () => {
  const res = await window.skillSwitch.githubConnect(els.ghToken.value);
  if (!res.ok) {
    els.ghStatus.textContent = `Could not connect: ${res.detail || "unknown error"}`;
    return;
  }
  els.ghToken.value = "";
  renderGithub(await window.skillSwitch.githubState());
});

els.ghDetectCli.addEventListener("click", async () => {
  const res = await window.skillSwitch.githubConnect("");
  if (!res.ok) {
    els.ghStatus.textContent = `CLI check: ${res.detail || "not signed in"}`;
    return;
  }
  renderGithub(await window.skillSwitch.githubState());
});

els.ghDisconnect.addEventListener("click", async () => {
  await window.skillSwitch.githubDisconnect();
  renderGithub(await window.skillSwitch.githubState());
});

els.ghOpen.addEventListener("click", () => window.skillSwitch.openUrl("https://github.com/dearsoft-bd"));

els.importFolder.addEventListener("click", async () => {
  els.importFolder.disabled = true;
  try {
    const res = await window.skillSwitch.importFolder();
    if (res && !res.canceled) {
      els.importResult.textContent = res.ok ? `Imported. ${res.detail}` : `Failed: ${res.detail}`;
      els.importResult.className = `import-result ${res.ok ? "ok" : "bad"}`;
      if (res.ok) await refresh();
    }
  } finally {
    els.importFolder.disabled = false;
  }
});

els.importSkill.addEventListener("click", async () => {
  const url = els.importUrl.value.trim();
  if (!url) return;
  els.importSkill.disabled = true;
  els.importResult.textContent = "Importing…";
  els.importResult.className = "import-result";
  try {
    const res = await window.skillSwitch.importSkill(url);
    els.importResult.textContent = res.ok ? `Imported. ${res.detail}` : `Failed: ${res.detail}`;
    els.importResult.className = `import-result ${res.ok ? "ok" : "bad"}`;
    if (res.ok) {
      els.importUrl.value = "";
      await refresh();
    }
  } finally {
    els.importSkill.disabled = false;
  }
});

loadProviders().catch(() => {});
window.skillSwitch.providerStoreStatus().then(async ({ connected }) => {
  setProviderStoreConnected(connected);
  if (connected) await loadManagedProviders();
  applyInitialNav();
}).catch(() => {
  setProviderStoreConnected(false);
  applyInitialNav();
});
window.skillSwitch.githubState().then(renderGithub).catch(() => {});
refresh().catch((error) => {
  els.apps.innerHTML = `<p style="color:#fca5a5">Could not read state: ${esc(error.message)}</p>`;
});
