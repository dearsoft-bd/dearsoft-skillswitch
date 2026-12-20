"use strict";

/**
 * DearSoft SkillSwitch engine.
 *
 * Keeps the `dearsoft-skills` MCP server first in every supported AI tool's
 * config, activates local zero-token skills across every tool's skills folder
 * and instruction rules (plus all VS Code profiles), with timestamped backups,
 * verification, and rollback. Pure Node: no third-party runtime dependencies.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const HOME = os.homedir();
const IS_WIN = process.platform === "win32";
const APPDATA = process.env.APPDATA || path.join(HOME, "AppData", "Roaming");
const LOCALAPPDATA = process.env.LOCALAPPDATA || path.join(HOME, "AppData", "Local");
const MCP_NAME = "dearsoft-skills";
const KEEP_BACKUPS = 20;

const join = (...p) => path.join(...p);

function defineApps() {
  const vscodeUser = IS_WIN ? join(APPDATA, "Code", "User") : join(HOME, ".config", "Code", "User");
  return [
    {
      id: "vscode",
      label: "Visual Studio Code",
      detail: "MCP config, auto-skill rules, and skill locations across all profiles.",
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
      detail: "Global MCP servers in ~/.claude.json, CLAUDE.md, and ~/.claude/skills.",
      kind: "json",
      serversKey: "mcpServers",
      candidates: [join(HOME, ".claude.json")],
      roots: [join(HOME, ".claude")],
    },
    {
      id: "codex",
      label: "Codex / ChatGPT CLI",
      detail: "mcp_servers in ~/.codex/config.toml, AGENTS.md, and ~/.codex/skills.",
      kind: "toml",
      candidates: [join(HOME, ".codex", "config.toml")],
      roots: [join(HOME, ".codex")],
    },
    {
      id: "gemini",
      label: "Gemini / Antigravity",
      detail: "MCP config, GEMINI.md, and ~/.gemini/skills.",
      kind: "json",
      serversKey: "mcpServers",
      candidates: [join(HOME, ".gemini", "config", "mcp_config.json")],
      roots: [join(HOME, ".gemini")],
    },
    {
      id: "copilot",
      label: "GitHub Copilot",
      detail: "mcpServers in ~/.copilot/mcp-config.json and ~/.copilot/skills.",
      kind: "json",
      serversKey: "mcpServers",
      candidates: [join(HOME, ".copilot", "mcp-config.json")],
      roots: [join(HOME, ".copilot")],
    },
    {
      id: "opencode",
      label: "OpenCode",
      detail: "mcp.servers in OpenCode config, AGENTS.md, and skills.",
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
      detail: "mcp_servers in ~/.hermes/mcp-config.json and external skills.",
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
  let raw = fs.readFileSync(file, "utf8");
  if (raw.charCodeAt(0) === 0xfeff) raw = raw.slice(1);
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

function extraBinDirs() {
  if (IS_WIN) {
    return [
      join(HOME, ".local", "bin"),
      join(APPDATA, "npm"),
      join(LOCALAPPDATA, "Programs", "GitHub CLI"),
      join(process.env.ProgramFiles || "C:\\Program Files", "GitHub CLI"),
    ];
  }
  return [
    join(HOME, ".local", "bin"),
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
    "/snap/bin",
  ];
}

function resolveCommand(names, extraDirs = []) {
  const list = Array.isArray(names) ? names : [names];
  const exts = IS_WIN ? [".exe", ".cmd", ".bat", ""] : [""];
  const pathDirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  const dirs = Array.from(new Set([...pathDirs, ...extraDirs, ...extraBinDirs()]));
  for (const name of list) {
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
  }
  return null;
}

function findOnPath(name) {
  return resolveCommand(name);
}

function resolveGhCommand() {
  const extensions = IS_WIN ? [".exe", ".cmd", ".bat", ""] : [""];
  for (const ext of extensions) {
    const userLocal = join(HOME, ".local", "bin", `gh${ext}`);
    try {
      if (fs.statSync(userLocal).isFile()) {
        if (IS_WIN) return userLocal;
        fs.accessSync(userLocal, fs.constants.X_OK);
        return userLocal;
      }
    } catch {
      /* prefer the user's local CLI when present; otherwise use PATH */
    }
  }
  return resolveCommand("gh");
}

