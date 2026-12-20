"""Clean-room provider preset catalog (M1a-10, CC Switch parity B1).

The catalog is authored for DearSoft SkillSwitch from vendor documentation and
the CC Switch user manual's preset behaviour (categories, plan/region version
merging, alias/domain search, "Needs Routing" badges and per-card preset
snapshots). No CC Switch source files are copied into the product.

Presets are generated per app so each entry already carries the endpoint,
upstream format and routing requirement for that app:

* direct apps (Claude Code, Claude Desktop, Codex, Grok Build, Gemini CLI,
  Antigravity) only have an accepted native format; a preset with another
  format is marked ``needs_routing``;
* coexist apps accept any available format directly;
* account sign-in presets are ``kind == "official"`` and flagged
  ``requires_login`` (OAuth flows are implemented in M4);
* vendors with several plans/regions share a ``family`` and are merged into
  one row in the preset picker, with the versions sorted plan → region.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from .app_registry import APP_IDS, APP_SPECS

PRESET_CATALOG_VERSION = "2026.12-cleanroom1"

PRESET_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("login", "Account sign-in"),
    ("vendor", "Model vendors"),
    ("thirdparty", "Third-party platforms"),
    ("cloud", "Cloud providers"),
    ("local", "Local"),
    ("plugin", "Plugin configs"),
)
GROUP_ORDER = {group: index for index, (group, _label) in enumerate(PRESET_GROUPS)}
GROUP_LABELS = dict(PRESET_GROUPS)

PLAN_LABELS = {
    "payg": "Pay-as-you-go",
    "coding": "Coding plan",
    "token": "Token plan",
    "free": "Free tier",
}
REGION_LABELS = {"cn": "China", "global": "Global"}
PLAN_ORDER = {"payg": 0, "coding": 1, "token": 2, "free": 3}
REGION_ORDER = {"cn": 0, "global": 1}

APP_ACCEPTED_FORMATS: Dict[str, Tuple[str, ...]] = {
    "claude": ("anthropic_messages",),
    "claude-desktop": ("anthropic_messages",),
    "codex": ("openai_responses",),
    "grokbuild": ("openai_responses",),
    "gemini": ("gemini_native",),
    "agy": ("gemini_native",),
}
_ADDITIVE_FORMAT_PREFERENCE = (
    "openai_chat",
    "openai_responses",
    "anthropic_messages",
    "gemini_native",
)

_DOMAIN_PREFIXES = re.compile(r"^(www|api|platform|open|console|cloud|dashboard|app|portal)\.", re.I)
_DOMAIN_SUFFIXES = re.compile(
    r"(\.(com|cn|ai|io|net|org|dev|app|top|xyz|cc|co|me|tech|site|pro|vip|us|hk|jp))+$",
    re.I,
)

_OFFICIAL_LOGINS: Dict[str, Dict[str, Any]] = {
    "claude": {
        "name": "Claude Official",
        "aliases": ["anthropic", "claude account", "官方", "登录"],
        "website": "https://www.anthropic.com",
        "icon": "claude",
        "needs_routing": False,
        "notes": "Use Claude's official subscription/sign-in; restores official mode.",
    },
    "claude-desktop": {
        "name": "Claude Desktop Official",
        "aliases": ["anthropic", "official"],
        "website": "https://claude.ai/download",
        "icon": "claude",
        "needs_routing": False,
        "notes": "Restores Claude Desktop's official sign-in mode.",
    },
    "codex": {
        "name": "Codex (ChatGPT account)",
        "aliases": ["openai", "chatgpt", "gpt"],
        "website": "https://chatgpt.com/codex",
        "icon": "openai",
        "needs_routing": True,
        "notes": "ChatGPT account sign-in; routed through the local proxy after account login (M4).",
    },
    "gemini": {
        "name": "Google Official",
        "aliases": ["google", "gemini account", "谷歌"],
        "website": "https://geminicli.com",
        "icon": "gemini",
        "needs_routing": True,
        "notes": "Sign in with a Google account; sign-in flows are added in M4.",
    },
    "grokbuild": {
        "name": "xAI (Grok)",
        "aliases": ["grok", "xai account"],
        "website": "https://x.ai",
        "icon": "xai",
        "needs_routing": True,
        "notes": "xAI account sign-in; routed through the local proxy (M4).",
    },
    "agy": {
        "name": "Google Official (Antigravity)",
        "aliases": ["google", "antigravity account"],
        "website": "https://antigravity.google",
        "icon": "gemini",
        "needs_routing": True,
        "notes": "Google account sign-in for Antigravity; account flow lands in M4.",
    },
    "kimi": {
        "name": "Kimi Official",
        "aliases": ["moonshot", "月之暗面"],
        "website": "https://www.kimi.com",
        "icon": "kimi",
        "needs_routing": True,
        "notes": "Kimi account sign-in; account flow lands in M4.",
    },
    "copilot": {
        "name": "GitHub Copilot",
        "aliases": ["github", "copilot"],
        "website": "https://github.com/features/copilot",
        "icon": "github",
        "needs_routing": True,
        "notes": "GitHub Copilot subscription sign-in; account flow lands in M4.",
    },
    "workbuddy": {
        "name": "WorkBuddy Official",
        "aliases": ["workbuddy"],
        "website": "https://www.codebuddy.ai",
        "icon": "workbuddy",
        "needs_routing": True,
        "notes": "WorkBuddy account sign-in; account flow lands in M4.",
    },
    "codebuddy": {
        "name": "CodeBuddy Official",
        "aliases": ["codebuddy", "tencent"],
        "website": "https://www.codebuddy.ai",
        "icon": "codebuddy",
        "needs_routing": True,
        "notes": "CodeBuddy account sign-in; account flow lands in M4.",
    },
    "qoder": {
        "name": "Qoder Official",
        "aliases": ["qoder"],
        "website": "https://qoder.com",
        "icon": "qoder",
        "needs_routing": True,
        "notes": "Qoder account sign-in; account flow lands in M4.",
    },
    "dsh": {
        "name": "DeepSeek Official",
        "aliases": ["deepseek", "深度求索"],
        "website": "https://www.deepseek.com",
        "icon": "deepseek",
        "needs_routing": True,
        "notes": "DeepSeek account sign-in; account flow lands in M4.",
    },
}

_CLAUDE_MODELS = ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"]
_OPENAI_MODELS = ["gpt-5", "gpt-5-mini", "o4-mini"]
_GEMINI_MODELS = ["gemini-2.5-pro", "gemini-2.5-flash"]
_DEEPSEEK_MODELS = ["deepseek-chat", "deepseek-reasoner"]
_KIMI_MODELS = ["kimi-k2-0905-preview", "kimi-k2-turbo-preview"]
_ZHIPU_MODELS = ["glm-4.6", "glm-4.5-air"]
_MINIMAX_MODELS = ["MiniMax-M2", "MiniMax-Text-01"]
_QWEN_MODELS = ["qwen3-coder-plus", "qwen3-max", "qwen-plus"]
_GLM_MODELS = _ZHIPU_MODELS


# Each vendor entry is clean-room data. ``endpoints`` keys are upstream formats;
# the first key is the preferred protocol when an app has no native match.
VENDORS: List[Dict[str, Any]] = [
    # ------------------------------------------------------------ model vendors
    {
        "key": "dearsoft-ai",
        "name": "DearSoft AI",
        "aliases": ["dearsoft", "dearsoft ai", "dearsoftai"],
        "website": "https://ai.dearsoft.bd",
        "icon": "dearsoft-ai",
        "models": _CLAUDE_MODELS + _OPENAI_MODELS,
        "endpoints": {
            "anthropic_messages": "https://ai.dearsoft.bd/api",
            "openai_responses": "https://ai.dearsoft.bd/api/v1",
            "openai_chat": "https://ai.dearsoft.bd/api/v1",
        },
    },
    {
        "key": "anthropic",
        "name": "Anthropic",
        "aliases": ["claude", "anthropic api"],
        "website": "https://www.anthropic.com",
        "icon": "anthropic",
        "models": _CLAUDE_MODELS,
        "endpoints": {"anthropic_messages": "https://api.anthropic.com"},
    },
    {
        "key": "openai",
        "name": "OpenAI",
        "aliases": ["chatgpt", "gpt", "openai api"],
        "website": "https://platform.openai.com",
        "icon": "openai",
        "models": _OPENAI_MODELS,
        "endpoints": {
            "openai_responses": "https://api.openai.com/v1",
            "openai_chat": "https://api.openai.com/v1",
        },
    },
    {
        "key": "google",
        "name": "Google Gemini",
        "aliases": ["google", "gemini", "谷歌", "aistudio"],
        "website": "https://ai.google.dev",
        "icon": "gemini",
        "models": _GEMINI_MODELS,
        "endpoints": {
            "gemini_native": "https://generativelanguage.googleapis.com",
            "openai_chat": "https://generativelanguage.googleapis.com/v1beta/openai",
        },
    },
    {
        "key": "deepseek",
        "name": "DeepSeek",
        "aliases": ["深度求索"],
        "website": "https://platform.deepseek.com",
        "icon": "deepseek",
        "models": _DEEPSEEK_MODELS,
        "endpoints": {
            "openai_chat": "https://api.deepseek.com",
            "anthropic_messages": "https://api.deepseek.com/anthropic",
        },
    },
    {
        "key": "kimi",
        "name": "Kimi",
        "aliases": ["moonshot", "月之暗面", "kimi.ai"],
        "website": "https://www.kimi.com",
        "icon": "kimi",
        "models": _KIMI_MODELS,
        "variants": [
            {
                "key": "cn",
                "region": "cn",
                "website": "https://platform.moonshot.cn",
                "endpoints": {
                    "openai_chat": "https://api.moonshot.cn/v1",
                    "anthropic_messages": "https://api.moonshot.cn/anthropic",
                },
            },
            {
                "key": "global",
                "region": "global",
                "website": "https://platform.moonshot.ai",
                "endpoints": {
                    "openai_chat": "https://api.moonshot.ai/v1",
                    "anthropic_messages": "https://api.moonshot.ai/anthropic",
                },
            },
        ],
    },
    {
        "key": "zhipu",
        "name": "Zhipu GLM",
        "aliases": ["智谱", "glm", "bigmodel", "z.ai", "chatglm"],
        "website": "https://www.zhipuai.cn",
        "icon": "zhipu",
        "models": _GLM_MODELS,
        "variants": [
            {
                "key": "payg-cn",
                "plan": "payg",
                "region": "cn",
                "website": "https://open.bigmodel.cn",
                "endpoints": {
                    "openai_chat": "https://open.bigmodel.cn/api/paas/v4",
                    "anthropic_messages": "https://open.bigmodel.cn/api/anthropic",
                },
            },
            {
                "key": "payg-global",
                "plan": "payg",
                "region": "global",
                "website": "https://z.ai",
                "endpoints": {
                    "openai_chat": "https://api.z.ai/api/paas/v4",
                    "anthropic_messages": "https://api.z.ai/api/anthropic",
                },
            },
            {
                "key": "coding-cn",
                "plan": "coding",
                "region": "cn",
                "website": "https://open.bigmodel.cn",
                "endpoints": {
                    "openai_chat": "https://open.bigmodel.cn/api/coding/paas/v4",
                    "anthropic_messages": "https://open.bigmodel.cn/api/anthropic",
                },
            },
            {
                "key": "coding-global",
                "plan": "coding",
                "region": "global",
                "website": "https://z.ai",
                "endpoints": {
                    "openai_chat": "https://api.z.ai/api/coding/paas/v4",
                    "anthropic_messages": "https://api.z.ai/api/anthropic",
                },
            },
        ],
    },
    {
        "key": "minimax",
        "name": "MiniMax",
        "aliases": ["海螺", "minimax.io", "minimaxi"],
        "website": "https://www.minimax.io",
        "icon": "minimax",
        "models": _MINIMAX_MODELS,
        "variants": [
            {
                "key": "cn",
                "region": "cn",
                "website": "https://platform.minimaxi.com",
                "endpoints": {
                    "openai_chat": "https://api.minimaxi.com/v1",
                    "anthropic_messages": "https://api.minimaxi.com/anthropic",
                },
            },
            {
                "key": "global",
                "region": "global",
                "website": "https://platform.minimax.io",
                "endpoints": {
                    "openai_chat": "https://api.minimax.io/v1",
                    "anthropic_messages": "https://api.minimax.io/anthropic",
                },
            },
        ],
    },
    {
        "key": "qwen",
        "name": "Qwen (DashScope)",
        "aliases": ["通义", "阿里", "alibaba", "qwen", "dashscope", "百炼", "bailian"],
        "website": "https://dashscope.aliyun.com",
        "icon": "qwen",
        "models": _QWEN_MODELS,
        "variants": [
            {
                "key": "cn",
                "region": "cn",
                "website": "https://dashscope.console.aliyun.com",
                "endpoints": {
                    "openai_chat": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "anthropic_messages": "https://dashscope.aliyuncs.com/apps/anthropic",
                },
            },
            {
                "key": "global",
                "region": "global",
                "website": "https://www.alibabacloud.com/product/model-studio",
                "endpoints": {
                    "openai_chat": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
                    "anthropic_messages": "https://dashscope-intl.aliyuncs.com/apps/anthropic",
                },
            },
        ],
    },
    {
        "key": "siliconflow",
        "name": "SiliconFlow",
        "aliases": ["硅基流动", "siliconflow en"],
        "website": "https://siliconflow.cn",
        "icon": "siliconflow",
        "models": _QWEN_MODELS + ["deepseek-ai/DeepSeek-V3"],
        "variants": [
            {
                "key": "cn",
                "region": "cn",
                "website": "https://cloud.siliconflow.cn",
                "endpoints": {"openai_chat": "https://api.siliconflow.cn/v1"},
            },
            {
                "key": "global",
                "region": "global",
                "website": "https://siliconflow.com",
                "endpoints": {"openai_chat": "https://api.siliconflow.com/v1"},
            },
        ],
    },
    {
        "key": "xai",
        "name": "xAI (Grok)",
        "aliases": ["grok", "xai"],
        "website": "https://x.ai",
        "icon": "xai",
        "models": ["grok-4", "grok-code-fast-1"],
        "endpoints": {
            "openai_responses": "https://api.x.ai/v1",
            "openai_chat": "https://api.x.ai/v1",
        },
    },
    {
        "key": "groq",
        "name": "Groq",
        "aliases": ["groqcloud"],
        "website": "https://console.groq.com",
        "icon": "groq",
        "models": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"],
        "endpoints": {"openai_chat": "https://api.groq.com/openai/v1"},
    },
    {
        "key": "mistral",
        "name": "Mistral AI",
        "aliases": ["codestral", "la plateforme", "法国"],
        "website": "https://console.mistral.ai",
        "icon": "mistral",
        "models": ["codestral-latest", "mistral-large-latest"],
        "endpoints": {"openai_chat": "https://api.mistral.ai/v1"},
    },
    {
        "key": "volcengine",
        "name": "Volcengine Ark",
        "aliases": ["火山", "豆包", "doubao", "ark", "字节", "byteplus"],
        "website": "https://www.volcengine.com/product/ark",
        "icon": "volcengine",
        "models": ["doubao-seed-1-6", "doubao-1-5-pro-32k"],
        "variants": [
            {
                "key": "cn",
                "region": "cn",
                "website": "https://console.volcengine.com/ark",
                "endpoints": {"openai_chat": "https://ark.cn-beijing.volces.com/api/v3"},
            },
            {
                "key": "global",
                "region": "global",
                "website": "https://www.byteplus.com/en/product/modelark",
                "endpoints": {"openai_chat": "https://ark.ap-southeast.bytepluses.com/api/v3"},
            },
        ],
    },
    {
        "key": "xiaomi",
        "name": "Xiaomi MiMo",
        "aliases": ["小米", "mimo"],
        "website": "https://platform.xiaomimimo.com",
        "icon": "xiaomi",
        "models": ["mimo-v2-flash"],
        "endpoints": {"openai_chat": "https://api.xiaomimimo.com/v1"},
    },
    {
        "key": "baidu",
        "name": "Baidu Qianfan",
        "aliases": ["百度", "千帆", "文心", "ernie"],
        "website": "https://cloud.baidu.com/product/qianfan",
        "icon": "baidu",
        "models": ["ernie-4.5-turbo-128k", "ernie-x1-turbo-32k"],
        "endpoints": {"openai_chat": "https://qianfan.baidubce.com/v2"},
    },
    {
        "key": "tencent",
        "name": "Tencent Hunyuan",
        "aliases": ["腾讯", "混元", "hunyuan"],
        "website": "https://cloud.tencent.com/product/hunyuan",
        "icon": "tencent",
        "models": ["hunyuan-turbos-latest", "hunyuan-a13b"],
        "endpoints": {"openai_chat": "https://api.hunyuan.cloud.tencent.com/v1"},
    },
    {
        "key": "stepfun",
        "name": "StepFun",
        "aliases": ["阶跃星辰", "step"],
        "website": "https://platform.stepfun.com",
        "icon": "stepfun",
        "models": ["step-3", "step-2-16k"],
        "endpoints": {"openai_chat": "https://api.stepfun.com/v1"},
    },
    {
        "key": "01ai",
        "name": "01.AI Yi",
        "aliases": ["零一万物", "yi"],
        "website": "https://platform.lingyiwanwu.com",
        "icon": "01ai",
        "models": ["yi-lightning", "yi-large"],
        "endpoints": {"openai_chat": "https://api.lingyiwanwu.com/v1"},
    },
    {
        "key": "baichuan",
        "name": "Baichuan",
        "aliases": ["百川"],
        "website": "https://platform.baichuan-ai.com",
        "icon": "baichuan",
        "models": ["Baichuan4-Turbo", "Baichuan4-Air"],
        "endpoints": {"openai_chat": "https://api.baichuan-ai.com/v1"},
    },
    {
        "key": "sensenova",
        "name": "SenseNova",
        "aliases": ["商汤", "日日新"],
        "website": "https://platform.sensenova.cn",
        "icon": "sensenova",
        "models": ["SenseNova-V6-Pro", "SenseNova-V6-Turbo"],
        "endpoints": {"openai_chat": "https://api.sensenova.cn/compatible-mode/v1"},
    },
    {
        "key": "spark",
        "name": "iFlytek Spark",
        "aliases": ["讯飞", "星火", "xfyun", "iflytek"],
        "website": "https://xinghuo.xfyun.cn",
        "icon": "spark",
        "models": ["4.0Ultra", "generalv3.5"],
        "endpoints": {"openai_chat": "https://spark-api-open.xf-yun.com/v1"},
    },
    {
        "key": "modelscope",
        "name": "ModelScope",
        "aliases": ["魔搭"],
        "website": "https://modelscope.cn",
        "icon": "modelscope",
        "models": ["Qwen/Qwen3-Coder-480B-A35B-Instruct"],
        "endpoints": {"openai_chat": "https://api-inference.modelscope.cn/v1"},
    },
    {
        "key": "qiniu",
        "name": "Qiniu AI",
        "aliases": ["七牛", "qnaigc"],
        "website": "https://www.qiniu.com/products/ai",
        "icon": "qiniu",
        "models": ["deepseek-v3", "qwen3-32b"],
        "endpoints": {"openai_chat": "https://api.qnaigc.com/v1"},
    },
    {
        "key": "ppio",
        "name": "PPIO",
        "aliases": ["派欧"],
        "website": "https://ppio.com",
        "icon": "ppio",
        "models": ["deepseek/deepseek-r1", "qwen/qwen3-235b-a22b"],
        "endpoints": {"openai_chat": "https://api.ppio.com/openai/v1"},
    },
    {
        "key": "longcat",
        "name": "LongCat",
        "aliases": ["美团", "meituan"],
        "website": "https://longcat.chat",
        "icon": "longcat",
        "models": ["LongCat-Flash-Chat", "LongCat-Flash-Thinking"],
        "endpoints": {"openai_chat": "https://api.longcat.chat/openai/v1"},
    },
    {
        "key": "opencode-zen",
        "name": "OpenCode Zen",
        "aliases": ["opencode", "zen"],
        "website": "https://opencode.ai",
        "icon": "opencode",
        "models": ["grok-code", "qwen3-coder"],
        "endpoints": {"openai_chat": "https://opencode.ai/zen/v1"},
    },
    {
        "key": "nvidia",
        "name": "NVIDIA NIM",
        "aliases": ["nvidia", "nim", "build.nvidia.com"],
        "website": "https://build.nvidia.com",
        "icon": "nvidia",
        "models": ["deepseek-ai/deepseek-r1", "qwen/qwen3-coder-480b-a35b-instruct"],
        "endpoints": {"openai_chat": "https://integrate.api.nvidia.com/v1"},
    },
    {
        "key": "together",
        "name": "Together AI",
        "aliases": ["together"],
        "website": "https://www.together.ai",
        "icon": "together",
        "models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo", "deepseek-ai/DeepSeek-R1"],
        "endpoints": {"openai_chat": "https://api.together.xyz/v1"},
    },
    {
        "key": "fireworks",
        "name": "Fireworks AI",
        "aliases": ["fireworks"],
        "website": "https://fireworks.ai",
        "icon": "fireworks",
        "models": ["accounts/fireworks/models/deepseek-v3", "accounts/fireworks/models/qwen3-coder"],
        "endpoints": {"openai_chat": "https://api.fireworks.ai/inference/v1"},
    },
    {
        "key": "cerebras",
        "name": "Cerebras",
        "aliases": ["cerebras"],
        "website": "https://cloud.cerebras.ai",
        "icon": "cerebras",
        "models": ["llama-3.3-70b", "qwen-3-coder-480b"],
        "endpoints": {"openai_chat": "https://api.cerebras.ai/v1"},
    },
    {
        "key": "sambanova",
        "name": "SambaNova",
        "aliases": ["sambacloud"],
        "website": "https://cloud.sambanova.ai",
        "icon": "sambanova",
        "models": ["DeepSeek-R1", "Llama-4-Maverick-17B-128E-Instruct"],
        "endpoints": {"openai_chat": "https://api.sambanova.ai/v1"},
    },
    {
        "key": "nebius",
        "name": "Nebius Token Factory",
        "aliases": ["nebius", "nbis"],
        "website": "https://studio.nebius.com",
        "icon": "nebius",
        "models": ["deepseek-ai/DeepSeek-R1", "Qwen/Qwen3-235B-A22B"],
        "endpoints": {"openai_chat": "https://api.studio.nebius.ai/v1"},
    },
    {
        "key": "deepinfra",
        "name": "DeepInfra",
        "aliases": ["deep infra", "deepinfra"],
        "website": "https://deepinfra.com",
        "icon": "deepinfra",
        "models": ["deepseek-ai/DeepSeek-R1", "Qwen/Qwen3-235B-A22B"],
        "endpoints": {"openai_chat": "https://api.deepinfra.com/v1/openai"},
    },
    {
        "key": "novita",
        "name": "Novita AI",
        "aliases": ["novita"],
        "website": "https://novita.ai",
        "icon": "novita",
        "models": ["deepseek/deepseek-r1", "qwen/qwen3-235b-a22b"],
        "endpoints": {"openai_chat": "https://api.novita.ai/v3/openai"},
    },
    {
        "key": "hyperbolic",
        "name": "Hyperbolic",
        "aliases": ["hyperbolic"],
        "website": "https://www.hyperbolic.xyz",
        "icon": "hyperbolic",
        "models": ["deepseek-ai/DeepSeek-R1", "Qwen/Qwen3-235B-A22B"],
        "endpoints": {"openai_chat": "https://api.hyperbolic.xyz/v1"},
    },
    {
        "key": "lambda",
        "name": "Lambda",
        "aliases": ["lambda labs", "lambdalabs"],
        "website": "https://lambda.ai",
        "icon": "lambda",
        "models": ["deepseek-r1-671b", "qwen3-235b-a22b"],
        "endpoints": {"openai_chat": "https://api.lambdalabs.com/v1"},
    },
    {
        "key": "perplexity",
        "name": "Perplexity",
        "aliases": ["sonar", "pplx"],
        "website": "https://www.perplexity.ai",
        "icon": "perplexity",
        "models": ["sonar-pro", "sonar-reasoning-pro"],
        "endpoints": {"openai_chat": "https://api.perplexity.ai"},
    },
    {
        "key": "cohere",
        "name": "Cohere",
        "aliases": ["command", "cohere api"],
        "website": "https://cohere.com",
        "icon": "cohere",
        "models": ["command-a-03-2025", "command-r-plus"],
        "endpoints": {"openai_chat": "https://api.cohere.ai/compatibility/v1"},
    },
    {
        "key": "upstage",
        "name": "Upstage",
        "aliases": ["solar"],
        "website": "https://console.upstage.ai",
        "icon": "upstage",
        "models": ["solar-pro2", "solar-mini"],
        "endpoints": {"openai_chat": "https://api.upstage.ai/v1"},
    },
    {
        "key": "baseten",
        "name": "Baseten",
        "aliases": ["baseten"],
        "website": "https://www.baseten.co",
        "icon": "baseten",
        "models": ["deepseek-ai/DeepSeek-V3"],
        "endpoints": {"openai_chat": "https://inference.baseten.co/v1"},
    },
    {
        "key": "featherless",
        "name": "Featherless AI",
        "aliases": ["featherless"],
        "website": "https://featherless.ai",
        "icon": "featherless",
        "models": ["meta-llama/Meta-Llama-3.1-70B-Instruct"],
        "endpoints": {"openai_chat": "https://api.featherless.ai/v1"},
    },
    {
        "key": "ai21",
        "name": "AI21 Labs",
        "aliases": ["jamba"],
        "website": "https://www.ai21.com",
        "icon": "ai21",
        "models": ["jamba-1.6-large", "jamba-1.6-mini"],
        "endpoints": {"openai_chat": "https://api.ai21.com/studio/v1"},
    },
    {
        "key": "cometapi",
        "name": "CometAPI",
        "aliases": ["comet"],
        "website": "https://www.cometapi.com",
        "icon": "cometapi",
        "models": ["gpt-4o", "claude-sonnet-4-5"],
        "endpoints": {
            "openai_chat": "https://api.cometapi.com/v1",
            "anthropic_messages": "https://api.cometapi.com",
        },
    },
    {
        "key": "packycode",
        "name": "PackyCode",
        "aliases": ["packy"],
        "website": "https://www.packycode.com",
        "icon": "packycode",
        "models": ["claude-sonnet-4-5", "gpt-5"],
        "needs_routing": False,
        "requires_configuration": True,
        "endpoints": {
            "openai_chat": "https://api.packycode.com/v1",
            "anthropic_messages": "https://api.packycode.com",
        },
    },
    # ------------------------------------------------------ third-party relays
    {
        "key": "openrouter",
        "name": "OpenRouter",
        "aliases": ["open router", "or"],
        "website": "https://openrouter.ai",
        "icon": "openrouter",
        "models": _CLAUDE_MODELS + _OPENAI_MODELS,
        "endpoints": {
            "openai_chat": "https://openrouter.ai/api/v1",
            "anthropic_messages": "https://openrouter.ai/api",
        },
    },
    {
        "key": "github-models",
        "name": "GitHub Models",
        "aliases": ["github", "gh models"],
        "website": "https://github.com/marketplace/models",
        "icon": "github",
        "models": ["openai/gpt-4.1", "meta/Llama-4-Scout-17B-16E-Instruct"],
        "endpoints": {"openai_chat": "https://models.github.ai/inference"},
    },
    {
        "key": "huggingface",
        "name": "Hugging Face",
        "aliases": ["hf", "抱抱脸", "huggingface"],
        "website": "https://huggingface.co",
        "icon": "huggingface",
        "models": ["deepseek-ai/DeepSeek-R1", "Qwen/Qwen3-235B-A22B"],
        "endpoints": {"openai_chat": "https://router.huggingface.co/v1"},
    },
    {
        "key": "vercel-ai-gateway",
        "name": "Vercel AI Gateway",
        "aliases": ["vercel"],
        "website": "https://vercel.com/ai-gateway",
        "icon": "vercel",
        "models": ["openai/gpt-5", "anthropic/claude-sonnet-4.5"],
        "endpoints": {"openai_chat": "https://ai-gateway.vercel.sh/v1"},
    },
    {
        "key": "requesty",
        "name": "Requesty",
        "aliases": ["requesty router"],
        "website": "https://www.requesty.ai",
        "icon": "requesty",
        "models": ["openai/gpt-5", "anthropic/claude-sonnet-4-5"],
        "endpoints": {"openai_chat": "https://router.requesty.ai/v1"},
    },
    {
        "key": "unify",
        "name": "Unify",
        "aliases": ["unify.ai"],
        "website": "https://unify.ai",
        "icon": "unify",
        "models": ["gpt-5@openai", "claude-sonnet-4-5@anthropic"],
        "endpoints": {"openai_chat": "https://api.unify.ai/v0"},
    },
    {
        "key": "chutes",
        "name": "Chutes",
        "aliases": ["chutes.ai"],
        "website": "https://chutes.ai",
        "icon": "chutes",
        "models": ["deepseek-ai/DeepSeek-V3", "Qwen/Qwen3-235B-A22B"],
        "endpoints": {"openai_chat": "https://llm.chutes.ai/v1"},
    },
    {
        "key": "aimlapi",
        "name": "AI/ML API",
        "aliases": ["aimlapi"],
        "website": "https://aimlapi.com",
        "icon": "aimlapi",
        "models": ["gpt-4o", "claude-sonnet-4-5"],
        "endpoints": {"openai_chat": "https://api.aimlapi.com/v1"},
    },
    {
        "key": "302ai",
        "name": "302.AI",
        "aliases": ["302"],
        "website": "https://302.ai",
        "icon": "302ai",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "endpoints": {
            "openai_chat": "https://api.302.ai/v1",
            "anthropic_messages": "https://api.302.ai",
        },
    },
    {
        "key": "aihubmix",
        "name": "AiHubMix",
        "aliases": ["aihubmix"],
        "website": "https://aihubmix.com",
        "icon": "aihubmix",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "endpoints": {
            "openai_chat": "https://aihubmix.com/v1",
            "anthropic_messages": "https://aihubmix.com",
        },
    },
    {
        "key": "dmxapi",
        "name": "DMXAPI",
        "aliases": ["dmx"],
        "website": "https://www.dmxapi.cn",
        "icon": "dmxapi",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "endpoints": {
            "openai_chat": "https://www.dmxapi.cn/v1",
            "anthropic_messages": "https://www.dmxapi.cn",
        },
    },
    {
        "key": "newapi",
        "name": "NewAPI",
        "aliases": ["new api"],
        "website": "https://www.newapi.pro",
        "icon": "newapi",
        "models": ["gpt-5", "claude-sonnet-4-5", "gemini-2.5-pro"],
        "requires_configuration": True,
        "endpoints": {
            "openai_chat": "https://your-newapi.example.com/v1",
            "anthropic_messages": "https://your-newapi.example.com",
        },
    },
    {
        "key": "oneapi",
        "name": "OneAPI",
        "aliases": ["one api"],
        "website": "https://github.com/songquanpeng/one-api",
        "icon": "oneapi",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "requires_configuration": True,
        "endpoints": {
            "openai_chat": "https://your-oneapi.example.com/v1",
            "anthropic_messages": "https://your-oneapi.example.com",
        },
    },
    {
        "key": "cloudflare-ai-gateway",
        "name": "Cloudflare AI Gateway",
        "aliases": ["cf aig", "cloudflare"],
        "website": "https://developers.cloudflare.com/ai-gateway",
        "icon": "cloudflare",
        "models": ["openai/gpt-5", "anthropic/claude-sonnet-4-5"],
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {
            "openai_chat": "https://gateway.ai.cloudflare.com/v1/YOUR_ACCOUNT/YOUR_GATEWAY/compat"
        },
    },
    {
        "key": "nanogpt",
        "name": "NanoGPT",
        "aliases": ["nano-gpt"],
        "website": "https://nano-gpt.com",
        "icon": "nanogpt",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "endpoints": {"openai_chat": "https://nano-gpt.com/api/v1"},
    },
    {
        "key": "venice",
        "name": "Venice AI",
        "aliases": ["venice"],
        "website": "https://venice.ai",
        "icon": "venice",
        "models": ["venice-uncensored", "qwen3-235b"],
        "endpoints": {"openai_chat": "https://api.venice.ai/api/v1"},
    },
    {
        "key": "electronhub",
        "name": "ElectronHub",
        "aliases": ["electron hub"],
        "website": "https://www.electronhub.ai",
        "icon": "electronhub",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "endpoints": {"openai_chat": "https://api.electronhub.top/v1"},
    },
    {
        "key": "redpill",
        "name": "RedPill",
        "aliases": ["redpill"],
        "website": "https://redpill.ai",
        "icon": "redpill",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "endpoints": {"openai_chat": "https://api.redpill.ai/v1"},
    },
    {
        "key": "kluster",
        "name": "Kluster",
        "aliases": ["kluster.ai"],
        "website": "https://www.kluster.ai",
        "icon": "kluster",
        "models": ["deepseek-ai/DeepSeek-R1", "meta-llama/Llama-3.3-70B-Instruct"],
        "endpoints": {"openai_chat": "https://api.kluster.ai/v1"},
    },
    {
        "key": "runpod",
        "name": "RunPod",
        "aliases": ["runpod"],
        "website": "https://www.runpod.io",
        "icon": "runpod",
        "models": ["deepseek-r1", "qwen3"],
        "requires_configuration": True,
        "endpoints": {
            "openai_chat": "https://api.runpod.ai/v2/YOUR_ENDPOINT/openai/v1"
        },
    },
    {
        "key": "custom-openai",
        "name": "Custom OpenAI Compatible",
        "aliases": ["openai compatible", "custom"],
        "website": "https://platform.openai.com/docs/api-reference",
        "icon": "openai",
        "models": [],
        "requires_configuration": True,
        "endpoints": {"openai_chat": "https://api.example.com/v1"},
    },
    {
        "key": "custom-anthropic",
        "name": "Custom Anthropic Compatible",
        "aliases": ["anthropic compatible", "custom"],
        "website": "https://docs.anthropic.com",
        "icon": "anthropic",
        "models": [],
        "requires_configuration": True,
        "endpoints": {"anthropic_messages": "https://api.example.com"},
    },
    {
        "key": "custom-gemini",
        "name": "Custom Gemini Native",
        "aliases": ["gemini compatible", "custom"],
        "website": "https://ai.google.dev",
        "icon": "gemini",
        "models": [],
        "requires_configuration": True,
        "endpoints": {"gemini_native": "https://generativelanguage.googleapis.com"},
    },
    {
        "key": "custom-openai-responses",
        "name": "Custom OpenAI Responses",
        "aliases": ["responses", "custom"],
        "website": "https://platform.openai.com/docs/api-reference/responses",
        "icon": "openai",
        "models": [],
        "requires_configuration": True,
        "endpoints": {"openai_responses": "https://api.example.com/v1"},
    },
    # ---------------------------------------------------------- cloud providers
    {
        "key": "azure-openai",
        "name": "Azure OpenAI",
        "aliases": ["microsoft", "微软", "foundry", "azure"],
        "website": "https://azure.microsoft.com/products/ai-foundry",
        "icon": "azure",
        "models": _OPENAI_MODELS,
        "group": "cloud",
        "requires_configuration": True,
        "endpoints": {
            "openai_responses": "https://YOUR-RESOURCE.openai.azure.com/openai/v1",
            "openai_chat": "https://YOUR-RESOURCE.openai.azure.com/openai/v1",
        },
    },
    {
        "key": "azure-foundry",
        "name": "Microsoft Foundry",
        "aliases": ["azure", "微软", "ai foundry"],
        "website": "https://ai.azure.com",
        "icon": "azure",
        "models": _CLAUDE_MODELS + _OPENAI_MODELS,
        "group": "cloud",
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {
            "openai_chat": "https://YOUR-RESOURCE.services.ai.azure.com/models"
        },
    },
    {
        "key": "aws-bedrock-aksk",
        "name": "AWS Bedrock (AKSK)",
        "aliases": ["amazon", "亚马逊", "bedrock", "aws"],
        "website": "https://aws.amazon.com/bedrock",
        "icon": "bedrock",
        "models": _CLAUDE_MODELS,
        "group": "cloud",
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {},
        "notes": "Requires AWS access key/secret and region; routed through the local proxy (M2).",
    },
    {
        "key": "aws-bedrock-api-key",
        "name": "AWS Bedrock (API Key)",
        "aliases": ["amazon", "亚马逊", "bedrock", "aws"],
        "website": "https://aws.amazon.com/bedrock",
        "icon": "bedrock",
        "models": _CLAUDE_MODELS,
        "group": "cloud",
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {"openai_chat": "https://bedrock-runtime.us-east-1.amazonaws.com"},
    },
    {
        "key": "google-vertex",
        "name": "Google Vertex AI",
        "aliases": ["vertex", "gcp", "谷歌云"],
        "website": "https://cloud.google.com/vertex-ai",
        "icon": "vertex",
        "models": _GEMINI_MODELS + _CLAUDE_MODELS,
        "group": "cloud",
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {
            "gemini_native": "https://us-central1-aiplatform.googleapis.com"
        },
    },
    {
        "key": "databricks",
        "name": "Databricks",
        "aliases": ["databricks"],
        "website": "https://www.databricks.com",
        "icon": "databricks",
        "models": ["databricks-meta-llama-3-3-70b-instruct"],
        "group": "cloud",
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {
            "openai_chat": "https://YOUR-WORKSPACE.cloud.databricks.com/serving-endpoints"
        },
    },
    {
        "key": "cloudflare-workers-ai",
        "name": "Cloudflare Workers AI",
        "aliases": ["cloudflare", "workers ai"],
        "website": "https://developers.cloudflare.com/workers-ai",
        "icon": "cloudflare",
        "models": ["@cf/meta/llama-3.3-70b-instruct-fp8-fast"],
        "group": "cloud",
        "requires_configuration": True,
        "requires_routing": True,
        "endpoints": {
            "openai_chat": "https://api.cloudflare.com/client/v4/accounts/YOUR_ACCOUNT/ai/v1"
        },
    },
    # ------------------------------------------------------------ local servers
    {
        "key": "ollama",
        "name": "Ollama",
        "aliases": ["ollama", "localhost"],
        "website": "https://ollama.com",
        "icon": "ollama",
        "models": ["qwen3:32b", "llama3.3:70b"],
        "group": "local",
        "endpoints": {"openai_chat": "http://localhost:11434/v1"},
    },
    {
        "key": "lmstudio",
        "name": "LM Studio",
        "aliases": ["lm studio", "lmstudio"],
        "website": "https://lmstudio.ai",
        "icon": "lmstudio",
        "models": ["local-model"],
        "group": "local",
        "endpoints": {"openai_chat": "http://localhost:1234/v1"},
    },
    {
        "key": "llamacpp",
        "name": "llama.cpp",
        "aliases": ["llamacpp", "llama-server", "ggml", "gguf"],
        "website": "https://github.com/ggml-org/llama.cpp",
        "icon": "llamacpp",
        "models": ["local-model"],
        "group": "local",
        "endpoints": {"openai_chat": "http://localhost:8080/v1"},
    },
    {
        "key": "vllm",
        "name": "vLLM",
        "aliases": ["vllm"],
        "website": "https://docs.vllm.ai",
        "icon": "vllm",
        "models": ["local-model"],
        "group": "local",
        "endpoints": {"openai_chat": "http://localhost:8000/v1"},
    },
    {
        "key": "localai",
        "name": "LocalAI",
        "aliases": ["local ai"],
        "website": "https://localai.io",
        "icon": "localai",
        "models": ["local-model"],
        "group": "local",
        "endpoints": {"openai_chat": "http://localhost:8080/v1"},
    },
    {
        "key": "litellm",
        "name": "LiteLLM Proxy",
        "aliases": ["litellm"],
        "website": "https://docs.litellm.ai",
        "icon": "litellm",
        "models": ["gpt-5", "claude-sonnet-4-5"],
        "group": "local",
        "requires_configuration": True,
        "endpoints": {"openai_chat": "http://localhost:4000/v1"},
    },
    # ------------------------------------------------------------ plugin configs
    {
        "key": "plugin-omo",
        "name": "Oh My OpenCode",
        "aliases": ["omo", "oh-my-opencode"],
        "website": "https://github.com/code-yeongyu/oh-my-opencode",
        "icon": "opencode",
        "models": [],
        "group": "plugin",
        "apps": ["opencode"],
        "requires_configuration": True,
        "endpoints": {"openai_chat": "https://api.example.com/v1"},
    },
    {
        "key": "plugin-omo-slim",
        "name": "Oh My OpenCode Slim",
        "aliases": ["omo-slim", "oh-my-opencode-slim"],
        "website": "https://github.com/code-yeongyu/oh-my-opencode",
        "icon": "opencode",
        "models": [],
        "group": "plugin",
        "apps": ["opencode"],
        "requires_configuration": True,
        "endpoints": {"openai_chat": "https://api.example.com/v1"},
    },
]


_THIRDPARTY_KEYS = {
    "openrouter",
    "github-models",
    "huggingface",
    "vercel-ai-gateway",
    "requesty",
    "unify",
    "chutes",
    "aimlapi",
    "302ai",
    "aihubmix",
    "dmxapi",
    "newapi",
    "oneapi",
    "cloudflare-ai-gateway",
    "nanogpt",
    "venice",
    "electronhub",
    "redpill",
    "kluster",
    "runpod",
    "custom-openai",
    "custom-anthropic",
    "custom-gemini",
    "custom-openai-responses",
    "cometapi",
    "packycode",
}
for _vendor in VENDORS:
    if _vendor["key"] in _THIRDPARTY_KEYS and not _vendor.get("group"):
        _vendor["group"] = "thirdparty"


@dataclass(frozen=True)
class Preset:
    id: str
    app_id: str
    key: str
    name: str
    group: str
    category: str
    aliases: Tuple[str, ...]
    website_url: str
    domain: str
    icon: Optional[str]
    base_url: Optional[str]
    upstream_format: Optional[str]
    default_model: Optional[str]
    models: Tuple[str, ...]
    notes: str
    family: Optional[str]
    plan: Optional[str]
    region: Optional[str]
    version_label: str
    needs_routing: bool
    requires_login: bool
    requires_configuration: bool
    kind: str
    settings: Dict[str, Any] = field(default_factory=dict)
    model_mappings: Tuple[Dict[str, Any], ...] = ()

    def to_public(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "app_id": self.app_id,
            "key": self.key,
            "name": self.name,
            "group": self.group,
            "category": self.category,
            "aliases": list(self.aliases),
            "website_url": self.website_url,
            "domain": self.domain,
            "icon": self.icon,
            "base_url": self.base_url,
            "upstream_format": self.upstream_format,
            "default_model": self.default_model,
            "models": list(self.models),
            "notes": self.notes,
            "family": self.family,
            "plan": self.plan,
            "region": self.region,
            "version_label": self.version_label,
            "needs_routing": self.needs_routing,
            "requires_login": self.requires_login,
            "requires_configuration": self.requires_configuration,
            "kind": self.kind,
            "settings": copy.deepcopy(self.settings),
            "model_mappings": [copy.deepcopy(item) for item in self.model_mappings],
        }

    def snapshot(self) -> Dict[str, Any]:
        data = self.to_public()
        data["snapshot_version"] = PRESET_CATALOG_VERSION
        return data


@dataclass
class PresetRow:
    key: str
    name: str
    group: str
    family: Optional[str]
    versions: Tuple[Preset, ...]

    @property
    def website_url(self) -> str:
        return self.versions[0].website_url

    @property
    def domain(self) -> str:
        return self.versions[0].domain

    @property
    def needs_routing(self) -> bool:
        return all(version.needs_routing for version in self.versions)

    def to_public(self) -> Dict[str, Any]:
        versions = [version.to_public() for version in self.versions]
        return {
            "key": self.key,
            "name": self.name,
            "group": self.group,
            "category": self.group,
            "family": self.family,
            "website_url": self.website_url,
            "domain": self.domain,
            "needs_routing": self.needs_routing,
            "version_count": len(versions),
            "versions": versions,
            "preset": versions[0] if len(versions) == 1 else None,
        }


def _domain(url: str) -> str:
    if not url:
        return ""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def domain_body(domain: str) -> str:
    if not domain:
        return ""
    return _DOMAIN_SUFFIXES.sub("", _DOMAIN_PREFIXES.sub("", domain.lower()))


def _version_label(plan: Optional[str], region: Optional[str], domain: str, name: str) -> str:
    parts: List[str] = []
    if plan:
        parts.append(PLAN_LABELS.get(plan, plan))
    if region:
        parts.append(REGION_LABELS.get(region, region))
    if parts:
        return " · ".join(parts)
    return domain or name


def _pick_format(app_id: str, endpoints: Dict[str, str]) -> Tuple[Optional[str], bool]:
    if not endpoints:
        return None, False
    accepted = APP_ACCEPTED_FORMATS.get(app_id)
    if accepted is not None:
        for fmt in accepted:
            if fmt in endpoints:
                return fmt, False
        for fmt in _ADDITIVE_FORMAT_PREFERENCE:
            if fmt in endpoints:
                return fmt, True
        fmt = next(iter(endpoints))
        return fmt, True
    for fmt in _ADDITIVE_FORMAT_PREFERENCE:
        if fmt in endpoints:
            return fmt, False
    fmt = next(iter(endpoints))
    return fmt, False


def _build_preset(
    app_id: str,
    vendor: Dict[str, Any],
    variant: Optional[Dict[str, Any]],
    *,
    family: Optional[str],
) -> Preset:
    endpoints: Dict[str, str] = dict(vendor.get("endpoints") or {})
    if variant:
        endpoints.update(variant.get("endpoints") or {})
    fmt, routing_from_format = _pick_format(app_id, endpoints)
    group = variant.get("group") if variant and variant.get("group") else vendor.get("group", "vendor")
    # A vendor-level group override (cloud/local/plugin) also applies to variants.
    if vendor.get("group") in ("cloud", "local", "plugin"):
        group = vendor["group"]
    website = (
        (variant or {}).get("website")
        or vendor.get("website")
        or ""
    )
    domain = _domain(website)
    plan = (variant or {}).get("plan")
    region = (variant or {}).get("region")
    name = (variant or {}).get("name") or vendor["name"]
    key = vendor["key"]
    if variant and variant.get("key"):
        key = f"{vendor['key']}-{variant['key']}"
    models = tuple((variant or {}).get("models") or vendor.get("models") or ())
    aliases = tuple(vendor.get("aliases") or ()) + tuple((variant or {}).get("aliases") or ())
    needs_routing = bool(vendor.get("requires_routing", False)) or routing_from_format
    kind = "official" if vendor.get("kind") == "official" else "api_key"
    settings = copy.deepcopy(vendor.get("settings") or {})
    if variant and variant.get("settings"):
        settings.update(copy.deepcopy(variant["settings"]))
    return Preset(
        id=f"{app_id}:{key}",
        app_id=app_id,
        key=key,
        name=name,
        group=group,
        category=group,
        aliases=aliases,
        website_url=website,
        domain=domain,
        icon=vendor.get("icon"),
        base_url=endpoints.get(fmt) if fmt else None,
        upstream_format=fmt,
        default_model=models[0] if models else None,
        models=models,
        notes=str(vendor.get("notes") or ""),
        family=family,
        plan=plan,
        region=region,
        version_label=_version_label(plan, region, domain, name),
        needs_routing=needs_routing,
        requires_login=bool(vendor.get("requires_login", False) or group == "login"),
        requires_configuration=bool(vendor.get("requires_configuration", False)),
        kind=kind,
        settings=settings,
        model_mappings=tuple(copy.deepcopy(vendor.get("model_mappings") or ())),
    )


def _official_preset(app_id: str) -> Optional[Preset]:
    spec = _OFFICIAL_LOGINS.get(app_id)
    if spec is None:
        return None
    fmt = APP_ACCEPTED_FORMATS.get(app_id, (None,))[0]
    website = spec.get("website", "")
    domain = _domain(website)
    return Preset(
        id=f"{app_id}:official",
        app_id=app_id,
        key="official",
        name=spec["name"],
        group="login",
        category="login",
        aliases=tuple(spec.get("aliases") or ()),
        website_url=website,
        domain=domain,
        icon=spec.get("icon"),
        base_url=None,
        upstream_format=fmt,
        default_model=None,
        models=(),
        notes=str(spec.get("notes") or ""),
        family=None,
        plan=None,
        region=None,
        version_label=spec["name"],
        needs_routing=bool(spec.get("needs_routing", False)),
        requires_login=True,
        requires_configuration=False,
        kind="official",
        settings={},
    )


@lru_cache(maxsize=None)
def presets_for_app(app_id: str) -> Tuple[Preset, ...]:
    if app_id not in APP_SPECS:
        raise KeyError("app_not_found")
    entries: List[Preset] = []
    official = _official_preset(app_id)
    if official is not None:
        entries.append(official)
    for vendor in VENDORS:
        apps = vendor.get("apps")
        if apps is not None and app_id not in apps:
            continue
        variants = vendor.get("variants") or []
        if variants:
            family = vendor["key"]
            for variant in variants:
                entries.append(_build_preset(app_id, vendor, variant, family=family))
        else:
            entries.append(_build_preset(app_id, vendor, None, family=None))
    return tuple(entries)


def all_presets() -> List[Preset]:
    result: List[Preset] = []
    for app_id in APP_IDS:
        result.extend(presets_for_app(app_id))
    return result


def _preset_index(app_id: str) -> Dict[str, Preset]:
    return {preset.key: preset for preset in presets_for_app(app_id)}


@lru_cache(maxsize=None)
def _preset_by_id_index() -> Dict[str, Preset]:
    return {preset.id: preset for preset in all_presets()}


def get_preset(app_id: str, preset_id_or_key: str) -> Preset:
    if app_id not in APP_SPECS:
        raise KeyError("app_not_found")
    index = _preset_index(app_id)
    if preset_id_or_key in index:
        return index[preset_id_or_key]
    full_id = (
        preset_id_or_key
        if preset_id_or_key.startswith(f"{app_id}:")
        else f"{app_id}:{preset_id_or_key}"
    )
    found = _preset_by_id_index().get(full_id)
    if found is not None and found.app_id == app_id:
        return found
    raise KeyError("preset_not_found")


def find_preset(preset_id: str) -> Preset:
    index = _preset_by_id_index()
    if preset_id in index:
        return index[preset_id]
    if ":" in preset_id:
        app_id, key = preset_id.split(":", 1)
        try:
            return get_preset(app_id, key)
        except KeyError as exc:
            raise KeyError("preset_not_found") from exc
    raise KeyError("preset_not_found")


def _version_sort_key(preset: Preset) -> Tuple[int, int, str]:
    plan_rank = PLAN_ORDER.get(preset.plan or "", 99)
    region_rank = REGION_ORDER.get(preset.region or "", 99)
    return plan_rank, region_rank, preset.id


def _build_rows(entries: Iterable[Preset]) -> List[PresetRow]:
    entry_list = list(entries)
    families: Dict[str, List[Preset]] = {}
    order: List[Tuple[str, Any]] = []
    seen_families = set()
    for entry in entry_list:
        if entry.family:
            families.setdefault(entry.family, []).append(entry)
            if entry.family not in seen_families:
                seen_families.add(entry.family)
                order.append(("family", entry.family))
        else:
            order.append(("single", entry))
    rows: List[PresetRow] = []
    for kind, value in order:
        if kind == "family":
            versions = sorted(families[value], key=_version_sort_key)
            if len(versions) > 1:
                rows.append(
                    PresetRow(
                        key=f"family:{value}",
                        name=versions[0].name,
                        group=versions[0].group,
                        family=value,
                        versions=tuple(versions),
                    )
                )
                continue
            single = versions[0]
            rows.append(
                PresetRow(
                    key=single.id,
                    name=single.name,
                    group=single.group,
                    family=None,
                    versions=(single,),
                )
            )
        else:
            single = value
            rows.append(
                PresetRow(
                    key=single.id,
                    name=single.name,
                    group=single.group,
                    family=None,
                    versions=(single,),
                )
            )
    rows.sort(
        key=lambda row: (
            GROUP_ORDER.get(row.group, 99),
            0 if row.versions and row.versions[0].key == "dearsoft-ai" else 1,
            _DOMAIN_PREFIXES.sub("", row.name).casefold(),
        )
    )
    return rows


def _fields_match(query: str, texts: Iterable[str], domains: Iterable[str] = ()) -> bool:
    needle = query.strip().lower()
    if not needle:
        return True
    haystack = " ".join(text for text in texts if text).lower()
    hosts = [domain.lower() for domain in domains if domain]
    for part in needle.split():
        if not part:
            return False
        if part in haystack:
            continue
        if "." in part and any(part in host for host in hosts):
            continue
        return False
    return True


def _preset_domains(preset: Preset) -> List[str]:
    domains: List[str] = []
    for candidate in (preset.domain, _domain(preset.base_url or "")):
        if candidate and candidate not in domains:
            domains.append(candidate)
    return domains


def _row_matches(row: PresetRow, query: str) -> bool:
    if not query.strip():
        return True
    if row.family:
        family_domains: List[str] = []
        family_texts = [row.name, *row.versions[0].aliases]
        for version in row.versions:
            for candidate in _preset_domains(version):
                if candidate not in family_domains:
                    family_domains.append(candidate)
                family_texts.append(domain_body(candidate))
        if _fields_match(query, family_texts, family_domains):
            return True
        for version in row.versions:
            domains = _preset_domains(version)
            texts = [
                version.name,
                version.version_label,
                *version.aliases,
                *[domain_body(candidate) for candidate in domains],
            ]
            if _fields_match(query, texts, domains):
                return True
        return False
    first = row.versions[0]
    domains = _preset_domains(first)
    texts = [
        first.name,
        *first.aliases,
        *[domain_body(candidate) for candidate in domains],
    ]
    return _fields_match(query, texts, domains)


def query_presets(
    app_id: str,
    *,
    query: str = "",
    category: str = "all",
) -> Dict[str, Any]:
    if app_id not in APP_SPECS:
        raise KeyError("app_not_found")
    valid_categories = {"all"} | {group for group, _label in PRESET_GROUPS}
    if category not in valid_categories:
        raise ValueError("invalid_category")

    rows = _build_rows(presets_for_app(app_id))
    matched = [row for row in rows if _row_matches(row, query)]

    counts: Dict[str, int] = {group: 0 for group, _label in PRESET_GROUPS}
    for row in matched:
        counts[row.group] = counts.get(row.group, 0) + 1
    categories = [
        {"id": "all", "label": "All", "count": len(matched)}
    ] + [
        {"id": group, "label": label, "count": counts.get(group, 0)}
        for group, label in PRESET_GROUPS
    ]

    selected = matched if category == "all" else [row for row in matched if row.group == category]
    public_rows = [row.to_public() for row in selected]
    return {
        "app_id": app_id,
        "query": query,
        "category": category,
        "categories": categories,
        "rows": public_rows,
        "row_count": len(public_rows),
        "preset_count": sum(len(row.versions) for row in selected),
        "total_rows": len(rows),
        "total_presets": sum(len(row.versions) for row in rows),
        "catalog_version": PRESET_CATALOG_VERSION,
    }


_CARD_OVERRIDE_FIELDS = {
    "kind",
    "name",
    "notes",
    "homepage",
    "icon",
    "category",
    "sort_order",
    "enabled",
    "upstream_format",
    "full_url",
    "upstream_stream_mode",
    "settings",
    "base_url",
    "env",
    "model_mapping",
    "default_model",
    "auth_env",
    "quick_toggles",
    "endpoints",
    "model_mappings",
}


def build_card_payload(
    app_id: str,
    preset_id: str,
    *,
    api_key: Optional[str] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    preset = get_preset(app_id, preset_id)
    if preset.app_id != app_id:
        raise KeyError("preset_not_found")
    settings = copy.deepcopy(preset.settings)
    if preset.models and "models" not in settings:
        settings["models"] = list(preset.models)
    payload: Dict[str, Any] = {
        "name": preset.name,
        "kind": preset.kind,
        "category": preset.group,
        "preset_id": preset.id,
        "preset_snapshot": preset.snapshot(),
        "notes": preset.notes,
        "homepage": preset.website_url,
        "icon": preset.icon,
        "upstream_format": preset.upstream_format,
        "settings": settings,
    }
    if preset.base_url:
        payload["base_url"] = preset.base_url
    if preset.default_model:
        payload["default_model"] = preset.default_model
    if preset.model_mappings:
        payload["model_mappings"] = [copy.deepcopy(item) for item in preset.model_mappings]
    if api_key not in (None, ""):
        payload["api_key"] = api_key
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise ValueError("overrides must be an object")
        unknown = set(overrides) - _CARD_OVERRIDE_FIELDS
        if unknown:
            raise ValueError(f"unknown override fields: {', '.join(sorted(unknown))}")
        for key, value in overrides.items():
            if key == "settings" and isinstance(value, dict):
                merged = dict(payload.get("settings") or {})
                merged.update(copy.deepcopy(value))
                payload["settings"] = merged
            elif key in ("env", "model_mapping", "quick_toggles", "endpoints", "model_mappings"):
                payload[key] = copy.deepcopy(value)
            elif key == "name" and value in (None, ""):
                continue
            elif key in ("base_url", "default_model", "upstream_format") and value in (None, ""):
                payload.pop(key, None)
            else:
                payload[key] = copy.deepcopy(value)
    # New third-party Claude Code providers default to skipping the auto-mode
    # server-side check (the official endpoint leaves it unchecked).
    if app_id == "claude" and payload.get("kind") != "official":
        settings = payload.setdefault("settings", {})
        if isinstance(settings, dict) and "quick_toggles" not in settings:
            settings["quick_toggles"] = {"disable_auto_mode_server_checks": True}
        if "quick_toggles" in payload:
            settings["quick_toggles"] = payload.pop("quick_toggles")
    return payload


def attach_preset_snapshot(app_id: str, data: Any) -> Any:
    """Fill ``preset_snapshot`` when a card is created with ``preset_id``."""
    if not isinstance(data, dict) or not data.get("preset_id"):
        return data
    if data.get("preset_snapshot") is not None:
        return data
    preset = get_preset(app_id, str(data["preset_id"]))
    updated = dict(data)
    updated["preset_snapshot"] = preset.snapshot()
    return updated


__all__ = [
    "GROUP_LABELS",
    "GROUP_ORDER",
    "PRESET_CATALOG_VERSION",
    "PRESET_GROUPS",
    "Preset",
    "PresetRow",
    "all_presets",
    "attach_preset_snapshot",
    "build_card_payload",
    "domain_body",
    "find_preset",
    "get_preset",
    "presets_for_app",
    "query_presets",
]
