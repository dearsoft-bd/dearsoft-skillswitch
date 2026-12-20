"use strict";

const { DEFAULT_APPS, PAGES } = require("./routes");
const { escapeHtml } = require("./sidebar");

function describeRoute(route, options = {}) {
  const pages = Array.isArray(options.pages) ? options.pages : PAGES;
  const apps = Array.isArray(options.apps) ? options.apps : DEFAULT_APPS;
  if (!route || route.name === "dashboard") {
    return {
      kind: "dashboard",
      title: "Dashboard",
      eyebrow: "Overview",
      description: "DearSoft guard, skills engine, provider profiles and routing.",
      badge: "",
      milestone: "",
    };
  }
  if (route.name === "app") {
    const app = apps.find((item) => item.id === route.appId);
    const label = app ? app.label || route.appId : route.appId;
    return {
      kind: "app",
      title: label,
      eyebrow: "App",
      description: app && app.description
        ? app.description
        : `Provider cards, direct switching and routing modes for ${label}.`,
      badge: "M1",
      milestone: "M1",
    };
  }
  if (route.name === "page") {
    const page = pages.find((item) => item.id === route.pageId);
    if (page) {
      return {
        kind: "page",
        title: page.label,
        eyebrow: page.group === "global" ? "Extension" : "Workspace",
        description: page.description || "",
        badge: page.milestone || "",
        milestone: page.milestone || "",
      };
    }
  }
  return {
    kind: "not-found",
    title: "Page not found",
    eyebrow: "Not found",
    description: "This route does not exist in the Skill Switch shell yet.",
    badge: "",
    milestone: "",
  };
}

function renderPlaceholderMarkup(info, route) {
  const badge = info.badge ? `<span class="page-badge">${escapeHtml(info.badge)}</span>` : "";
  const milestoneText = info.milestone
    ? `The full page arrives in ${escapeHtml(info.milestone)}.`
    : "It is part of the CC Switch parity roadmap.";
  const pageAttr = escapeHtml(route && route.pageId ? route.pageId : route && route.appId ? `app:${route.appId}` : info.kind);
  return [
    `<section class="page-placeholder" data-page="${pageAttr}">`,
    '  <header class="page-header">',
    "    <div>",
    `      <span class="page-eyebrow">${escapeHtml(info.eyebrow)}</span>`,
    `      <h2>${escapeHtml(info.title)}</h2>`,
    `      <p>${escapeHtml(info.description)}</p>`,
    "    </div>",
    `    ${badge}`,
    "  </header>",
    '  <div class="page-empty">',
    `    <p>This page is part of the CC Switch parity roadmap. The shell, routing and navigation are ready. ${milestoneText}</p>`,
    '    <a class="page-back" href="#/dashboard" data-route-href="#/dashboard">Back to Dashboard</a>',
    "  </div>",
    "</section>",
  ].join("\n");
}

function createPageHost(options = {}) {
  const dashboardEl = options.dashboardEl || null;
  const pageEl = options.pageEl || null;
  const onNavigate = options.onNavigate || null;
  const getPages = options.getPages || (() => PAGES);
  const getApps = options.getApps || (() => DEFAULT_APPS);
  const createAppPage = options.createAppPage || null;
  const pageFactories = options.pageFactories || {};
  const pageInstances = {};
  let listenerAttached = false;
  let appPage = null;

  function toggle(el, hidden) {
    if (!el) return;
    el.hidden = hidden;
    if (el.classList && typeof el.classList.toggle === "function") {
      el.classList.toggle("hidden", hidden);
    }
  }

  function hideControllers(exceptKey) {
    if (appPage && typeof appPage.hide === "function" && exceptKey !== "app") {
      appPage.hide();
    }
    for (const key of Object.keys(pageInstances)) {
      const controller = pageInstances[key];
      if (key !== exceptKey && controller && typeof controller.hide === "function") {
        controller.hide();
      }
    }
  }

  function handleClick(event) {
    const target = event && event.target;
    const link = target && typeof target.closest === "function"
      ? target.closest("a[data-route-href]")
      : null;
    if (!link) return;
    if (typeof event.preventDefault === "function") event.preventDefault();
    const href = (link.dataset && link.dataset.routeHref) || (typeof link.getAttribute === "function" ? link.getAttribute("href") : "");
    if (href && typeof onNavigate === "function") onNavigate(href);
  }

  function show(route) {
    const info = describeRoute(route, { pages: getPages(), apps: getApps() });
    const isDashboard = info.kind === "dashboard";
    toggle(dashboardEl, !isDashboard);
    toggle(pageEl, isDashboard);
    if (!isDashboard && pageEl) {
      if (info.kind === "app" && typeof createAppPage === "function") {
        hideControllers("app");
        if (!appPage) {
          appPage = createAppPage({
            root: pageEl,
            onNavigate,
            getApps,
          });
        }
        if (appPage && typeof appPage.show === "function") {
          const pending = appPage.show(route.appId, info);
          if (pending && typeof pending.catch === "function") {
            pending.catch(() => {
              /* app page renders its own errors */
            });
          }
        }
      } else if (
        info.kind === "page" &&
        route &&
        route.pageId &&
        typeof pageFactories[route.pageId] === "function"
      ) {
        const key = `page:${route.pageId}`;
        hideControllers(key);
        if (!pageInstances[key]) {
          pageInstances[key] = pageFactories[route.pageId]({
            root: pageEl,
            onNavigate,
            getApps,
          });
        }
        const controller = pageInstances[key];
        if (controller && typeof controller.show === "function") {
          const pending = controller.show(info);
          if (pending && typeof pending.catch === "function") {
            pending.catch(() => {
              /* page renders its own errors */
            });
          }
        }
      } else {
        hideControllers(null);
        pageEl.innerHTML = renderPlaceholderMarkup(info, route || {});
        if (!listenerAttached && typeof pageEl.addEventListener === "function") {
          pageEl.addEventListener("click", handleClick);
          listenerAttached = true;
        }
      }
    } else {
      hideControllers(null);
    }
    return info;
  }

  return { show, handleClick };
}

module.exports = { describeRoute, renderPlaceholderMarkup, createPageHost };