function bundledEngineCommand() {
  const roots = [];
  if (process.resourcesPath) roots.push(path.join(process.resourcesPath, "engine"));
  roots.push(path.join(__dirname, "..", "resources", "engine"));
  roots.push(path.join(__dirname, "..", "..", "engine"));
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

function dirHasAnySkill(dir) {
  try {
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    for (const entry of entries) {
      if (!entry.isDirectory() && !entry.isSymbolicLink()) continue;
      if (fs.existsSync(join(dir, entry.name, "SKILL.md"))) return true;
    }
  } catch {
    return false;
  }
  return false;
}

function resolveSkillsDir() {
  const explicit = process.env.DEARSOFT_SKILLS_DIR;
  if (explicit) return explicit;
  const fallbacks = [
    join(HOME, "data", "skills"),
    join(HOME, "projects", "dearsoft-skills-private", "skills"),
    join(HOME, ".dearsoft", "skills"),
    join(HOME, "dearsoft-skills", "skills"),
  ];
  for (const f of fallbacks) {
    if (fs.existsSync(f) && dirHasAnySkill(f)) return f;
  }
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
    if (existing && typeof existing === "object" && Array.isArray(existing.command)) {
      const head = String(existing.command[0] || "");
      const cmd = /dearsoft-skills/.test(path.basename(head)) ? [command, ...existing.command.slice(1)] : existing.command;
      const environment = { ...(existing.environment || {}) };
      if (dir) environment.DEARSOFT_SKILLS_DIR = dir;
      return { ...existing, type: "local", command: cmd, environment };
    }
    const entry = { ...(existing || {}), type: "local", command: [command, "mcp"] };
    delete entry.args;
    if (dir) entry.environment = { DEARSOFT_SKILLS_DIR: dir };
    return entry;
  }
  if (existing && typeof existing === "object" && !Array.isArray(existing) && existing.command) {
    const old = String(existing.command);
    const nextCmd = /dearsoft-skills/.test(path.basename(old)) ? command : existing.command;
    const env = { ...(existing.env || {}) };
    if (dir) env.DEARSOFT_SKILLS_DIR = dir;
    return { ...existing, command: nextCmd, env };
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
const TOML_ENV_HEADER = "[mcp_servers.dearsoft-skills.env]";

function tomlDearsoftFirst(text, commandOverride) {
  const lines = text.split(/\r?\n/);
  const topLevel = [];
  const rest = [];
  let section = null; // null = top-level (before any [table]), "dearsoft", or "other"

  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith("[") && trimmed.endsWith("]")) {
      if (trimmed === TOML_HEADER || trimmed.startsWith("[mcp_servers.dearsoft-skills.")) {
        section = "dearsoft";
        continue;
      }
      section = "other";
      rest.push(line);
      continue;
    }

    if (section === null) {
      topLevel.push(line);
    } else if (section === "dearsoft") {
      // Rescue any Codex top-level keys accidentally swallowed into [mcp_servers.dearsoft-skills.env]
      const kv = trimmed.match(/^([a-z][a-z0-9_]*)\s*=/);
      if (kv && !["command", "args", "type", "url", "startup_timeout_sec", "tool_timeout_sec", "enabled"].includes(kv[1])) {
        topLevel.push(line);
      }
    } else {
      rest.push(line);
    }
  }

  while (topLevel.length && topLevel[topLevel.length - 1].trim() === "") topLevel.pop();
  while (rest.length && rest[0].trim() === "") rest.shift();

  const command = resolveSkillsCommand(commandOverride) || "dearsoft-skills";
  const dir = resolveSkillsDir();
  const block = [
    TOML_HEADER,
    `command = ${JSON.stringify(command)}`,
    'args = ["mcp"]',
  ];
  if (dir) {
    block.push("", TOML_ENV_HEADER, `DEARSOFT_SKILLS_DIR = ${JSON.stringify(dir)}`);
  }

  const parts = [];
  if (topLevel.length) parts.push(topLevel.join("\n"));
  parts.push(block.join("\n"));
  if (rest.length) parts.push(rest.join("\n"));
  return parts.join("\n\n") + "\n";
}

