"use strict";

const { app, BrowserWindow, Tray, Menu, nativeImage, ipcMain, shell, dialog, Notification, safeStorage, clipboard } = require("electron");
const { createPermissionBroker } = require("./engine/permissions.cjs");
const { engineEnv, resolveGhCommand } = require("./engine/core.cjs");
const { PROVIDERS, testProvider } = require("./engine/providers.cjs");
const { updateSkillsFromGithub, DEFAULT_REPO } = require("./engine/github-update.cjs");
const { importSkill, importFolder } = require("./engine/skill-import.cjs");
const { detectOnce, defaultRoots, startAutoDetect: startDetectLoop } = require("./engine/auto-detect.cjs");
const { selfCheck } = require("./engine/self-heal.cjs");
const { getAutoStartState, setAutoStart } = require("./engine/autostart.cjs");
const { spawn, spawnSync } = require("node:child_process");
const os = require("node:os");
const fs = require("node:fs");
const path = require("node:path");
const { createEngine, APPS } = require("./engine/core.cjs");

const ICON = path.join(__dirname, "renderer", "assets", "icon.png");
const isSmokeTest = process.argv.includes("--smoke-test");
const isEnforceAll = process.argv.includes("--enforce-all");
const settingsFile = () => path.join(app.getPath("userData"), "settings.json");
const backupRoot = () => path.join(app.getPath("userData"), "backups");

let mainWindow = null;
let tray = null;
let engine = null;
let quitting = false;
let timer = null;
let updateTimer = null;
let broker = null;
let updatingSkills = false;
let detector = null;
let selfTimer = null;
let lastDetect = null;
let lastSelfCheck = null;
let providerStoreSession = null;
let providerDaemonProcess = null;
let providerDaemonStartPromise = null;
const activity = [];

const detectStateFile = () => path.join(app.getPath("userData"), "auto-detect.json");

function loadSettings() {
  try {
    return JSON.parse(fs.readFileSync(settingsFile(), "utf8"));
  } catch {
    return { autoHeal: true, autoUpdate: true, autoDetect: true, engineCommand: null, tokenGate: true, autoStart: true };
  }
}

function encryptKey(raw) {
  if (!raw) return null;
  if (!safeStorage.isEncryptionAvailable()) return null;
  return "enc:" + safeStorage.encryptString(raw).toString("base64");
}

function decryptKey(stored) {
  if (!stored) return "";
  try {
    if (stored.startsWith("enc:")) return safeStorage.decryptString(Buffer.from(stored.slice(4), "base64"));
    if (stored.startsWith("plain:")) return Buffer.from(stored.slice(6), "base64").toString("utf8");
  } catch {
    return "";
  }
  return "";
}

async function providerStoreRequest(route, options = {}, retriedDaemon = false) {
  if (!providerStoreSession && route !== "/api/auth/login") return { ok: false, error: "not_connected" };
  const headers = { Accept: "application/json" };
  if (providerStoreSession) headers.Authorization = `Bearer ${providerStoreSession}`;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(`http://127.0.0.1:8768${route}`, {
      method: options.method || "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: AbortSignal.timeout(10000),
    });
  } catch (error) {
    if (route === "/api/auth/login" && !retriedDaemon) {
      await startProviderDaemon();
      return providerStoreRequest(route, options, true);
    }
    return { ok: false, error: error.name === "TimeoutError" ? "daemon_timeout" : "daemon_unavailable" };
  }
  let payload = {};
  try { payload = await response.json(); } catch { /* handled below */ }
  if (response.status === 401 && route !== "/api/auth/login") providerStoreSession = null;
  if (!response.ok) return { ok: false, error: payload.error || `http_${response.status}` };
  return { ok: true, data: payload };
}

function canConnectProviderDaemon() {
  return fetch("http://127.0.0.1:8768/api/version", { signal: AbortSignal.timeout(700) })
    .then((response) => response.json())
    .then((payload) => payload.service === "dearsoft-skillsd" && payload.api_version >= 2)
    .catch(() => false);
}

