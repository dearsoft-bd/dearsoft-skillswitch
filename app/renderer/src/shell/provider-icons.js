"use strict";

// Clean-room provider badge icons: simple colored SVG tiles with a monogram or
// a basic geometric mark for every built-in preset icon, plus a deterministic
// fallback for unknown/custom providers. No third-party logo assets are copied.

const ICON_STYLES = {
  dearsoftai: ["#0a0a12", "#ffffff", "", "logo"],
  anthropic: ["#D97757", "#ffffff", "A"],
  openai: ["#10A37F", "#ffffff", "O"],
  gemini: ["#4285F4", "#ffffff", "", "star"],
  deepseek: ["#4D6BFE", "#ffffff", "", "wave"],
  kimi: ["#7C5CFF", "#ffffff", "", "moon"],
  zhipu: ["#2563EB", "#ffffff", "Z"],
  minimax: ["#E11D48", "#ffffff", "M"],
  qwen: ["#615CED", "#ffffff", "Q"],
  siliconflow: ["#7C3AED", "#ffffff", "S"],
  xai: ["#111827", "#ffffff", "X"],
  groq: ["#F55036", "#ffffff", "", "bolt"],
  mistral: ["#FF7000", "#ffffff", "M"],
  volcengine: ["#1D4ED8", "#ffffff", "V"],
  xiaomi: ["#FF6900", "#ffffff", "MI"],
  baidu: ["#2932E1", "#ffffff", "B"],
  tencent: ["#0052D9", "#ffffff", "T"],
  stepfun: ["#0EA5E9", "#ffffff", "S"],
  "01ai": ["#16A34A", "#ffffff", "01"],
  baichuan: ["#1F2937", "#ffffff", "B"],
  sensenova: ["#7C3AED", "#ffffff", "S"],
  spark: ["#0EA5E9", "#ffffff", "", "spark"],
  modelscope: ["#6D28D9", "#ffffff", "M"],
  qiniu: ["#06B6D4", "#ffffff", "Q"],
  ppio: ["#F59E0B", "#ffffff", "P"],
  longcat: ["#F97316", "#ffffff", "L"],
  opencode: ["#111827", "#ffffff", "", "terminal"],
  nvidia: ["#76B900", "#111827", "N"],
  together: ["#0F6FFF", "#ffffff", "T"],
  fireworks: ["#FF4D8D", "#ffffff", "", "spark"],
  cerebras: ["#F26522", "#ffffff", "C"],
  sambanova: ["#E11D48", "#ffffff", "S"],
  nebius: ["#2563EB", "#ffffff", "N"],
  deepinfra: ["#0EA5E9", "#ffffff", "D"],
  novita: ["#7C3AED", "#ffffff", "N"],
  hyperbolic: ["#F59E0B", "#ffffff", "H"],
  lambda: ["#111827", "#ffffff", "L"],
  perplexity: ["#20808D", "#ffffff", "P"],
  cohere: ["#39594D", "#ffffff", "C"],
  upstage: ["#7C3AED", "#ffffff", "U"],
  baseten: ["#10B981", "#ffffff", "B"],
  featherless: ["#F59E0B", "#ffffff", "F"],
  ai21: ["#111827", "#ffffff", "21"],
  cometapi: ["#6366F1", "#ffffff", "C"],
  packycode: ["#F97316", "#ffffff", "P"],
  openrouter: ["#6467F2", "#ffffff", "OR"],
  github: ["#24292F", "#ffffff", "", "branch"],
  huggingface: ["#FFD21E", "#111827", "", "smile"],
  vercel: ["#111827", "#ffffff", "V"],
  requesty: ["#10B981", "#ffffff", "R"],
  unify: ["#111827", "#ffffff", "U"],
  chutes: ["#10B981", "#ffffff", "C"],
  aimlapi: ["#EC4899", "#ffffff", "AI"],
  "302ai": ["#F59E0B", "#ffffff", "3"],
  aihubmix: ["#3B82F6", "#ffffff", "AI"],
  dmxapi: ["#6366F1", "#ffffff", "D"],
  newapi: ["#10B981", "#ffffff", "N"],
  oneapi: ["#2563EB", "#ffffff", "1"],
  cloudflare: ["#F38020", "#ffffff", "CF"],
  nanogpt: ["#111827", "#ffffff", "N"],
  venice: ["#14B8A6", "#ffffff", "V"],
  electronhub: ["#2563EB", "#ffffff", "E"],
  redpill: ["#EF4444", "#ffffff", "R"],
  kluster: ["#7C3AED", "#ffffff", "K"],
  runpod: ["#6366F1", "#ffffff", "R"],
  azure: ["#0078D4", "#ffffff", "A"],
  bedrock: ["#FF9900", "#111827", "B"],
  vertex: ["#4285F4", "#ffffff", "", "star"],
  databricks: ["#FF3621", "#ffffff", "D"],
  ollama: ["#111827", "#ffffff", "O"],
  lmstudio: ["#6C5CE7", "#ffffff", "LM"],
  llamacpp: ["#8B5CF6", "#ffffff", "L"],
  vllm: ["#0EA5E9", "#ffffff", "V"],
  localai: ["#10B981", "#ffffff", "LA"],
  litellm: ["#F59E0B", "#111827", "L"],
  claude: ["#D97757", "#ffffff", "", "spark"],
  codex: ["#111827", "#ffffff", "", "terminal"],
  copilot: ["#24292F", "#ffffff", "C"],
  workbuddy: ["#10B981", "#ffffff", "W"],
  codebuddy: ["#2563EB", "#ffffff", "C"],
  qoder: ["#2563EB", "#ffffff", "Q"],
  custom: ["#64748B", "#ffffff", "C"],
};