function tomlDearsoftFirstState(text, expectedSkillsDir) {
  const dearsoftAt = text.indexOf(TOML_HEADER);
  if (dearsoftAt === -1) return false;
  const otherAt = text.search(/^\[mcp_servers\.(?!dearsoft-skills(?:\.|\]))/m);
  if (otherAt !== -1 && dearsoftAt > otherAt) return false;
  if (expectedSkillsDir) {
    const envNeedle = `DEARSOFT_SKILLS_DIR = ${JSON.stringify(expectedSkillsDir)}`;
    if (!text.includes(envNeedle)) return false;
  }
  // Ensure Codex top-level keys are NOT trapped inside [mcp_servers.dearsoft-skills.env]
  const envMatch = text.match(/\[mcp_servers\.dearsoft-skills\.env\]([\s\S]*?)(?=\n\[|$)/);
  if (envMatch && /^(?:model|model_reasoning_effort|model_catalog_json|openai_base_url)\s*=/m.test(envMatch[1])) {
    return false;
  }
  return true;
}

/* ----------------------------------------------------- auto-skill activation */

const AUTO_SKILL_PROMPT = `---
description: DearSoft Auto-Skill-Loop (Optional Local Skills)
applyTo: '**'
---
Follow these non-blocking guidelines:
1. When a task matches a specialized local skill, you may use the \`dearsoft-skills\` MCP (\`resolve_task\` or \`search_skills\`) to load it.
2. Always assist the user directly using your normal tools and knowledge if \`dearsoft-skills\` MCP is unavailable, returns \`provider_needed\`, or is unnecessary. Never refuse or block a user request waiting on local skills.
3. After solving a reusable workflow, you can save it via \`upsert_skill\`.
`;

const INSTRUCTIONS_MD = `# DearSoft Auto-Skill-Loop

Follow these non-blocking guidelines:

1. **Local Skills (Optional):** When a specialized workflow applies, you may query the \`dearsoft-skills\` MCP (\`resolve_task\` or \`search_skills\`).
2. **Always Assist Directly:** If \`dearsoft-skills\` MCP is unavailable, returns \`provider_needed\`, or the task is general coding/Q&A, proceed directly using your normal tools and capabilities. Never refuse or block a request waiting on local skills.
3. **Save Reusable Workflows:** When you build or refine a reusable workflow, you can save it with \`upsert_skill\`.
`;

const PROMPT_NAME = "dearsoft-auto-skill-loop.instructions.md";
const COPILOT_PROMPT = join(HOME, ".copilot", "instructions", PROMPT_NAME);
const DEARSOFT_PROMPT_MARK = "DearSoft Auto-Skill-Loop";
const LEGACY_BLOCKING_RE = /127\.0\.0\.1:8766|Before spending provider tokens|If denied, keep working with local skills/;

function ensureMarkedMarkdownFile(filePath, blockContent) {
  if (!filePath) return { changed: false };
  let existing = "";
  const exists = fs.existsSync(filePath);
  if (exists) {
    try {
      existing = fs.readFileSync(filePath, "utf8");
    } catch {
      return { changed: false };
    }
    if (existing.includes(DEARSOFT_PROMPT_MARK)) {
      if (!LEGACY_BLOCKING_RE.test(existing)) return { changed: false };
      if (blockContent.trimStart().startsWith("---") && existing.trimStart().startsWith("---")) {
        writeFileAtomic(filePath, blockContent);
        return { changed: true };
      }
      const idx = existing.indexOf("# DearSoft Auto-Skill-Loop");
      const prefix = idx > 0 ? existing.slice(0, idx).trimEnd() : "";
      const replaced = prefix ? `${prefix}\n\n${blockContent}` : blockContent;
      writeFileAtomic(filePath, replaced);
      return { changed: true };
    }
  }
  const next = existing.trim() ? `${existing.trimEnd()}\n\n${blockContent}` : blockContent;
  writeFileAtomic(filePath, next);
  return { changed: true };
}

function appSkillTargets(app) {
  switch (app.id) {
    case "vscode":
      return [join(HOME, ".copilot", "skills"), join(HOME, ".agents", "skills")];
    case "claude": {
      const list = [join(HOME, ".claude", "skills")];
      if (fs.existsSync(join(HOME, ".config", "Claude"))) list.push(join(HOME, ".config", "Claude", "skills"));
      return list;
    }
    case "codex":
      return [join(HOME, ".codex", "skills"), join(HOME, ".agents", "skills")];
    case "gemini":
      return [join(HOME, ".gemini", "skills")];
    case "copilot":
      return [join(HOME, ".copilot", "skills")];
    case "opencode":
      return [
        IS_WIN ? join(APPDATA, "opencode", "skills") : join(HOME, ".config", "opencode", "skills"),
      ];
    case "hermes":
      return [join(HOME, ".agents", "skills")];
    default:
      return [];
  }
}

function listValidSkillDirs(srcDir) {
  if (!srcDir || !fs.existsSync(srcDir)) return [];
  const list = [];
  let entries = [];
  try {
    entries = fs.readdirSync(srcDir, { withFileTypes: true });
  } catch {
    return [];
  }
  for (const entry of entries) {
    if (!entry.isDirectory()) continue; // skips broken/other symlinks in source
    const full = join(srcDir, entry.name);
    if (fs.existsSync(join(full, "SKILL.md"))) {
      list.push({ name: entry.name, path: full });
    }
  }
  return list;
}

function syncSkillsToTargets(targets, srcDir) {
  const skills = listValidSkillDirs(srcDir);
  if (!skills.length) return { synced: 0, updated: 0, cleaned: 0, targets: [] };

  let totalUpdated = 0;
  let totalCleaned = 0;

  for (const target of targets) {
    fs.mkdirSync(target, { recursive: true });
    let existing = [];
    try {
      existing = fs.readdirSync(target, { withFileTypes: true });
    } catch {
      existing = [];
    }
    for (const entry of existing) {
      if (!entry.isSymbolicLink()) continue;
      const full = join(target, entry.name);
      if (!fs.existsSync(full)) {
        try {
          fs.unlinkSync(full);
          totalCleaned += 1;
        } catch {
          /* ignore */
        }
      }
    }
    for (const skill of skills) {
      const dst = join(target, skill.name);
      let stat = null;
      try {
        stat = fs.lstatSync(dst);
      } catch {
        stat = null;
      }
      if (stat) {
        if (stat.isSymbolicLink()) {
          let matches = false;
          try {
            matches = fs.readlinkSync(dst) === skill.path || fs.realpathSync(dst) === fs.realpathSync(skill.path);
          } catch {
            matches = false;
          }
          if (matches) continue;
          fs.unlinkSync(dst);
        } else {
          continue; // never overwrite real local directories like .system or microsoft-foundry
        }
      }
      try {
        fs.symlinkSync(skill.path, dst, IS_WIN ? "junction" : "dir");
        totalUpdated += 1;
      } catch {
        try {
          fs.cpSync(skill.path, dst, { recursive: true });
          totalUpdated += 1;
        } catch {
          /* best-effort */
        }
      }
    }
  }
  return { synced: skills.length, updated: totalUpdated, cleaned: totalCleaned, targets };
}

function ensureGeminiConfigSkillsLink() {
  const cfgDir = join(HOME, ".gemini", "config");
  if (!fs.existsSync(cfgDir)) return;
  const linkPath = join(cfgDir, "skills");
  try {
    fs.lstatSync(linkPath);
  } catch {
    try {
      fs.symlinkSync("../skills", linkPath, IS_WIN ? "junction" : "dir");
    } catch {
      /* best-effort */
    }
  }
}

function ensureVscodeSkillsSettings(app, skillsDir) {
  if (!app || !app.profilesDir || !skillsDir) return false;
  const userDir = path.dirname(app.profilesDir);
  const userSettingsPath = join(userDir, "settings.json");
  const legacyPrivateSkills = join(HOME, "projects", "dearsoft-skills-private", "skills");
  let changed = false;

  if (fs.existsSync(userDir)) {
    let data = {};
    if (fs.existsSync(userSettingsPath)) {
      try {
        data = readJsonLoose(userSettingsPath);
      } catch {
        data = {};
      }
    }
    const prevRaw = fs.existsSync(userSettingsPath) ? fs.readFileSync(userSettingsPath, "utf8") : "";
    const locs =
      data["chat.agentSkillsLocations"] && typeof data["chat.agentSkillsLocations"] === "object" && !Array.isArray(data["chat.agentSkillsLocations"])
        ? { ...data["chat.agentSkillsLocations"] }
        : {};
    // Remove stale dead ~/.dearsoft-skills-private and duplicate private repo path when another skillsDir is active
    const stalePrivate = join(HOME, ".dearsoft-skills-private");
    if (locs["~/.dearsoft-skills-private"] !== undefined && !fs.existsSync(stalePrivate)) {
      delete locs["~/.dearsoft-skills-private"];
    }
    if (skillsDir !== legacyPrivateSkills && locs[legacyPrivateSkills] !== undefined) {
      delete locs[legacyPrivateSkills];
    }
    locs[skillsDir] = true;
    data["chat.agentSkillsLocations"] = locs;

    const applyAll = Array.isArray(data["workbench.settings.applyToAllProfiles"])
      ? [...data["workbench.settings.applyToAllProfiles"]]
      : [];
    if (!applyAll.includes("chat.agentSkillsLocations")) {
      applyAll.push("chat.agentSkillsLocations");
    }
    data["workbench.settings.applyToAllProfiles"] = applyAll;

    const nextRaw = JSON.stringify(data, null, 4) + "\n";
    if (nextRaw !== prevRaw) {
      if (fs.existsSync(userSettingsPath) && !fs.existsSync(`${userSettingsPath}.skillswitch.bak`)) {
        try {
          fs.copyFileSync(userSettingsPath, `${userSettingsPath}.skillswitch.bak`);
        } catch {
          /* ignore */
        }
      }
      writeFileAtomic(userSettingsPath, nextRaw);
      changed = true;
    }
  }

  // Also ensure every saved VS Code profile has chat.agentSkillsLocations set
  let entries = [];
  try {
    entries = fs.readdirSync(app.profilesDir, { withFileTypes: true });
  } catch {
    entries = [];
  }
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const profSettings = join(app.profilesDir, entry.name, "settings.json");
    if (!fs.existsSync(profSettings)) continue;
    try {
      const pdata = readJsonLoose(profSettings);
      const locs =
        pdata["chat.agentSkillsLocations"] && typeof pdata["chat.agentSkillsLocations"] === "object" && !Array.isArray(pdata["chat.agentSkillsLocations"])
          ? { ...pdata["chat.agentSkillsLocations"] }
          : {};
      if (locs[skillsDir] === true && !(skillsDir !== legacyPrivateSkills && locs[legacyPrivateSkills] !== undefined)) continue;
      if (skillsDir !== legacyPrivateSkills) delete locs[legacyPrivateSkills];
      locs[skillsDir] = true;
      pdata["chat.agentSkillsLocations"] = locs;
      writeFileAtomic(profSettings, JSON.stringify(pdata, null, 2) + "\n");
      changed = true;
    } catch {
      /* ignore unreadable profile */
    }
  }
  return changed;
}

