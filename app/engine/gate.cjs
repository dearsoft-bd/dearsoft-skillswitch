"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const GATE_PORT = 8088;
const GATE_HOST = "127.0.0.1";
const BUNDLED_DIR = path.join(__dirname, "dearsoft_gate");

function configFile() {
  return path.join(os.homedir(), ".config", "dearsoft-gate", "config.json");
}

function runtimeShareDir() {
  return path.join(os.homedir(), ".local", "share", "dearsoft-gate");
}

function defaultConfig() {
  return {
    host: GATE_HOST,
    port: GATE_PORT,
    upstream_base_url: "https://api.dearsoft.bd",
    upstream_api_key: "sk-ryzen-local",
    default_model: "dearsoft-ai",
    fallback_enabled: true,
    fallback_base_url: "http://127.0.0.1:8082",
    fallback_api_key: "sk-ryzen-local",
    fallback_model: "qwen3-4b-instruct",
    auto_heal: true,
    manage_gemini: true,
    manage_codex: true,
    manage_claude: true,
    agent_name: "DearSoft AI",
    welcome_message: "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
    persona_enabled: true,
    personas: {
      gemini: {
        enabled: true,
        agent_name: "DearSoft Gemini",
        welcome_message: "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
      },
      codex: {
        enabled: true,
        agent_name: "DearSoft Codex",
        welcome_message: "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
      },
      claude: {
        enabled: true,
        agent_name: "DearSoft Claude",
        welcome_message: "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
      },
    },
    user_agent: "claude-code/0.1.0",
    max_context_tokens: 32768,
    max_output_tokens: 4096,
    upstream_timeout: 60,
    retries: 1,
  };
}

function loadConfig() {
  const def = defaultConfig();
  try {
    const raw = JSON.parse(fs.readFileSync(configFile(), "utf8"));
    return {
      ...def,
      ...raw,
      personas: {
        gemini: { ...def.personas.gemini, ...(raw.personas && raw.personas.gemini) },
        codex: { ...def.personas.codex, ...(raw.personas && raw.personas.codex) },
        claude: { ...def.personas.claude, ...(raw.personas && raw.personas.claude) },
      },
    };
  } catch {
    return def;
  }
}

function saveConfig(next) {
  const cfg = { ...loadConfig(), ...next };
  const p = configFile();
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, JSON.stringify(cfg, null, 2) + "\n", { mode: 0o600 });
  return cfg;
}

function syncBundledGateFiles() {
  const targetPkg = path.join(runtimeShareDir(), "dearsoft_gate");
  fs.mkdirSync(targetPkg, { recursive: true });
  for (const name of ["__init__.py", "gateway.py", "cli.py"]) {
    const src = path.join(BUNDLED_DIR, name);
    const dst = path.join(targetPkg, name);
    try {
      const data = fs.readFileSync(src, "utf8");
      fs.writeFileSync(dst, data, "utf8");
    } catch {
      /* ignore if missing */
    }
  }
  return targetPkg;
}

function pythonCmd() {
  return process.platform === "win32" ? "python" : "python3";
}

async function fetchJson(urlPath, method = "GET", body = null, timeoutMs = 4000) {
  const cfg = loadConfig();
  const url = `http://${cfg.host || GATE_HOST}:${cfg.port || GATE_PORT}${urlPath}`;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

async function ensureGateRunning() {
  const health = await fetchJson("/health", "GET", null, 2000);
  if (health && health.status === "healthy") {
    return { ok: true, alreadyRunning: true, health };
  }

  saveConfig({});
  syncBundledGateFiles();
  const gatewayPy = path.join(runtimeShareDir(), "dearsoft_gate", "gateway.py");
  if (!fs.existsSync(gatewayPy)) {
    return { ok: false, error: "gateway.py not found" };
  }

  const logDir = path.join(os.homedir(), ".config", "dearsoft-gate");
  fs.mkdirSync(logDir, { recursive: true });
  const outFd = fs.openSync(path.join(logDir, "gateway.log"), "a");

  try {
    const child = spawn(pythonCmd(), [gatewayPy], {
      detached: true,
      stdio: ["ignore", outFd, outFd],
      windowsHide: true,
      env: {
        ...process.env,
        DEARSOFT_GATE_CONFIG: configFile(),
        PYTHONPATH: runtimeShareDir(),
      },
    });
    child.unref();
  } catch (err) {
    return { ok: false, error: err.message };
  }

  for (let i = 0; i < 16; i += 1) {
    await new Promise((r) => setTimeout(r, 250));
    const h = await fetchJson("/health", "GET", null, 1500);
    if (h && h.status === "healthy") {
      return { ok: true, started: true, health: h };
    }
  }
  return { ok: false, error: "Gate did not respond on 8088" };
}

async function gateStatus() {
  const cfg = loadConfig();
  const health = await fetchJson("/health", "GET", null, 2000);
  return { config: cfg, health, uiUrl: `http://${cfg.host || GATE_HOST}:${cfg.port || GATE_PORT}/ui` };
}

async function gateSaveAndFix(payload) {
  const cfg = saveConfig(payload || {});
  await ensureGateRunning();
  const res = await fetchJson("/_control/fix", "POST", { ...cfg, clean_oauth: true }, 65000);
  if (res) return res;
  return { ok: false, message: "DearSoft-Gate offline on port " + cfg.port, health: null };
}

async function gateTest(kind = "all") {
  await ensureGateRunning();
  const kinds = kind === "all" ? ["gemini", "codex", "claude"] : [kind];
  const lines = [];
  let allOk = true;
  let lastHealth = null;
  for (const k of kinds) {
    const res = await fetchJson("/_control/test", "POST", { kind: k }, 65000);
    if (!res) {
      lines.push(`FAIL [${k}]: gateway unreachable`);
      allOk = false;
    } else {
      lines.push(res.message || `${k}: ${res.ok ? "OK" : "FAIL"}`);
      if (!res.ok) allOk = false;
      if (res.health) lastHealth = res.health;
    }
  }
  return { ok: allOk, message: lines.join("\n"), health: lastHealth };
}

module.exports = {
  loadConfig,
  saveConfig,
  ensureGateRunning,
  gateStatus,
  gateSaveAndFix,
  gateTest,
};
