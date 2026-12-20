"""Line-preserving TOML editor for provider config files (Codex, Grok Build, ...).

Untouched lines (comments, ordering, formatting) are kept byte-for-byte apart
from the line endings normalisation. Supports top-level keys and tables named
like ``[model_providers.custom]`` / ``[mcp_servers.dearsoft-skills.env]``.
"""

from __future__ import annotations

import json
import re
from typing import Any, List, Optional, Sequence, Tuple

_HEADER_RE = re.compile(r"^\s*(\[\[?)\s*(.+?)\s*(\]\]?)\s*(?:#.*)?$")
_KEY_RE = re.compile(r"^(\s*)([A-Za-z0-9_\-\.\"']+)\s*=(.*)$")


def render_toml_value(value: Any) -> str:
    """Render a Python value as a TOML literal (basic types only)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(render_toml_value(item) for item in value) + "]"
    if value is None:
        raise ValueError("TOML has no null value")
    raise TypeError(f"unsupported TOML value type: {type(value).__name__}")


def _strip_inline_comment(raw: str) -> str:
    """Return the value part without an unquoted trailing ``# comment``."""
    out: List[str] = []
    in_basic = False
    in_literal = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if in_basic:
            out.append(ch)
            if ch == "\\" and i + 1 < len(raw):
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_basic = False
            i += 1
            continue
        if in_literal:
            out.append(ch)
            if ch == "'":
                in_literal = False
            i += 1
            continue
        if ch == '"':
            in_basic = True
            out.append(ch)
        elif ch == "'":
            in_literal = True
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out).strip()


def parse_toml_value(raw: str) -> Any:
    """Lenient parser for the scalar/array values used in provider configs."""
    text = _strip_inline_comment(raw)
    if text == "":
        return ""
    if text in ("true", "false"):
        return text == "true"
    if text.startswith('"') and text.endswith('"'):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text[1:-1]
    if text.startswith("'") and text.endswith("'"):
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    try:
        if re.fullmatch(r"[+-]?\d+", text):
            return int(text)
        if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+)([eE][+-]?\d+)?", text):
            return float(text)
    except ValueError:
        pass
    return text


def _norm_section(section: Optional[str]) -> Optional[str]:
    if section is None:
        return None
    value = str(section).strip()
    if value.startswith("[[") and value.endswith("]]"):
        value = value[2:-2].strip()
    elif value.startswith("[") and value.endswith("]"):
        value = value[1:-1].strip()
    return value or None


