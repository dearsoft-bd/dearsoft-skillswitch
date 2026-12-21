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
  gateMeta: document.getElementById("gateMeta"),
  gateDot: document.getElementById("gateDot"),
  gateStatusText: document.getElementById("gateStatusText"),
  gateSaveFix: document.getElementById("gateSaveFix"),
  gateTestAll: document.getElementById("gateTestAll"),
  gatePresetApi: document.getElementById("gatePresetApi"),
  gatePresetLocal: document.getElementById("gatePresetLocal"),
  gateToggleEdit: document.getElementById("gateToggleEdit"),
  gateOpenUi: document.getElementById("gateOpenUi"),
  gateConfigPanel: document.getElementById("gateConfigPanel"),
  gatePrimUrl: document.getElementById("gatePrimUrl"),
  gatePrimKey: document.getElementById("gatePrimKey"),
  gatePrimModel: document.getElementById("gatePrimModel"),
  gateFbEn: document.getElementById("gateFbEn"),
  gateFbUrl: document.getElementById("gateFbUrl"),
  gateFbKey: document.getElementById("gateFbKey"),
  gateFbModel: document.getElementById("gateFbModel"),
  pgEn: document.getElementById("pgEn"),
  pgName: document.getElementById("pgName"),
  pgMsg: document.getElementById("pgMsg"),
  pcEn: document.getElementById("pcEn"),
  pcName: document.getElementById("pcName"),
  pcMsg: document.getElementById("pcMsg"),
  paEn: document.getElementById("paEn"),
  paName: document.getElementById("paName"),
  paMsg: document.getElementById("paMsg"),
  gateResult: document.getElementById("gateResult"),
};

const STATE_LABEL = {
  guarded: "Guarded",
  drift: "Needs fix",
  not_configured: "Ready to connect",
  not_installed: "Not installed",
  unreadable: "Unreadable",
};

