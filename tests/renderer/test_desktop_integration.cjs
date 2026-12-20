"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const ENGINE_DIR = path.join(APP_DIR, "engine");
const desktop = require(path.join(ENGINE_DIR, "desktop-integration.cjs"));
const PATCH_SCRIPT = path.join(__dirname, "patch_m5i.py");

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("Deep-link argument extraction and parse", () => {
  assert.equal(desktop.isDeepLink("ccswitch://v1/import?resource=skill&repo=a/b"), true);
  assert.equal(desktop.isDeepLink("dearsoft-skillswitch://v1/import?resource=skill&repo=a/b"), true);
  assert.equal(desktop.isDeepLink("https://example.com"), false);
  assert.equal(desktop.isDeepLink(null), false);
  assert.equal(
    desktop.extractDeepLinkFromArgv(["--hidden", "/usr/bin/app", "dearsoft-skillswitch://v1/import?resource=provider&app=claude&name=X"]),
    "dearsoft-skillswitch://v1/import?resource=provider&app=claude&name=X"
  );
  assert.equal(desktop.extractDeepLinkFromArgv(["--hidden", "foo"]), null);
  assert.equal(desktop.extractDeepLinkFromArgv(null), null);
  const parsed = desktop.parseDeepLink("ccswitch://v1/import?resource=provider&app=claude&name=Relay");
  assert.equal(parsed.scheme, "ccswitch");
  assert.equal(parsed.version, "v1");
  assert.equal(parsed.action, "import");
  assert.equal(parsed.resource, "provider");
  assert.equal(parsed.raw, "ccswitch://v1/import?resource=provider&app=claude&name=Relay");
  const own = desktop.parseDeepLink("dearsoft-skillswitch://v1/import?resource=skill&repo=owner/repo");
  assert.equal(own.scheme, "dearsoft-skillswitch");
  assert.equal(own.resource, "skill");
  assert.equal(desktop.parseDeepLink("https://example.com"), null);
  assert.equal(desktop.parseDeepLink("ccswitch://"), null);
});

test("Desktop settings defaults and hidden-start decision", () => {
  assert.deepEqual(desktop.desktopSettingsDefaults({}), {
    closeToTray: true,
    startHidden: false,
    silentStart: false,
    lightweight: false,
  });
  assert.deepEqual(
    desktop.desktopSettingsDefaults({ closeToTray: false, startHidden: true, lightweight: true }),
    { closeToTray: false, startHidden: true, silentStart: true, lightweight: true }
  );
  assert.equal(desktop.shouldStartHidden({}, ["--hidden"]), true);
  assert.equal(desktop.shouldStartHidden({}, ["--minimized"]), true);
  assert.equal(desktop.shouldStartHidden({}, ["--other"]), false);
  assert.equal(desktop.shouldStartHidden({ startHidden: true }, []), true);
  assert.equal(desktop.shouldStartHidden({ silentStart: true }, []), true);
  assert.equal(desktop.shouldStartHidden({ lightweight: true }, []), true);
  assert.equal(desktop.shouldStartHidden(null, null), false);
});

test("Linux desktop entry is valid and registers both schemes", () => {
  const entry = desktop.buildLinuxDesktopEntry({
    name: "DearSoft Skill Switch",
    execPath: "/opt/DearSoft Skill Switch/app",
    iconPath: "/opt/DearSoft/app/icon.png",
  });
  assert.ok(entry.includes("[Desktop Entry]"));
  assert.ok(entry.includes("Type=Application"));
  assert.ok(entry.includes("Name=DearSoft Skill Switch"));
  assert.ok(entry.includes('Exec="/opt/DearSoft Skill Switch/app" %U'));
  assert.ok(entry.includes("Icon=/opt/DearSoft/app/icon.png"));
  assert.ok(entry.includes("MimeType=x-scheme-handler/ccswitch;x-scheme-handler/dearsoft-skillswitch;"));
  assert.ok(entry.endsWith("\n"));
  const withArgs = desktop.buildLinuxDesktopEntry({
    execPath: "/usr/bin/app",
    extraArgs: ["--hidden"],
    schemes: ["ccswitch", "ignored"],
  });
  assert.ok(withArgs.includes("Exec=/usr/bin/app --hidden %U"));
  assert.ok(withArgs.includes("MimeType=x-scheme-handler/ccswitch;"));
  assert.ok(!withArgs.includes("dearsoft-skillswitch"));
  assert.throws(() => desktop.buildLinuxDesktopEntry({ execPath: "" }));
  const sanitized = desktop.buildLinuxDesktopEntry({ name: "Line\nBreak", execPath: "/usr/bin/app" });
  assert.ok(sanitized.includes("Name=Line Break"));
  assert.ok(!sanitized.includes("Line\nBreak"));
});