async function startProviderDaemon() {
  if (providerDaemonStartPromise) return providerDaemonStartPromise;
  providerDaemonStartPromise = (async () => {
    if (await canConnectProviderDaemon()) return true;
    const resources = process.resourcesPath;
    const daemonRoot = app.isPackaged ? path.join(resources, "daemon") : path.resolve(__dirname, "../daemon");
    const engineRoot = app.isPackaged ? path.join(resources, "engine") : path.join(__dirname, "resources", "engine");
    const python = process.platform === "win32" && app.isPackaged
      ? path.join(engineRoot, "win-python", "python.exe")
      : (process.platform === "win32" ? "python" : "python3");
    try {
      providerDaemonProcess = spawn(python, ["-m", "dearsoft_skillsd.app"], {
        cwd: daemonRoot,
        detached: true,
        stdio: "ignore",
        windowsHide: true,
        env: {
          ...process.env,
          DEARSOFT_SKILLSWITCH_HOST: "127.0.0.1",
          DEARSOFT_SKILLSWITCH_PORT: "8768",
          PYTHONPATH: [daemonRoot, engineRoot, process.env.PYTHONPATH || ""].filter(Boolean).join(path.delimiter),
        },
      });
      providerDaemonProcess.once("error", () => { providerDaemonProcess = null; });
      providerDaemonProcess.unref();
      for (let attempt = 0; attempt < 24; attempt += 1) {
        if (await canConnectProviderDaemon()) return true;
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    } catch {
      providerDaemonProcess = null;
    }
    return false;
  })();
  try {
    return await providerDaemonStartPromise;
  } finally {
    providerDaemonStartPromise = null;
  }
}

const GITHUB_REPO = "https://github.com/dearsoft-bd/dearsoft-skills-engine";

function ghLoginFromCli() {
  const gh = resolveGhCommand();
  if (!gh) return null;
  const res = spawnSync(gh, ["api", "user", "--jq", ".login"], { timeout: 15000, encoding: "utf8", windowsHide: true });
  if (res.status === 0 && (res.stdout || "").trim()) return res.stdout.trim();
  const status = spawnSync(gh, ["auth", "status"], { timeout: 10000, encoding: "utf8", windowsHide: true });
  const text = `${status.stdout || ""}\n${status.stderr || ""}`;
  const m = text.match(/Logged in to [^\s]+ account ([^\s(]+)/i);
  return status.status === 0 && m ? m[1].trim() : null;
}

async function validateGithubToken(token) {
  try {
    const res = await fetch("https://api.github.com/user", {
      headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "User-Agent": "DearSoft-SkillSwitch" },
    });
    if (!res.ok) return { ok: false, status: res.status };
    const user = await res.json();
    return { ok: true, login: user.login, avatar: user.avatar_url, name: user.name || null };
  } catch (error) {
    return { ok: false, error: error.code || error.message };
  }
}

function githubSnapshot() {
  const settings = loadSettings();
  const saved = settings.github || {};
  const ghCommand = resolveGhCommand();
  const cliLogin = ghLoginFromCli();
  let login = saved.login || null;
  let method = saved.method || null;
  if (!login && cliLogin) {
    login = cliLogin;
    method = "gh";
  }
  return {
    connected: Boolean(login),
    login,
    method,
    ghInstalled: Boolean(ghCommand),
    ghCommand: ghCommand || null,
    ghCliLogin: cliLogin,
    authCommands: {
      login: "gh auth login --web -h github.com -s repo,read:org",
      tokenLogin: "gh auth login --with-token",
      status: "gh auth status",
      install: process.platform === "win32"
        ? "winget install GitHub.cli"
        : process.platform === "darwin" ? "brew install gh" : "sudo apt install gh",
    },
    repo: GITHUB_REPO,
    profileUrl: login ? `https://github.com/${login}` : null,
    source: {
      repo: DEFAULT_REPO,
      last: (loadSettings().githubUpdate || null),
    },
  };
}

function resolveCliForImport() {
  if (engine) {
    const snap = engine.snapshot();
    if (snap.engine && snap.engine.command) return snap.engine.command;
  }
  return null;
}

function providerSnapshot() {
  const settings = loadSettings();
  const saved = settings.providers || {};
  let migrated = false;
  if (safeStorage.isEncryptionAvailable()) {
    for (const entry of Object.values(saved)) {
      if (entry && typeof entry.keyEnc === "string" && entry.keyEnc.startsWith("plain:")) {
        const legacyKey = decryptKey(entry.keyEnc);
        const encrypted = legacyKey ? encryptKey(legacyKey) : null;
        if (encrypted) {
          entry.keyEnc = encrypted;
          migrated = true;
        }
      }
    }
    if (migrated) saveSettings(settings);
  }
  return PROVIDERS.map((p) => ({
    id: p.id,
    label: p.label,
    kind: p.kind,
    baseUrl: p.baseUrl || null,
    docs: p.docs,
    hint: p.hint,
    hasKey: Boolean(saved[p.id] && saved[p.id].keyEnc),
  }));
}

function saveSettings(next) {
  try {
    fs.mkdirSync(path.dirname(settingsFile()), { recursive: true });
    fs.writeFileSync(settingsFile(), JSON.stringify(next, null, 2) + "\n");
    return true;
  } catch {
    /* settings are best-effort */
    return false;
  }
}

function pushEvent(event) {
  activity.unshift(event);
  if (activity.length > 100) activity.length = 100;
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send("ss:event", event);
  refreshTrayMenu();
}

function refreshTrayMenu() {
  if (!tray) return;
  const statuses = engine ? engine.snapshot().apps : [];
  const guarded = statuses.filter((s) => s.state === "guarded").length;
  tray.setToolTip(`DearSoft Skill Switch - ${guarded}/${statuses.length} guarded`);
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: `Guarded: ${guarded}/${statuses.length}`, enabled: false },
      { type: "separator" },
      { label: "Open SkillSwitch", click: showWindow },
      { label: "Enforce all now", click: () => engine && engine.enforce(null) },
      { label: "Update skills from GitHub", click: () => runGithubUpdate() },
      {
        label: "Auto-heal drift",
        type: "checkbox",
        checked: Boolean(engine && engine.snapshot().autoHeal),
        click: (item) => {
          if (!engine) return;
          engine.autoHeal(item.checked);
          saveSettings({ ...loadSettings(), autoHeal: item.checked });
        },
      },
      {
        label: "Auto-run on boot",
        type: "checkbox",
        checked: getAutoStartState({ app }).enabled,
        click: (item) => {
          setAutoStart(item.checked, { app });
          saveSettings({ ...loadSettings(), autoStart: Boolean(item.checked) });
          pushEvent({ type: "setting", ok: true, detail: `auto-run ${item.checked ? "on" : "off"}`, at: new Date().toISOString() });
        },
      },
      { type: "separator" },
      {
        label: "Quit",
        click: () => {
          quitting = true;
          app.quit();
        },
      },
    ]),
  );
}