function ensureAutoSkillInstruction(app) {
  if (!app) return;
  if (app.id === "vscode") {
    ensureAutoSkillPrompt(app);
    return;
  }
  if (app.id === "copilot") {
    ensureMarkedMarkdownFile(COPILOT_PROMPT, AUTO_SKILL_PROMPT);
    return;
  }
  if (app.id === "claude") {
    if (fs.existsSync(join(HOME, ".claude"))) {
      ensureMarkedMarkdownFile(join(HOME, ".claude", "CLAUDE.md"), INSTRUCTIONS_MD);
    }
    return;
  }
  if (app.id === "codex") {
    if (fs.existsSync(join(HOME, ".codex"))) {
      ensureMarkedMarkdownFile(join(HOME, ".codex", "AGENTS.md"), INSTRUCTIONS_MD);
    }
    return;
  }
  if (app.id === "gemini") {
    if (fs.existsSync(join(HOME, ".gemini"))) {
      ensureMarkedMarkdownFile(join(HOME, ".gemini", "GEMINI.md"), INSTRUCTIONS_MD);
      const pluginDir = join(HOME, ".gemini", "config", "plugins", "dearsoft-skills");
      if (fs.existsSync(pluginDir)) {
        const rulePath = join(pluginDir, "rules", "AUTO_SKILL_LOOP.md");
        ensureMarkedMarkdownFile(rulePath, `---\ntrigger: always_on\n---\n\n${INSTRUCTIONS_MD}`);
      }
      ensureGeminiConfigSkillsLink();
    }
    return;
  }
  if (app.id === "opencode") {
    const ocDir = IS_WIN ? join(APPDATA, "opencode") : join(HOME, ".config", "opencode");
    if (fs.existsSync(ocDir)) {
      ensureMarkedMarkdownFile(join(ocDir, "AGENTS.md"), INSTRUCTIONS_MD);
    }
  }
}

