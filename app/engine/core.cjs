"use strict";

/**
 * DearSoft SkillSwitch engine.
 *
 * Keeps the `dearsoft-skills` MCP server first in every supported AI tool's
 * config, with timestamped backups, verification and rollback. Pure Node: no
 * Python, no network, no third-party runtime dependencies.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const HOME = os.homedir();
const IS_WIN = process.platform === "win32";
const APPDATA = process.env.APPDATA || path.join(HOME, "AppData", "Roaming");
const MCP_NAME = "dearsoft-skills";
const KEEP_BACKUPS = 20;

const join = (...p) => path.join(...p);

function defineApps() {
  const vscodeUser = IS_WIN ? join(APPDATA, "Code", "User") : join(HOME, ".config", "Code", "User");
  return [
    {
      id: "vscode",
      label: "Visual Studio Code",
      detail: "MCP config for the user profile and every saved code profile.",
      kind: "json",
      serversKey: "servers",
      candidates: [join(vscodeUser, "mcp.json")],
      roots: [vscodeUser],
      profilesDir: join(vscodeUser, "profiles"),
      extra: "prompt",
    },
    {
      id: "claude",
      label: "Claude Code",
      detail: "Global MCP servers in ~/.claude.json.",
      kind: "json",
      serversKey: "mcpServers",
      candidates: [join(HOME, ".claude.json")],
      roots: [join(HOME, ".claude")],
    },
    {
      id: "codex",
      label: "Codex / ChatGPT CLI",
      detail: "mcp_servers table in ~/.codex/config.toml.",
      kind: "toml",
      candidates: [join(HOME, ".codex", "config.toml")],
      roots: [join(HOME, ".codex")],
    },
    {
      id: "gemini",
      label: "Gemini CLI",
      detail: "mcpServers in ~/.gemini/config/mcp_config.json.",
      kind: "json",
      serversKey: "mcpServers",
      candidates: [join(HOME, ".gemini", "config", "mcp_config.json")],
      roots: [join(HOME, ".gemini")],
    },
    {
      id: "copilot",
      label: "GitHub Copilot",
      detail: "mcpServers in ~/.copilot/mcp-config.json.",
      kind: "json",
      serversKey: "mcpServers",
      candidates: [join(HOME, ".copilot", "mcp-config.json")],
      roots: [join(HOME, ".copilot")],
    },
    {
      id: "opencode",
      label: "OpenCode",
      detail: "mcp.servers in the OpenCode config.",
      kind: "json",
      serversKey: "mcp.servers",
      candidates: IS_WIN
        ? [join(APPDATA, "opencode", "opencode.json"), join(HOME, ".config", "opencode", "opencode.json")]
        : [join(HOME, ".config", "opencode", "opencode.json")],
      roots: IS_WIN ? [join(APPDATA, "opencode")] : [join(HOME, ".config", "opencode")],
    },
    {
      id: "hermes",
      label: "Hermes",
      detail: "mcp_servers in ~/.hermes/mcp-config.json.",
      kind: "json",
      serversKey: "mcp_servers",
      candidates: [join(HOME, ".hermes", "mcp-config.json")],
      roots: [join(HOME, ".hermes")],
    },
  ];
}

const APPS = defineApps();

/* ------------------------------------------------------------------ helpers */

function stripJsonc(text) {
  let out = "";
  let i = 0;
  const n = text.length;
  let inStr = false;
  while (i < n) {
    const ch = text[i];
    if (inStr) {
      out += ch;
      if (ch === "\\" && i + 1 < n) {
        out += text[i + 1];
        i += 2;
        continue;
      }
      if (ch === '"') inStr = false;
      i += 1;
      continue;
    }
    if (ch === '"') {
      inStr = true;
      out += ch;
      i += 1;
      continue;
    }
    if (ch === "/" && text[i + 1] === "/") {
      while (i < n && text[i] !== "\n") i += 1;
      continue;
    }
    if (ch === "/" && text[i + 1] === "*") {
      i += 2;
      while (i + 1 < n && !(text[i] === "*" && text[i + 1] === "/")) i += 1;
      i += 2;
      continue;
    }
    out += ch;
    i += 1;
  }
  return out.replace(/,(\s*[}\]])/g, "$1");
}