function showWindow() {
  if (!mainWindow) return createWindow();
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 980,
    height: 720,
    minWidth: 760,
    minHeight: 560,
    title: "DearSoft Skill Switch",
    backgroundColor: "#0b1020",
    icon: ICON,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  mainWindow.loadFile(path.join(__dirname, "renderer", "index.html"));
  mainWindow.on("close", (event) => {
    if (quitting) return;
    event.preventDefault();
    mainWindow.hide();
  });
  return mainWindow;
}

function createTray() {
  const image = nativeImage.createFromPath(ICON).resize({ width: 22, height: 22 });
  tray = new Tray(image);
  tray.on("click", () => (mainWindow && mainWindow.isVisible() ? mainWindow.hide() : showWindow()));
  refreshTrayMenu();
}

const AUTO_UPDATE_MS = 30 * 60 * 1000;

async function runGithubUpdate() {
  if (updatingSkills) return { ok: false, detail: "update already running" };
  updatingSkills = true;
  try {
    const settings = loadSettings();
    const cli = engine && engine.snapshot().engine.command;
    const token = decryptKey(settings.github && settings.github.tokenEnc ? settings.github.tokenEnc : null);
    pushEvent({ type: "github_update", ok: null, detail: "checking GitHub…", at: new Date().toISOString() });
    const result = await updateSkillsFromGithub({
      repo: DEFAULT_REPO,
      cli,
      token,
      onProgress: (detail) => pushEvent({ type: "github_update", ok: null, detail, at: new Date().toISOString() }),
    });
    const at = new Date().toISOString();
    saveSettings({ ...loadSettings(), githubUpdate: { at, ok: result.ok, detail: result.detail } });
    pushEvent({ type: "github_update", ok: result.ok, detail: result.detail, at });
    if (engine) engine.probe();
    refreshTrayMenu();
    return { ...result, at };
  } finally {
    updatingSkills = false;
  }
}

function startTokenGate() {
  const settings = loadSettings();
  if (!broker) {
    broker = createPermissionBroker({
      onChange: (event) => {
        pushEvent(event);
        if (event.type === "token_request" && Notification.isSupported()) {
          const who = event.app || "An AI app";
          const note = new Notification({
            title: "Token permission requested",
            body: `${who} wants to spend tokens${event.tokens ? ` (~${event.tokens})` : ""}. Approve or deny in SkillSwitch.`,
            icon: ICON,
          });
          note.on("click", showWindow);
          note.show();
        }
        if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send("ss:permission", event);
      },
    });
  }
  broker.setEnabled(settings.tokenGate !== false);
  broker.start();
}

function permissionSnapshot() {
  return {
    enabled: Boolean(broker && loadSettings().tokenGate !== false),
    pending: broker ? broker.listPending() : [],
    recent: broker ? broker.history().filter((h) => h.type === "token_decision") : [],
  };
}

