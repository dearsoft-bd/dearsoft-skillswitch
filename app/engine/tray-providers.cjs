"use strict";

// Pure Electron tray menu template builder for per-app provider switching
// with cached quota summaries. No Electron APIs are referenced here so the
// module can be tested with plain Node.

const { trayT } = require("./tray-i18n.cjs");

function defaultTranslate(key, vars) {
  return trayT("en", key, vars);
}

function numberText(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value == null ? "" : value);
  if (Math.abs(number - Math.round(number)) < 0.005) return String(Math.round(number));
  return String(Math.round(number * 100) / 100);
}

function unitText(value, unit) {
  const text = numberText(value);
  const cleanUnit = String(unit || "").trim();
  if (!cleanUnit) return text;
  if (cleanUnit === "%") return `${text}%`;
  return `${text} ${cleanUnit}`;
}

function formatQuota(result, translate) {
  const t = typeof translate === "function" ? translate : defaultTranslate;
  if (!result || typeof result !== "object") return "";
  if (result.ok === false) return t("tray.quota_error");
  if (result.valid === false) return t("tray.quota_invalid");
  const plan =
    result.primary && typeof result.primary === "object"
      ? result.primary
      : Array.isArray(result.plans) && result.plans.length && result.plans[0]
        ? result.plans[0]
        : null;
  if (!plan) return "";
  const unit = String(plan.unit || "").trim();
  const remaining = plan.remaining != null && Number.isFinite(Number(plan.remaining)) ? Number(plan.remaining) : null;
  const used = plan.used != null && Number.isFinite(Number(plan.used)) ? Number(plan.used) : null;
  const total = plan.total != null && Number.isFinite(Number(plan.total)) ? Number(plan.total) : null;
  const bits = [];
  if (remaining != null) {
    bits.push(t("tray.left", { value: unitText(remaining, unit) }));
    if (total != null && total > 0 && unit !== "%") {
      bits.push(`${Math.max(0, Math.min(100, Math.round((remaining / total) * 100)))}%`);
    }
  } else if (used != null) {
    bits.push(t("tray.used", { value: unitText(used, unit) }));
  } else if (total != null) {
    bits.push(t("tray.total", { value: unitText(total, unit) }));
  }
  if (plan.extra) bits.push(String(plan.extra).slice(0, 60));
  if (!bits.length) return "";
  const name = String(plan.plan_name || "").trim();
  return `${name ? `${name}: ` : ""}${bits.join(" · ")}`;
}

function buildProviderTrayTemplate(data, options = {}) {
  const opts = options || {};
  const onSwitch = typeof opts.onSwitch === "function" ? opts.onSwitch : null;
  const t = typeof opts.t === "function" ? opts.t : defaultTranslate;
  if (!opts.connected) {
    return [{ label: t("tray.connect_hint"), enabled: false }];
  }
  const apps = data && Array.isArray(data.apps) ? data.apps : [];
  if (!apps.length) {
    const reason = data && data.error ? ` (${data.error})` : "";
    return [{ label: t("tray.no_data", { reason }), enabled: false }];
  }
  const quotaByCard =
    opts.quotaByCard && typeof opts.quotaByCard === "object"
      ? opts.quotaByCard
      : data && data.quotaByCard && typeof data.quotaByCard === "object"
        ? data.quotaByCard
        : {};
  return apps.map((app) => {
    const cards = Array.isArray(app.cards) ? app.cards : [];
    const activeId = app.active_card_id || null;
    const activeCard = cards.find((card) => card.id === activeId);
    const appLabel = app.label || app.id;
    const activeQuota = activeCard ? formatQuota(quotaByCard[activeCard.id], t) : "";
    const title = activeCard
      ? `${appLabel} — ${activeCard.name}${activeQuota ? ` · ${activeQuota}` : ""}`
      : `${appLabel} — ${t("tray.official_short")}`;
    const submenu = [];
    for (const card of cards) {
      const quotaText = formatQuota(quotaByCard[card.id], t);
      submenu.push({
        label: `${card.name || card.id}${card.enabled === false ? ` ${t("tray.disabled")}` : ""}${quotaText ? ` — ${quotaText}` : ""}`,
        type: "radio",
        checked: card.id === activeId,
        click: () => {
          if (onSwitch) onSwitch(app.id, card.id);
        },
      });
    }
    submenu.push({ type: "separator" });
    submenu.push({
      label: t("tray.official_login"),
      type: "radio",
      checked: !activeId,
      click: () => {
        if (onSwitch) onSwitch(app.id, null);
      },
    });
    return { label: title, submenu };
  });
}

module.exports = { buildProviderTrayTemplate, formatQuota, defaultTranslate };