let busy = false;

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
  const { fix, restore, open, approve, deny, ptest, pdocs, savekey, copy } = target.dataset;
  if (copy) {
    await window.skillSwitch.copyText(copy);
    const prev = target.textContent;
    target.textContent = "Copied";
    setTimeout(() => { target.textContent = prev; }, 1200);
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
    await window.skillSwitch.setProviderKey(savekey, input.value.trim());
    input.value = "";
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
  if (!window.confirm("Restore configs and uninstall DearSoft SkillSwitch?")) return;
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
window.skillSwitch.githubState().then(renderGithub).catch(() => {});

let gateLoadedInputs = false;
function renderGate(st) {
  if (!st || !els.gateStatusText) return;
  const c = st.config || {};
  const h = st.health;
  if (!gateLoadedInputs) {
    els.gatePrimUrl.value = c.upstream_base_url || "";
    els.gatePrimKey.value = c.upstream_api_key || "";
    els.gatePrimModel.value = c.default_model || "";
    els.gateFbEn.checked = c.fallback_enabled !== false;
    els.gateFbUrl.value = c.fallback_base_url || "";
    els.gateFbKey.value = c.fallback_api_key || "";
    els.gateFbModel.value = c.fallback_model || "";
    const ps = c.personas || {};
    const pg = ps.gemini || {}, pc = ps.codex || {}, pa = ps.claude || {};
    els.pgEn.checked = pg.enabled !== false;
    els.pgName.value = pg.agent_name || "DearSoft Gemini";
    els.pgMsg.value = pg.welcome_message || "";
    els.pcEn.checked = pc.enabled !== false;
    els.pcName.value = pc.agent_name || "DearSoft Codex";
    els.pcMsg.value = pc.welcome_message || "";
    els.paEn.checked = pa.enabled !== false;
    els.paName.value = pa.agent_name || "DearSoft Claude";
    els.paMsg.value = pa.welcome_message || "";
    gateLoadedInputs = true;
  }
  if (!h) {
    els.gateDot.className = "dot drift";
    els.gateStatusText.textContent = "Offline — click Save & Fix All to start";
    els.gateMeta.textContent = "127.0.0.1:" + (c.port || 8088);
  } else if (h.active_target === "fallback") {
    els.gateDot.className = "dot drift";
    els.gateStatusText.textContent = `Fallback Active -> ${h.fallback_upstream} (${h.fallback_model})`;
    els.gateMeta.textContent = `Failovers: ${h.failover_count || 0} · Auto-Heals: ${h.heal_count || 0}`;
  } else {
    els.gateDot.className = "dot guarded";
    els.gateStatusText.textContent = `Connected -> ${h.upstream} (${h.default_model})`;
    els.gateMeta.textContent = `v${h.version || "3.0.0"} · Reqs: ${h.total_requests || 0} · Latency: ${h.last_latency_ms || 0}ms`;
  }
}
function collectGatePayload() {
  return {
    upstream_base_url: els.gatePrimUrl.value.trim(),
    upstream_api_key: els.gatePrimKey.value.trim(),
    default_model: els.gatePrimModel.value.trim() || "dearsoft-ai",
    fallback_enabled: els.gateFbEn.checked,
    fallback_base_url: els.gateFbUrl.value.trim(),
    fallback_api_key: els.gateFbKey.value.trim(),
    fallback_model: els.gateFbModel.value.trim() || "qwen3-4b-instruct",
    personas: {
      gemini: { enabled: els.pgEn.checked, agent_name: els.pgName.value.trim() || "DearSoft Gemini", welcome_message: els.pgMsg.value.trim() },
      codex: { enabled: els.pcEn.checked, agent_name: els.pcName.value.trim() || "DearSoft Codex", welcome_message: els.pcMsg.value.trim() },
      claude: { enabled: els.paEn.checked, agent_name: els.paName.value.trim() || "DearSoft Claude", welcome_message: els.paMsg.value.trim() },
    },
  };
}
async function refreshGate() {
  try { renderGate(await window.skillSwitch.gateStatus()); } catch {}
}
if (els.gateToggleEdit) {
  els.gateToggleEdit.addEventListener("click", () => els.gateConfigPanel.classList.toggle("hidden"));
  els.gateOpenUi.addEventListener("click", () => window.skillSwitch.gateOpenUi());
  els.gateSaveFix.addEventListener("click", async () => {
    els.gateResult.textContent = "Saving, syncing Gemini/Codex/Claude & testing…";
    els.gateResult.className = "gate-result";
    const res = await window.skillSwitch.gateSaveFix(collectGatePayload());
    els.gateResult.textContent = res.message || "Done";
    els.gateResult.className = `gate-result ${res.ok ? "ok" : "bad"}`;
    await refreshGate();
  });
  els.gateTestAll.addEventListener("click", async () => {
    els.gateResult.textContent = "Testing Gemini, Codex & Claude…";
    els.gateResult.className = "gate-result";
    const res = await window.skillSwitch.gateTest("all");
    els.gateResult.textContent = res.message || "Done";
    els.gateResult.className = `gate-result ${res.ok ? "ok" : "bad"}`;
    await refreshGate();
  });
  els.gatePresetApi.addEventListener("click", async () => {
    els.gatePrimUrl.value = "https://api.dearsoft.bd";
    els.gatePrimKey.value = "sk-ryzen-local";
    els.gatePrimModel.value = "dearsoft-ai";
    els.gateSaveFix.click();
  });
  els.gatePresetLocal.addEventListener("click", async () => {
    els.gatePrimUrl.value = "http://127.0.0.1:8082";
    els.gatePrimKey.value = "sk-ryzen-local";
    els.gatePrimModel.value = "qwen3-4b-instruct";
    els.gateSaveFix.click();
  });
  refreshGate();
  setInterval(refreshGate, 5000);
}

refresh().catch((error) => {
  els.apps.innerHTML = `<p style="color:#fca5a5">Could not read state: ${esc(error.message)}</p>`;
});
