"use strict";

/**
 * Skills auto-update from GitHub.
 *
 * Downloads a skills repository (private repos included) and ingests every
 * SKILL.md into the local engine, then syncs to all agents. Prefers the GitHub
 * CLI for the download; falls back to `git clone` with the token passed through
 * environment config so it never appears in the process arguments.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { Readable } = require("node:stream");
const { pipeline } = require("node:stream/promises");
const { engineEnv, resolveSkillsDir, resolveGhCommand } = require("./core.cjs");

const DEFAULT_REPO = "dearsoft-bd/dearsoft-skills-private";

async function hasGh() {
  const gh = resolveGhCommand();
  if (!gh) return false;
  const res = await run(gh, ["auth", "status"]);
  return res.ok;
}

function runToFile(command, args, target, env) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(command, args, { env: env || process.env, windowsHide: true });
    } catch (error) {
      return resolve({ ok: false, error: error.message });
    }
    const out = fs.createWriteStream(target);
    let stderr = "";
    child.stdout.pipe(out);
    child.stderr.on("data", (chunk) => {
      stderr += chunk.toString().slice(0, 2000);
    });
    const timer = setTimeout(() => {
      try { child.kill(); } catch { /* already gone */ }
    }, 10 * 60 * 1000);
    child.on("error", (error) => {
      clearTimeout(timer);
      resolve({ ok: false, error: error.message });
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      out.end(() => resolve({ ok: code === 0, code, stderr }));
    });
  });
}

function run(command, args, opts = {}) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(command, args, { windowsHide: true, env: opts.env || process.env });
    } catch (error) {
      return resolve({ ok: false, error: error.message });
    }
    let stdout = "";
    let stderr = "";
    const cap = 4 * 1024 * 1024;
    child.stdout.on("data", (c) => {
      if (stdout.length < cap) stdout += c.toString();
    });
    child.stderr.on("data", (c) => {
      if (stderr.length < cap) stderr += c.toString();
    });
    child.on("error", (error) => resolve({ ok: false, error: error.message }));
    child.on("close", (code) => resolve({ ok: code === 0, code, stdout, stderr }));
  });
}

function findSkillsRoot(root) {
  const queue = [root];
  for (let depth = 0; depth < 4 && queue.length; depth += 1) {
    const level = queue.splice(0, queue.length);
    for (const dir of level) {
      let entries = [];
      try {
        entries = fs.readdirSync(dir, { withFileTypes: true });
      } catch {
        continue;
      }
      if (entries.some((e) => e.isDirectory() && e.name === "skills")) {
        return path.join(dir, "skills");
      }
      for (const entry of entries) {
        if (entry.isDirectory() && !entry.name.startsWith(".")) queue.push(path.join(dir, entry.name));
      }
    }
  }
  return null;
}

async function updateSkillsFromGithub({ repo = DEFAULT_REPO, ref = "main", token = null, cli, onProgress }) {
  const progress = (detail) => onProgress && onProgress(detail);
  if (!cli) return { ok: false, detail: "skills engine not connected" };
  const work = fs.mkdtempSync(path.join(os.tmpdir(), "skillswitch-gh-"));
  const tarball = path.join(work, "repo.tar.gz");
  let sourceDir = null;
  try {
    progress("Checking GitHub…");
    if (await hasGh()) {
      const gh = resolveGhCommand();
      progress("Downloading from GitHub…");
      const res = await runToFile(gh, ["api", `repos/${repo}/tarball/${ref}`], tarball);
      if (!res.ok || !fs.existsSync(tarball) || fs.statSync(tarball).size === 0) {
        return { ok: false, detail: res.stderr || "download failed" };
      }
      const extractDir = path.join(work, "src");
      fs.mkdirSync(extractDir, { recursive: true });
      const untar = await run("tar", ["-xzf", tarball, "-C", extractDir]);
      if (!untar.ok) return { ok: false, detail: `extract failed: ${untar.stderr || untar.error}` };
      sourceDir = extractDir;
    } else if (token) {
      progress("Cloning from GitHub…");
      const cloneDir = path.join(work, "repo");
      const auth = Buffer.from(`x-access-token:${token}`).toString("base64");
      const res = await run("git", ["clone", "--depth", "1", "--branch", ref, `https://github.com/${repo}.git`, cloneDir], {
        env: {
          ...process.env,
          GIT_CONFIG_COUNT: "1",
          GIT_CONFIG_KEY_0: "http.https://github.com/.extraheader",
          GIT_CONFIG_VALUE_0: `AUTHORIZATION: basic ${auth}`,
        },
      });
      if (!res.ok) return { ok: false, detail: `clone failed: ${res.stderr || res.error}` };
      sourceDir = cloneDir;
    } else {
      // Publicly readable repository: download the tarball anonymously, so a
      // fresh machine can update skills without any GitHub login.
      progress("Downloading from GitHub (public)…");
      const res = await fetch(`https://codeload.github.com/${repo}/tar.gz/${ref}`, {
        headers: { "User-Agent": "DearSoft-SkillSwitch" },
      });
      if (!res.ok) {
        return { ok: false, detail: `GitHub is not connected and the repository is not public (HTTP ${res.status})` };
      }
      await pipeline(Readable.fromWeb(res.body), fs.createWriteStream(tarball));
      const extractDir = path.join(work, "src");
      fs.mkdirSync(extractDir, { recursive: true });
      const untar = await run("tar", ["-xzf", tarball, "-C", extractDir]);
      if (!untar.ok) return { ok: false, detail: `extract failed: ${untar.stderr || untar.error}` };
      sourceDir = extractDir;
    }

    const skillsRoot = findSkillsRoot(sourceDir);
    if (!skillsRoot) return { ok: false, detail: "no skills folder found in the repository" };
    const count = fs.readdirSync(skillsRoot, { withFileTypes: true }).filter((e) => e.isDirectory()).length;
    progress(`Importing ${count} skills…`);
    const skillsDir = resolveSkillsDir() || path.join(os.homedir(), ".agents", "skills");
    fs.mkdirSync(skillsDir, { recursive: true });
    const ingest = await run(cli, ["batch-ingest", "-d", skillsDir, skillsRoot], { env: engineEnv() });
    if (!ingest.ok) return { ok: false, detail: `ingest failed: ${(ingest.stderr || ingest.error || "").slice(0, 300)}` };
    progress("Syncing to AI apps…");
    const sync = await run(cli, ["sync", "--target", "all"]);
    if (!sync.ok) return { ok: false, detail: `sync failed: ${(sync.stderr || sync.error || "").slice(0, 300)}` };
    return { ok: true, detail: `${count} skills updated from ${repo}`, repo, at: new Date().toISOString() };
  } finally {
    await fs.promises.rm(work, { recursive: true, force: true }).catch(() => {});
  }
}

module.exports = { updateSkillsFromGithub, DEFAULT_REPO };
