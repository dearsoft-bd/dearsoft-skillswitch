"use strict";

/**
 * Skill import from a URL.
 *
 * Accepts the URL shapes people actually paste:
 *   https://github.com/o/r/blob/main/skills/x/SKILL.md   (file)
 *   https://github.com/o/r/tree/main/skills/x            (folder -> its SKILL.md)
 *   https://raw.githubusercontent.com/.../SKILL.md       (raw)
 *   any https://.../SKILL.md
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { engineEnv, resolveSkillsDir } = require("./core.cjs");

const FRONTMATTER = /^---\s*[\s\S]*?name:\s*\S+[\s\S]*?description:\s*\S+/m;

function isPrivateHost(host) {
  return /^(localhost|127\.|10\.|192\.168\.|169\.254\.|0\.)/.test(host);
}

function resolveTarget(input) {
  let url;
  try {
    url = new URL(String(input || "").trim());
  } catch {
    return { error: "That is not a valid URL." };
  }
  if (url.protocol !== "https:") return { error: "Only https:// URLs are supported." };
  if (isPrivateHost(url.hostname)) return { error: "Local addresses are not allowed." };

  const parts = url.pathname.split("/").filter(Boolean);
  if (url.hostname === "github.com") {
    const [owner, repo] = parts;
    if (!owner || !repo) return { error: "Unrecognised GitHub URL." };
    const kind = parts[2];
    if (kind === "blob" || kind === "tree") {
      const branch = parts[3];
      const rest = parts.slice(4).join("/");
      if (!branch || !rest) {
        return { error: "Paste the SKILL.md file URL or the skill folder URL (…/tree/main/skills/name)." };
      }
      const filePath = kind === "blob" ? rest : `${rest.replace(/\/+$/, "")}/SKILL.md`;
      return { kind: "file", raw: `https://raw.githubusercontent.com/${owner}/${repo}/${branch}/${filePath}` };
    }
    if (parts.length === 2) {
      return {
        error:
          "That is a repository URL. Open the skill folder, then copy its URL (it contains /tree/main/skills/…) or the SKILL.md file URL.",
      };
    }
    return { error: "Use a /blob/ or /tree/ GitHub URL." };
  }
  if (url.hostname === "raw.githubusercontent.com") return { kind: "file", raw: url.toString() };
  if (/\.md$/i.test(url.pathname)) return { kind: "file", raw: url.toString() };
  return { error: "Paste a SKILL.md URL or a GitHub skill-folder URL." };
}

async function download(raw, token) {
  const headers = { "User-Agent": "DearSoft-SkillSwitch" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(raw, { headers });
  if (!res.ok) return { ok: false, status: res.status, detail: res.status === 404 ? "not found (private repo? connect GitHub first)" : `HTTP ${res.status}` };
  const text = await res.text();
  if (text.length > 512 * 1024) return { ok: false, detail: "skill file too large (max 512 KB)" };
  if (!FRONTMATTER.test(text.slice(0, 4000))) return { ok: false, detail: "not a skill file (missing name/description frontmatter)" };
  return { ok: true, text };
}

async function importSkill({ input, cli, token, onProgress }) {
  const target = resolveTarget(input);
  if (target.error) return { ok: false, detail: target.error };
  if (!cli) return { ok: false, detail: "skills engine not connected" };
  if (onProgress) onProgress(`Downloading ${target.raw}`);
  const got = await download(target.raw, token);
  if (!got.ok) return { ok: false, detail: got.detail };

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "skillswitch-import-"));
  const file = path.join(dir, "SKILL.md");
  try {
    fs.writeFileSync(file, got.text);
    const dirPath = resolveSkillsDir() || path.join(os.homedir(), ".agents", "skills");
    fs.mkdirSync(dirPath, { recursive: true });
    const res = spawnSync(cli, ["ingest", "-d", dirPath, file], {
      timeout: 180000,
      encoding: "utf8",
      windowsHide: true,
      maxBuffer: 32 * 1024 * 1024,
      env: engineEnv(),
    });
    const output = `${res.stdout || ""}${res.stderr || ""}`.trim();
    const ok = !res.error && res.status === 0 && !/REJECTED/.test(output);
    return {
      ok,
      detail: output.split("\\n").filter(Boolean).slice(0, 3).join(" | ") || (ok ? "imported" : "ingest failed"),
    };
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

function importFolder({ folder, cli }) {
  if (!cli) return { ok: false, detail: "skills engine not connected" };
  const dir = String(folder || "");
  if (!fs.existsSync(dir) || !fs.statSync(dir).isDirectory()) return { ok: false, detail: "folder not found" };
  const skillsDir = resolveSkillsDir() || path.join(os.homedir(), ".agents", "skills");
  fs.mkdirSync(skillsDir, { recursive: true });
  const env = engineEnv();

  // a single skill folder, a "skills/" root, or a directory of skill folders
  const single = path.join(dir, "SKILL.md");
  if (fs.existsSync(single)) {
    const res = spawnSync(cli, ["ingest", "-d", skillsDir, single], { timeout: 180000, encoding: "utf8", maxBuffer: 32 * 1024 * 1024, env });
    const out = `${res.stdout || ""}${res.stderr || ""}`.trim();
    return { ok: !res.error && res.status === 0, detail: out.split("\n").filter(Boolean).slice(0, 3).join(" | ") };
  }
  const roots = [path.join(dir, "skills"), dir];
  const root = roots.find((r) => {
    try {
      return fs.readdirSync(r, { withFileTypes: true }).some((e) => e.isDirectory() && fs.existsSync(path.join(r, e.name, "SKILL.md")));
    } catch {
      return false;
    }
  });
  if (!root) return { ok: false, detail: "no SKILL.md files found in that folder" };
  const res = spawnSync(cli, ["batch-ingest", "-d", skillsDir, root], { timeout: 300000, encoding: "utf8", maxBuffer: 64 * 1024 * 1024, env });
  const out = `${res.stdout || ""}${res.stderr || ""}`.trim();
  const summary = out.split("\n").filter((l) => /Summary:|ADDED|UPDATED/.test(l)).slice(-2).join(" | ");
  return { ok: !res.error && res.status === 0, detail: summary || out.slice(0, 200) || "imported" };
}

module.exports = { importSkill, importFolder, resolveTarget };
