"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");

const { createDesktopAuth, normalizeProfile } = require(
  path.resolve(__dirname, "../../app/engine/desktop-auth.cjs")
);

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function fakeEncrypt(value) {
  return "enc:" + Buffer.from("salt:" + value, "utf8").toString("base64");
}
function fakeDecrypt(text) {
  if (typeof text !== "string" || !text.startsWith("enc:")) return "";
  const decoded = Buffer.from(text.slice(4), "base64").toString("utf8");
  return decoded.startsWith("salt:") ? decoded.slice(5) : "";
}

function makeHarness(overrides) {
  const o = overrides || {};
  let settings = o.settings ? JSON.parse(JSON.stringify(o.settings)) : {};
  let session = o.session || null;
  const calls = [];
  let logouts = 0;
  let loginEvents = 0;
  let logoutEvents = 0;
  const auth = createDesktopAuth({
    loadSettings: () => settings,
    saveSettings: (next) => {
      settings = JSON.parse(JSON.stringify(next));
      return true;
    },
    encryptSecret: o.encrypt === undefined ? fakeEncrypt : o.encrypt,
    decryptSecret: o.decrypt === undefined ? fakeDecrypt : o.decrypt,
    login: async (profile, secret) => {
      calls.push([profile, secret]);
      if (o.login) return o.login(profile, secret);
      return { ok: true, data: { token: "sess_new", profile, expires_at: 123 } };
    },
    logoutRequest: async () => {
      logouts += 1;
      return { ok: true };
    },
    getSession: () => session,
    setSession: (value) => {
      session = value;
    },
    onLogin: () => {
      loginEvents += 1;
    },
    onLogout: () => {
      logoutEvents += 1;
    },
  });
  return {
    auth,
    calls,
    getSettings: () => settings,
    getSession: () => session,
    logouts: () => logouts,
    loginEvents: () => loginEvents,
    logoutEvents: () => logoutEvents,
  };
}

test("normalizeProfile validates profile and secret", () => {
  assert.deepEqual(normalizeProfile(" default ", " pw "), { profile: "default", secret: " pw " });
  assert.equal(normalizeProfile("", "pw"), null);
  assert.equal(normalizeProfile("default", ""), null);
  assert.equal(normalizeProfile("bad/name", "pw"), null);
  assert.equal(normalizeProfile("default", "x".repeat(4097)), null);
});

test("login stores encrypted credentials and never plaintext", async () => {
  const h = makeHarness();
  const result = await h.auth.login(" default ", "my-secret");
  assert.equal(result.ok, true);
  assert.equal(result.profile, "default");
  assert.equal(result.expiresAt, 123);
  assert.equal(result.remembered, true);
  assert.equal(h.getSession(), "sess_new");
  assert.equal(h.loginEvents(), 1);
  assert.deepEqual(h.calls, [["default", "my-secret"]]);
  const serialized = JSON.stringify(h.getSettings());
  assert.ok(!serialized.includes("my-secret"));
  assert.equal(h.getSettings().providerStore.profile, "default");
  assert.ok(h.getSettings().providerStore.secretEnc.startsWith("enc:"));
  assert.deepEqual(h.auth.storedCredentials(), { profile: "default", secret: "my-secret" });
});

test("ensureSession auto-logs in from stored credentials and dedupes concurrent calls", async () => {
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const h2 = makeHarness({
    settings: { providerStore: { profile: "default", secretEnc: fakeEncrypt("pw") } },
    login: async (profile, secret) => {
      await gate;
      return { ok: true, data: { token: "sess_restored", profile, expires_at: 456 } };
    },
  });
  const p1 = h2.auth.ensureSession();
  const p2 = h2.auth.ensureSession();
  release();
  const [a, b] = await Promise.all([p1, p2]);
  assert.equal(a, true);
  assert.equal(b, true);
  assert.equal(h2.calls.length, 1);
  assert.deepEqual(h2.calls[0], ["default", "pw"]);
  assert.equal(h2.getSession(), "sess_restored");
  assert.equal(h2.loginEvents(), 1);
  assert.equal(await h2.auth.ensureSession(), true);
  assert.equal(h2.calls.length, 1);
});

test("invalid stored credentials are cleared; transient failures are kept", async () => {
  const invalid = makeHarness({
    settings: { providerStore: { profile: "default", secretEnc: fakeEncrypt("wrong") }, foo: 1 },
    login: async () => ({ ok: false, error: "invalid credentials" }),
  });
  assert.equal(await invalid.auth.ensureSession(), false);
  assert.equal(invalid.getSettings().providerStore, undefined);
  assert.equal(invalid.getSettings().foo, 1);
  assert.equal(invalid.getSession(), null);

  const transient = makeHarness({
    settings: { providerStore: { profile: "default", secretEnc: fakeEncrypt("pw") } },
    login: async () => ({ ok: false, error: "daemon_unavailable" }),
  });
  assert.equal(await transient.auth.ensureSession(), false);
  assert.equal(transient.getSettings().providerStore.profile, "default");

  const badDecrypt = makeHarness({
    settings: { providerStore: { profile: "default", secretEnc: "enc:garbage" } },
    decrypt: () => "",
  });
  assert.equal(badDecrypt.auth.storedCredentials(), null);
  assert.equal(await badDecrypt.auth.ensureSession(), false);
  assert.equal(badDecrypt.calls.length, 0);
});

test("encryption unavailable skips persistence and logout clears it", async () => {
  const noEncrypt = makeHarness({ encrypt: () => null });
  const res = await noEncrypt.auth.login("default", "pw");
  assert.equal(res.ok, true);
  assert.equal(res.remembered, false);
  assert.equal(noEncrypt.getSettings().providerStore, undefined);
  assert.equal(noEncrypt.getSession(), "sess_new");

  const h = makeHarness();
  await h.auth.login("default", "pw");
  const out = await h.auth.logout();
  assert.equal(out.ok, true);
  assert.equal(h.logouts(), 1);
  assert.equal(h.getSession(), null);
  assert.equal(h.getSettings().providerStore, undefined);
  assert.equal(h.logoutEvents(), 1);
  assert.equal(h.auth.hasStoredCredentials(), false);

  const rejected = await h.auth.login("bad profile", "pw");
  assert.equal(rejected.ok, false);
  assert.equal(rejected.error, "profile_and_secret_required");

  const invalidLogin = makeHarness({
    login: async () => ({ ok: false, error: "invalid credentials" }),
  });
  const bad = await invalidLogin.auth.login("default", "pw");
  assert.deepEqual(bad, { ok: false, error: "invalid credentials" });
  assert.equal(invalidLogin.getSettings().providerStore, undefined);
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
  console.log(`${tests.length} desktop auth tests passed`);
})();
