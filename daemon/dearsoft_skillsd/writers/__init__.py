"""Per-app config writers (M1)."""

from .base import (
    ExternalChangeError,
    FilePlan,
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    SwitchPlan,
    UnsupportedAppError,
    WriterError,
    execute_plan,
    plan_file,
)
from .additive import (
    CodeBuddyWriter,
    CopilotWriter,
    OpenCodeWriter,
    PiWriter,
    QoderWriter,
    WorkBuddyWriter,
    ZCodeWriter,
    additive_key,
)
from .agy import AgyWriter, gateway_url
from .claude_code import CLAUDE_MANAGED_ENV_KEYS, ClaudeCodeWriter
from .claude_desktop import ClaudeDesktopWriter, is_safe_model_id
from .codex import CodexWriter, build_model_catalog
from .dsh import DshWriter
from .gemini_cli import GEMINI_MANAGED_ENV_KEYS, GeminiCliWriter
from .grokbuild import GrokBuildWriter
from .legacy_apps import (
    HermesWriter,
    KimiWriter,
    McodeWriter,
    OmpWriter,
    OpenClawWriter,
)

WRITERS = {
    "claude": ClaudeCodeWriter,
    "claude-desktop": ClaudeDesktopWriter,
    "codex": CodexWriter,
    "gemini": GeminiCliWriter,
    "grokbuild": GrokBuildWriter,
    "agy": AgyWriter,
    "opencode": OpenCodeWriter,
    "pi": PiWriter,
    "copilot": CopilotWriter,
    "codebuddy": CodeBuddyWriter,
    "workbuddy": WorkBuddyWriter,
    "qoder": QoderWriter,
    "zcode": ZCodeWriter,
    "openclaw": OpenClawWriter,
    "hermes": HermesWriter,
    "mcode": McodeWriter,
    "omp": OmpWriter,
    "kimi": KimiWriter,
    "dsh": DshWriter,
}


def get_writer(app_id: str, config_dir, backup_root=None):
    writer_cls = WRITERS.get(app_id)
    if writer_cls is None:
        raise UnsupportedAppError(f"no writer registered for app: {app_id}")
    return writer_cls(config_dir, backup_root)


__all__ = [
    "AgyWriter",
    "CLAUDE_MANAGED_ENV_KEYS",
    "ClaudeCodeWriter",
    "ClaudeDesktopWriter",
    "CodeBuddyWriter",
    "CodexWriter",
    "CopilotWriter",
    "DshWriter",
    "ExternalChangeError",
    "GEMINI_MANAGED_ENV_KEYS",
    "GeminiCliWriter",
    "GrokBuildWriter",
    "HermesWriter",
    "KimiWriter",
    "McodeWriter",
    "OmpWriter",
    "OpenClawWriter",
    "FilePlan",
    "NeedsRoutingError",
    "OpenCodeWriter",
    "ParseError",
    "PiWriter",
    "ProviderTarget",
    "QoderWriter",
    "SwitchPlan",
    "UnsupportedAppError",
    "WRITERS",
    "WorkBuddyWriter",
    "WriterError",
    "ZCodeWriter",
    "additive_key",
    "build_model_catalog",
    "execute_plan",
    "gateway_url",
    "get_writer",
    "is_safe_model_id",
    "plan_file",
]