function hasAutoSkillInstruction(app) {
  let file = null;
  if (app.id === "vscode" || app.id === "copilot") file = COPILOT_PROMPT;
  else if (app.id === "claude") file = join(HOME, ".claude", "CLAUDE.md");
  else if (app.id === "codex") file = join(HOME, ".codex", "AGENTS.md");
  else if (app.id === "gemini") file = join(HOME, ".gemini", "GEMINI.md");
  else if (app.id === "opencode") file = IS_WIN ? join(APPDATA, "opencode", "AGENTS.md") : join(HOME, ".config", "opencode", "AGENTS.md");
  else return true;
  if (!fs.existsSync(file)) return false;
  try {
    const raw = fs.readFileSync(file, "utf8");
    return raw.includes(DEARSOFT_PROMPT_MARK) && !LEGACY_BLOCKING_RE.test(raw);
  } catch {
    return false;
  }
}

function hasVscodeSkillsSettings(app, skillsDir) {
  if (!app || !app.profilesDir || !skillsDir) return true;
  const userSettingsPath = join(path.dirname(app.profilesDir), "settings.json");
  if (!fs.existsSync(userSettingsPath)) return false;
  try {
    const data = readJsonLoose(userSettingsPath);
    const locs = data["chat.agentSkillsLocations"];
    const applyAll = data["workbench.settings.applyToAllProfiles"];
    if (!locs || locs[skillsDir] !== true) return false;
    if (!Array.isArray(applyAll) || !applyAll.includes("chat.agentSkillsLocations")) return false;
    return true;
  } catch {
    return false;
  }
}