async function runDetect() {
  if (!engine) return { ok: false, detail: "engine not started" };
  const command = engine.snapshot().engine.command;
  if (!command) return { ok: false, detail: "skills engine not connected" };
  const settings = loadSettings();
  const result = await detectOnce({
    cli: command,
    roots: defaultRoots(settings.detectFolders || []),
    stateFile: detectStateFile(),
    onProgress: (detail) => pushEvent({ type: "auto_detect", ok: null, detail, at: new Date().toISOString() }),
  });
  lastDetect = { ...result, at: new Date().toISOString() };
  pushEvent({ type: "auto_detect", ok: result.ok !== false, detail: result.detail, at: lastDetect.at });
  if (result.imported && engine) engine.probe();
  return result;
}

function startAutoDetect() {
  if (detector) detector.stop();
  detector = null;
  const settings = loadSettings();
  if (settings.autoDetect === false) return;
  const command = engine && engine.snapshot().engine.command;
  detector = startDetectLoop({
    cli: command,
    folders: settings.detectFolders || [],
    stateFile: detectStateFile(),
    intervalMs: 60000,
    onResult: (result) => {
      lastDetect = { ...result, at: new Date().toISOString() };
      if (result.imported) {
        pushEvent({ type: "auto_detect", ok: true, detail: result.detail, at: lastDetect.at });
        if (engine) engine.probe();
      }
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send("ss:detect", lastDetect);
    },
  });
}

function runSelfCheck() {
  const result = selfCheck({ engine, settings: loadSettings(), detectStateFile: detectStateFile() });
  lastSelfCheck = result;
  pushEvent({ type: "self_check", ok: result.ok, detail: result.detail, at: result.at });
  return result;
}

function startSelfCheck() {
  if (selfTimer) clearInterval(selfTimer);
  selfTimer = setInterval(() => {
    try {
      runSelfCheck();
    } catch {
      /* never let the timer die */
    }
  }, 10 * 60 * 1000);
  setTimeout(() => {
    try {
      runSelfCheck();
    } catch {
      /* best-effort */
    }
  }, 40000);
}

function startEngine() {
  const settings = loadSettings();
  if (settings.engineCommand && !fs.existsSync(settings.engineCommand)) {
    delete settings.engineCommand;
    saveSettings(settings);
  }
  engine = createEngine({
    backupRoot: backupRoot(),
    autoHeal: settings.autoHeal !== false,
    autoUpdate: settings.autoUpdate !== false,
    engineCommand: settings.engineCommand || null,
    onEvent: pushEvent,
  });
  timer = setInterval(() => {
    try {
      engine.tick();
      refreshTrayMenu();
    } catch {
      /* never let the timer die */
    }
  }, 5000);
  updateTimer = setInterval(() => {
    const current = loadSettings();
    if (current.autoUpdate === false) return;
    runGithubUpdate().catch(() => {
      /* failures are reported through events */
    });
  }, AUTO_UPDATE_MS);
  if (settings.autoUpdate !== false) {
    setTimeout(() => {
      runGithubUpdate().catch(() => {
        /* first update is best-effort */
      });
    }, 15000);
  }
  if (!headlessRun) {
    try {
      setAutoStart(settings.autoStart !== false, { app });
    } catch {
      /* best-effort */
    }
    if (settings.autoHeal !== false) {
      setTimeout(() => {
        try {
          engine.enforce(null);
          refreshTrayMenu();
        } catch {
          /* best-effort startup enforce */
        }
      }, 2500);
    }
  }
  startAutoDetect();
  startSelfCheck();
}

function fullSnapshot() {
  const settings = loadSettings();
  return {
    ...engine.snapshot(),
    autoStart: getAutoStartState({ app }).enabled,
    activity,
    permissions: permissionSnapshot(),
    github: githubSnapshot(),
    autoDetect: {
      on: settings.autoDetect !== false,
      folders: settings.detectFolders || [],
      roots: defaultRoots(settings.detectFolders || []),
      last: lastDetect,
    },
    selfCheck: lastSelfCheck,
  };
}

