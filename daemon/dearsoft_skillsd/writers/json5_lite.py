"""Small JSON5 reader for OpenClaw configs (no third-party dependencies).

Only parsing is provided: additive writers modify the decoded mapping and write
strict JSON back, which OpenClaw reads as valid JSON5. Supports comments,
unquoted identifier keys, single/double quoted strings, trailing commas,
hex/decimal numbers and the JSON5 Infinity/NaN literals.
"""

from __future__ import annotations

import math
import re
from typing import Any


class Json5Error(ValueError):
    pass


_IDENT_START = re.compile(r"[A-Za-z_$]")
_IDENT_CHAR = re.compile(r"[A-Za-z0-9_$]")


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0

    def error(self, message: str) -> Json5Error:
        return Json5Error(f"{message} at offset {self.i}")

    def skip_ws(self) -> None:
        text = self.text
        while self.i < self.n:
            ch = text[self.i]
            if ch in " \t\r\n  ﻿":
                self.i += 1
            elif ch == "/" and self.i + 1 < self.n and text[self.i + 1] == "/":
                self.i += 2
                while self.i < self.n and text[self.i] not in "\r\n  ":
                    self.i += 1
            elif ch == "/" and self.i + 1 < self.n and text[self.i + 1] == "*":
                end = text.find("*/", self.i + 2)
                if end == -1:
                    raise self.error("unterminated block comment")
                self.i = end + 2
            else:
                break

    def parse(self) -> Any:
        self.skip_ws()
        value = self.parse_value()
        self.skip_ws()
        if self.i != self.n:
            raise self.error("unexpected trailing content")
        return value

    def parse_value(self) -> Any:
        self.skip_ws()
        if self.i >= self.n:
            raise self.error("unexpected end of input")
        ch = self.text[self.i]
        if ch == "{":
            return self.parse_object()
        if ch == "[":
            return self.parse_array()
        if ch in ('"', "'"):
            return self.parse_string()
        return self.parse_literal()

    def parse_object(self) -> Any:
        self.i += 1
        result = {}
        self.skip_ws()
        if self.i < self.n and self.text[self.i] == "}":
            self.i += 1
            return result
        while True:
            self.skip_ws()
            if self.i >= self.n:
                raise self.error("unterminated object")
            ch = self.text[self.i]
            if ch in ('"', "'"):
                key = self.parse_string()
            elif _IDENT_START.match(ch):
                start = self.i
                self.i += 1
                while self.i < self.n and _IDENT_CHAR.match(self.text[self.i]):
                    self.i += 1
                key = self.text[start : self.i]
            else:
                raise self.error("expected object key")
            self.skip_ws()
            if self.i >= self.n or self.text[self.i] != ":":
                raise self.error("expected ':'")
            self.i += 1
            value = self.parse_value()
            result[key] = value
            self.skip_ws()
            if self.i < self.n and self.text[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "}":
                    self.i += 1
                    return result
                continue
            if self.i < self.n and self.text[self.i] == "}":
                self.i += 1
                return result
            raise self.error("expected ',' or '}'")

    def parse_array(self) -> Any:
        self.i += 1
        result = []
        self.skip_ws()
        if self.i < self.n and self.text[self.i] == "]":
            self.i += 1
            return result
        while True:
            value = self.parse_value()
            result.append(value)
            self.skip_ws()
            if self.i < self.n and self.text[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "]":
                    self.i += 1
                    return result
                continue
            if self.i < self.n and self.text[self.i] == "]":
                self.i += 1
                return result
            raise self.error("expected ',' or ']'")

    def parse_string(self) -> str:
        quote = self.text[self.i]
        self.i += 1
        out = []
        while self.i < self.n:
            ch = self.text[self.i]
            self.i += 1
            if ch == quote:
                return "".join(out)
            if ch == "\\":
                if self.i >= self.n:
                    raise self.error("unterminated escape")
                esc = self.text[self.i]
                self.i += 1
                if esc == "n":
                    out.append("\n")
                elif esc == "r":
                    out.append("\r")
                elif esc == "t":
                    out.append("\t")
                elif esc == "b":
                    out.append("\b")
                elif esc == "f":
                    out.append("\f")
                elif esc == "v":
                    out.append("\v")
                elif esc == "0":
                    out.append("\0")
                elif esc in "\r\n":
                    if esc == "\r" and self.i < self.n and self.text[self.i] == "\n":
                        self.i += 1
                elif esc == "x":
                    hex_part = self.text[self.i : self.i + 2]
                    if len(hex_part) != 2:
                        raise self.error("bad \\x escape")
                    try:
                        out.append(chr(int(hex_part, 16)))
                    except ValueError as exc:
                        raise self.error("bad \\x escape") from exc
                    self.i += 2
                elif esc == "u":
                    hex_part = self.text[self.i : self.i + 4]
                    if len(hex_part) != 4:
                        raise self.error("bad \\u escape")
                    try:
                        out.append(chr(int(hex_part, 16)))
                    except ValueError as exc:
                        raise self.error("bad \\u escape") from exc
                    self.i += 4
                else:
                    out.append(esc)
            elif ch in "\r\n":
                raise self.error("newline in string")
            else:
                out.append(ch)
        raise self.error("unterminated string")

    def parse_literal(self) -> Any:
        start = self.i
        while self.i < self.n:
            ch = self.text[self.i]
            if ch in ",:{}[]/ \t\r\n  ":
                break
            self.i += 1
        raw = self.text[start : self.i]
        if not raw:
            raise self.error("unexpected token")
        if raw == "true":
            return True
        if raw == "false":
            return False
        if raw == "null":
            return None
        if raw in ("Infinity", "+Infinity"):
            return math.inf
        if raw == "-Infinity":
            return -math.inf
        if raw == "NaN":
            return math.nan
        sign = ""
        body = raw
        if body.startswith(("+", "-")):
            sign, body = body[0], body[1:]
        try:
            if body.startswith(("0x", "0X")):
                return int(sign + body, 16)
            if body.startswith("."):
                return float(sign + "0" + body)
            if body.endswith("."):
                return float(sign + body + "0")
            if body in ("", ".", "+", "-"):
                raise ValueError
            if any(ch in body for ch in ".eE"):
                return float(sign + body)
            return int(sign + body)
        except ValueError as exc:
            raise self.error(f"invalid literal {raw!r}") from exc


def loads(text: str) -> Any:
    if text is None:
        raise Json5Error("empty input")
    stripped = text.lstrip("﻿")
    if stripped.strip() == "":
        raise Json5Error("empty input")
    return _Parser(stripped).parse()


__all__ = ["Json5Error", "loads"]