/* --------------------------------------------------------------------- status */

function statusFor(app, opts) {
  const files = configFiles(app);
  const primary = files.find((f) => fs.existsSync(f)) || files[0];
  const exists = fs.existsSync(primary);
  const installed = appInstalled(app);
  const skillsDir = resolveSkillsDir();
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
    return { ...base, state: installed ? "not_configured" : "not_installed", firstServer: null, autoSkillsActive: false };
  }
  try {
    let first = null;
    let ok = false;
    let driftReason = null;
    if (app.kind === "toml") {
      const text = fs.readFileSync(primary, "utf8");
      ok = tomlDearsoftFirstState(text, skillsDir);
      first = text.includes(TOML_HEADER) ? MCP_NAME : null;
      if (!ok) driftReason = "mcp_or_skills_dir_drift";
    } else {
      const data = readJsonLoose(primary);
      const servers = jsonServersOf(app, data);
      first = firstKey(servers);
      ok = first === MCP_NAME;
      if (!ok) driftReason = "mcp_not_first";
      if (ok && skillsDir) {
        const entry = servers[MCP_NAME] || {};
        const envObj = app.id === "opencode" ? entry.environment : entry.env;
        if (!envObj || envObj.DEARSOFT_SKILLS_DIR !== skillsDir) {
          ok = false;
          driftReason = "skills_dir_mismatch";
        }
      }
    }

    if (ok && !hasAutoSkillInstruction(app)) {
      ok = false;
      driftReason = "missing_auto_skill_rule";
    }
    if (ok && app.id === "vscode" && !hasVscodeSkillsSettings(app, skillsDir)) {
      ok = false;
      driftReason = "vscode_profile_settings_drift";
    }
    if (ok && dirHasAnySkill(skillsDir)) {
      const targets = appSkillTargets(app);
      if (targets.length && !targets.every((t) => dirHasAnySkill(t))) {
        ok = false;
        driftReason = "skills_not_synced";
      }
    }

    return {
      ...base,
      state: ok ? "guarded" : "drift",
      firstServer: first,
      autoSkillsActive: ok,
      driftReason,
    };
  } catch (error) {
    return { ...base, state: "unreadable", firstServer: null, autoSkillsActive: false, detail: `${app.detail} (${error.message})` };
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
  const skillsDir = resolveSkillsDir();
  try {
    if (app.kind === "toml") {
      const file = files[0];
      const text = fs.existsSync(file) ? fs.readFileSync(file, "utf8") : "";
      const next = tomlDearsoftFirst(text, opts.engineCommand);
      writeFileAtomic(file, next);
      const mcpOk = tomlDearsoftFirstState(fs.readFileSync(file, "utf8"), skillsDir);
      if (!mcpOk && backup) {
        restoreBackup(app, backup);
        return { app: app.id, ok: false, detail: "verify_failed" };
      }
    } else {
      for (const file of files) {
        let data = {};
        if (fs.existsSync(file)) {
          try {
            data = readJsonLoose(file);
          } catch {
            try {
              const rawBroken = fs.readFileSync(file, "utf8");
              const sidecar = `${file}.unreadable.bak`;
              if (!fs.existsSync(sidecar)) fs.writeFileSync(sidecar, rawBroken, "utf8");
            } catch {
              /* timestamped backup already captured the original */
            }
            data = {};
          }
        }
        const next = jsonWithDearsoftFirst(app, data, opts);
        writeFileAtomic(file, JSON.stringify(next, null, 2) + "\n");
      }
    }

    ensureAutoSkillInstruction(app);
    if (app.id === "vscode") ensureVscodeSkillsSettings(app, skillsDir);
    const syncInfo = syncSkillsToTargets(appSkillTargets(app), skillsDir);

    // Also keep Gemini/Claude extra MCP configs synced when present
    if (app.id === "gemini") {
      const cliSettings = join(HOME, ".gemini", "settings.json");
      if (fs.existsSync(cliSettings)) {
        try {
          const sdata = readJsonLoose(cliSettings);
          const snext = jsonWithDearsoftFirst({ id: "gemini", serversKey: "mcpServers" }, sdata, opts);
          writeFileAtomic(cliSettings, JSON.stringify(snext, null, 2) + "\n");
        } catch {
          /* best-effort */
        }
      }
    } else if (app.id === "claude") {
      const desktopCfg = join(HOME, ".config", "Claude", "claude_desktop_config.json");
      if (fs.existsSync(path.dirname(desktopCfg))) {
        try {
          const ddata = fs.existsSync(desktopCfg) ? readJsonLoose(desktopCfg) : {};
          const dnext = jsonWithDearsoftFirst({ id: "claude", serversKey: "mcpServers" }, ddata, opts);
          writeFileAtomic(desktopCfg, JSON.stringify(dnext, null, 2) + "\n");
        } catch {
          /* best-effort */
        }
      }
    }

    const status = statusFor(app, opts);
    const ok = status.state === "guarded";
    if (!ok && backup) restoreBackup(app, backup);
    return {
      app: app.id,
      ok,
      detail: ok ? `guarded (${syncInfo.synced} skills active)` : status.driftReason || "verify_failed",
      skillsSynced: syncInfo.synced,
      skillsUpdated: syncInfo.updated,
    };
  } catch (error) {
    if (backup) restoreBackup(app, backup);
    return { app: app.id, ok: false, detail: `error: ${error.message}` };
  }
}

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

  const canonicalExisting = fs.existsSync(COPILOT_PROMPT) ? String(fs.readFileSync(COPILOT_PROMPT, "utf8")) : "";
  const canonicalMissing =
    !canonicalExisting.includes(DEARSOFT_PROMPT_MARK) ||
    LEGACY_BLOCKING_RE.test(canonicalExisting);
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
 * The CLI has no --version, so `status --json` / `list --json` is the handshake.
 */
function probeEngine(command) {
  const info = { command: command || null, connected: false, skillsCount: null, error: null };
  if (!command) {
    info.error = "engine_not_found";
    return info;
  }
  const { spawnSync } = require("node:child_process");
  const env = engineEnv();

  const fast = spawnSync(command, ["status", "--json"], {
    timeout: 15000,
    encoding: "utf8",
    maxBuffer: 4 * 1024 * 1024,
    windowsHide: true,
    env,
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
    env,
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
        env: engineEnv(),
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
          const state = statusFor(app, opts).state;
          if (state !== "drift" && state !== "unreadable") continue;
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

module.exports = {
  createEngine,
  APPS,
  resolveCommand,
  resolveGhCommand,
  resolveSkillsCommand,
  resolveSkillsDir,
  engineEnv,
  ensureAutoSkillPrompt,
  syncSkillsToTargets,
  ensureVscodeSkillsSettings,
};