function registerIpc() {
  ipcMain.handle("ss:snapshot", () => fullSnapshot());
  ipcMain.handle("ss:setTokenGate", (_e, on) => {
    saveSettings({ ...loadSettings(), tokenGate: Boolean(on) });
    if (!broker) startTokenGate();
    broker.setEnabled(Boolean(on));
    broker.start();
    pushEvent({ type: "token_gate", ok: Boolean(on), detail: on ? "on" : "off", at: new Date().toISOString() });
    return { ...engine.snapshot(), activity, permissions: permissionSnapshot() };
  });
  ipcMain.handle("ss:decideToken", (_e, id, approved) => {
    const res = broker ? broker.approve(id, Boolean(approved)) : { ok: false, detail: "gate_off" };
    return { ...engine.snapshot(), activity, permissions: permissionSnapshot(), result: res };
  });
  ipcMain.handle("ss:enforce", (_e, appId) => engine.enforce(appId || null));
  ipcMain.handle("ss:rollback", (_e, appId) => engine.rollback(appId));
  ipcMain.handle("ss:autoHeal", (_e, on) => {
    engine.autoHeal(on);
    saveSettings({ ...loadSettings(), autoHeal: Boolean(on) });
    return engine.snapshot();
  });
  ipcMain.handle("ss:setAutoStart", (_e, on) => {
    setAutoStart(Boolean(on), { app });
    saveSettings({ ...loadSettings(), autoStart: Boolean(on) });
    pushEvent({ type: "setting", ok: true, detail: `auto-run ${on ? "on" : "off"}`, at: new Date().toISOString() });
    refreshTrayMenu();
    return fullSnapshot();
  });
  ipcMain.handle("ss:openConfig", (_e, appId) => {
    const status = engine.snapshot().apps.find((a) => a.id === appId);
    if (!status) return false;
    if (!fs.existsSync(status.path)) {
      fs.mkdirSync(path.dirname(status.path), { recursive: true });
    }
    shell.showItemInFolder(status.path);
    return true;
  });
  ipcMain.handle("ss:openSkillsDir", () => {
    const dir = engine.snapshot().engine.skillsDir;
    if (!dir) return false;
    shell.openPath(dir);
    return true;
  });
  ipcMain.handle("ss:autoDetect", (_e, on) => {
    saveSettings({ ...loadSettings(), autoDetect: Boolean(on) });
    startAutoDetect();
    if (on) setTimeout(() => { runDetect().catch(() => {}); }, 500);
    return true;
  });
  ipcMain.handle("ss:detectNow", () => runDetect());
  ipcMain.handle("ss:addDetectFolder", async () => {
    const picks = await dialog.showOpenDialog(mainWindow || undefined, {
      title: "Add a folder to watch for skills",
      properties: ["openDirectory"],
    });
    if (picks.canceled || !picks.filePaths.length) return { canceled: true };
    const settings = loadSettings();
    const folders = Array.from(new Set([...(settings.detectFolders || []), picks.filePaths[0]]));
    settings.detectFolders = folders;
    saveSettings(settings);
    startAutoDetect();
    const result = await runDetect();
    return { ...result, folders };
  });
  ipcMain.handle("ss:selfCheck", () => runSelfCheck());
  ipcMain.handle("ss:autoUpdate", (_e, on) => {
    engine.autoUpdate(on);
    saveSettings({ ...loadSettings(), autoUpdate: Boolean(on) });
    return engine.snapshot();
  });
  ipcMain.handle("ss:syncNow", () => runGithubUpdate());
  ipcMain.handle("ss:updateSkills", () => runGithubUpdate());
  ipcMain.handle("ss:connectEngine", async () => {
    const picks = await dialog.showOpenDialog(mainWindow || undefined, {
      title: "Select the dearpsoft-skills engine",
      properties: ["openFile"],
      filters:
        process.platform === "win32"
          ? [{ name: "Skills engine", extensions: ["exe", "cmd", "bat"] }, { name: "All files", extensions: ["*"] }]
          : [{ name: "All files", extensions: ["*"] }],
    });
    if (picks.canceled || !picks.filePaths.length) return { ok: false, canceled: true };
    const res = engine.connect(picks.filePaths[0]);
    if (res.ok) {
      saveSettings({ ...loadSettings(), engineCommand: picks.filePaths[0] });
      startAutoDetect();
    }
    refreshTrayMenu();
    return res;
  });
  ipcMain.handle("ss:version", () => app.getVersion());
  ipcMain.handle("ss:providers", () => providerSnapshot());
  ipcMain.handle("ss:providerStoreStatus", () => ({ connected: Boolean(providerStoreSession) }));
  ipcMain.handle("ss:providerStoreLogin", async (_e, profile, secret) => {
    const cleanProfile = String(profile || "").trim();
    const cleanSecret = String(secret || "");
    if (!/^[A-Za-z0-9._-]{1,64}$/.test(cleanProfile) || !cleanSecret || cleanSecret.length > 4096) {
      return { ok: false, error: "profile_and_secret_required" };
    }
    const result = await providerStoreRequest("/api/auth/login", {
      method: "POST", body: { profile: cleanProfile, secret: cleanSecret },
    });
    if (!result.ok) return result;
    providerStoreSession = result.data.token;
    return { ok: true, profile: result.data.profile, expiresAt: result.data.expires_at };
  });
  ipcMain.handle("ss:providerStoreLogout", async () => {
    await providerStoreRequest("/api/auth/logout", { method: "POST", body: {} });
    providerStoreSession = null;
    return { ok: true };
  });
  ipcMain.handle("ss:providerProfiles", async () => providerStoreRequest("/api/providers"));
  ipcMain.handle("ss:activeProvider", async () => providerStoreRequest("/api/providers/active"));
  ipcMain.handle("ss:routingConfig", async () => providerStoreRequest("/api/routing/config"));
  ipcMain.handle("ss:saveRoutingConfig", async (_e, config) => {
    if (!config || typeof config !== "object" || Array.isArray(config)) return { ok: false, error: "invalid_routing_config" };
    return providerStoreRequest("/api/routing/config", { method: "PUT", body: config });
  });
  ipcMain.handle("ss:activateProvider", async (_e, id, model) => {
    const cleanId = String(id || "").trim();
    const cleanModel = String(model || "").trim();
    if (!cleanId || !/^[a-z0-9][a-z0-9._-]{0,63}$/.test(cleanId) || !cleanModel || cleanModel.length > 200) {
      return { ok: false, error: "provider_and_model_required" };
    }
    return providerStoreRequest("/api/providers/active", { method: "PUT", body: { id: cleanId, model: cleanModel } });
  });
  ipcMain.handle("ss:clearActiveProvider", async () => providerStoreRequest("/api/providers/active", { method: "PUT", body: { id: null } }));
  ipcMain.handle("ss:providerUsage", async () => providerStoreRequest("/api/metrics/savings"));
  ipcMain.handle("ss:saveProviderProfile", async (_e, profile) => {
    if (!profile || typeof profile !== "object") return { ok: false, error: "invalid_profile" };
    return providerStoreRequest("/api/providers", { method: "POST", body: profile });
  });
  ipcMain.handle("ss:deleteProviderProfile", async (_e, id) => {
    const cleanId = String(id || "");
    if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(cleanId)) return { ok: false, error: "invalid_provider_id" };
    return providerStoreRequest(`/api/providers/${encodeURIComponent(cleanId)}`, { method: "DELETE" });
  });
  ipcMain.handle("ss:testProviderProfile", async (_e, id) => {
    const cleanId = String(id || "");
    if (!/^[a-z0-9][a-z0-9._-]{0,63}$/.test(cleanId)) return { ok: false, error: "invalid_provider_id" };
    return providerStoreRequest(`/api/providers/${encodeURIComponent(cleanId)}/test`);
  });
  ipcMain.handle("ss:exportProviderProfiles", async () => {
    const result = await providerStoreRequest("/api/providers/export");
    if (!result.ok) return result;
    const picked = await dialog.showSaveDialog(mainWindow || undefined, {
      title: "Export provider profiles",
      defaultPath: "dearsoft-provider-profiles.json",
      filters: [{ name: "JSON", extensions: ["json"] }],
    });
    if (picked.canceled || !picked.filePath) return { ok: false, error: "canceled" };
    try {
      fs.writeFileSync(picked.filePath, JSON.stringify(result.data, null, 2) + "\n", { mode: 0o600 });
      return { ok: true, filePath: picked.filePath };
    } catch {
      return { ok: false, error: "export_failed" };
    }
  });
  ipcMain.handle("ss:importProviderProfiles", async () => {
    const picked = await dialog.showOpenDialog(mainWindow || undefined, {
      title: "Import provider profiles",
      properties: ["openFile"],
      filters: [{ name: "JSON", extensions: ["json"] }],
    });
    if (picked.canceled || !picked.filePaths.length) return { ok: false, error: "canceled" };
    try {
      const stat = fs.statSync(picked.filePaths[0]);
      if (stat.size > 1024 * 1024) return { ok: false, error: "file_too_large" };
      const data = JSON.parse(fs.readFileSync(picked.filePaths[0], "utf8"));
      if (data.schema_version !== 1 || !Array.isArray(data.providers) || data.secrets_included !== false) {
        return { ok: false, error: "invalid_export_format" };
      }
      return providerStoreRequest("/api/providers/import", { method: "POST", body: { providers: data.providers } });
    } catch {
      return { ok: false, error: "invalid_export_file" };
    }
  });
  ipcMain.handle("ss:configurationProfiles", async () => providerStoreRequest("/api/config/profiles"));
  ipcMain.handle("ss:createConfigurationProfile", async (_e, name) => {
    const displayName = String(name || "").trim();
    if (!displayName || displayName.length > 100) return { ok: false, error: "profile_name_required" };
    return providerStoreRequest("/api/config/profiles", { method: "POST", body: { display_name: displayName } });
  });
  ipcMain.handle("ss:activateConfigurationProfile", async (_e, id) => {
    const cleanId = String(id || "");
    if (!/^config-[a-f0-9]{16}$/.test(cleanId)) return { ok: false, error: "invalid_profile_id" };
    return providerStoreRequest(`/api/config/profiles/${encodeURIComponent(cleanId)}/activate`, { method: "PUT" });
  });
  ipcMain.handle("ss:deleteConfigurationProfile", async (_e, id) => {
    const cleanId = String(id || "");
    if (!/^config-[a-f0-9]{16}$/.test(cleanId)) return { ok: false, error: "invalid_profile_id" };
    return providerStoreRequest(`/api/config/profiles/${encodeURIComponent(cleanId)}`, { method: "DELETE" });
  });
  ipcMain.handle("ss:exportConfigurationProfiles", async () => {
    const result = await providerStoreRequest("/api/config/profiles/export");
    if (!result.ok) return result;
    const picked = await dialog.showSaveDialog(mainWindow || undefined, {
      title: "Export configuration snapshots",
      defaultPath: "dearsoft-configuration-snapshots.json",
      filters: [{ name: "JSON", extensions: ["json"] }],
    });
    if (picked.canceled || !picked.filePath) return { ok: false, error: "canceled" };
    try {
      fs.writeFileSync(picked.filePath, JSON.stringify(result.data, null, 2) + "\n", { mode: 0o600 });
      fs.chmodSync(picked.filePath, 0o600);
      return { ok: true, filePath: picked.filePath };
    } catch {
      return { ok: false, error: "export_failed" };
    }
  });
  ipcMain.handle("ss:importConfigurationProfiles", async () => {
    const picked = await dialog.showOpenDialog(mainWindow || undefined, {
      title: "Import configuration snapshots",
      properties: ["openFile"],
      filters: [{ name: "JSON", extensions: ["json"] }],
    });
    if (picked.canceled || !picked.filePaths.length) return { ok: false, error: "canceled" };
    try {
      const stat = fs.statSync(picked.filePaths[0]);
      if (stat.size > 1024 * 1024) return { ok: false, error: "file_too_large" };
      const data = JSON.parse(fs.readFileSync(picked.filePaths[0], "utf8"));
      if (data.schema_version !== 1 || data.secrets_included !== false || !Array.isArray(data.profiles)) {
        return { ok: false, error: "invalid_export_format" };
      }
      return providerStoreRequest("/api/config/profiles/import", { method: "POST", body: data });
    } catch {
      return { ok: false, error: "invalid_export_file" };
    }
  });
  ipcMain.handle("ss:githubState", () => githubSnapshot());
  ipcMain.handle("ss:githubConnect", async (_e, token) => {
    const clean = String(token || "").trim();
    if (clean) {
      const check = await validateGithubToken(clean);
      if (!check.ok) return { ok: false, detail: check.error || `HTTP ${check.status}` };
      const settings = loadSettings();
      settings.github = { login: check.login, method: "token", tokenEnc: encryptKey(clean) };
      saveSettings(settings);
      pushEvent({ type: "github", ok: true, detail: `connected as ${check.login}`, at: new Date().toISOString() });
      return { ok: true, login: check.login, avatar: check.avatar };
    }
    const ghCommand = resolveGhCommand();
    if (!ghCommand) {
      return {
        ok: false,
        detail: "GitHub CLI (gh) not found. Install it first or paste a personal access token below.",
      };
    }
    const login = ghLoginFromCli();
    if (!login) {
      return {
        ok: false,
        detail: "GitHub CLI is not signed in. Run `gh auth login --web -h github.com -s repo,read:org` in your terminal, or paste a token below.",
      };
    }
    const settings = loadSettings();
    settings.github = { login, method: "gh" };
    saveSettings(settings);
    pushEvent({ type: "github", ok: true, detail: `connected as ${login} (gh)` , at: new Date().toISOString() });
    return { ok: true, login };
  });
  ipcMain.handle("ss:githubDisconnect", () => {
    const settings = loadSettings();
    delete settings.github;
    saveSettings(settings);
    pushEvent({ type: "github", ok: true, detail: "disconnected", at: new Date().toISOString() });
    return { ok: true };
  });
  ipcMain.handle("ss:importSkill", async (_e, url) => {
    const settings = loadSettings();
    const token = decryptKey(settings.github && settings.github.tokenEnc ? settings.github.tokenEnc : null);
    const result = await importSkill({
      input: url,
      cli: resolveCliForImport(),
      token,
      onProgress: (detail) => pushEvent({ type: "skill_import", ok: null, detail, at: new Date().toISOString() }),
    });
    pushEvent({ type: "skill_import", ok: result.ok, detail: result.detail, at: new Date().toISOString() });
    if (result.ok && engine) engine.probe();
    return result;
  });
  ipcMain.handle("ss:importFolder", async () => {
    const picks = await dialog.showOpenDialog(mainWindow || undefined, {
      title: "Choose a folder containing skills",
      properties: ["openDirectory"],
    });
    if (picks.canceled || !picks.filePaths.length) return { ok: false, canceled: true };
    const result = importFolder({ folder: picks.filePaths[0], cli: resolveCliForImport() });
    pushEvent({ type: "skill_import", ok: result.ok, detail: result.detail, at: new Date().toISOString() });
    if (result.ok && engine) engine.probe();
    return result;
  });
  ipcMain.handle("ss:copyText", (_e, text) => {
    clipboard.writeText(String(text || ""));
    return true;
  });
  ipcMain.handle("ss:openUrl", (_e, url) => {
    try {
      const parsed = new URL(String(url));
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return false;
      shell.openExternal(parsed.toString());
      return true;
    } catch {
      return false;
    }
  });
  ipcMain.handle("ss:setProviderKey", (_e, id, key) => {
    const clean = String(key || "").trim();
    if (!clean) return { ok: false, error: "api_key_required" };
    const keyEnc = encryptKey(clean);
    if (!keyEnc) return { ok: false, error: "secure_storage_unavailable" };
    const settings = loadSettings();
    settings.providers = settings.providers || {};
    settings.providers[id] = { ...(settings.providers[id] || {}), keyEnc };
    if (!saveSettings(settings)) return { ok: false, error: "settings_write_failed" };
    pushEvent({ type: "provider_key", ok: true, detail: `key saved for ${id}`, at: new Date().toISOString() });
    return { ok: true, providers: providerSnapshot() };
  });
  ipcMain.handle("ss:testProvider", async (_e, id, inlineKey) => {
    const provider = PROVIDERS.find((p) => p.id === id);
    if (!provider) return { ok: false, error: "unknown_provider" };
    const settings = loadSettings();
    const savedKey = decryptKey(settings.providers && settings.providers[id] ? settings.providers[id].keyEnc : null);
    const key = String(inlineKey || "").trim() || savedKey;
    const result = await testProvider(provider, key);
    pushEvent({
      type: "provider_test",
      ok: Boolean(result.ok),
      detail: `${id}: ${result.ok ? "working" : result.error}${result.version ? ` v${result.version}` : ""}`,
      at: new Date().toISOString(),
    });
    return { ...result, hasKey: Boolean(key) };
  });
  ipcMain.handle("ss:openProvider", (_e, id) => {
    const provider = PROVIDERS.find((p) => p.id === id);
    if (!provider) return false;
    shell.openExternal(provider.docs);
    return true;
  });
  ipcMain.handle("ss:restoreAll", () => {
    const results = engine.restoreAll();
    refreshTrayMenu();
    return results;
  });
  ipcMain.handle("ss:uninstall", () => {
    if (process.platform === "win32") {
      const dir = path.dirname(app.getPath("exe"));
      try {
        const uninstaller = fs.readdirSync(dir).find((f) => /^Uninstall.*\.exe$/i.test(f));
        if (uninstaller) {
          spawn(path.join(dir, uninstaller), [], { detached: true, stdio: "ignore" }).unref();
          quitting = true;
          setTimeout(() => app.quit(), 500);
          return { ok: true, action: "launched", detail: uninstaller };
        }
      } catch {
        /* fall through to the manual instructions */
      }
      return { ok: false, action: "manual", detail: "Settings > Apps > DearSoft Skill Switch > Uninstall" };
    }
    return { ok: false, action: "manual", detail: "sudo apt remove dearpsoft-skillswitch" };
  });
}