const ICON_ALIASES = {
  moonshot: "kimi",
  google: "gemini",
  "01.ai": "01ai",
  anthropic: "anthropic",
  "claude-official": "claude",
  "claude-desktop": "claude",
  openai: "openai",
  "github-copilot": "copilot",
  "azure-openai": "azure",
  "aws-bedrock": "bedrock",
  "google-vertex": "vertex",
};

const FALLBACK_PALETTE = [
  "#2563EB",
  "#7C3AED",
  "#DB2777",
  "#DC2626",
  "#EA580C",
  "#D97706",
  "#65A30D",
  "#059669",
  "#0891B2",
  "#0284C7",
  "#4F46E5",
  "#9333EA",
];

function normalizeIconKey(icon) {
  const raw = String(icon == null ? "" : icon).trim().toLowerCase();
  if (!raw) return "";
  const unprefixed = raw.indexOf("custom:") === 0 ? raw.slice(7) : raw;
  if (ICON_ALIASES[unprefixed]) return ICON_ALIASES[unprefixed];
  const compact = unprefixed.replace(/[^a-z0-9]/g, "");
  if (ICON_ALIASES[compact]) return ICON_ALIASES[compact];
  if (ICON_STYLES[compact]) return compact;
  if (ICON_ALIASES[unprefixed.replace(/\s+/g, "-")]) {
    return ICON_ALIASES[unprefixed.replace(/\s+/g, "-")];
  }
  return compact;
}

function initialsFor(label) {
  const words = String(label == null ? "" : label)
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!words.length) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0].charAt(0) + words[1].charAt(0)).toUpperCase();
}

function hashString(text) {
  let hash = 0;
  for (let i = 0; i < text.length; i += 1) {
    hash = (hash * 31 + text.charCodeAt(i)) >>> 0;
  }
  return hash;
}

function escapeXml(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[char]));
}

function iconStyle(icon, fallbackLabel) {
  const key = normalizeIconKey(icon) || normalizeIconKey(fallbackLabel);
  if (key && ICON_STYLES[key]) {
    const [bg, fg, mark, shape] = ICON_STYLES[key];
    return { key, bg, fg, mark: mark || "", shape: shape || "" };
  }
  const label = String(fallbackLabel || icon || "provider").trim() || "provider";
  const bg = FALLBACK_PALETTE[hashString(key || label) % FALLBACK_PALETTE.length];
  return {
    key: key || "unknown",
    bg,
    fg: "#ffffff",
    mark: initialsFor(label),
    shape: "",
  };
}

