"use strict";

// First-run onboarding and one-time "What's New" modal for the shell.
// Storage failures are tolerated so the UI never blocks on localStorage.

const { escapeHtml } = require("./sidebar");

const ONBOARDING_KEY = "dss.onboarding.v1";
const WHATS_NEW_KEY = "dss.whatsNew.seen";

const RELEASE_NOTES = [
  {
    version: "1.8.2",
    title: "CC Switch parity release",
    items: [
      "Provider cards for 19 apps with presets, direct switching, model tests, speed tests and gateway routing/failover.",
      "MCP center, Prompts library, Skills discovery, Plugins, Sessions reader, Workspace memory and project switcher.",
      "Usage analytics, pricing, quota checks, OAuth accounts, CLI tools, SQL export/import, backups and encrypted cloud sync.",
      "Theme and language settings, deep links, tray provider switching, one-time local daemon sign-in that reconnects automatically, and session-log usage scanning.",
    ],
  },
];

function storageGet(storage, key) {
  try {
    if (!storage || typeof storage.getItem !== "function") return null;
    return storage.getItem(key);
  } catch {
    return null;
  }
}

function storageSet(storage, key, value) {
  try {
    if (storage && typeof storage.setItem === "function") storage.setItem(key, String(value));
    return true;
  } catch {
    return false;
  }
}

function needsOnboarding(storage) {
  return storageGet(storage, ONBOARDING_KEY) !== "done";
}

function markOnboardingDone(storage) {
  return storageSet(storage, ONBOARDING_KEY, "done");
}

function latestRelease(version) {
  const clean = String(version == null ? "" : version).trim();
  if (clean) {
    const found = RELEASE_NOTES.find((entry) => entry.version === clean);
    if (found) return found;
  }
  return RELEASE_NOTES[0] || null;
}

function needsWhatsNew(storage, version) {
  const clean = String(version == null ? "" : version).trim();
  if (!clean) return false;
  return storageGet(storage, WHATS_NEW_KEY) !== clean;
}

function markWhatsNewSeen(storage, version) {
  const clean = String(version == null ? "" : version).trim();
  if (!clean) return false;
  return storageSet(storage, WHATS_NEW_KEY, clean);
}

function renderOnboardingMarkup() {
  return [
    '<div class="onboarding-backdrop" role="dialog" aria-modal="true" aria-labelledby="onboardingTitle">',
    '  <section class="onboarding-card">',
    '    <div class="onboarding-head">',
    '      <span class="onboarding-logo onboarding-logo-image" aria-hidden="true"><img src="assets/icon.png" alt="" /></span>',
    "      <div>",
    '        <span class="page-eyebrow">Welcome</span>',
    '        <h2 id="onboardingTitle">DearSoft Skill Switch</h2>',
    '        <p class="muted">Zero-token skills first, in every AI tool. Three quick things to get started.</p>',
    "      </div>",
    "    </div>",
    '    <ol class="onboarding-steps">',
    '      <li><strong>Connect the local daemon once</strong><span>Open an app from the sidebar and sign in with a local profile + passphrase. It is saved with OS keychain encryption and reconnects automatically next time.</span></li>',
    '      <li><strong>Pick a provider per app</strong><span>Use presets or custom cards for Claude Code, Codex, Gemini CLI and 16 more apps — direct switching or gateway routing with failover.</span></li>',
    '      <li><strong>Manage everything in one place</strong><span>MCP, Prompts, Skills, Plugins, Sessions, Usage, Accounts, CLI Tools and System &amp; Data are in the sidebar.</span></li>',
    "    </ol>",
    '    <div class="onboarding-actions">',
    '      <button type="button" class="btn" data-onboarding-action="settings">Theme &amp; language settings</button>',
    '      <button type="button" class="btn" data-onboarding-action="whats-new">What\'s new</button>',
    '      <button type="button" class="btn btn-primary" data-onboarding-action="start">Get started</button>',
    "    </div>",
    "  </section>",
    "</div>",
  ].join("\n");
}

