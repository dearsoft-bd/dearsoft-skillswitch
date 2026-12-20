"use strict";

// Theme system (M5f): system / dark / light, persisted in local storage,
// applied as data-theme on <html>, follows prefers-color-scheme in system mode.

const THEME_STORAGE_KEY = "dss.theme";
const THEMES = [
  { id: "system", label: "System" },
  { id: "dark", label: "Dark" },
  { id: "light", label: "Light" },
];

function normalizeTheme(value) {
  const text = String(value == null ? "" : value).trim().toLowerCase();
  return text === "dark" || text === "light" || text === "system" ? text : "system";
}

function resolveTheme(theme, prefersDark) {
  const normalized = normalizeTheme(theme);
  if (normalized === "dark" || normalized === "light") return normalized;
  return prefersDark ? "dark" : "light";
}

function applyTheme(theme, doc) {
  const targetDoc = doc || (typeof document !== "undefined" ? document : null);
  const prefersDark =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    typeof window.matchMedia("(prefers-color-scheme: dark)").matches === "boolean"
      ? window.matchMedia("(prefers-color-scheme: dark)").matches
      : true;
  const resolved = resolveTheme(theme, prefersDark);
  if (targetDoc && targetDoc.documentElement) {
    try {
      targetDoc.documentElement.setAttribute("data-theme", resolved);
      if (targetDoc.documentElement.style) {
        targetDoc.documentElement.style.colorScheme = resolved;
      }
    } catch (error) {
      /* ignore */
    }
  }
  if (targetDoc && targetDoc.body && targetDoc.body.dataset) {
    try {
      targetDoc.body.dataset.theme = resolved;
    } catch (error) {
      /* ignore */
    }
  }
  return resolved;
}

function readStorage(storage, key) {
  if (!storage || typeof storage.getItem !== "function") return null;
  try {
    return storage.getItem(key);
  } catch (error) {
    return null;
  }
}

function writeStorage(storage, key, value) {
  if (!storage || typeof storage.setItem !== "function") return;
  try {
    storage.setItem(key, value);
  } catch (error) {
    /* ignore quota/security errors */
  }
}

function safeStorage(win) {
  try {
    return win && win.localStorage ? win.localStorage : null;
  } catch (error) {
    return null;
  }
}

function createThemeController(options = {}) {
  const win = options.window || (typeof window !== "undefined" ? window : null);
  const doc = options.document || (typeof document !== "undefined" ? document : null);
  const storage =
    options.storage !== undefined ? options.storage : safeStorage(win);
  const listeners = [];
  let mediaQuery = null;
  let mediaHandler = null;
  try {
    if (win && typeof win.matchMedia === "function") {
      mediaQuery = win.matchMedia("(prefers-color-scheme: dark)");
    }
  } catch (error) {
    mediaQuery = null;
  }
  let current = normalizeTheme(
    options.initial || readStorage(storage, THEME_STORAGE_KEY)
  );

  function prefersDark() {
    if (mediaQuery && typeof mediaQuery.matches === "boolean") return mediaQuery.matches;
    return true;
  }

  function resolved() {
    return resolveTheme(current, prefersDark());
  }

  function apply() {
    const value = resolved();
    if (doc && doc.documentElement) {
      try {
        doc.documentElement.setAttribute("data-theme", value);
        if (doc.documentElement.style) doc.documentElement.style.colorScheme = value;
      } catch (error) {
        /* ignore */
      }
    }
    if (doc && doc.body && doc.body.dataset) {
      try {
        doc.body.dataset.theme = value;
      } catch (error) {
        /* ignore */
      }
    }
    return value;
  }

  function notify() {
    const detail = { theme: current, resolved: resolved() };
    for (const listener of listeners.slice()) {
      try {
        listener(detail);
      } catch (error) {
        /* listeners must not break the shell */
      }
    }
    if (typeof options.onChange === "function") {
      try {
        options.onChange(detail);
      } catch (error) {
        /* ignore */
      }
    }
  }

  function setTheme(next) {
    const normalized = normalizeTheme(next);
    current = normalized;
    writeStorage(storage, THEME_STORAGE_KEY, normalized);
    const value = apply();
    notify();
    return value;
  }

  function getTheme() {
    return current;
  }

  function getResolved() {
    return resolveTheme(current, prefersDark());
  }

  function onChange(listener) {
    if (typeof listener === "function") listeners.push(listener);
    return function unsubscribe() {
      const index = listeners.indexOf(listener);
      if (index >= 0) listeners.splice(index, 1);
    };
  }

  if (mediaQuery && typeof mediaQuery.addEventListener === "function") {
    mediaHandler = () => {
      if (current === "system") {
        apply();
        notify();
      }
    };
    try {
      mediaQuery.addEventListener("change", mediaHandler);
    } catch (error) {
      mediaHandler = null;
    }
  }

  function destroy() {
    if (mediaQuery && mediaHandler && typeof mediaQuery.removeEventListener === "function") {
      try {
        mediaQuery.removeEventListener("change", mediaHandler);
      } catch (error) {
        /* ignore */
      }
    }
    mediaHandler = null;
  }

  apply();

  return {
    getTheme,
    getResolved,
    setTheme,
    apply,
    onChange,
    destroy,
  };
}

module.exports = {
  THEMES,
  THEME_STORAGE_KEY,
  normalizeTheme,
  resolveTheme,
  applyTheme,
  createThemeController,
};
