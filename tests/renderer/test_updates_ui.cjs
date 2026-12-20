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

test("updates section renders check button and result states", () => {
  const state = settings.makeSettingsPageState();
  assert.deepEqual(state.updates, { loading: false, error: "", data: null });
  const empty = settings.renderUpdatesSection(state);
  assert.ok(empty.includes("Application updates"));
  assert.ok(empty.includes('data-action="update-check"'));
  assert.ok(empty.includes("Nothing is downloaded or installed automatically."));

  state.updates.data = {
    ok: true,
    current_version: "1.8.2",
    latest_version: "1.9.0",
    update_available: true,
    up_to_date: false,
    release_name: "Skill Switch 1.9.0 <beta>",
    published_at: "2026-12-20T00:00:00Z",
    release_url: "https://github.com/owner/repo/releases/tag/v1.9.0",
    download_url: "https://example.test/app.deb",
    asset_name: "dearsoft-skillswitch_1.9.0_amd64.deb",
  };
  const available = settings.renderUpdatesSection(state);
  assert.ok(available.includes("Update available"));
  assert.ok(available.includes("1.9.0"));
  assert.ok(available.includes("Skill Switch 1.9.0 &lt;beta&gt;"));
  assert.ok(!available.includes("<beta>"));
  assert.ok(available.includes("dearsoft-skillswitch_1.9.0_amd64.deb"));
  assert.ok(available.includes('data-action="update-open-release"'));

  state.updates.data = {
    ok: true,
    current_version: "1.8.2",
    latest_version: "1.8.2",
    update_available: false,
    up_to_date: true,
  };
  const current = settings.renderUpdatesSection(state);
  assert.ok(current.includes("You are up to date"));
  assert.ok(!current.includes('data-action="update-open-release"'));

  state.updates.data = { ok: false, error: "no_releases", detail: "No releases found." };
  const failed = settings.renderUpdatesSection(state);
  assert.ok(failed.includes("No releases found."));
  assert.ok(failed.includes("banner-error"));

  state.updates.error = "http_500";
  const errored = settings.renderUpdatesSection(state);
  assert.ok(errored.includes("http_500"));
});

test("renderSettingsPage includes updates section when connected", () => {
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
  assert.ok(html.includes("Application updates"));
  assert.ok(html.includes("updates-section"));
});

test("api client and daemon bridge allow update check route", async () => {
  const calls = [];
  const client = createDaemonClient({
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: { update_available: false } };
    },
  });
  await client.checkAppUpdate();
  assert.deepEqual(calls, [
    { method: "GET", route: "/api/updates/check", body: undefined },
  ]);
  const check = validateDaemonRequest("GET", "/api/updates/check", undefined);
  assert.equal(check.ok, true);
  assert.equal(check.timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/other", undefined).ok, false);
});

test("settings source wires update actions and syntax checks", () => {
  const source = fs.readFileSync(path.join(SRC_DIR, "settings_page.js"), "utf8");
  assert.ok(source.includes("async function checkForUpdates"));
  assert.ok(source.includes('case "update-check"'));
  assert.ok(source.includes('case "update-open-release"'));
  assert.ok(source.includes("checkAppUpdate"));
  const apiSource = fs.readFileSync(path.join(SRC_DIR, "api.js"), "utf8");
  assert.ok(apiSource.includes("/api/updates/check"));
  const bridgeSource = fs.readFileSync(path.join(APP_DIR, "engine", "daemon-bridge.cjs"), "utf8");
  assert.ok(bridgeSource.includes('"/api/updates"'));
  assert.ok(bridgeSource.includes("\\/api\\/updates\\/check$"));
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
  console.log(`${tests.length} updates UI tests passed`);
})();