function renderWhatsNewMarkup(release) {
  const entry = release || latestRelease("");
  if (!entry) return "";
  const items = Array.isArray(entry.items)
    ? entry.items.map((item) => `<li>${escapeHtml(item)}</li>`).join("\n")
    : "";
  return [
    '<div class="onboarding-backdrop" role="dialog" aria-modal="true" aria-labelledby="whatsNewTitle">',
    '  <section class="onboarding-card">',
    '    <div class="onboarding-head">',
    '      <span class="onboarding-logo" aria-hidden="true">✦</span>',
    "      <div>",
    `        <span class="page-eyebrow">Version ${escapeHtml(entry.version)}</span>`,
    `        <h2 id="whatsNewTitle">${escapeHtml(entry.title || "What's new")}</h2>`,
    "      </div>",
    "    </div>",
    `    <ul class="onboarding-release-list">${items}</ul>`,
    '    <div class="onboarding-actions">',
    '      <button type="button" class="btn btn-primary" data-onboarding-action="whats-new-close">Close</button>',
    "    </div>",
    "  </section>",
    "</div>",
  ].join("\n");
}

function createOnboardingController(options) {
  const opts = options || {};
  const win = opts.window || (typeof window !== "undefined" ? window : null);
  const doc = opts.document || (typeof document !== "undefined" ? document : null);
  const storage = opts.storage || (win && win.localStorage ? win.localStorage : null);
  const navigate = typeof opts.navigate === "function" ? opts.navigate : () => {};
  let version = String(opts.version == null ? "" : opts.version).trim();
  let mode = null;
  let root = opts.root || null;
  let listenerAttached = false;

  function ensureRoot() {
    if (root) return root;
    if (!doc) return null;
    try {
      if (typeof doc.getElementById === "function") {
        root = doc.getElementById("onboardingRoot");
        if (root) return root;
      }
      if (doc.body && typeof doc.body.appendChild === "function") {
        root = typeof doc.createElement === "function" ? doc.createElement("div") : { innerHTML: "", addEventListener() {} };
        if (root) {
          root.id = "onboardingRoot";
          root.className = "onboarding-root";
          doc.body.appendChild(root);
        }
      }
    } catch {
      root = null;
    }
    return root;
  }

  function render() {
    const el = ensureRoot();
    if (!el) return "";
    let html = "";
    if (mode === "welcome") html = renderOnboardingMarkup();
    else if (mode === "whats-new") html = renderWhatsNewMarkup(latestRelease(version));
    el.innerHTML = html;
    if (!listenerAttached && typeof el.addEventListener === "function") {
      el.addEventListener("click", handleClick);
      listenerAttached = true;
    }
    return html;
  }

  function dismiss() {
    if (mode === "welcome") {
      markOnboardingDone(storage);
      if (version) markWhatsNewSeen(storage, version);
    }
    if (mode === "whats-new" && version) markWhatsNewSeen(storage, version);
    mode = null;
    render();
    return null;
  }

  function showWelcome() {
    mode = "welcome";
    render();
    return mode;
  }

  function showWhatsNew() {
    ensureRoot();
    mode = "whats-new";
    render();
    return mode;
  }

  function handleClick(event) {
    const target = event && event.target;
    const button =
      target && typeof target.closest === "function"
        ? target.closest("[data-onboarding-action]")
        : null;
    if (!button) return false;
    const action =
      (button.dataset && button.dataset.onboardingAction) ||
      (typeof button.getAttribute === "function"
        ? button.getAttribute("data-onboarding-action")
        : "");
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (action === "start") {
      dismiss();
      return true;
    }
    if (action === "settings") {
      dismiss();
      navigate("#/settings");
      return true;
    }
    if (action === "whats-new") {
      showWhatsNew();
      return true;
    }
    if (action === "whats-new-close") {
      dismiss();
      return true;
    }
    return false;
  }

  function boot(appVersion) {
    if (appVersion != null && String(appVersion).trim()) {
      version = String(appVersion).trim();
    }
    if (needsOnboarding(storage)) {
      showWelcome();
      return "welcome";
    }
    if (needsWhatsNew(storage, version)) {
      showWhatsNew();
      return "whats-new";
    }
    return null;
  }

  return {
    boot,
    render,
    dismiss,
    showWelcome,
    showWhatsNew,
    handleClick,
    getMode: () => mode,
    getVersion: () => version,
    storage,
  };
}

module.exports = {
  ONBOARDING_KEY,
  WHATS_NEW_KEY,
  RELEASE_NOTES,
  needsOnboarding,
  markOnboardingDone,
  latestRelease,
  needsWhatsNew,
  markWhatsNewSeen,
  renderOnboardingMarkup,
  renderWhatsNewMarkup,
  createOnboardingController,
};
