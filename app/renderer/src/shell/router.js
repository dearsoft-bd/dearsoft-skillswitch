"use strict";

const { GLOBAL_PAGE_IDS } = require("./routes");

const LEGACY_PROVIDER_HASHES = new Set(["providerRouting", "configurationSnapshots", "usage"]);

function normalizeHashInput(input) {
  let value = String(input || "").trim();
  if (!value) return "#/dashboard";
  if (value.charAt(0) !== "#") value = `#${value}`;
  return value;
}

function parseRoute(hash) {
  const raw = String(hash || "").replace(/^#/, "");
  if (!raw || raw === "dashboard" || raw === "/dashboard" || LEGACY_PROVIDER_HASHES.has(raw)) {
    return {
      name: "dashboard",
      href: "#/dashboard",
      legacyHash: LEGACY_PROVIDER_HASHES.has(raw) ? raw : null,
    };
  }
  if (raw.charAt(0) !== "/") {
    return { name: "not-found", raw, href: `#${raw}` };
  }
  const normalized = raw.slice(1);
  const parts = normalized.split("/").filter(Boolean);
  if (parts[0] === "app" && parts[1]) {
    let appId = parts[1];
    try {
      appId = decodeURIComponent(parts[1]);
    } catch {
      /* keep raw segment */
    }
    return { name: "app", appId, href: `#/app/${encodeURIComponent(appId)}` };
  }
  if (parts.length === 1 && GLOBAL_PAGE_IDS.indexOf(parts[0]) !== -1) {
    return { name: "page", pageId: parts[0], href: `#/${parts[0]}` };
  }
  return { name: "not-found", raw, href: `#${raw}` };
}

function createRouter(options = {}) {
  const getHash = options.getHash || (() => "");
  const setHash = options.setHash || (() => {});
  const onChange = options.onChange || (() => {});
  const win = options.win || null;
  let started = false;
  let current = null;

  function dispatch(route, meta) {
    current = route;
    onChange(route, meta || {});
  }

  function handleHashChange() {
    dispatch(parseRoute(getHash()), { source: "hash" });
  }

  function start() {
    if (started) return current;
    started = true;
    if (win && typeof win.addEventListener === "function") {
      win.addEventListener("hashchange", handleHashChange);
    }
    dispatch(parseRoute(getHash()), { source: "start" });
    return current;
  }

  function stop() {
    if (!started) return;
    started = false;
    if (win && typeof win.removeEventListener === "function") {
      win.removeEventListener("hashchange", handleHashChange);
    }
  }

  function navigate(input, opts = {}) {
    const hash = normalizeHashInput(input);
    if (opts.replace) setHash(hash, true);
    else setHash(hash, false);
    const route = parseRoute(hash);
    dispatch(route, { source: "navigate" });
    return route;
  }

  return {
    start,
    stop,
    navigate,
    resolve: () => parseRoute(getHash()),
    current: () => current,
  };
}

module.exports = { LEGACY_PROVIDER_HASHES, normalizeHashInput, parseRoute, createRouter };
