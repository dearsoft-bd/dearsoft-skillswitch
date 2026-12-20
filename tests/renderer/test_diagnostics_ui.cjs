"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP_DIR = path.resolve(__dirname, "../../app");
const SRC_DIR = path.join(APP_DIR, "renderer", "src", "shell");

const settings = require(path.join(SRC_DIR, "settings_page.js"));
const { createDaemonClient } = require(path.join(SRC_DIR, "api.js"));
const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("diagnostics section markup renders local checks, ports, proxies and public IP", () => {
  const state = settings.makeSettingsPageState();
  assert.deepEqual(state.diagnostics, {
    loading: false,
    externalLoading: false,
    error: "",
    externalError: "",
    data: null,
  });
  const empty = settings.renderDiagnosticsSection(state);
  assert.ok(empty.includes("Network &amp; IP diagnostics"));
  assert.ok(empty.includes('data-action="diagnostics-run"'));
  assert.ok(empty.includes('data-action="diagnostics-public-ip"'));
  assert.ok(empty.includes("No diagnostics run yet."));

  state.diagnostics.data = {
    hostname: "demo-host",
    platform: "linux",
    addresses: ["192.168.1.5", "<script>x</script>"],
    ports: [
      { port: 8768, label: "desktop daemon", state: "open" },
      { port: 8766, label: "token gate", state: "closed" },
    ],
    proxies: [
      { name: "HTTP_PROXY", value: "http://***@proxy.local:8080" },
    ],
    external_checked: true,
    public_ip: "203.0.113.7",
    public_ip_error: null,
  };
  const html = settings.renderDiagnosticsSection(state);
  assert.ok(html.includes("demo-host"));
  assert.ok(html.includes("127.0.0.1:8768"));
  assert.ok(html.includes("desktop daemon"));
  assert.ok(html.includes("open"));
  assert.ok(html.includes("closed"));
  assert.ok(html.includes("HTTP_PROXY"));
  assert.ok(html.includes("http://***@proxy.local:8080"));
  assert.ok(html.includes("203.0.113.7"));
  assert.ok(html.includes("&lt;script&gt;x&lt;/script&gt;"));
  assert.ok(!html.includes("<script>"));

  state.diagnostics.data.external_checked = false;
  state.diagnostics.data.public_ip = null;
  let notChecked = settings.renderDiagnosticsSection(state);
  assert.ok(notChecked.includes("not checked"));

  state.diagnostics.data.external_checked = true;
  state.diagnostics.data.public_ip = null;
  state.diagnostics.data.public_ip_error = "offline";
  notChecked = settings.renderDiagnosticsSection(state);
  assert.ok(notChecked.includes("offline"));
  assert.ok(notChecked.includes("banner-error") === false);

  state.diagnostics.error = "daemon_timeout";
  const errored = settings.renderDiagnosticsSection(state);
  assert.ok(errored.includes("daemon_timeout"));
  assert.ok(errored.includes("banner-error"));
});

test("renderSettingsPage includes diagnostics section when connected", () => {
  const state = settings.makeSettingsPageState();
  state.connection.connected = true;
  state.settings = {
    theme: "system",
    language: "en",
    preferred_terminal: "",
    backup_auto_interval_hours: 0,
    backup_retention: 10,
  };
  state.featureFlags = {};
  const html = settings.renderSettingsPage(state);
  assert.ok(html.includes("Network &amp; IP diagnostics"));
  assert.ok(html.includes("settings-section diagnostics-section"));
});

test("api client and daemon bridge allow diagnostics network route", async () => {
  const calls = [];
  const client = createDaemonClient({
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: { hostname: "demo-host" } };
    },
  });
  await client.networkDiagnostics();
  await client.networkDiagnostics({ external: true });
  assert.deepEqual(calls, [
    { method: "GET", route: "/api/diagnostics/network", body: undefined },
    { method: "GET", route: "/api/diagnostics/network?external=1", body: undefined },
  ]);
  const check = validateDaemonRequest("GET", "/api/diagnostics/network?external=1", undefined);
  assert.equal(check.ok, true);
  assert.equal(check.timeoutMs, 10000);
  assert.equal(validateDaemonRequest("GET", "/api/other", undefined).ok, false);
});

test("settings source wires diagnostics actions and syntax checks", () => {
  const source = fs.readFileSync(path.join(SRC_DIR, "settings_page.js"), "utf8");
  assert.ok(source.includes("refreshDiagnostics"));
  assert.ok(source.includes('case "diagnostics-run"'));
  assert.ok(source.includes('case "diagnostics-public-ip"'));
  assert.ok(source.includes("networkDiagnostics"));
  const apiSource = fs.readFileSync(path.join(SRC_DIR, "api.js"), "utf8");
  assert.ok(apiSource.includes("/api/diagnostics/network"));
  const bridgeSource = fs.readFileSync(path.join(APP_DIR, "engine", "daemon-bridge.cjs"), "utf8");
  assert.ok(bridgeSource.includes('"/api/diagnostics"'));
  const css = fs.readFileSync(path.join(APP_DIR, "renderer", "shell.css"), "utf8");
  assert.ok(css.includes(".diagnostics-grid"));
});

(async () => {
  let failed = 0;
  for (const t of tests) {
    let timer = null;
    try {
      const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("test timeout")), 5000);
      });
      await Promise.race([t.fn(), timeout]);
      console.log(`ok - ${t.name}`);
    } catch (error) {
      failed += 1;
      console.error(`FAIL - ${t.name}`);
      console.error(error && error.stack ? error.stack : error);
    } finally {
      if (timer) clearTimeout(timer);
    }
  }
  if (failed) process.exit(1);
  console.log(`${tests.length} diagnostics UI tests passed`);
})();
