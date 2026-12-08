"use strict";

/**
 * Skill auto-detect: watches the folders people actually save things into
 * (network downloads, app exports, USB copies, desktop drops) and imports any
 * skill definition it finds, then syncs it to every AI tool.
 *
 * A skill definition is either a folder containing SKILL.md or a Markdown file
 * that starts with YAML frontmatter carrying `name:` and `description:`.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { resolveSkillsDir, engineEnv } = require("./core.cjs");

const MAX_DEPTH = 4;
const MAX_ENTRIES = 800;
const SKIP_DIRS = new Set([
  "node_modules", ".git", ".svn", ".hg", ".venv", "venv", "env", "dist", "build",
  "out", "target", "__pycache__", "site-packages", ".cache", ".npm", ".local",
  "AppData", "Library", "snap", "proc", "sys", "dev", "run", "tmp", "backups",
]);

function looksLikeSkillDir(dir) {
  try {
    return fs.existsSync(path.join(dir, "SKILL.md"));
  } catch {
    return false;
  }
}

function hasFrontmatterName(file) {
  try {
    const stat = fs.statSync(file);
    if (!stat.isFile() || stat.size > 2 * 1024 * 1024) return false;
    const fd = fs.openSync(file, "r");
    const buf = Buffer.alloc(Math.min(4096, stat.size));
    fs.readSync(fd, buf, 0, buf.length, 0);
    fs.closeSync(fd);
    const head = buf.toString("utf8");
    if (!head.trimStart().startsWith("---")) return false;
    const end = head.indexOf("\n---", 3);
    if (end < 0) return false;
    const front = head.slice(0, end);
    return /^name:\s*\S/m.test(front) && /^description:\s*\S/m.test(front);
  } catch {
    return false;
  }
}

/** Breadth-first discovery, depth limited, never descends into a skill folder. */
function discover(roots, skillsDir) {
  const found = [];
  const seenDirs = new Set();
  const queue = roots.map((root) => ({ dir: root, depth: 0 }));
  let visited = 0;

  while (queue.length && visited < MAX_ENTRIES) {
    const { dir, depth } = queue.shift();
    visited += 1;
    let real;
    try {
      real = fs.realpathSync(dir);
    } catch {
      continue;
    }
    if (seenDirs.has(real)) continue;
    seenDirs.add(real);
    if (skillsDir && (real === skillsDir || real.startsWith(skillsDir + path.sep))) continue;

    if (looksLikeSkillDir(real)) {
      found.push({ file: path.join(real, "SKILL.md"), dir: real });
      continue; // a skill folder: do not descend into its references/assets
    }

    let entries = [];
    try {
      entries = fs.readdirSync(real, { withFileTypes: true });
    } catch {
      continue;
    }

    for (const entry of entries) {
      const full = path.join(real, entry.name);
      if (entry.isDirectory()) {
        if (depth >= MAX_DEPTH) continue;
        if (entry.name.startsWith(".")) continue;
        if (SKIP_DIRS.has(entry.name)) continue;
        queue.push({ dir: full, depth: depth + 1 });
      } else if (entry.isFile() && depth < MAX_DEPTH && /\.md$/i.test(entry.name)) {
        if (hasFrontmatterName(full)) found.push({ file: full, dir: real });
      }
    }
  }
  return found;
}

function loadState(file) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8")) || { seen: {} };
  } catch {
    return { seen: {} };
  }
}

function saveState(file, state) {
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(state));
  } catch {
    /* state is best-effort; worst case a skill is re-ingested (idempotent) */
  }
}

function signature(file) {
  try {
    const stat = fs.statSync(file);
    return `${stat.size}:${Math.round(stat.mtimeMs)}`;
  } catch {
    return null;
  }
}

/**
 * One detection pass. Imports only files that are new or changed since the
 * last pass, then syncs the skills library to every configured AI app.
 */
function detectOnce({ cli, roots, stateFile, onProgress }) {
  const skillsDir = resolveSkillsDir() || path.join(os.homedir(), ".agents", "skills");
  const originals = (roots && roots.length ? roots : defaultRoots()).filter((r) => {
    try {
      return fs.statSync(r).isDirectory();
    } catch {
      return false;
    }
  });
  const found = discover(Array.from(new Set(originals)), skillsDir);
  const state = loadState(stateFile);
  const env = engineEnv();
  let imported = 0;
  let skipped = 0;
  let failed = 0;

  for (const item of found) {
    const sig = signature(item.file);
    if (!sig || state.seen[item.file] === sig) {
      skipped += 1;
      continue;
    }
    if (onProgress) onProgress(`importing ${path.basename(item.dir)}…`);
    const res = spawnSync(cli, ["ingest", "-d", skillsDir, item.file], {
      timeout: 120000,
      encoding: "utf8",
      windowsHide: true,
      maxBuffer: 16 * 1024 * 1024,
      env,
    });
    const out = `${res.stdout || ""}${res.stderr || ""}`;
    if (!res.error && res.status === 0) {
      imported += 1;
      state.seen[item.file] = sig;
    } else {
      failed += 1;
      state.seen[item.file] = `${sig}|failed`; // do not retry every minute
    }
  }

  // forget files that disappeared so a re-download is picked up again
  for (const file of Object.keys(state.seen)) {
    if (!fs.existsSync(file)) delete state.seen[file];
  }
  saveState(stateFile, state);

  if (imported > 0) {
    spawnSync(cli, ["sync", "--target", "all"], { timeout: 300000, encoding: "utf8", windowsHide: true, maxBuffer: 16 * 1024 * 1024, env });
  }

  const detail = imported
    ? `${imported} new skill${imported === 1 ? "" : "s"} imported and synced`
    : found.length
      ? `no new skills (${skipped} already known${failed ? `, ${failed} skipped` : ""})`
      : "no skill files found yet";
  return { ok: true, imported, skipped, failed, scanned: found.length, roots: originals.length, detail };
}

function defaultRoots(extra) {
  const home = os.homedir();
  const roots = [
    path.join(home, "Downloads"),
    path.join(home, "Desktop"),
    path.join(home, "Documents"),
    path.join(home, "Skills"),
  ];
  for (const folder of extra || []) {
    if (folder && !roots.includes(folder)) roots.push(folder);
  }
  return roots;
}

function startAutoDetect({ cli, folders, stateFile, intervalMs = 60000, onResult, onProgress }) {
  let running = false;
  let stopped = false;
  const pass = () => {
    if (running || stopped) return;
    running = true;
    try {
      const res = detectOnce({ cli, roots: defaultRoots(folders), stateFile, onProgress });
      if (onResult) onResult(res);
    } catch (error) {
      if (onResult) onResult({ ok: false, detail: String((error && error.message) || error) });
    } finally {
      running = false;
    }
  };
  const timer = setInterval(pass, intervalMs);
  if (timer.unref) timer.unref();
  setTimeout(pass, 20000);
  return {
    pass,
    stop() {
      stopped = true;
      clearInterval(timer);
    },
  };
}

module.exports = { detectOnce, discover, defaultRoots, startAutoDetect };
