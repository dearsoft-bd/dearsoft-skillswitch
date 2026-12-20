"use strict";

const { DEFAULT_APPS, PAGES } = require("./routes");

function escapeHtml(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[char]));
}

function buildSidebarModel(options = {}) {
  const route = options.route || { name: "dashboard" };
  const apps = Array.isArray(options.apps) ? options.apps : DEFAULT_APPS;
  const pages = Array.isArray(options.pages) ? options.pages : PAGES;
  const hidden = new Set(Array.isArray(options.hiddenApps) ? options.hiddenApps : []);
  const activeAppId = route.name === "app" ? route.appId : null;
  const activePageId = route.name === "page"
    ? route.pageId
    : route.name === "dashboard"
      ? "dashboard"
      : null;

  function pageItem(page) {
    return {
      id: page.id,
      label: page.label,
      href: page.href || `#/${page.id}`,
      milestone: page.milestone || "",
      active: page.id === activePageId,
    };
  }

  return {
    primary: pages.filter((page) => page.group === "primary").map(pageItem),
    apps: apps
      .filter((app) => !hidden.has(app.id))
      .map((app) => ({
        id: app.id,
        label: app.label || app.id,
        href: `#/app/${encodeURIComponent(app.id)}`,
        active: app.id === activeAppId,
      })),
    global: pages.filter((page) => page.group === "global").map(pageItem),
    bottom: pages.filter((page) => page.group === "bottom").map(pageItem),
  };
}

function renderLink(item) {
  const activeClass = item.active ? " active" : "";
  const current = item.active ? ' aria-current="page"' : "";
  const badge = item.milestone
    ? `<span class="sidebar-badge">${escapeHtml(item.milestone)}</span>`
    : "";
  return `<a href="${escapeHtml(item.href)}" data-route-href="${escapeHtml(item.href)}" class="sidebar-link${activeClass}"${current}><span class="sidebar-label">${escapeHtml(item.label)}</span>${badge}</a>`;
}

function renderSidebarMarkup(model) {
  const primary = model.primary.map(renderLink).join("");
  const apps = model.apps.map(renderLink).join("");
  const global = model.global.map(renderLink).join("");
  const bottom = model.bottom.map(renderLink).join("");
  return [
    '<div class="sidebar-brand">',
    '  <img class="sidebar-logo" src="assets/icon.png" alt="" />',
    "  <div><strong>Skill Switch</strong><span>CC parity shell</span></div>",
    "</div>",
    '<nav class="sidebar-nav" aria-label="Sidebar">',
    `  <div class="sidebar-links">${primary}</div>`,
    '  <details class="sidebar-section" open>',
    "    <summary>Apps</summary>",
    `    <div class="sidebar-links" data-group="apps">${apps}</div>`,
    "  </details>",
    '  <div class="sidebar-section">',
    '    <div class="sidebar-heading">Pages</div>',
    `    <div class="sidebar-links" data-group="global">${global}</div>`,
    "  </div>",
    "</nav>",
    `<nav class="sidebar-bottom" aria-label="Secondary">${bottom}</nav>`,
    '<button type="button" class="sidebar-whatsnew" data-sidebar-action="whats-new">What\'s new</button>',
  ].join("\n");
}

function createSidebar(options = {}) {
  const root = options.root || null;
  const onNavigate = options.onNavigate || null;
  const onAction = options.onAction || null;
  const getApps = options.getApps || (() => DEFAULT_APPS);
  const getHiddenApps = options.getHiddenApps || (() => []);
  const getPages = options.getPages || (() => PAGES);
  let mounted = false;
  let currentRoute = { name: "dashboard" };

  function model(route) {
    return buildSidebarModel({
      route: route || currentRoute,
      apps: getApps(),
      hiddenApps: getHiddenApps(),
      pages: getPages(),
    });
  }

  function render(route) {
    if (route) currentRoute = route;
    if (!root) return;
    root.innerHTML = renderSidebarMarkup(model(currentRoute));
  }

  function handleClick(event) {
    const target = event && event.target;
    const actionEl = target && typeof target.closest === "function"
      ? target.closest("[data-sidebar-action]")
      : null;
    if (actionEl) {
      if (typeof event.preventDefault === "function") event.preventDefault();
      const action =
        (actionEl.dataset && actionEl.dataset.sidebarAction) ||
        (typeof actionEl.getAttribute === "function"
          ? actionEl.getAttribute("data-sidebar-action")
          : "");
      if (action && typeof onAction === "function") onAction(action);
      return;
    }
    const link = target && typeof target.closest === "function"
      ? target.closest("a[data-route-href]")
      : null;
    if (!link) return;
    if (typeof event.preventDefault === "function") event.preventDefault();
    const href = (link.dataset && link.dataset.routeHref) || (typeof link.getAttribute === "function" ? link.getAttribute("href") : "");
    if (href && typeof onNavigate === "function") onNavigate(href);
  }

  function mount(route) {
    if (root && !mounted && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      mounted = true;
    }
    render(route);
  }

  function destroy() {
    if (root && mounted && typeof root.removeEventListener === "function") {
      root.removeEventListener("click", handleClick);
    }
    mounted = false;
  }

  return { mount, render, destroy, handleClick, model };
}

module.exports = { escapeHtml, buildSidebarModel, renderSidebarMarkup, createSidebar };