test("Protocol registration descriptors", () => {
  assert.equal(desktop.protocolRegistration("https", "/usr/bin/app", {}), null);
  assert.deepEqual(desktop.protocolRegistration("ccswitch", "/usr/bin/app", {}), {
    scheme: "ccswitch",
    execPath: "/usr/bin/app",
    args: [],
  });
  assert.deepEqual(
    desktop.protocolRegistration("dearsoft-skillswitch", "/usr/bin/electron", {
      isDefaultApp: true,
      scriptPath: "/repo/app/main.cjs",
    }),
    { scheme: "dearsoft-skillswitch", execPath: "/usr/bin/electron", args: ["/repo/app/main.cjs"] }
  );
  assert.equal(
    desktop.protocolRegistration("ccswitch", "/usr/bin/electron", { isDefaultApp: true, scriptPath: "" }),
    null
  );
  assert.deepEqual(desktop.PROTOCOL_SCHEMES, ["ccswitch", "dearsoft-skillswitch"]);
});

test("Main patch script is idempotent and produces valid JS", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dss-m5i-"));
  const target = path.join(tmp, "main.cjs");
  const source = [
    '"use strict";',
    'const { getAutoStartState, setAutoStart } = require("./engine/autostart.cjs");',
    "function pushEvent(event) { void event; }",
    "function registerIpc() {",
    "  return true;",
    "}",
    "function showWindow() { return true; }",
    "if (!app.requestSingleInstanceLock()) { app.quit(); } else {",
    '  app.on("second-instance", showWindow);',
    "  app.whenReady().then(() => {",
    "    registerIpc();",
    '    if (!process.argv.includes("--hidden")) createWindow();',
    "  });",
    "}",
    "",
  ].join("\n");
  fs.writeFileSync(target, source);
  for (let run = 0; run < 2; run += 1) {
    const res = spawnSync("python3", [PATCH_SCRIPT, target], { encoding: "utf8" });
    assert.equal(res.status, 0, res.stderr || res.stdout);
    if (run === 0) assert.ok(res.stdout.includes("patched:"));
    else assert.ok(res.stdout.includes("skip (already patched):"));
  }
  const patched = fs.readFileSync(target, "utf8");
  assert.ok(patched.includes('require("./engine/desktop-integration.cjs")'));
  assert.ok(patched.includes("function registerProtocolClients()"));
  assert.ok(patched.includes("function handleDeepLinkArgv(argv)"));
  assert.ok(patched.includes("app.on(\"open-url\""));
  assert.ok(patched.includes("registerProtocolClients();"));
  assert.ok(patched.includes("handleDeepLinkArgv(process.argv);"));
  assert.ok(patched.includes("desktopIntegration.shouldStartHidden(loadSettings(), process.argv)"));
  assert.ok(patched.includes("app.on(\"second-instance\", (_event, argv) => {"));
  const check = spawnSync(process.execPath, ["--check", target], { encoding: "utf8" });
  assert.equal(check.status, 0, check.stderr);
  const helperCheck = spawnSync(process.execPath, ["--check", path.join(ENGINE_DIR, "desktop-integration.cjs")], {
    encoding: "utf8",
  });
  assert.equal(helperCheck.status, 0, helperCheck.stderr);
});

(async () => {
  let passed = 0;
  for (const entry of tests) {
    try {
      await entry.fn();
      passed += 1;
    } catch (error) {
      console.error(`FAIL ${entry.name}`);
      console.error(error && error.stack ? error.stack : error);
      process.exitCode = 1;
    }
  }
  if (!process.exitCode) {
    console.log(`desktop integration tests: ${passed} passed`);
  }
})();