function markSvg(style) {
  const fg = style.fg;
  switch (style.shape) {
    case "star":
      return `<path d="M12 2.2l2.6 7.2L22 12l-7.4 2.6L12 21.8l-2.6-7.2L2 12l7.4-2.6z" fill="${fg}"/>`;
    case "spark":
      return `<path d="M12 2.5l1.9 6.1 5.6 1.4-5.6 1.4L12 17.5l-1.9-6.1L4.5 10l5.6-1.4z" fill="${fg}"/><circle cx="18.5" cy="18" r="2" fill="${fg}"/>`;
    case "bolt":
      return `<path d="M13.2 2L4 13.5h6.1L8.8 22l9.2-12h-6z" fill="${fg}"/>`;
    case "moon":
      return `<path d="M15.6 4.2a8 8 0 1 0 4.2 12.6 7 7 0 0 1-4.2-12.6z" fill="${fg}"/>`;
    case "terminal":
      return `<path d="M4.5 6.5l5 5.5-5 5.5" fill="none" stroke="${fg}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M12 17.5h7.5" fill="none" stroke="${fg}" stroke-width="2.2" stroke-linecap="round"/>`;
    case "branch":
      return `<circle cx="7" cy="5.5" r="2.1" fill="${fg}"/><circle cx="7" cy="18.5" r="2.1" fill="${fg}"/><circle cx="17" cy="9" r="2.1" fill="${fg}"/><path d="M7 7.6v8.8M17 11.1c0 2.8-10 1.8-10 5.3" fill="none" stroke="${fg}" stroke-width="1.8" stroke-linecap="round"/>`;
    case "smile":
      return `<circle cx="8.5" cy="9.5" r="1.3" fill="${fg}"/><circle cx="15.5" cy="9.5" r="1.3" fill="${fg}"/><path d="M7.5 14.2c1 2.3 7.9 2.3 9 0" fill="none" stroke="${fg}" stroke-width="1.9" stroke-linecap="round"/>`;
    case "wave":
      return `<path d="M3.5 14.5c2.2-3.3 4.7-4.5 7.2-3.2 2.2 1.1 4.6.8 7.3-1.2 1.1-.8 2-.8 2.5-.5-1.8 3.6-4.8 5.3-8.4 4.1-2.1-.7-4.1-.5-6.1.8-.8.5-1.7 1.1-2.5 2z" fill="${fg}"/><circle cx="16.5" cy="11.8" r="1" fill="${style.bg}"/>`;
    default: {
      const mark = style.mark || "?";
      const size = mark.length >= 3 ? 7.4 : mark.length === 2 ? 9.4 : 12.5;
      return `<text x="12" y="12" text-anchor="middle" dominant-baseline="central" font-family="Segoe UI, Arial, sans-serif" font-weight="700" font-size="${size}" fill="${fg}">${escapeXml(mark)}</text>`;
    }
  }
}

function renderProviderIcon(icon, fallbackLabel, className) {
  const style = iconStyle(icon, fallbackLabel);
  const cls = className || "provider-avatar";
  if (style.key === "dearsoftai") {
    return `<span class="${escapeXml(cls)} provider-glyph provider-logo provider-glyph-dearsoftai" data-icon="dearsoftai" aria-hidden="true"><img src="assets/dearsoft-ai.svg" alt="" draggable="false" /></span>`;
  }
  return `<span class="${escapeXml(cls)} provider-glyph provider-glyph-${escapeXml(style.key)}" data-icon="${escapeXml(style.key)}" aria-hidden="true"><svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg" focusable="false"><rect width="24" height="24" rx="6" fill="${escapeXml(style.bg)}"/>${markSvg(style)}</svg></span>`;
}

module.exports = {
  ICON_STYLES,
  FALLBACK_PALETTE,
  normalizeIconKey,
  iconStyle,
  renderProviderIcon,
};