class TomlDocument:
    """Small, safe TOML line editor.

    Typical use::

        doc = TomlDocument.read(path)
        doc.set_value(None, "model", "gpt-5.6")
        doc.set_value("model_providers.custom", "base_url", "https://...")
        doc.write(path)
    """

    def __init__(self, text: str = "") -> None:
        self._newline = "\r\n" if "\r\n" in text else "\n"
        self._lines: List[str] = text.splitlines()

    @classmethod
    def read(cls, path) -> "TomlDocument":
        from pathlib import Path

        return cls(Path(path).read_text(encoding="utf-8"))

    # -- structure helpers ------------------------------------------------
    def _header_at(self, index: int) -> Optional[Tuple[str, bool]]:
        match = _HEADER_RE.match(self._lines[index])
        if not match:
            return None
        name = match.group(2).strip()
        return name, match.group(1) == "[["

    def _find_section(self, name: str) -> Optional[Tuple[int, int]]:
        """Return (header_index, end_index) for [name] or None."""
        for index in range(len(self._lines)):
            header = self._header_at(index)
            if header is not None and header[0] == name and not header[1]:
                end = len(self._lines)
                for probe in range(index + 1, len(self._lines)):
                    if self._header_at(probe) is not None:
                        end = probe
                        break
                return index, end
        return None

    def _top_level_range(self) -> Tuple[int, int]:
        end = len(self._lines)
        for index in range(len(self._lines)):
            if self._header_at(index) is not None:
                end = index
                break
        return 0, end

    @staticmethod
    def _line_key(line: str) -> Optional[Tuple[re.Match, str]]:
        match = _KEY_RE.match(line)
        if not match:
            return None
        key = match.group(2)
        if len(key) >= 2 and key[0] == key[-1] and key[0] in ("'", '"'):
            key = key[1:-1]
        return match, key

    def _region(self, section: Optional[str]) -> Optional[Tuple[int, int]]:
        norm = _norm_section(section)
        if norm is None:
            return self._top_level_range()
        return self._find_section(norm)

    def _region_for_edit(self, section: Optional[str]) -> Tuple[int, int]:
        """Return region for editing; for a missing named section, create it."""
        norm = _norm_section(section)
        if norm is None:
            return self._top_level_range()
        found = self._find_section(norm)
        if found is not None:
            return found
        if self._lines and self._lines[-1].strip() != "":
            self._lines.append("")
        self._lines.append(f"[{norm}]")
        return len(self._lines) - 1, len(self._lines)

    # -- read -------------------------------------------------------------
    def get_value(self, section: Optional[str], key: str, default: Any = None) -> Any:
        region = self._region(section)
        if region is None:
            return default
        start, end = region
        for index in range(start + (0 if _norm_section(section) is None else 1), end):
            parsed = self._line_key(self._lines[index])
            if parsed and parsed[1] == key:
                return parse_toml_value(parsed[0].group(3))
        return default

    def has_key(self, section: Optional[str], key: str) -> bool:
        region = self._region(section)
        if region is None:
            return False
        start, end = region
        for index in range(start + (0 if _norm_section(section) is None else 1), end):
            parsed = self._line_key(self._lines[index])
            if parsed and parsed[1] == key:
                return True
        return False

    def keys(self, section: Optional[str] = None) -> List[str]:
        region = self._region(section)
        if region is None:
            return []
        start, end = region
        result: List[str] = []
        for index in range(start + (0 if _norm_section(section) is None else 1), end):
            parsed = self._line_key(self._lines[index])
            if parsed:
                result.append(parsed[1])
        return result

    def section_names(self) -> List[str]:
        names: List[str] = []
        for index in range(len(self._lines)):
            header = self._header_at(index)
            if header is not None and not header[1]:
                names.append(header[0])
        return names

    # -- write ------------------------------------------------------------
    def set_value(self, section: Optional[str], key: str, value: Any) -> bool:
        rendered_value = render_toml_value(value)
        start, end = self._region_for_edit(section)
        body_start = start if _norm_section(section) is None else start + 1
        for index in range(body_start, end):
            parsed = self._line_key(self._lines[index])
            if parsed and parsed[1] == key:
                indent = parsed[0].group(1)
                key_text = parsed[0].group(2)
                new_line = f"{indent}{key_text} = {rendered_value}"
                changed = self._lines[index] != new_line
                self._lines[index] = new_line
                return changed

        # Insert new key at the end of the region's non-blank body.
        insert_at = end
        while insert_at > body_start and self._lines[insert_at - 1].strip() == "":
            insert_at -= 1
        self._lines.insert(insert_at, f"{key} = {rendered_value}")
        # If inserting at the very end of a top-level region followed by a
        # header and no blank line separates them, add one for readability.
        if _norm_section(section) is None and insert_at == len(self._lines) and len(self._lines) > 1:
            pass
        elif insert_at < len(self._lines) - 1 and self._lines[insert_at + 1].lstrip().startswith("["):
            self._lines.insert(insert_at + 1, "")
        return True

    def remove_key(self, section: Optional[str], key: str) -> bool:
        region = self._region(section)
        if region is None:
            return False
        start, end = region
        body_start = start if _norm_section(section) is None else start + 1
        for index in range(body_start, end):
            parsed = self._line_key(self._lines[index])
            if parsed and parsed[1] == key:
                del self._lines[index]
                return True
        return False

    def remove_section(self, section: str) -> bool:
        norm = _norm_section(section)
        if norm is None:
            return False
        found = self._find_section(norm)
        if found is None:
            return False
        start, end = found
        # Also drop one trailing blank separator if present
        if end < len(self._lines) and self._lines[end].strip() == "":
            end += 1
        del self._lines[start:end]
        # Collapse accidental double blank lines at the seam
        while start > 0 and start < len(self._lines) and self._lines[start].strip() == "" and self._lines[start - 1].strip() == "":
            del self._lines[start]
        return True

    def render(self) -> str:
        if not self._lines:
            return ""
        return self._newline.join(self._lines) + self._newline

    def write(self, path, *, mode: Optional[int] = None) -> None:
        from .atomic import atomic_write_text

        atomic_write_text(path, self.render(), mode=mode)
