"""DearSoft SkillSwitch config engine (M0).

Shared, dependency-free primitives used by every per-app provider writer:
atomic writes, first-write backups, crash-safe intents, JSONC / TOML / .env
editors and external-change detection.
"""

from .atomic import (
    atomic_write_bytes,
    atomic_write_text,
    ensure_private_dir,
    external_change,
    file_fingerprint,
    fingerprint,
    secure_file,
)
from .backup import LIVE_FIRST_WRITE, backup_first_write, snapshot_file
from .dotenv import DotenvDocument
from .golden import GoldenMismatch, apply_fixture, check_fixture, load_fixture, run_fixture_dir
from .journal import IntentJournal
from .json_edit import (
    JsonEditError,
    SurgicalJsonDocument,
    json_edit_delete,
    json_edit_set,
    json_get,
)
from .jsonc import (
    JsoncDocument,
    JsonParseError,
    delete_path,
    dumps_json,
    get_path,
    loads_jsonc,
    set_path,
    strip_jsonc,
)
from .toml_edit import TomlDocument, parse_toml_value, render_toml_value
from .yaml_edit import (
    YamlDocument,
    YamlEditError,
    YamlParseError,
    parse_yaml_scalar,
    render_yaml_scalar,
)

__all__ = [
    "LIVE_FIRST_WRITE",
    "DotenvDocument",
    "GoldenMismatch",
    "IntentJournal",
    "JsonEditError",
    "JsonParseError",
    "JsoncDocument",
    "SurgicalJsonDocument",
    "TomlDocument",
    "YamlDocument",
    "YamlEditError",
    "YamlParseError",
    "apply_fixture",
    "atomic_write_bytes",
    "atomic_write_text",
    "backup_first_write",
    "check_fixture",
    "delete_path",
    "dumps_json",
    "ensure_private_dir",
    "external_change",
    "file_fingerprint",
    "fingerprint",
    "get_path",
    "json_edit_delete",
    "json_edit_set",
    "json_get",
    "load_fixture",
    "loads_jsonc",
    "parse_toml_value",
    "parse_yaml_scalar",
    "render_toml_value",
    "render_yaml_scalar",
    "run_fixture_dir",
    "secure_file",
    "set_path",
    "snapshot_file",
    "strip_jsonc",
]