const headlessRun = isSmokeTest || isEnforceAll || process.argv.includes("--self-check");

if (!headlessRun && !app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", showWindow);
  app.whenReady().then(() => {
    startEngine();
    startProviderDaemon();
    startTokenGate();
    registerIpc();
    if (isEnforceAll) {
      const results = engine.enforce(null);
      console.log(JSON.stringify(results, null, 2));
      app.exit(results.every((r) => r.ok || r.detail === "not_installed") ? 0 : 1);
      return;
    }
    if (process.argv.includes("--self-check")) {
      const result = runSelfCheck();
      console.log(JSON.stringify(result, null, 2));
      app.exit(result.ok ? 0 : 2);
      return;
    }
    if (isSmokeTest) {
      const snap = fullSnapshot();
      console.log(JSON.stringify(snap, null, 2));
      app.exit(snap.apps.length ? 0 : 1);
      return;
    }
    if (!process.argv.includes("--hidden")) createWindow();
    createTray();
    app.on("activate", showWindow);
  });
}

app.on("window-all-closed", () => {
  // stay resident in the tray
});
app.on("before-quit", () => {
  quitting = true;
  if (timer) clearInterval(timer);
  if (updateTimer) clearInterval(updateTimer);
  if (selfTimer) clearInterval(selfTimer);
  if (detector) detector.stop();
  if (broker) broker.stop();
});
