"use strict";

const { spawnSync } = require("node:child_process");
const { resolveCommand } = require("./core.cjs");

const PROVIDERS = [
  {
    id: "nvidia",
    label: "NVIDIA NIM",
    kind: "http",
    baseUrl: "https://integrate.api.nvidia.com/v1",
    docs: "https://build.nvidia.com",
    hint: "API key from build.nvidia.com",
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    kind: "http",
    baseUrl: "https://openrouter.ai/api/v1",
    docs: "https://openrouter.ai/keys",
    hint: "API key from openrouter.ai/keys",
  },
  {
    id: "antigravity",
    label: "Antigravity CLI",
    kind: "cli",
    commands: ["agy", "antigravity"],
    docs: "https://antigravity.google",
    hint: "Detected from the installed CLI",
  },
];

function findByPath(names) {
  const path = require("node:path");
  const fs = require("node:fs");
  const dirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const name of names) {
    for (const dir of dirs) {
      for (const ext of process.platform === "win32" ? [".exe", ".cmd", ".bat", ""] : [""]) {
        const candidate = path.join(dir, name + ext);
        try {
          if (fs.statSync(candidate).isFile()) return candidate;
        } catch {
          /* next */
        }
      }
    }
  }
  return null;
}

async function testHttp(provider, apiKey, timeoutMs = 15000) {
  const started = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const headers = { Accept: "application/json" };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  try {
    const res = await fetch(`${provider.baseUrl}/models`, { headers, signal: controller.signal });
    const latencyMs = Date.now() - started;
    let models = null;
    try {
      const body = await res.json();
      const list = Array.isArray(body) ? body : body && body.data;
      models = Array.isArray(list) ? list.length : null;
    } catch {
      /* non-JSON body is still a reachable endpoint */
    }
    if (res.status === 401 || res.status === 403) {
      return { ok: false, reachable: true, status: res.status, latencyMs, models, error: "auth_required" };
    }
    return {
      ok: res.ok,
      reachable: true,
      status: res.status,
      latencyMs,
      models,
      error: res.ok ? null : `http_${res.status}`,
    };
  } catch (error) {
    return {
      ok: false,
      reachable: false,
      status: null,
      latencyMs: Date.now() - started,
      models: null,
      error: error.name === "AbortError" ? "timeout" : error.code || error.message,
    };
  } finally {
    clearTimeout(timer);
  }
}

function testCli(provider) {
  const command = resolveCommand(provider.commands) || findByPath(provider.commands);
  if (!command) return { ok: false, reachable: false, error: "not_installed" };
  const started = Date.now();
  const res = spawnSync(command, ["--version"], { timeout: 15000, encoding: "utf8", windowsHide: true });
  const version = (res.stdout || "").trim().split(/\s+/)[0] || null;
  return {
    ok: !res.error && res.status === 0,
    reachable: true,
    command,
    version,
    latencyMs: Date.now() - started,
    error: res.error ? res.error.code : res.status === 0 ? null : `exit_${res.status}`,
  };
}

async function testProvider(provider, apiKey) {
  if (provider.kind === "cli") return testCli(provider);
  return testHttp(provider, apiKey);
}

module.exports = { PROVIDERS, testProvider };
