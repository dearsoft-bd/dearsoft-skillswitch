"""Quota / balance query backend (M4c).

Stores per-card usage-query configs in ``quota_configs`` with secrets in the
vault, provides built-in query templates (official subscription, token plans,
third-party balances, custom/normalized scripts), executes custom JavaScript
scripts in a restricted Node ``vm`` child process with placeholders and a
daemon-side HTTP requester (injectable for tests), normalizes extractor
results, and persists last results on manual/auto refresh.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

CARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,127}$")
TEMPLATE_PARAM_KEYS = {"base_url", "api_key", "access_token", "user_id", "headers"}
SECRET_PARAM_KEYS = ("api_key", "access_token")
PLACEHOLDERS = ("apiKey", "baseUrl", "accessToken", "userId")
MAX_SCRIPT_CHARS = 100000
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_PLANS = 50
DEFAULT_TIMEOUT_S = 10

GENERAL_SCRIPT = """({
  request: {
    url: "{{baseUrl}}/user/balance",
    method: "GET",
    headers: {
      "Authorization": "Bearer {{apiKey}}",
      "User-Agent": "dearsoft-skillswitch/1.0"
    }
  },
  extractor: function (response) {
    var r = response || {};
    return {
      isValid: r.is_active !== false,
      remaining: Number(r.balance || 0),
      unit: "USD"
    };
  }
})"""

NEWAPI_SCRIPT = """({
  request: {
    url: "{{baseUrl}}/api/user/self",
    method: "GET",
    headers: {
      "Content-Type": "application/json",
      "Authorization": "Bearer {{accessToken}}",
      "New-Api-User": "{{userId}}"
    }
  },
  extractor: function (response) {
    if (response && response.success && response.data) {
      var quota = Number(response.data.quota || 0);
      var used = Number(response.data.used_quota || 0);
      return {
        planName: response.data.group || "Default Plan",
        remaining: quota / 500000,
        used: used / 500000,
        total: (quota + used) / 500000,
        unit: "USD"
      };
    }
    return {
      isValid: false,
      invalidMessage: (response && response.message) || "Query failed"
    };
  }
})"""

SUB2API_SCRIPT = """({
  request: {
    url: "{{baseUrl}}".replace(/\\/+$/, "").replace(/\\/v1$/, "") + "/v1/usage",
    method: "GET",
    headers: {
      "Authorization": "Bearer {{apiKey}}",
      "User-Agent": "dearsoft-skillswitch/1.0"
    }
  },
  extractor: function (response) {
    var r = response || {};
    var quota = r.quota || {};
    var out = {
      isValid: r.isValid !== false,
      unit: r.unit || quota.unit || "USD"
    };
    if (typeof r.planName === "string") out.planName = r.planName;
    if (typeof r.remaining === "number" && r.remaining >= 0) out.remaining = r.remaining;
    if (Number(quota.limit || 0) > 0) {
      out.used = quota.used;
      out.total = quota.limit;
    }
    if (!out.isValid) {
      out.invalidMessage = r.status ? String(r.status) : "Query failed";
    }
    return out;
  }
})"""

DEARSOFT_AI_SCRIPT = """({
  request: {
    url: (function () {
      var base = "{{baseUrl}}".replace(/\\/+$/, "");
      if (/:\\/\\/api\\.dearsoft\\.bd/i.test(base)) {
        return "https://ai.dearsoft.bd/api/v1/usage";
      }
      if (/\\/v1$/i.test(base)) return base + "/usage";
      if (/\\/api$/i.test(base)) return base + "/v1/usage";
      return base + "/api/v1/usage";
    })(),
    method: "GET",
    headers: {
      "Accept": "application/json",
      "Authorization": "Bearer {{apiKey}}",
      "X-API-Key": "{{apiKey}}",
      "User-Agent": "dearsoft-skillswitch/1.0"
    }
  },
  extractor: function (response) {
    var r = response || {};
    if (r.detail) {
      var detail = r.detail;
      if (typeof detail === "string") {
        return { isValid: false, invalidMessage: detail };
      }
      if (typeof detail === "object") {
        return {
          isValid: false,
          invalidMessage: String(detail.message || detail.code || "Query failed")
        };
      }
    }
    function firstNumber(obj, keys) {
      if (!obj || typeof obj !== "object") return null;
      for (var i = 0; i < keys.length; i += 1) {
        var value = obj[keys[i]];
        if (typeof value === "number" && isFinite(value)) return value;
        if (typeof value === "string" && value.trim() !== "" && isFinite(Number(value))) {
          return Number(value);
        }
      }
      return null;
    }
    function firstString(obj, keys) {
      if (!obj || typeof obj !== "object") return "";
      for (var i = 0; i < keys.length; i += 1) {
        var value = obj[keys[i]];
        if (typeof value === "string" && value) return value;
      }
      return "";
    }
    var data = r.data && typeof r.data === "object"
      ? r.data
      : (r.result && typeof r.result === "object" ? r.result : r);
    var quota = data.quota && typeof data.quota === "object"
      ? data.quota
      : (r.quota && typeof r.quota === "object" ? r.quota : null);
    if (data.valid === false || data.isValid === false || data.success === false) {
      return {
        isValid: false,
        invalidMessage: firstString(data, ["invalidMessage", "message", "error", "status"]) || "Query failed"
      };
    }
    var out = { isValid: true };
    var planName = firstString(data, ["planName", "plan_name", "plan", "group", "tier"]) ||
      (quota ? firstString(quota, ["planName", "plan_name", "plan", "group"]) : "");
    if (planName) out.planName = planName;
    var unit = firstString(data, ["unit", "currency"]) ||
      (quota ? firstString(quota, ["unit", "currency"]) : "");
    if (unit) out.unit = unit;
    var remaining = firstNumber(data, ["remaining", "remaining_balance", "balance", "left", "available", "credits"]);
    if (remaining == null && quota) {
      remaining = firstNumber(quota, ["remaining", "remaining_balance", "balance", "left", "available", "credits"]);
    }
    var total = firstNumber(data, ["total", "limit", "quota_limit", "total_credits", "credit_limit", "max"]);
    if (total == null && quota) {
      total = firstNumber(quota, ["total", "limit", "quota_limit", "total_credits", "credit_limit", "max"]);
    }
    var used = firstNumber(data, ["used", "used_quota", "usage", "spent", "consumed"]);
    if (used == null && quota) {
      used = firstNumber(quota, ["used", "used_quota", "usage", "spent", "consumed"]);
    }
    if (remaining == null && total != null && used != null) {
      remaining = Math.max(0, total - used);
    }
    if (remaining == null && typeof data.quota === "number") remaining = data.quota;
    if (remaining != null) out.remaining = remaining;
    if (total != null) out.total = total;
    if (used != null) out.used = used;
    var extra = firstString(data, ["extra", "reset_at", "resetAt", "expires_at", "plan_expires_at"]);
    if (extra) out.extra = extra;
    if (out.remaining == null && out.total == null && out.used == null && !out.planName) {
      return {
        isValid: false,
        invalidMessage: firstString(data, ["message", "error", "status"]) || "Unexpected usage response"
      };
    }
    return out;
  }
})"""

GENERIC_USAGE_SCRIPT = """({
  request: {
    url: "{{baseUrl}}/api/usage",
    method: "GET",
    headers: {
      "Authorization": "Bearer {{accessToken}}",
      "User-Agent": "dearsoft-skillswitch/1.0"
    }
  },
  extractor: function (response) {
    var r = response || {};
    var data = r.data && typeof r.data === "object" ? r.data : r;
    if (data.isValid === false || data.valid === false) {
      return {
        isValid: false,
        invalidMessage: data.invalidMessage || data.message || "Query failed"
      };
    }
    var out = {
      isValid: true,
      planName: data.planName || data.plan_name || data.plan || "Plan",
      unit: data.unit || "USD"
    };
    if (data.remaining != null) out.remaining = Number(data.remaining);
    if (data.total != null) out.total = Number(data.total);
    if (data.used != null) out.used = Number(data.used);
    if (data.extra != null) out.extra = String(data.extra);
    return out;
  }
})"""

PLAN_REQUEST_SCRIPT = """({
  request: {
    url: "{{baseUrl}}/api/usage",
    method: "GET",
    headers: {
      "Authorization": "Bearer {{apiKey}}",
      "User-Agent": "dearsoft-skillswitch/1.0"
    }
  },
  extractor: function (response) {
    var r = (response && response.data) || response || {};
    var out = {
      isValid: r.isValid !== false,
      planName: r.planName || r.plan_name || r.plan || "Token Plan",
      unit: r.unit || "USD"
    };
    if (r.remaining != null) out.remaining = Number(r.remaining);
    if (r.limit != null) out.total = Number(r.limit);
    if (r.total != null) out.total = Number(r.total);
    if (r.used != null) out.used = Number(r.used);
    if (!out.isValid) out.invalidMessage = r.message || r.invalidMessage || "Query failed";
    return out;
  }
})"""


def _balance_script(path: str, extractor_body: str) -> str:
    return (
        "({ request: { url: \"{{baseUrl}}"
        + path
        + "\", method: \"GET\", headers: { \"Authorization\": \"Bearer {{apiKey}}\", "
        "\"User-Agent\": \"dearsoft-skillswitch/1.0\" } }, extractor: function (response) { "
        + extractor_body
        + " } })"
    )


DEEPSEEK_SCRIPT = _balance_script(
    "/user/balance",
    "var r = response || {}; var info = Array.isArray(r.balance_infos) && r.balance_infos[0] ? r.balance_infos[0] : r; "
    "return { isValid: r.is_available !== false, remaining: Number(info.total_balance != null ? info.total_balance : (info.balance || 0)), unit: info.currency || 'CNY' };",
)
SILICONFLOW_SCRIPT = _balance_script(
    "/v1/user/info",
    "var r = (response && response.data) || response || {}; return { isValid: r.status !== false, remaining: Number(r.balance != null ? r.balance : (r.totalBalance || 0)), unit: 'CNY' };",
)
OPENROUTER_SCRIPT = _balance_script(
    "/api/v1/credits",
    "var d = (response && response.data) || response || {}; var total = Number(d.total_credits || 0); var used = Number(d.total_usage || 0); return { isValid: true, remaining: Math.max(0, total - used), total: total, used: used, unit: 'USD' };",
)
STEPFUN_SCRIPT = _balance_script(
    "/v1/balance",
    "var r = (response && response.data) || response || {}; return { isValid: true, remaining: Number(r.balance != null ? r.balance : (r.available || 0)), unit: 'USD' };",
)
GENERIC_BALANCE_SCRIPT = _balance_script(
    "/user/balance",
    "var r = (response && response.data) || response || {}; var out = { isValid: r.isValid !== false, unit: r.currency || r.unit || 'USD' }; "
    "if (r.remaining != null) out.remaining = Number(r.remaining); else if (r.balance != null) out.remaining = Number(r.balance); "
    "if (r.total != null) out.total = Number(r.total); if (r.used != null) out.used = Number(r.used); return out;",
)


def _template(
    template_id: str,
    name: str,
    category: str,
    description: str,
    *,
    fields: Optional[List[str]] = None,
    providers: Optional[List[str]] = None,
    script: str = "",
) -> Dict[str, Any]:
    return {
        "id": template_id,
        "name": name,
        "category": category,
        "description": description,
        "fields": list(fields or []),
        "providers": list(providers or []),
        "script": script,
    }


QUOTA_TEMPLATES: List[Dict[str, Any]] = [
    _template("custom", "Custom", "custom", "Fully custom script"),
    _template(
        "general",
        "General",
        "custom",
        "Standard balance endpoint with API key",
        fields=["base_url", "api_key"],
        script=GENERAL_SCRIPT,
    ),
    _template(
        "newapi",
        "New API",
        "custom",
        "New API relay service balance",
        fields=["base_url", "access_token", "user_id"],
        script=NEWAPI_SCRIPT,
    ),
    _template(
        "sub2api",
        "Sub2API",
        "custom",
        "Sub2API relay service usage",
        fields=["base_url", "api_key"],
        script=SUB2API_SCRIPT,
    ),
    _template(
        "dearsoft_ai",
        "DearSoft AI",
        "balance",
        "DearSoft AI tenant usage",
        fields=["base_url", "api_key"],
        providers=["dearsoft-ai", "dearsoftai", "ai.dearsoft.bd"],
        script=DEARSOFT_AI_SCRIPT,
    ),
    _template(
        "official_subscription",
        "Official Subscription",
        "official_subscription",
        "Official subscription quota query",
        fields=["base_url", "access_token"],
        providers=["claude", "codex", "gemini", "grokbuild"],
        script=GENERIC_USAGE_SCRIPT,
    ),
    _template(
        "kimi_plan",
        "Kimi Token Plan",
        "token_plan",
        "Kimi coding plan usage",
        fields=["base_url", "api_key"],
        providers=["kimi"],
        script=PLAN_REQUEST_SCRIPT,
    ),
    _template(
        "zhipu_plan",
        "Zhipu GLM Token Plan",
        "token_plan",
        "Zhipu GLM coding plan usage",
        fields=["base_url", "api_key"],
        providers=["zhipu"],
        script=PLAN_REQUEST_SCRIPT,
    ),
    _template(
        "minimax_plan",
        "MiniMax Token Plan",
        "token_plan",
        "MiniMax coding plan usage",
        fields=["base_url", "api_key"],
        providers=["minimax"],
        script=PLAN_REQUEST_SCRIPT,
    ),
    _template(
        "volcengine_plan",
        "Volcengine Ark Token Plan",
        "token_plan",
        "Volcengine Ark coding plan usage",
        fields=["base_url", "api_key"],
        providers=["volcengine"],
        script=PLAN_REQUEST_SCRIPT,
    ),
    _template(
        "opencode_go_plan",
        "OpenCode Go Token Plan",
        "token_plan",
        "OpenCode Go coding plan usage",
        fields=["base_url", "api_key"],
        providers=["opencode_go"],
        script=PLAN_REQUEST_SCRIPT,
    ),
    _template(
        "command_code_plan",
        "Command Code Token Plan",
        "token_plan",
        "Command Code coding plan usage",
        fields=["base_url", "api_key"],
        providers=["command_code"],
        script=PLAN_REQUEST_SCRIPT,
    ),
    _template(
        "deepseek_balance",
        "DeepSeek Balance",
        "balance",
        "DeepSeek account balance",
        fields=["base_url", "api_key"],
        providers=["deepseek"],
        script=DEEPSEEK_SCRIPT,
    ),
    _template(
        "stepfun_balance",
        "StepFun Balance",
        "balance",
        "StepFun account balance",
        fields=["base_url", "api_key"],
        providers=["stepfun"],
        script=STEPFUN_SCRIPT,
    ),
    _template(
        "siliconflow_balance",
        "SiliconFlow Balance",
        "balance",
        "SiliconFlow account balance",
        fields=["base_url", "api_key"],
        providers=["siliconflow"],
        script=SILICONFLOW_SCRIPT,
    ),
    _template(
        "openrouter_balance",
        "OpenRouter Balance",
        "balance",
        "OpenRouter credits balance",
        fields=["base_url", "api_key"],
        providers=["openrouter"],
        script=OPENROUTER_SCRIPT,
    ),
    _template(
        "novita_balance",
        "Novita AI Balance",
        "balance",
        "Novita AI account balance",
        fields=["base_url", "api_key"],
        providers=["novita"],
        script=GENERIC_BALANCE_SCRIPT,
    ),
    _template(
        "api88_balance",
        "88API Balance",
        "balance",
        "88API wallet balance",
        fields=["base_url", "api_key"],
        providers=["88api"],
        script=GENERIC_BALANCE_SCRIPT,
    ),
]
TEMPLATE_IDS = tuple(item["id"] for item in QUOTA_TEMPLATES)
_TEMPLATE_BY_ID = {item["id"]: item for item in QUOTA_TEMPLATES}

_NODE_HARNESS = r"""
const vm = require("vm");
let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => {
  function emit(obj) { process.stdout.write(JSON.stringify(obj)); }
  let parsed;
  try { parsed = JSON.parse(input); } catch (e) { emit({ok:false,error:"invalid_input"}); return; }
  const script = String(parsed.script || "");
  if (script.length > 100000) { emit({ok:false,error:"script_too_large"}); return; }
  let code = script;
  const vars = parsed.vars || {};
  for (const [key, value] of Object.entries(vars)) {
    const token = "{{" + key + "}}";
    const safe = String(value == null ? "" : value)
      .replace(/\\/g, "\\\\").replace(/"/g, "\\\"").replace(/'/g, "\\'")
      .replace(/\r/g, "\\r").replace(/\n/g, "\\n");
    code = code.split(token).join(safe);
  }
  let program;
  try {
    const sandbox = Object.create(null);
    const context = vm.createContext(sandbox, {codeGeneration: {strings: false, wasm: false}});
    program = vm.runInContext("(" + code + ")", context, {timeout: 1000});
  } catch (e) {
    emit({ok:false,error:"script_error",detail:String(e && e.message ? e.message : e).slice(0, 500)});
    return;
  }
  if (parsed.phase === "request") {
    if (!program || typeof program !== "object" || !program.request || typeof program.request !== "object") {
      emit({ok:false,error:"invalid_script",detail:"script must return {request, extractor}"});
      return;
    }
    const req = program.request;
    const headers = {};
    if (req.headers && typeof req.headers === "object") {
      for (const [k, v] of Object.entries(req.headers)) {
        if (typeof k === "string" && k.length <= 200 && headersCount(headers) < 40) {
          headers[k] = String(v == null ? "" : v).slice(0, 2000);
        }
      }
    }
    function headersCount(obj) { return Object.keys(obj).length; }
    let body = null;
    if (req.body !== undefined && req.body !== null) {
      if (typeof req.body === "string") body = req.body.slice(0, 100000);
      else { try { body = JSON.stringify(req.body).slice(0, 100000); } catch (e) { body = null; } }
    }
    emit({ok:true,request:{url:String(req.url || ""),method:String(req.method || "GET"),headers:headers,body:body}});
    return;
  }
  if (parsed.phase === "extract") {
    if (!program || typeof program !== "object" || typeof program.extractor !== "function") {
      emit({ok:false,error:"invalid_script",detail:"script must provide extractor function"});
      return;
    }
    let result;
    try {
      const extractContext = vm.createContext(
        Object.assign(Object.create(null), {__p: program, __response: parsed.response === undefined ? null : parsed.response}),
        {codeGeneration: {strings: false, wasm: false}}
      );
      result = vm.runInContext("__p.extractor(__response)", extractContext, {timeout: 1000});
    } catch (e) {
      emit({ok:false,error:"extractor_error",detail:String(e && e.message ? e.message : e).slice(0, 500)});
      return;
    }
    try { JSON.stringify(result); } catch (e) { emit({ok:false,error:"extractor_error",detail:"result not JSON serializable"}); return; }
    emit({ok:true,result:result});
    return;
  }
  emit({ok:false,error:"invalid_phase"});
});
"""


class QuotaError(ValueError):
    pass


def template_catalog() -> List[Dict[str, Any]]:
    return [dict(item, fields=list(item["fields"]), providers=list(item["providers"])) for item in QUOTA_TEMPLATES]


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number == number and number not in (float("inf"), float("-inf")):
            return number
    if isinstance(value, str) and value.strip():
        try:
            number = float(value.strip())
        except ValueError:
            return None
        if number == number and number not in (float("inf"), float("-inf")):
            return number
    return None


def _normalize_plan(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    plan: Dict[str, Any] = {
        "plan_name": str(raw.get("planName") or raw.get("plan_name") or "")[:200],
        "remaining": _finite_number(raw.get("remaining")),
        "unit": str(raw.get("unit") or "")[:40],
        "total": _finite_number(raw.get("total")),
        "used": _finite_number(raw.get("used")),
        "extra": str(raw.get("extra") or "")[:500],
    }
    return plan


def normalize_extractor_result(result: Any) -> Dict[str, Any]:
    if isinstance(result, list):
        entries = result
        valid = True
        invalid_message = ""
    elif isinstance(result, dict):
        if isinstance(result.get("plans"), list):
            entries = result["plans"]
        else:
            entries = [result]
        valid = result.get("isValid") is not False and result.get("valid") is not False
        invalid_message = str(
            result.get("invalidMessage") or result.get("invalid_message") or ""
        )[:500]
    else:
        entries = []
        valid = True
        invalid_message = ""
    plans: List[Dict[str, Any]] = []
    if valid:
        for entry in entries[:MAX_PLANS]:
            plan = _normalize_plan(entry)
            if plan is not None:
                plans.append(plan)
    return {
        "valid": bool(valid),
        "invalid_message": invalid_message if not valid else "",
        "plans": plans,
        "primary": plans[0] if plans else None,
    }


class QuotaService:
    def __init__(
        self,
        store: Any,
        *,
        vault: Any = None,
        clock: Any = None,
        runner: Optional[Callable[..., Dict[str, Any]]] = None,
        requester: Optional[Callable[..., Tuple[int, Dict[str, str], bytes]]] = None,
    ) -> None:
        self.store = store
        self.vault = vault
        self.clock = clock or time.time
        self.runner = runner or self._node_runner
        self.requester = requester or self._default_requester
        self.ensure_schema()

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def ensure_schema(self) -> None:
        with self.store._lock:
            self.store._conn.execute(
                """CREATE TABLE IF NOT EXISTS quota_configs (
                    card_id TEXT PRIMARY KEY,
                    enabled INTEGER DEFAULT 0,
                    template TEXT DEFAULT 'custom',
                    script TEXT DEFAULT '',
                    params_json TEXT DEFAULT '{}',
                    auto_interval_min INTEGER DEFAULT 0,
                    timeout_s INTEGER DEFAULT 10,
                    last_result_json TEXT,
                    last_checked_at REAL
                )"""
            )
            self.store._conn.commit()

    # -- card helpers ----------------------------------------------------

    @staticmethod
    def _validate_card(card_id: Any) -> str:
        if not isinstance(card_id, str) or not CARD_ID_RE.match(card_id):
            raise QuotaError("invalid card id")
        return card_id

    def _vault_ref(self, card_id: str, key: str) -> str:
        return f"quota/{card_id}/{key}"

    def _card_fallback(self, card_id: str) -> Dict[str, Any]:
        base_url = ""
        api_key = ""
        try:
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT settings_json FROM app_providers WHERE id=?", (card_id,)
                ).fetchone()
                endpoint = None
                if row is not None:
                    endpoint = self.store._conn.execute(
                        "SELECT url FROM provider_endpoints WHERE provider_card_id=? "
                        "ORDER BY is_default DESC, position ASC, id ASC LIMIT 1",
                        (card_id,),
                    ).fetchone()
        except Exception:  # noqa: BLE001
            row = None
            endpoint = None
        credential_ref = f"app-provider/{card_id}"
        if row is not None:
            try:
                settings = json.loads(row["settings_json"] or "{}")
            except (TypeError, ValueError):
                settings = {}
            if isinstance(settings, dict):
                base_url = str(settings.get("base_url") or "")
                credential_ref = str(settings.get("credential_ref") or credential_ref)
        if not base_url and endpoint is not None:
            base_url = str(endpoint["url"] or "")
        if self.vault is not None:
            try:
                api_key = self.vault.get_secret(credential_ref) or ""
                if not api_key and credential_ref != f"app-provider/{card_id}":
                    api_key = self.vault.get_secret(f"app-provider/{card_id}") or ""
            except Exception:  # noqa: BLE001
                api_key = ""
        return {
            "base_url": base_url.rstrip("/"),
            "api_key": api_key,
            "credential_ref": credential_ref,
        }

    # -- config CRUD -----------------------------------------------------

    def _default_config(self, card_id: str) -> Dict[str, Any]:
        return {
            "card_id": card_id,
            "enabled": False,
            "template": "custom",
            "script": "",
            "params": {
                "base_url": "",
                "user_id": "",
                "headers": {},
                "has_api_key": False,
                "has_access_token": False,
            },
            "auto_interval_min": 0,
            "timeout_s": DEFAULT_TIMEOUT_S,
            "last_result": None,
            "last_checked_at": None,
        }

    def _load_raw(self, card_id: str) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM quota_configs WHERE card_id=?", (card_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def _row_to_public(self, card_id: str, raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        config = self._default_config(card_id)
        if raw is None:
            return config
        try:
            params = json.loads(raw.get("params_json") or "{}")
        except (TypeError, ValueError):
            params = {}
        if not isinstance(params, dict):
            params = {}
        has_api_key = False
        has_access_token = False
        if self.vault is not None:
            try:
                has_api_key = bool(self.vault.get_secret(self._vault_ref(card_id, "api_key")))
                has_access_token = bool(
                    self.vault.get_secret(self._vault_ref(card_id, "access_token"))
                )
            except Exception:  # noqa: BLE001
                pass
        config.update(
            {
                "enabled": bool(raw.get("enabled")),
                "template": raw.get("template") or "custom",
                "script": raw.get("script") or "",
                "params": {
                    "base_url": str(params.get("base_url") or ""),
                    "user_id": str(params.get("user_id") or ""),
                    "headers": params.get("headers") if isinstance(params.get("headers"), dict) else {},
                    "has_api_key": has_api_key,
                    "has_access_token": has_access_token,
                },
                "auto_interval_min": int(raw.get("auto_interval_min") or 0),
                "timeout_s": int(raw.get("timeout_s") or DEFAULT_TIMEOUT_S),
                "last_checked_at": raw.get("last_checked_at"),
            }
        )
        last_result = None
        if raw.get("last_result_json"):
            try:
                last_result = json.loads(raw["last_result_json"])
            except (TypeError, ValueError):
                last_result = None
        config["last_result"] = last_result
        return config

    def get_config(self, card_id: Any) -> Dict[str, Any]:
        key = self._validate_card(card_id)
        return self._row_to_public(key, self._load_raw(key))

    def list_configs(self) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT card_id FROM quota_configs ORDER BY card_id"
            ).fetchall()
        return [self._row_to_public(row["card_id"], self._load_raw(row["card_id"])) for row in rows]

    def _validate_payload(
        self, card_id: str, payload: Any, *, partial: bool
    ) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise QuotaError("quota config payload must be an object")
        allowed = {
            "enabled",
            "template",
            "script",
            "params",
            "auto_interval_min",
            "timeout_s",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise QuotaError(f"unknown quota config fields: {', '.join(sorted(unknown))}")
        result: Dict[str, Any] = {}
        if "enabled" in payload:
            if not isinstance(payload["enabled"], bool):
                raise QuotaError("enabled must be a boolean")
            result["enabled"] = payload["enabled"]
        elif not partial:
            result["enabled"] = False
        if "template" in payload:
            template = payload["template"]
            if not isinstance(template, str) or template not in TEMPLATE_IDS:
                raise QuotaError("unknown quota template")
            result["template"] = template
        elif not partial:
            result["template"] = "custom"
        if "script" in payload:
            script = payload["script"]
            if not isinstance(script, str) or len(script) > MAX_SCRIPT_CHARS:
                raise QuotaError("script must be a string up to 100000 characters")
            result["script"] = script
        elif not partial:
            result["script"] = ""
        if "auto_interval_min" in payload:
            value = payload["auto_interval_min"]
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1440:
                raise QuotaError("auto_interval_min must be an integer between 0 and 1440")
            result["auto_interval_min"] = value
        elif not partial:
            result["auto_interval_min"] = 0
        if "timeout_s" in payload:
            value = payload["timeout_s"]
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 120:
                raise QuotaError("timeout_s must be an integer between 1 and 120")
            result["timeout_s"] = value
        elif not partial:
            result["timeout_s"] = DEFAULT_TIMEOUT_S
        if "params" in payload:
            params = payload["params"]
            if params is None:
                params = {}
            if not isinstance(params, dict):
                raise QuotaError("params must be an object")
            unknown_params = set(params) - TEMPLATE_PARAM_KEYS
            if unknown_params:
                raise QuotaError(
                    f"unknown quota params: {', '.join(sorted(unknown_params))}"
                )
            cleaned_params: Dict[str, Any] = {}
            if "base_url" in params:
                url = params["base_url"] or ""
                if not isinstance(url, str) or len(url) > 1000:
                    raise QuotaError("params.base_url must be a string up to 1000 characters")
                if url and not (url.startswith("http://") or url.startswith("https://")):
                    raise QuotaError("params.base_url must be an http(s) URL")
                cleaned_params["base_url"] = url.rstrip("/")
            if "user_id" in params:
                user_id = params["user_id"] or ""
                if not isinstance(user_id, str) or len(user_id) > 200:
                    raise QuotaError("params.user_id must be a string up to 200 characters")
                cleaned_params["user_id"] = user_id
            if "headers" in params:
                headers = params["headers"] or {}
                if not isinstance(headers, dict) or len(headers) > 40:
                    raise QuotaError("params.headers must be an object with up to 40 entries")
                cleaned_headers: Dict[str, str] = {}
                for key, value in headers.items():
                    if (
                        not isinstance(key, str)
                        or not key
                        or len(key) > 200
                        or not isinstance(value, str)
                        or len(value) > 2000
                    ):
                        raise QuotaError("invalid header in params.headers")
                    cleaned_headers[key] = value
                cleaned_params["headers"] = cleaned_headers
            for secret_key in SECRET_PARAM_KEYS:
                if secret_key in params:
                    value = params[secret_key]
                    if value is None:
                        continue
                    if not isinstance(value, str) or len(value) > 8192:
                        raise QuotaError(f"params.{secret_key} must be a string")
                    cleaned_params[secret_key] = value
            result["params"] = cleaned_params
        elif not partial:
            result["params"] = {}
        return result

    def update_config(self, card_id: Any, payload: Any) -> Dict[str, Any]:
        key = self._validate_card(card_id)
        cleaned = self._validate_payload(key, payload, partial=True)
        if not cleaned:
            raise QuotaError("no quota config fields provided")
        raw = self._load_raw(key)
        existing_public = self._row_to_public(key, raw)
        # Validate secret storage before writing anything.
        secret_values: Dict[str, str] = {}
        params_update = cleaned.get("params") or {}
        for secret_key in SECRET_PARAM_KEYS:
            if secret_key in params_update and params_update[secret_key] != "":
                if self.vault is None:
                    raise QuotaError("vault_unavailable")
                secret_values[secret_key] = params_update[secret_key]
        nonsecret_params = {
            "base_url": existing_public["params"].get("base_url", ""),
            "user_id": existing_public["params"].get("user_id", ""),
            "headers": existing_public["params"].get("headers", {}),
        }
        for field in ("base_url", "user_id", "headers"):
            if field in params_update:
                nonsecret_params[field] = params_update[field]
        merged = {
            "enabled": existing_public["enabled"],
            "template": existing_public["template"],
            "script": existing_public["script"],
            "auto_interval_min": existing_public["auto_interval_min"],
            "timeout_s": existing_public["timeout_s"],
        }
        for field in merged:
            if field in cleaned:
                merged[field] = cleaned[field]
        for secret_key, value in secret_values.items():
            self.vault.set_secret(self._vault_ref(key, secret_key), value)
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO quota_configs
                   (card_id, enabled, template, script, params_json,
                    auto_interval_min, timeout_s, last_result_json, last_checked_at)
                   VALUES (?,?,?,?,?,?,?,
                           (SELECT last_result_json FROM quota_configs WHERE card_id=?),
                           (SELECT last_checked_at FROM quota_configs WHERE card_id=?))
                   ON CONFLICT(card_id) DO UPDATE SET
                       enabled=excluded.enabled,
                       template=excluded.template,
                       script=excluded.script,
                       params_json=excluded.params_json,
                       auto_interval_min=excluded.auto_interval_min,
                       timeout_s=excluded.timeout_s""",
                (
                    key,
                    1 if merged["enabled"] else 0,
                    merged["template"],
                    merged["script"],
                    json.dumps(nonsecret_params, ensure_ascii=False),
                    int(merged["auto_interval_min"]),
                    int(merged["timeout_s"]),
                    key,
                    key,
                ),
            )
            self.store._conn.commit()
        return self.get_config(key)

    def delete_config(self, card_id: Any) -> Dict[str, Any]:
        key = self._validate_card(card_id)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM quota_configs WHERE card_id=?", (key,)
            )
            self.store._conn.commit()
        if self.vault is not None:
            for secret_key in SECRET_PARAM_KEYS:
                try:
                    self.vault.delete_secret(self._vault_ref(key, secret_key))
                except Exception:  # noqa: BLE001
                    pass
        return {"ok": True, "card_id": key}

    # -- execution -------------------------------------------------------

    def _runtime_config(
        self, card_id: str, overrides: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        raw = self._load_raw(card_id)
        public = self._row_to_public(card_id, raw)
        override_clean = self._validate_payload(card_id, overrides, partial=True) if overrides else {}
        template = override_clean.get("template", public["template"])
        script = override_clean.get("script", public["script"])
        timeout_s = override_clean.get(
            "timeout_s", public["timeout_s"] or DEFAULT_TIMEOUT_S
        )
        if not script:
            template_def = _TEMPLATE_BY_ID.get(template)
            if template_def is not None:
                script = template_def.get("script") or ""
        params = dict(public["params"])
        params_update = override_clean.get("params") or {}
        for field in ("base_url", "user_id", "headers"):
            if field in params_update:
                params[field] = params_update[field]
        secrets: Dict[str, str] = {}
        for secret_key in SECRET_PARAM_KEYS:
            value = params_update.get(secret_key)
            if value:
                secrets[secret_key] = value
            elif self.vault is not None:
                try:
                    stored = self.vault.get_secret(self._vault_ref(card_id, secret_key))
                except Exception:  # noqa: BLE001
                    stored = None
                if stored:
                    secrets[secret_key] = stored
        fallback = self._card_fallback(card_id)
        api_key = secrets.get("api_key") or fallback["api_key"]
        access_token = secrets.get("access_token") or secrets.get("api_key") or fallback["api_key"]
        base_url = (params.get("base_url") or fallback["base_url"] or "").rstrip("/")
        return {
            "script": script,
            "timeout_s": timeout_s,
            "variables": {
                "apiKey": api_key,
                "baseUrl": base_url,
                "accessToken": access_token,
                "userId": str(params.get("user_id") or ""),
            },
            "headers": params.get("headers") if isinstance(params.get("headers"), dict) else {},
        }

    def _run_phase(
        self,
        phase: str,
        script: str,
        variables: Dict[str, str],
        response: Any = None,
    ) -> Dict[str, Any]:
        try:
            result = self.runner(phase, script, variables, response)
        except QuotaError:
            raise
        except FileNotFoundError as exc:
            raise QuotaError("sandbox_unavailable") from exc
        except subprocess.TimeoutExpired as exc:
            raise QuotaError("script_timeout") from exc
        except Exception as exc:  # noqa: BLE001
            raise QuotaError(f"script_error: {exc}") from exc
        if not isinstance(result, dict):
            raise QuotaError("script_error")
        if not result.get("ok"):
            raise QuotaError(str(result.get("error") or "script_error"))
        return result

    def _node_runner(
        self,
        phase: str,
        script: str,
        variables: Dict[str, str],
        response: Any = None,
    ) -> Dict[str, Any]:
        node = shutil.which("node")
        if not node:
            raise QuotaError("sandbox_unavailable")
        payload = {
            "phase": phase,
            "script": script,
            "vars": variables,
        }
        if phase == "extract":
            payload["response"] = response
        try:
            completed = subprocess.run(
                [node, "-e", _NODE_HARNESS],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                timeout=5,
                env={"PATH": os.path.dirname(node) or os.environ.get("PATH", "")},
                cwd="/tmp" if os.path.isdir("/tmp") else None,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise QuotaError("script_timeout") from exc
        if completed.returncode != 0:
            raise QuotaError("sandbox_error")
        try:
            return json.loads(completed.stdout or "{}")
        except ValueError as exc:
            raise QuotaError("sandbox_error") from exc

    @staticmethod
    def _default_requester(
        request: Dict[str, Any], timeout: float
    ) -> Tuple[int, Dict[str, str], bytes]:
        headers = dict(request.get("headers") or {})
        headers.setdefault("User-Agent", "dearsoft-skillswitch/1.0")
        data = request.get("body")
        if data is not None:
            data = str(data).encode("utf-8")
        req = urllib.request.Request(
            request["url"], data=data, headers=headers, method=request["method"]
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES)
                return int(response.status), dict(response.headers.items()), body
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(MAX_RESPONSE_BYTES)
            except Exception:  # noqa: BLE001
                body = b""
            return int(exc.code), dict(exc.headers.items() if exc.headers else {}), body
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise QuotaError(f"request_failed: {exc}") from exc

    def _execute(self, card_id: str, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        runtime = self._runtime_config(card_id, overrides)
        script = runtime["script"]
        if not script.strip():
            raise QuotaError("script_required")
        variables = runtime["variables"]
        request_result = self._run_phase("request", script, variables)
        request = request_result.get("request") or {}
        url = str(request.get("url") or "")
        if len(url) > 2000 or not (url.startswith("http://") or url.startswith("https://")):
            raise QuotaError("invalid_request_url")
        method = str(request.get("method") or "GET").upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise QuotaError("invalid_request_method")
        headers = request.get("headers")
        headers = dict(headers) if isinstance(headers, dict) else {}
        merged_headers = dict(runtime.get("headers") or {})
        merged_headers.update(headers)
        body = request.get("body")
        if body is not None:
            body = str(body)[:MAX_SCRIPT_CHARS]
        timeout_s = max(1, min(int(runtime["timeout_s"] or DEFAULT_TIMEOUT_S), 120))
        try:
            status, _response_headers, raw_body = self.requester(
                {"url": url, "method": method, "headers": merged_headers, "body": body},
                timeout_s,
            )
        except QuotaError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise QuotaError(f"request_failed: {exc}") from exc
        if not isinstance(raw_body, (bytes, bytearray)):
            raw_body = str(raw_body).encode("utf-8")
        if status >= 400:
            raise QuotaError(f"http_{int(status)}")
        text = bytes(raw_body[:MAX_RESPONSE_BYTES]).decode("utf-8", errors="replace")
        try:
            response_data = json.loads(text) if text.strip() else {}
        except ValueError:
            response_data = {"raw": text[:20000]}
        extract_result = self._run_phase("extract", script, variables, response_data)
        normalized = normalize_extractor_result(extract_result.get("result"))
        return {
            "ok": True,
            **normalized,
            "checked_at": self._now(),
            "http_status": int(status),
        }

    def test_config(
        self, card_id: Any, overrides: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        key = self._validate_card(card_id)
        try:
            return self._execute(key, overrides if overrides else None)
        except QuotaError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "valid": False,
                "invalid_message": "",
                "plans": [],
                "primary": None,
                "checked_at": self._now(),
            }

    def refresh_config(self, card_id: Any) -> Dict[str, Any]:
        key = self._validate_card(card_id)
        raw = self._load_raw(key)
        if raw is None or not bool(raw.get("enabled")):
            raise QuotaError("quota_not_enabled")
        result = self.test_config(key)
        now = self._now()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE quota_configs SET last_result_json=?, last_checked_at=? WHERE card_id=?",
                (
                    json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                    now,
                    key,
                ),
            )
            self.store._conn.commit()
        return {
            "ok": True,
            "result": result,
            "config": self.get_config(key),
        }


__all__ = [
    "QUOTA_TEMPLATES",
    "QuotaError",
    "QuotaService",
    "TEMPLATE_IDS",
    "normalize_extractor_result",
    "template_catalog",
]
