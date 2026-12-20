"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP_DIR = path.resolve(__dirname, "../../app");
const { buildProviderTrayTemplate, formatQuota } = require(path.join(APP_DIR, "engine", "tray-providers.cjs"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("tray template shows a disabled hint when the daemon is not connected", () => {
  const template = buildProviderTrayTemplate({ apps: [] }, { connected: false });
  assert.equal(template.length, 1);
  assert.equal(template[0].enabled, false);
  assert.ok(template[0].label.includes("Connect"));
});

test("tray template shows loading or error placeholder before data arrives", () => {
  const loading = buildProviderTrayTemplate({ apps: [] }, { connected: true });
  assert.equal(loading.length, 1);
  assert.equal(loading[0].enabled, false);
  assert.ok(loading[0].label.includes("No provider data"));

  const errored = buildProviderTrayTemplate(
    { apps: [], error: "daemon_timeout" },
    { connected: true }
  );
  assert.ok(errored[0].label.includes("daemon_timeout"));
});

test("tray template builds per-app submenus with switch callbacks", () => {
  const switched = [];
  const data = {
    apps: [
      {
        id: "claude",
        label: "Claude Code",
        active_card_id: "c1",
        cards: [
          { id: "c1", name: "Acme", kind: "api_key", category: "vendor", enabled: true },
          { id: "c2", name: "Beta", kind: "api_key", category: "custom", enabled: false },
        ],
      },
      {
        id: "codex",
        label: "Codex",
        active_card_id: null,
        cards: [{ id: "x1", name: "OpenAIish", kind: "api_key", enabled: true }],
      },
    ],
  };
  const template = buildProviderTrayTemplate(data, {
    connected: true,
    onSwitch: (appId, cardId) => switched.push([appId, cardId]),
  });
  assert.equal(template.length, 2);
  assert.equal(template[0].label, "Claude Code — Acme");
  assert.equal(template[1].label, "Codex — Official");
  assert.equal(template[0].submenu.length, 4);
  assert.equal(template[0].submenu[0].label, "Acme");
  assert.equal(template[0].submenu[0].type, "radio");
  assert.equal(template[0].submenu[0].checked, true);
  assert.equal(template[0].submenu[1].label, "Beta (disabled)");
  assert.equal(template[0].submenu[1].checked, false);
  assert.equal(template[0].submenu[2].type, "separator");
  assert.equal(template[0].submenu[3].label, "Official login");
  assert.equal(template[0].submenu[3].checked, false);

  template[0].submenu[1].click();
  template[0].submenu[3].click();
  template[1].submenu[2].click();
  assert.deepEqual(switched, [
    ["claude", "c2"],
    ["claude", null],
    ["codex", null],
  ]);
  assert.equal(template[1].submenu[template[1].submenu.length - 1].checked, true);
});

test("quota summaries format plans and appear in tray labels", () => {
  assert.equal(formatQuota(null), "");
  assert.equal(formatQuota({ ok: false, error: "http_500" }), "quota error");
  assert.equal(formatQuota({ valid: false }), "quota invalid");
  assert.equal(formatQuota({ plans: [] }), "");
  assert.equal(
    formatQuota({ valid: true, primary: { plan_name: "Plus", remaining: 40, total: 100, unit: "USD" } }),
    "Plus: 40 USD left · 40%"
  );
  assert.equal(
    formatQuota({ primary: { remaining: 74, unit: "%" } }),
    "74% left"
  );
  assert.equal(
    formatQuota({ primary: { used: 12.5, unit: "requests", extra: "resets 10:00" } }),
    "12.5 requests used · resets 10:00"
  );
  assert.equal(
    formatQuota({ primary: { total: 500, unit: "calls" } }),
    "500 calls total"
  );
  const data = {
    apps: [
      {
        id: "claude",
        label: "Claude Code",
        active_card_id: "c1",
        cards: [
          { id: "c1", name: "Acme", enabled: true },
          { id: "c2", name: "Beta", enabled: false },
          { id: "c3", name: "Gamma", enabled: true },
        ],
      },
    ],
    quotaByCard: {
      c1: { valid: true, primary: { plan_name: "Plus", remaining: 40, total: 100, unit: "USD" } },
      c2: { ok: false, error: "http_500" },
      c3: { valid: true, primary: { plan_name: "Pro", remaining: 3, unit: "days" } },
    },
  };
  const template = buildProviderTrayTemplate(data, { connected: true });
  assert.equal(template[0].label, "Claude Code — Acme · Plus: 40 USD left · 40%");
  assert.equal(template[0].submenu[0].label, "Acme — Plus: 40 USD left · 40%");
  assert.equal(template[0].submenu[1].label, "Beta (disabled) — quota error");
  assert.equal(template[0].submenu[2].label, "Gamma — Pro: 3 days left");
  const explicit = buildProviderTrayTemplate(data, {
    connected: true,
    quotaByCard: { c1: { valid: true, primary: { remaining: 5, unit: "USD" } } },
  });
  assert.equal(explicit[0].label, "Claude Code — Acme · 5 USD left");
});

test("main.cjs is patched with the tray provider bridge markers", () => {
  const mainPath = path.join(APP_DIR, "main.cjs");
  const text = fs.readFileSync(mainPath, "utf8");
  assert.ok(text.includes('require("./engine/tray-providers.cjs")'));
  assert.ok(text.includes("let trayProviderData = { apps: [], fetchedAt: 0, error: null };"));
  assert.ok(text.includes("async function refreshTrayProviders()"));
  assert.ok(text.includes("switchTrayProvider(appId, cardId)"));
  assert.ok(text.includes("buildProviderTrayTemplate(trayProviderData"));
  assert.ok(text.includes("scheduleTrayProviderRefresh(true)"));
  assert.ok(text.includes("trayProviderTimer = setInterval"));
  assert.ok(text.includes("if (trayProviderTimer) clearInterval(trayProviderTimer);"));
  assert.ok(text.includes('trayDaemonCall("/api/quota/configs")'));
  assert.ok(text.includes("quotaByCard"));
  assert.ok(text.includes('check.route.indexOf("/api/quota/") === 0'));
  const syntax = require("node:child_process").spawnSync(process.execPath, ["--check", mainPath], {
    encoding: "utf8",
  });
  assert.equal(syntax.status, 0, syntax.stderr);
});

let passed = 0;
let failed = 0;
for (const item of tests) {
  try {
    item.fn();
    passed += 1;
  } catch (error) {
    failed += 1;
    console.error(`FAIL: ${item.name}`);
    console.error(error && error.stack ? error.stack : error);
    process.exitCode = 1;
  }
}
if (!failed) console.log(`renderer tray provider tests: ${passed} passed`);
