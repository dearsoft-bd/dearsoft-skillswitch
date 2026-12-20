"use strict";

// Lightweight runtime i18n (M5f): 8 CC Switch languages + Bangla, persisted
// language choice, string lookup with English fallback and DOM translation of
// data-i18n / data-i18n-placeholder / data-i18n-title attributes.

const LANGUAGE_STORAGE_KEY = "dss.language";
const DEFAULT_LANGUAGE = "en";
const LANGUAGES = [
  { id: "en", label: "English" },
  { id: "zh", label: "简体中文" },
  { id: "ja", label: "日本語" },
  { id: "ko", label: "한국어" },
  { id: "de", label: "Deutsch" },
  { id: "es", label: "Español" },
  { id: "fr", label: "Français" },
  { id: "ru", label: "Русский" },
  { id: "bn", label: "বাংলা" },
];
const MESSAGES = {
  en: {
    "common.language": "Language",
    "common.theme": "Theme",
    "theme.system": "System",
    "theme.dark": "Dark",
    "theme.light": "Light",
    "common.save": "Save",
    "common.cancel": "Cancel",
    "nav.dashboard": "Dashboard",
    "nav.tools": "CLI Tools",
    "nav.settings": "Settings",
  },
  zh: {
    "common.language": "语言",
    "common.theme": "主题",
    "theme.system": "跟随系统",
    "theme.dark": "深色",
    "theme.light": "浅色",
    "common.save": "保存",
    "common.cancel": "取消",
    "nav.dashboard": "仪表盘",
    "nav.tools": "CLI 工具",
    "nav.settings": "设置",
  },
  ja: {
    "common.language": "言語",
    "common.theme": "テーマ",
    "theme.system": "システム",
    "theme.dark": "ダーク",
    "theme.light": "ライト",
    "common.save": "保存",
    "common.cancel": "キャンセル",
    "nav.dashboard": "ダッシュボード",
    "nav.tools": "CLI ツール",
    "nav.settings": "設定",
  },
  ko: {
    "common.language": "언어",
    "common.theme": "테마",
    "theme.system": "시스템",
    "theme.dark": "다크",
    "theme.light": "라이트",
    "common.save": "저장",
    "common.cancel": "취소",
    "nav.dashboard": "대시보드",
    "nav.tools": "CLI 도구",
    "nav.settings": "설정",
  },
  de: {
    "common.language": "Sprache",
    "common.theme": "Design",
    "theme.system": "System",
    "theme.dark": "Dunkel",
    "theme.light": "Hell",
    "common.save": "Speichern",
    "common.cancel": "Abbrechen",
    "nav.dashboard": "Übersicht",
    "nav.tools": "CLI-Werkzeuge",
    "nav.settings": "Einstellungen",
  },
  es: {
    "common.language": "Idioma",
    "common.theme": "Tema",
    "theme.system": "Sistema",
    "theme.dark": "Oscuro",
    "theme.light": "Claro",
    "common.save": "Guardar",
    "common.cancel": "Cancelar",
    "nav.dashboard": "Panel",
    "nav.tools": "Herramientas CLI",
    "nav.settings": "Ajustes",
  },
  fr: {
    "common.language": "Langue",
    "common.theme": "Thème",
    "theme.system": "Système",
    "theme.dark": "Sombre",
    "theme.light": "Clair",
    "common.save": "Enregistrer",
    "common.cancel": "Annuler",
    "nav.dashboard": "Tableau de bord",
    "nav.tools": "Outils CLI",
    "nav.settings": "Paramètres",
  },
  ru: {
    "common.language": "Язык",
    "common.theme": "Тема",
    "theme.system": "Системная",
    "theme.dark": "Тёмная",
    "theme.light": "Светлая",
    "common.save": "Сохранить",
    "common.cancel": "Отмена",
    "nav.dashboard": "Панель",
    "nav.tools": "CLI-инструменты",
    "nav.settings": "Настройки",
  },
  bn: {
    "common.language": "ভাষা",
    "common.theme": "থিম",
    "theme.system": "সিস্টেম",
    "theme.dark": "ডার্ক",
    "theme.light": "লাইট",
    "common.save": "সংরক্ষণ",
    "common.cancel": "বাতিল",
    "nav.dashboard": "ড্যাশবোর্ড",
    "nav.tools": "CLI টুলস",
    "nav.settings": "সেটিংস",
  },
};

