"use strict";

const { app, BrowserWindow, Tray, Menu, nativeImage, ipcMain, shell, dialog, Notification, safeStorage } = require("electron");
const { createPermissionBroker } = require("./engine/permissions.cjs");
const { PROVIDERS, testProvider } = require("./engine/providers.cjs");
const { updateSkillsFromGithub, DEFAULT_REPO } = require("./engine/github-update.cjs");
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
const activity = [];

function loadSettings() {
  try {
    return JSON.parse(fs.readFileSync(settingsFile(), "utf8"));
  } catch {
    return { autoHeal: true, autoUpdate: true, engineCommand: null, tokenGate: true };
  }
}

function encryptKey(raw) {
  if (!raw) return null;
  if (safeStorage.isEncryptionAvailable()) return "enc:" + safeStorage.encryptString(raw).toString("base64");
  return "plain:" + Buffer.from(raw, "utf8").toString("base64");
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

const GITHUB_REPO = "https://github.com/dearsoft-bd/dearsoft-skills-engine";

function ghLoginFromCli() {
  const res = spawnSync("gh", ["api", "user", "--jq", ".login"], { timeout: 15000, encoding: "utf8", windowsHide: true });
  return res.status === 0 ? (res.stdout || "").trim() || null : null;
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
  let login = saved.login || null;
  let method = saved.method || null;
  if (!login) {
    login = ghLoginFromCli();
    method = login ? "gh" : null;
  }
  return {
    connected: Boolean(login),
    login,
    method,
    repo: GITHUB_REPO,
    profileUrl: login ? `https://github.com/${login}` : null,
    source: {
      repo: DEFAULT_REPO,
      last: (loadSettings().githubUpdate || null),
    },
  };
}

function normalizeSkillUrl(input) {
  let url;
  try {
    url = new URL(String(input || "").trim());
  } catch {
    return null;
  }
  if (url.protocol !== "https:") return null;
  const host = url.hostname;
  if (/^(localhost|127\.|10\.|192\.168\.|169\.254\.|0\.)/.test(host)) return null;
  if (host === "github.com" && url.pathname.includes("/blob/")) {
    const parts = url.pathname.split("/").filter(Boolean);
    const [owner, repo, , branch, ...rest] = parts;
    if (!owner || !repo || !branch || !rest.length) return null;
    return `https://raw.githubusercontent.com/${owner}/${repo}/${branch}/${rest.join("/")}`;
  }
  if (host === "raw.githubusercontent.com" || /\.md$/i.test(url.pathname)) return url.toString();
  return null;
}

async function importSkillFromUrl(input) {
  const raw = normalizeSkillUrl(input);
  if (!raw) return { ok: false, detail: "Use a GitHub blob URL or a raw .md skill URL" };
  let text;
  try {
    const res = await fetch(raw, { headers: { "User-Agent": "DearSoft-SkillSwitch" } });
    if (!res.ok) return { ok: false, detail: `download failed (HTTP ${res.status})` };
    text = await res.text();
  } catch (error) {
    return { ok: false, detail: error.code || error.message };
  }
  if (text.length > 512 * 1024) return { ok: false, detail: "skill file too large (max 512 KB)" };
  if (!/^---\s*[\s\S]*?name:\s*\S+[\s\S]*?description:\s*\S+/m.test(text.slice(0, 4000))) {
    return { ok: false, detail: "not a skill file (missing name/description frontmatter)" };
  }
  const command = resolveCliForImport();
  if (!command) return { ok: false, detail: "skills engine not connected" };
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "skillswitch-import-"));
  const file = path.join(dir, "SKILL.md");
  try {
    fs.writeFileSync(file, text);
    const res = spawnSync(command, ["ingest", file], { timeout: 180000, encoding: "utf8", windowsHide: true, maxBuffer: 32 * 1024 * 1024 });
    const output = `${res.stdout || ""}${res.stderr || ""}`.trim();
    const ok = !res.error && res.status === 0;
    pushEvent({ type: "skill_import", ok, detail: ok ? "skill imported" : "import failed", at: new Date().toISOString() });
    if (engine) engine.probe();
    return { ok, detail: output.split("\n").filter(Boolean).slice(0, 4).join(" | ") || (ok ? "imported" : "failed") };
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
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
  } catch {
    /* settings are best-effort */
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
  tray.setToolTip(`DearSoft SkillSwitch - ${guarded}/${statuses.length} guarded`);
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
          saveSettings({ autoHeal: item.checked });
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
    title: "DearSoft SkillSwitch",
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
  if (settings.tokenGate !== false) broker.start();
}

function permissionSnapshot() {
  return {
    enabled: Boolean(broker && loadSettings().tokenGate !== false),
    pending: broker ? broker.listPending() : [],
    recent: broker ? broker.history().filter((h) => h.type === "token_decision") : [],
  };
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
}

function registerIpc() {
  ipcMain.handle("ss:snapshot", () => ({ ...engine.snapshot(), activity, permissions: permissionSnapshot(), github: githubSnapshot() }));
  ipcMain.handle("ss:setTokenGate", (_e, on) => {
    saveSettings({ ...loadSettings(), tokenGate: Boolean(on) });
    if (!broker) startTokenGate();
    if (on) broker.start();
    else broker.stop();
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
    saveSettings({ autoHeal: Boolean(on) });
    return engine.snapshot();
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
    if (res.ok) saveSettings({ ...loadSettings(), engineCommand: picks.filePaths[0] });
    refreshTrayMenu();
    return res;
  });
  ipcMain.handle("ss:version", () => app.getVersion());
  ipcMain.handle("ss:providers", () => providerSnapshot());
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
    const login = ghLoginFromCli();
    if (!login) return { ok: false, detail: "GitHub CLI is not signed in - paste a token instead" };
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
  ipcMain.handle("ss:importSkill", (_e, url) => importSkillFromUrl(url));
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
    const settings = loadSettings();
    settings.providers = settings.providers || {};
    settings.providers[id] = { ...(settings.providers[id] || {}), keyEnc: encryptKey(String(key || "").trim()) };
    saveSettings(settings);
    pushEvent({ type: "provider_key", ok: true, detail: `key saved for ${id}`, at: new Date().toISOString() });
    return providerSnapshot();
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
      return { ok: false, action: "manual", detail: "Settings > Apps > DearSoft SkillSwitch > Uninstall" };
    }
    return { ok: false, action: "manual", detail: "sudo apt remove dearpsoft-skillswitch" };
  });
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", showWindow);
  app.whenReady().then(() => {
    startEngine();
    startTokenGate();
    registerIpc();
    if (isEnforceAll) {
      const results = engine.enforce(null);
      console.log(JSON.stringify(results, null, 2));
      app.exit(results.every((r) => r.ok || r.detail === "not_installed") ? 0 : 1);
      return;
    }
    if (isSmokeTest) {
      const snap = { ...engine.snapshot(), activity, permissions: permissionSnapshot(), github: githubSnapshot() };
      console.log(JSON.stringify(snap, null, 2));
      app.exit(snap.apps.length ? 0 : 1);
      return;
    }
    createWindow();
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
  if (broker) broker.stop();
});
