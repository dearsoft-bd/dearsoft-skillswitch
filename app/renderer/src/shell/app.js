"use strict";

const { createRouter, parseRoute } = require("./router");
const { createSidebar } = require("./sidebar");
const { createPageHost } = require("./pages");
const { createAppPage } = require("./app_page");
const { createSettingsPage } = require("./settings_page");
const { createMcpPage } = require("./mcp_page");
const { createPromptsPage } = require("./prompts_page");
const { createSkillsPage } = require("./skills_page");
const { createPluginsPage } = require("./plugins_page");
const { createSessionsPage } = require("./sessions_page");
const { createWorkspacePage } = require("./workspace_page");
const { createUsagePage } = require("./usage_page");
const { createAccountsPage } = require("./accounts_page");
const { createToolsPage } = require("./tools_page");
const { createSystemPage } = require("./system_page");
const { createThemeController } = require("./theme");
const { createI18nController } = require("./i18n");
const { createOnboardingController } = require("./onboarding");
const { PAGES, DEFAULT_APPS } = require("./routes");

function bootShell(win, doc) {
  const browserWindow = win || (typeof window !== "undefined" ? window : null);
  const browserDocument = doc || (typeof document !== "undefined" ? document : null);
  if (!browserWindow || !browserDocument) return null;

  const sidebarRoot = browserDocument.getElementById("sidebar");
  const dashboardEl = browserDocument.getElementById("dashboardView");
  const pageEl = browserDocument.getElementById("pageView");
  let currentRoute = parseRoute(browserWindow.location ? browserWindow.location.hash : "");
  let apps = DEFAULT_APPS.slice();
  let hiddenApps = [];
  let sidebar = null;
  let host = null;
  let router = null;
  let themeController = null;
  let i18nController = null;
  let onboardingController = null;
  try {
    themeController = createThemeController({ window: browserWindow, document: browserDocument });
  } catch (error) {
    themeController = null;
  }
  try {
    i18nController = createI18nController({ window: browserWindow, document: browserDocument });
  } catch (error) {
    i18nController = null;
  }
  function syncTrayLanguage(language) {
    try {
      if (
        browserWindow.skillSwitch &&
        typeof browserWindow.skillSwitch.setLanguage === "function"
      ) {
        Promise.resolve(browserWindow.skillSwitch.setLanguage(language)).catch(() => {});
      }
    } catch {
      /* tray language sync is best-effort */
    }
  }
  if (i18nController) {
    syncTrayLanguage(i18nController.getLanguage());
    i18nController.onChange((detail) =>
      syncTrayLanguage(detail && detail.language ? detail.language : "en")
    );
  }

  function onChange(route) {
    currentRoute = route;
    if (sidebar) sidebar.render(route);
    const info = host ? host.show(route) : null;
    if (browserDocument && info && info.title) {
      browserDocument.title = `${info.title} — DearSoft Skill Switch`;
    }
    const existing = browserWindow.DSS;
    if (existing && typeof existing.onRoute === "function") {
      try {
        existing.onRoute(route);
      } catch {
        /* listeners must never break the shell */
      }
    }
  }

  sidebar = createSidebar({
    root: sidebarRoot,
    onNavigate: (href) => router && router.navigate(href),
    onAction: (action) => {
      if (action === "whats-new" && onboardingController) {
        onboardingController.showWhatsNew();
      }
    },
    getApps: () => apps,
    getHiddenApps: () => hiddenApps,
    getPages: () => PAGES,
  });
  host = createPageHost({
    dashboardEl,
    pageEl,
    onNavigate: (href) => router && router.navigate(href),
    getPages: () => PAGES,
    getApps: () => apps,
    createAppPage: (pageOptions) => createAppPage({
      root: pageOptions.root,
      onNavigate: (href) => router && router.navigate(href),
      getApps: () => apps,
    }),
    pageFactories: {
      settings: (pageOptions) => createSettingsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      mcp: (pageOptions) => createMcpPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      prompts: (pageOptions) => createPromptsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      skills: (pageOptions) => createSkillsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      plugins: (pageOptions) => createPluginsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      sessions: (pageOptions) => createSessionsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      workspace: (pageOptions) => createWorkspacePage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      usage: (pageOptions) => createUsagePage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      accounts: (pageOptions) => createAccountsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      tools: (pageOptions) => createToolsPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
      system: (pageOptions) => createSystemPage({
        root: pageOptions.root,
        onNavigate: (href) => router && router.navigate(href),
        getApps: () => apps,
      }),
    },
  });
  router = createRouter({
    getHash: () => (browserWindow.location ? browserWindow.location.hash : ""),
    setHash: (hash, replace) => {
      if (replace && browserWindow.history && typeof browserWindow.history.replaceState === "function") {
        browserWindow.history.replaceState(null, "", hash);
      } else if (browserWindow.location) {
        browserWindow.location.hash = hash;
      }
    },
    onChange,
    win: browserWindow,
  });

  // Legacy main-nav links live inside the Dashboard view. If they are clicked
  // while another route is showing, switch back to Dashboard synchronously
  // before the legacy handler scrolls to the target panel.
  const mainNav = browserDocument.getElementById("mainNav");
  if (mainNav && typeof mainNav.addEventListener === "function") {
    mainNav.addEventListener("click", (event) => {
      const link = event.target && typeof event.target.closest === "function"
        ? event.target.closest("a")
        : null;
      if (!link) return;
      const isDashboardLink = link.dataset && (link.dataset.nav === "dashboard" || link.dataset.providerNav);
      if (isDashboardLink && currentRoute.name !== "dashboard") {
        router.navigate("#/dashboard", { replace: true });
      }
    }, true);
  }

  const api = {
    router,
    navigate: (href) => router.navigate(href),
    currentRoute: () => currentRoute,
    setApps: (nextApps) => {
      apps = Array.isArray(nextApps) && nextApps.length ? nextApps : DEFAULT_APPS.slice();
      sidebar.render(currentRoute);
    },
    setHiddenApps: (ids) => {
      hiddenApps = Array.isArray(ids) ? ids : [];
      sidebar.render(currentRoute);
    },
  };
  if (!browserWindow.DSS || typeof browserWindow.DSS !== "object") {
    browserWindow.DSS = {};
  }
  onboardingController = createOnboardingController({
    window: browserWindow,
    document: browserDocument,
    storage: browserWindow.localStorage,
    navigate: (href) => router && router.navigate(href),
  });
  browserWindow.DSS.shell = api;
  browserWindow.DSS.system = {
    theme: themeController,
    i18n: i18nController,
    onboarding: onboardingController,
    setTheme: (value) => (themeController ? themeController.setTheme(value) : "system"),
    setLanguage: (value) => (i18nController ? i18nController.setLanguage(value) : "en"),
    translate: (key, vars) => (i18nController ? i18nController.translate(key, vars) : key),
  };

  sidebar.mount(currentRoute);
  host.show(currentRoute);
  router.start();
  try {
    if (browserWindow.skillSwitch && typeof browserWindow.skillSwitch.version === "function") {
      Promise.resolve(browserWindow.skillSwitch.version())
        .then((version) => onboardingController.boot(version))
        .catch(() => onboardingController.boot(""));
    }
  } catch {
    /* onboarding is best-effort */
  }
  return { router, sidebar, host, api };
}

if (typeof document !== "undefined" && typeof window !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => bootShell(window, document), { once: true });
  } else {
    bootShell(window, document);
  }
}

module.exports = { bootShell };