function readJsonLoose(file) {
  const raw = fs.readFileSync(file, "utf8");
  try {
    return JSON.parse(raw);
  } catch {
    return JSON.parse(stripJsonc(raw));
  }
}

function writeFileAtomic(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.skillswitch.tmp`;
  fs.writeFileSync(tmp, text);
  fs.renameSync(tmp, file);
}

function getDotted(obj, dotted) {
  let node = obj;
  for (const part of dotted.split(".")) {
    if (!node || typeof node !== "object") return {};
    node = node[part];
  }
  return node && typeof node === "object" && !Array.isArray(node) ? node : {};
}

function setDotted(obj, dotted, value) {
  const parts = dotted.split(".");
  let node = obj;
  for (const part of parts.slice(0, -1)) {
    if (!node[part] || typeof node[part] !== "object" || Array.isArray(node[part])) node[part] = {};
    node = node[part];
  }
  node[parts[parts.length - 1]] = value;
}

function firstKey(obj) {
  const keys = Object.keys(obj || {});
  return keys.length ? keys[0] : null;
}

/* ------------------------------------------------------- skills command/paths */

function findOnPath(name) {
  const exts = IS_WIN ? [".exe", ".cmd", ".bat", ""] : [""];
  const dirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const dir of dirs) {
    for (const ext of exts) {
      const candidate = join(dir, name + ext);
      try {
        if (fs.statSync(candidate).isFile()) return candidate;
      } catch {
        /* keep looking */
      }
    }
  }
  return null;
}

function bundledEngineCommand() {
  const roots = [];
  if (process.resourcesPath) roots.push(path.join(process.resourcesPath, "engine"));
  roots.push(path.join(__dirname, "..", "resources", "engine"));
  for (const root of roots) {
    const bin = path.join(root, "bin", IS_WIN ? "dearsoft-skills.cmd" : "dearsoft-skills");
    try {
      if (fs.statSync(bin).isFile()) return bin;
    } catch {
      /* try the next root */
    }
  }
  return null;
}

function resolveSkillsCommand(override) {
  if (override && fs.existsSync(override)) return override;
  const explicit = process.env.DEARSOFT_SKILLS_BIN;
  if (explicit && fs.existsSync(explicit)) return explicit;
  const bundled = bundledEngineCommand();
  if (bundled) return bundled;
  const onPath = findOnPath("dearsoft-skills");
  if (onPath) return onPath;
  const fallbacks = [
    join(HOME, ".local", "bin", "dearsoft-skills"),
    join(HOME, "projects", "dearsoft-skills-engine", ".venv", "bin", "dearsoft-skills"),
    IS_WIN ? join(APPDATA, "npm", "dearsoft-skills.cmd") : "",
  ].filter(Boolean);
  for (const f of fallbacks) if (fs.existsSync(f)) return f;
  return null;
}

function resolveSkillsDir() {
  const explicit = process.env.DEARSOFT_SKILLS_DIR;
  if (explicit) return explicit;
  const fallbacks = [
    join(HOME, "projects", "dearsoft-skills-private", "skills"),
    join(HOME, ".dearsoft", "skills"),
    join(HOME, "dearsoft-skills", "skills"),
  ];
  for (const f of fallbacks) if (fs.existsSync(f)) return f;
  // Fresh machine: the engine creates this folder on first write.
  return join(HOME, ".agents", "skills");
}

/* --------------------------------------------------------------- config files */

function configFiles(app) {
  const files = [];
  const primary = app.candidates.find((f) => fs.existsSync(f)) || app.candidates[0];
  files.push(primary);
  if (app.profilesDir) {
    let entries = [];
    try {
      entries = fs.readdirSync(app.profilesDir, { withFileTypes: true });
    } catch {
      entries = [];
    }
    for (const entry of entries) {
      if (!entry.isDirectory()) continue;
      for (const leaf of ["mcp.json", join("mcp", "mcp.json")]) {
        const candidate = join(app.profilesDir, entry.name, leaf);
        if (fs.existsSync(candidate)) files.push(candidate);
      }
    }
  }
  return files;
}

function appInstalled(app) {
  return app.roots.some((r) => fs.existsSync(r)) || app.candidates.some((f) => fs.existsSync(f));
}

/* ------------------------------------------------------------------- backups */

function backupDir(appId) {
  return join(this.backupRoot, appId);
}

function makeBackup(appId, files) {
  const stamp = new Date().toISOString().replace(/[:.]/g, "-");
  const dest = join(this.backupRoot, appId, stamp);
  fs.mkdirSync(dest, { recursive: true });
  let copied = 0;
  files.forEach((file, index) => {
    if (!fs.existsSync(file)) return;
    fs.copyFileSync(file, join(dest, `${index}-${path.basename(file)}`));
    copied += 1;
  });
  rotateBackups.call(this, appId);
  return copied ? dest : null;
}

function rotateBackups(appId) {
  const dir = join(this.backupRoot, appId);
  let snaps = [];
  try {
    snaps = fs.readdirSync(dir).filter((n) => fs.statSync(join(dir, n)).isDirectory()).sort();
  } catch {
    return;
  }
  for (const old of snaps.slice(0, Math.max(0, snaps.length - KEEP_BACKUPS))) {
    fs.rmSync(join(dir, old), { recursive: true, force: true });
  }
}

function latestBackup(appId) {
  const dir = join(this.backupRoot, appId);
  let snaps = [];
  try {
    snaps = fs.readdirSync(dir).filter((n) => fs.statSync(join(dir, n)).isDirectory()).sort();
  } catch {
    return null;
  }
  return snaps.length ? join(dir, snaps[snaps.length - 1]) : null;
}

/* -------------------------------------------------------------- MCP insertion */

function buildEntry(existing, opts, app) {
  const command = resolveSkillsCommand(opts && opts.engineCommand) || "dearsoft-skills";
  const dir = resolveSkillsDir();
  if (app && app.id === "opencode") {
    // OpenCode expects {"type":"local","command":[binary,"mcp"]}; repair legacy
    // string-style entries instead of preserving a schema it rejects.
    if (existing && typeof existing === "object" && Array.isArray(existing.command)) {
      const head = String(existing.command[0] || "");
      if (/dearsoft-skills/.test(path.basename(head)) && head !== command) {
        return { ...existing, command: [command, ...existing.command.slice(1)] };
      }
      return existing;
    }
    const entry = { ...(existing || {}), type: "local", command: [command, "mcp"] };
    delete entry.args;
    if (dir) entry.environment = { DEARSOFT_SKILLS_DIR: dir };
    return entry;
  }
  if (existing && typeof existing === "object" && !Array.isArray(existing) && existing.command) {
    const old = String(existing.command);
    if (/dearsoft-skills/.test(path.basename(old)) && old !== command) {
      return { ...existing, command };
    }
    return existing;
  }
  const entry = { type: "stdio", command, args: ["mcp"] };
  if (dir) entry.env = { DEARSOFT_SKILLS_DIR: dir };
  return entry;
}

function jsonServersOf(app, data) {
  return getDotted(data, app.serversKey);
}

function jsonWithDearsoftFirst(app, data, opts) {
  const servers = jsonServersOf(app, data);
  const entry = buildEntry(servers[MCP_NAME], opts, app);
  const rest = {};
  for (const [k, v] of Object.entries(servers)) if (k !== MCP_NAME) rest[k] = v;
  setDotted(data, app.serversKey, { [MCP_NAME]: entry, ...rest });
  return data;
}

const TOML_HEADER = "[mcp_servers.dearsoft-skills]";

function tomlDearsoftFirst(text, commandOverride) {
  const lines = text.split(/\r?\n/);
  const cleaned = [];
  let skipping = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed === TOML_HEADER) {
      skipping = true;
      continue;
    }
    if (skipping) {
      if (trimmed.startsWith("[") && trimmed !== TOML_HEADER) skipping = false;
      else continue;
    }
    cleaned.push(line);
  }
  const command = resolveSkillsCommand(commandOverride) || "dearsoft-skills";
  const block = [
    TOML_HEADER,
    `command = ${JSON.stringify(command)}`,
    'args = ["mcp"]',
    "",
    "",
  ].join("\n");
  return block + cleaned.join("\n");
}

function tomlDearsoftFirstState(text) {
  const dearsoftAt = text.indexOf(TOML_HEADER);
  if (dearsoftAt === -1) return false;
  const otherAt = text.search(/^\[mcp_servers\.(?!dearsoft-skills\])/m);
  return otherAt === -1 || dearsoftAt < otherAt;
}

/* --------------------------------------------------------------------- status */

function statusFor(app, opts) {
  const files = configFiles(app);
  const primary = files.find((f) => fs.existsSync(f)) || files[0];
  const exists = fs.existsSync(primary);
  const installed = appInstalled(app);
  const base = {
    id: app.id,
    label: app.label,
    detail: app.detail,
    path: primary,
    installed,
    exists,
    backup: latestBackup.call(opts, app.id),
  };
  if (!exists) {
    return { ...base, state: installed ? "not_configured" : "not_installed", firstServer: null };
  }
  try {
    let first = null;
    let ok = false;
    if (app.kind === "toml") {
      const text = fs.readFileSync(primary, "utf8");
      ok = tomlDearsoftFirstState(text);
      first = ok ? MCP_NAME : null;
    } else {
      const data = readJsonLoose(primary);
      const servers = jsonServersOf(app, data);
      first = firstKey(servers);
      ok = first === MCP_NAME;
    }
    return { ...base, state: ok ? "guarded" : "drift", firstServer: first };
  } catch (error) {
    return { ...base, state: "unreadable", firstServer: null, detail: `${app.detail} (${error.message})` };
  }
}

function snapshot(opts) {
  return {
    platform: process.platform,
    engine: {
      command: (opts.engineInfo && opts.engineInfo.command) || resolveSkillsCommand(opts.engineCommand),
      source: opts.engineCommand
        ? "custom"
        : ((opts.engineInfo && opts.engineInfo.command) || resolveSkillsCommand(null)) === bundledEngineCommand()
          ? "bundled"
          : "system",
      skillsDir: resolveSkillsDir(),
      connected: Boolean(opts.engineInfo && opts.engineInfo.connected),
      skillsCount: opts.engineInfo ? opts.engineInfo.skillsCount : null,
      error: opts.engineInfo ? opts.engineInfo.error : null,
    },
    apps: APPS.map((app) => statusFor(app, opts)),
    autoHeal: Boolean(opts.autoHeal),
    autoUpdate: Boolean(opts.autoUpdate),
    updatedAt: new Date().toISOString(),
  };
}

/* ------------------------------------------------------------------- enforce */

function enforceApp(app, opts) {
  const files = configFiles(app);
  const existingFiles = files.filter((f) => fs.existsSync(f));
  if (!existingFiles.length && !appInstalled(app)) {
    return { app: app.id, ok: false, detail: "not_installed" };
  }
  const backup = makeBackup.call(opts, app.id, existingFiles);
  try {
    if (app.kind === "toml") {
      const file = files[0];
      const text = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
      const next = tomlDearsoftFirst(text, opts.engineCommand);
      writeFileAtomic(file, next);
      const ok = tomlDearsoftFirstState(fs.readFileSync(file, "utf8"));
      if (!ok && backup) restoreBackup(app, backup);
      return { app: app.id, ok, detail: ok ? "guarded" : "verify_failed" };
    }
    for (const file of files) {
      const data = fs.existsSync(file) ? readJsonLoose(file) : {};
      const next = jsonWithDearsoftFirst(app, data, opts);
      writeFileAtomic(file, JSON.stringify(next, null, 2) + "\n");
    }
    if (app.extra === "prompt") ensureAutoSkillPrompt(app);
    const status = statusFor(app, opts);
    const ok = status.state === "guarded";
    if (!ok && backup) restoreBackup(app, backup);
    return { app: app.id, ok, detail: ok ? "guarded" : "verify_failed" };
  } catch (error) {
    if (backup) restoreBackup(app, backup);
    return { app: app.id, ok: false, detail: `error: ${error.message}` };
  }
}

const AUTO_SKILL_PROMPT = `---
description: DearSoft Auto-Skill-Loop (Zero-Token-First + Auto-Upsert)
applyTo: '**'
---
Follow this 3-step loop on every task:
1. Zero-Token Local Skills First: call \`dearsoft-skills\` \`resolve_task\`. If \`mode == "local_skill"\`, follow the matched skill and run bundled scripts directly.
2. Provider Help Only When Needed: \`provider_with_skills\` → pass matched skills as compact context; \`provider_needed\` → use active provider.
3. Token permission: before any PAID provider call, POST http://127.0.0.1:8766/api/permission/request?wait=1 with {app, reason, est_tokens} and continue only if the response status is "approved". If denied, keep working with local skills.
4. Auto-Test & Upsert: after a new reusable task, call \`upsert_skill\` to smoke-test and sync across all agents.
`;

const PROMPT_NAME = "dearsoft-auto-skill-loop.instructions.md";
const COPILOT_PROMPT = join(HOME, ".copilot", "instructions", PROMPT_NAME);
const DEARSOFT_PROMPT_MARK = "DearSoft Auto-Skill-Loop";

/**
 * One rule, one file. Copilot keeps its customizations in
 * ~/.copilot/instructions/. A second copy of the same name in VS Code's
 * User/prompts folder makes Copilot's migration fail on every launch
 * ("... a customization already exists ..."), so any copy we created there is
 * retired to a .bak file and the canonical copy lives in Copilot's store.
 */
function ensureAutoSkillPrompt(app) {
  const result = { fixed: [], blockers: [] };
  if (!app || !app.profilesDir) return result;
  const userDir = path.dirname(app.profilesDir);
  const targets = [join(userDir, "prompts", PROMPT_NAME)];
  try {
    for (const entry of fs.readdirSync(app.profilesDir, { withFileTypes: true })) {
      if (entry.isDirectory()) targets.push(join(app.profilesDir, entry.name, "prompts", PROMPT_NAME));
    }
  } catch {
    /* no profiles yet */
  }

  const canonicalMissing =
    !fs.existsSync(COPILOT_PROMPT) ||
    !String(fs.readFileSync(COPILOT_PROMPT, "utf8")).includes(DEARSOFT_PROMPT_MARK);
  if (canonicalMissing) {
    try {
      fs.mkdirSync(path.dirname(COPILOT_PROMPT), { recursive: true });
      writeFileAtomic(COPILOT_PROMPT, AUTO_SKILL_PROMPT);
      result.fixed.push("wrote the auto-skill-loop rule to ~/.copilot/instructions");
    } catch (error) {
      result.blockers.push(`could not write ~/.copilot/instructions: ${error.message}`);
      return result;
    }
  }

  for (const file of targets) {
    if (!fs.existsSync(file)) continue;
    let body = "";
    try {
      body = fs.readFileSync(file, "utf8");
    } catch {
      continue;
    }
    if (!body.includes(DEARSOFT_PROMPT_MARK)) {
      result.blockers.push(
        `${file} is your own customization and shares a name with the DearSoft rule; rename it so Copilot can migrate`,
      );
      continue;
    }
    try {
      let target = `${file}.retired.bak`;
      let index = 1;
      while (fs.existsSync(target)) {
        target = `${file}.retired-${index}.bak`;
        index += 1;
      }
      fs.renameSync(file, target);
      result.fixed.push(`retired the duplicate VS Code prompt copy (${path.basename(path.dirname(path.dirname(file)))})`);
    } catch (error) {
      result.blockers.push(`could not retire ${file}: ${error.message}`);
    }
  }
  return result;
}

function restoreBackup(app, dir) {
  let entries = [];
  try {
    entries = fs.readdirSync(dir);
  } catch {
    return false;
  }
  const files = configFiles(app);
  for (const entry of entries) {
    const match = entry.match(/^(\d+)-(.+)$/);
    if (!match) continue;
    const idx = Number(match[1]);
    const target = files[idx] || files.find((f) => path.basename(f) === match[2]);
    if (!target) continue;
    fs.copyFileSync(join(dir, entry), target);
  }
  return true;
}

function rollbackApp(app, opts) {
  const dir = latestBackup.call(opts, app.id);
  if (!dir) return { app: app.id, ok: false, detail: "no_backup" };
  try {
    restoreBackup(app, dir);
    return { app: app.id, ok: true, detail: "rolled_back" };
  } catch (error) {
    return { app: app.id, ok: false, detail: `error: ${error.message}` };
  }
}

/* --------------------------------------------------------------- public API */

/**
 * Validate a skills CLI binary by listing skills. Returns the parsed count.
 * The CLI has no --version, so `list --json` is the cheapest real handshake.
 */
function probeEngine(command) {
  const info = { command: command || null, connected: false, skillsCount: null, error: null };
  if (!command) {
    info.error = "engine_not_found";
    return info;
  }
  const { spawnSync } = require("node:child_process");

  // Fast path: `status --json` counts folders without parsing every skill, so
  // startup does not wait seconds for a full catalog. Older engines do not have
  // the subcommand and fall through to the list probe below.
  const fast = spawnSync(command, ["status", "--json"], {
    timeout: 15000,
    encoding: "utf8",
    maxBuffer: 4 * 1024 * 1024,
    windowsHide: true,
  });
  if (!fast.error && fast.status === 0) {
    try {
      const status = JSON.parse(fast.stdout);
      if (status && typeof status.count === "number") {
        info.skillsCount = status.count;
        info.connected = true;
        return info;
      }
    } catch {
      /* not this engine version; use the full probe */
    }
  }

  const res = spawnSync(command, ["list", "--json"], {
    timeout: 30000,
    encoding: "utf8",
    maxBuffer: 128 * 1024 * 1024,
    windowsHide: true,
  });
  if (res.error || res.status !== 0) {
    info.error = (res.error && res.error.code) || `exit_${res.status}`;
    return info;
  }
  try {
    const skills = JSON.parse(res.stdout);
    info.skillsCount = Array.isArray(skills) ? skills.length : null;
    info.connected = true;
  } catch {
    info.error = "unexpected_output";
  }
  return info;
}

function createEngine({ backupRoot, autoHeal = false, autoUpdate = false, engineCommand = null, onEvent } = {}) {
  const opts = {
    backupRoot,
    autoHeal: Boolean(autoHeal),
    autoUpdate: Boolean(autoUpdate),
    engineCommand,
  };
  let engineInfo = probeEngine(resolveSkillsCommand(engineCommand));
  engineInfo.skillsDir = resolveSkillsDir();
  const emit = (event) => {
    if (typeof onEvent === "function") onEvent(event);
  };

  const engine = {
    apps: APPS,
    snapshot() {
      return snapshot(opts);
    },
    probe() {
      engineInfo = probeEngine(resolveSkillsCommand(opts.engineCommand));
      engineInfo.skillsDir = resolveSkillsDir();
      opts.engineInfo = engineInfo;
      emit({ type: "engine_probe", ok: engineInfo.connected, detail: engineInfo.connected ? `${engineInfo.skillsCount} skills` : engineInfo.error, at: new Date().toISOString() });
      return engineInfo;
    },
    connect(commandPath) {
      const candidate = String(commandPath || "").trim();
      const info = probeEngine(candidate);
      if (!info.connected) {
        return { ok: false, error: info.error || "not_a_skills_engine" };
      }
      opts.engineCommand = candidate;
      engineInfo = info;
      engineInfo.skillsDir = resolveSkillsDir();
      emit({ type: "engine_connect", ok: true, detail: `${info.skillsCount} skills`, at: new Date().toISOString() });
      return { ok: true, info };
    },
    syncNow() {
      const command = resolveSkillsCommand(opts.engineCommand);
      if (!command) return { ok: false, detail: "engine_not_found" };
      const res = require("node:child_process").spawnSync(command, ["sync", "--target", "all"], {
        timeout: 180000,
        encoding: "utf8",
        maxBuffer: 128 * 1024 * 1024,
        windowsHide: true,
      });
      const ok = !res.error && res.status === 0;
      const detail = ok ? "skills updated" : (res.error && res.error.code) || `exit_${res.status}`;
      emit({ type: "sync", ok, detail, at: new Date().toISOString() });
      return { ok, detail };
    },
    enforce(appId) {
      const targets = appId ? APPS.filter((a) => a.id === appId) : APPS;
      return targets.map((app) => {
        const res = enforceApp(app, opts);
        emit({ type: "enforce", app: app.id, ok: res.ok, detail: res.detail, at: new Date().toISOString() });
        return res;
      });
    },
    restoreAll() {
      return APPS.map((app) => {
        const dir = latestBackup.call(opts, app.id);
        if (!dir) return { app: app.id, ok: false, detail: "no_backup" };
        try {
          restoreBackup(app, dir);
          emit({ type: "rollback", app: app.id, ok: true, detail: "restored", at: new Date().toISOString() });
          return { app: app.id, ok: true, detail: "restored" };
        } catch (error) {
          return { app: app.id, ok: false, detail: error.message };
        }
      });
    },
    rollback(appId) {
      const app = APPS.find((a) => a.id === appId);
      if (!app) return [{ app: appId, ok: false, detail: "unknown_app" }];
      const res = rollbackApp(app, opts);
      emit({ type: "rollback", app: app.id, ok: res.ok, detail: res.detail, at: new Date().toISOString() });
      return [res];
    },
    autoHeal(next) {
      opts.autoHeal = Boolean(next);
      emit({ type: "setting", ok: true, detail: `auto-heal ${next ? "on" : "off"}`, at: new Date().toISOString() });
    },
    autoUpdate(next) {
      opts.autoUpdate = Boolean(next);
      emit({ type: "setting", ok: true, detail: `auto-update ${next ? "on" : "off"}`, at: new Date().toISOString() });
    },
    tick() {
      const healed = [];
      if (opts.autoHeal) {
        for (const app of APPS) {
          if (statusFor(app, opts).state !== "drift") continue;
          const res = enforceApp(app, opts);
          emit({ type: "auto_heal", app: app.id, ok: res.ok, detail: res.detail, at: new Date().toISOString() });
          healed.push(res);
        }
      }
      return healed;
    },
  };
  opts.engineInfo = engineInfo;
  return engine;
}

function engineEnv(extra) {
  const dir = resolveSkillsDir() || join(HOME, ".agents", "skills");
  fs.mkdirSync(dir, { recursive: true });
  return { ...process.env, DEARSOFT_SKILLS_DIR: dir, ...(extra || {}) };
}

module.exports = { createEngine, APPS, resolveSkillsCommand, resolveSkillsDir, engineEnv, ensureAutoSkillPrompt };