function normalizeLanguage(value) {
  const raw = String(value == null ? "" : value).trim().replace(/_/g, "-").toLowerCase();
  if (!raw) return DEFAULT_LANGUAGE;
  if (Object.prototype.hasOwnProperty.call(MESSAGES, raw)) return raw;
  const base = raw.split("-")[0];
  if (Object.prototype.hasOwnProperty.call(MESSAGES, base)) return base;
  return DEFAULT_LANGUAGE;
}

function languageLabel(lang) {
  const id = normalizeLanguage(lang);
  const found = LANGUAGES.find((item) => item.id === id);
  return found ? found.label : "English";
}

function t(lang, key, vars) {
  const language = normalizeLanguage(lang);
  const table = MESSAGES[language] || {};
  let text = Object.prototype.hasOwnProperty.call(table, key)
    ? table[key]
    : MESSAGES.en[key] != null
      ? MESSAGES.en[key]
      : key;
  if (vars && typeof vars === "object") {
    text = String(text).replace(/\{(\w+)\}/g, (match, name) =>
      vars[name] != null ? String(vars[name]) : match
    );
  }
  return text;
}

function translateDocument(doc, lang) {
  const language = normalizeLanguage(lang);
  if (!doc) return language;
  if (doc.documentElement) {
    try {
      doc.documentElement.lang = language;
    } catch (error) {
      /* ignore */
    }
  }
  if (typeof doc.querySelectorAll !== "function") return language;
  try {
    const textNodes = doc.querySelectorAll("[data-i18n]") || [];
    for (const node of Array.from(textNodes)) {
      const key = node.getAttribute ? node.getAttribute("data-i18n") : "";
      if (key) node.textContent = t(language, key);
    }
    const placeholderNodes = doc.querySelectorAll("[data-i18n-placeholder]") || [];
    for (const node of Array.from(placeholderNodes)) {
      const key = node.getAttribute ? node.getAttribute("data-i18n-placeholder") : "";
      if (key && typeof node.setAttribute === "function") {
        node.setAttribute("placeholder", t(language, key));
      }
    }
    const titleNodes = doc.querySelectorAll("[data-i18n-title]") || [];
    for (const node of Array.from(titleNodes)) {
      const key = node.getAttribute ? node.getAttribute("data-i18n-title") : "";
      if (key && typeof node.setAttribute === "function") {
        node.setAttribute("title", t(language, key));
      }
    }
  } catch (error) {
    /* never break rendering */
  }
  return language;
}

function safeStorage(win) {
  try {
    return win && win.localStorage ? win.localStorage : null;
  } catch (error) {
    return null;
  }
}

function createI18nController(options = {}) {
  const doc = options.document || (typeof document !== "undefined" ? document : null);
  const win = options.window || (typeof window !== "undefined" ? window : null);
  const storage =
    options.storage !== undefined ? options.storage : safeStorage(win);
  const listeners = [];

  function read() {
    if (!storage || typeof storage.getItem !== "function") return null;
    try {
      return storage.getItem(LANGUAGE_STORAGE_KEY);
    } catch (error) {
      return null;
    }
  }

  function persist(value) {
    if (!storage || typeof storage.setItem !== "function") return;
    try {
      storage.setItem(LANGUAGE_STORAGE_KEY, value);
    } catch (error) {
      /* ignore */
    }
  }

  let current = normalizeLanguage(options.initial || read());

  function apply() {
    translateDocument(doc, current);
    if (doc && doc.documentElement) {
      try {
        doc.documentElement.setAttribute("lang", current);
      } catch (error) {
        /* ignore */
      }
    }
    return current;
  }

  function notify() {
    const detail = { language: current };
    for (const listener of listeners.slice()) {
      try {
        listener(detail);
      } catch (error) {
        /* ignore */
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

  function setLanguage(next) {
    const normalized = normalizeLanguage(next);
    current = normalized;
    persist(normalized);
    apply();
    notify();
    return normalized;
  }

  function getLanguage() {
    return current;
  }

  function translate(key, vars) {
    return t(current, key, vars);
  }

  function onChange(listener) {
    if (typeof listener === "function") listeners.push(listener);
    return function unsubscribe() {
      const index = listeners.indexOf(listener);
      if (index >= 0) listeners.splice(index, 1);
    };
  }

  apply();

  return {
    getLanguage,
    setLanguage,
    translate,
    apply,
    onChange,
  };
}

module.exports = {
  LANGUAGES,
  MESSAGES,
  LANGUAGE_STORAGE_KEY,
  DEFAULT_LANGUAGE,
  normalizeLanguage,
  languageLabel,
  t,
  translateDocument,
  createI18nController,
};
