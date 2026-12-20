"use strict";

// Desktop daemon session helper: remembers the local profile + secret with
// OS-backed encryption (Electron safeStorage via callbacks) and restores the
// daemon session automatically after the app restarts. Secrets are never
// written in plaintext and never logged.

function normalizeProfile(profile, secret) {
  const cleanProfile = String(profile == null ? "" : profile).trim();
  const cleanSecret = String(secret == null ? "" : secret);
  if (!/^[A-Za-z0-9._-]{1,64}$/.test(cleanProfile) || !cleanSecret || cleanSecret.length > 4096) {
    return null;
  }
  return { profile: cleanProfile, secret: cleanSecret };
}

function createDesktopAuth(options) {
  const opts = options || {};
  let pending = null;

  function getSession() {
    return typeof opts.getSession === "function" ? opts.getSession() : null;
  }

  function setSession(token) {
    if (typeof opts.setSession === "function") opts.setSession(token || null);
  }

  function notify(kind) {
    try {
      if (kind === "logout") {
        if (typeof opts.onLogout === "function") opts.onLogout();
      } else if (typeof opts.onLogin === "function") {
        opts.onLogin();
      }
    } catch {
      /* UI refresh callbacks are best-effort */
    }
  }

  function storedCredentials() {
    let settings;
    try {
      settings = opts.loadSettings ? opts.loadSettings() : {};
    } catch {
      return null;
    }
    const saved = settings && typeof settings === "object" ? settings.providerStore : null;
    if (!saved || typeof saved !== "object") return null;
    const profile = typeof saved.profile === "string" ? saved.profile.trim() : "";
    if (!/^[A-Za-z0-9._-]{1,64}$/.test(profile)) return null;
    if (typeof saved.secretEnc !== "string" || !saved.secretEnc) return null;
    let secret = "";
    try {
      secret = opts.decryptSecret ? String(opts.decryptSecret(saved.secretEnc) || "") : "";
    } catch {
      secret = "";
    }
    if (!secret) return null;
    return { profile, secret };
  }

  function remember(profile, secret) {
    let encrypted = "";
    try {
      encrypted = opts.encryptSecret ? String(opts.encryptSecret(secret) || "") : "";
    } catch {
      encrypted = "";
    }
    if (!encrypted) return false;
    let settings;
    try {
      settings = opts.loadSettings ? opts.loadSettings() : {};
    } catch {
      settings = {};
    }
    const next = Object.assign({}, settings && typeof settings === "object" ? settings : {});
    next.providerStore = { profile, secretEnc: encrypted };
    try {
      if (opts.saveSettings) opts.saveSettings(next);
    } catch {
      return false;
    }
    return true;
  }

  function forget() {
    let settings;
    try {
      settings = opts.loadSettings ? opts.loadSettings() : {};
    } catch {
      return;
    }
    if (!settings || typeof settings !== "object" || !settings.providerStore) return;
    const next = Object.assign({}, settings);
    delete next.providerStore;
    try {
      if (opts.saveSettings) opts.saveSettings(next);
    } catch {
      /* best-effort */
    }
  }

  async function ensureSession() {
    if (getSession()) return true;
    if (pending) return pending;
    const creds = storedCredentials();
    if (!creds) return false;
    pending = Promise.resolve()
      .then(() => opts.login(creds.profile, creds.secret))
      .then((result) => {
        if (result && result.ok && result.data && result.data.token) {
          setSession(result.data.token);
          notify("login");
          return true;
        }
        const error = result && result.error ? String(result.error) : "";
        if (
          error === "invalid credentials" ||
          error === "invalid_credentials" ||
          error === "invalid profile"
        ) {
          forget();
        }
        return false;
      })
      .catch(() => false)
      .finally(() => {
        pending = null;
      });
    return pending;
  }

  async function login(profile, secret) {
    const clean = normalizeProfile(profile, secret);
    if (!clean) return { ok: false, error: "profile_and_secret_required" };
    const result = await opts.login(clean.profile, clean.secret);
    if (!result || !result.ok) return result || { ok: false, error: "login_failed" };
    const data = result.data || {};
    if (!data.token) return { ok: false, error: "invalid_response" };
    setSession(data.token);
    const remembered = remember(clean.profile, clean.secret);
    notify("login");
    return {
      ok: true,
      profile: data.profile || clean.profile,
      expiresAt: data.expires_at || null,
      remembered,
    };
  }

  async function logout() {
    try {
      if (opts.logoutRequest) await opts.logoutRequest();
    } catch {
      /* logout is best-effort */
    }
    setSession(null);
    forget();
    notify("logout");
    return { ok: true };
  }

  return {
    storedCredentials,
    hasStoredCredentials: () => Boolean(storedCredentials()),
    remember,
    forget,
    ensureSession,
    login,
    logout,
  };
}

module.exports = { normalizeProfile, createDesktopAuth };
