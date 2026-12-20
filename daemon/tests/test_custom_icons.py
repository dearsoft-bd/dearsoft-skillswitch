from __future__ import annotations

import base64
import json
import struct
import sys
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.icons import (  # noqa: E402
    BUILTIN_ICONS,
    MAX_ICON_BYTES,
    PNG_SIGNATURE,
    CustomIconStore,
    decode_icon_data,
    icon_ref,
)
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


def make_png(width=96, height=96) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


def data_url(raw: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def test_icon_crud_roundtrip(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    icons = CustomIconStore(store)
    raw = make_png(96, 96)
    assert icons.list_icons() == []
    payload = icons.list_payload()
    assert payload["icons"] == []
    assert "openai" in payload["builtin"]
    assert "anthropic" in payload["builtin"]
    assert "opencode" in payload["builtin"]
    assert "claude" in payload["builtin"]
    assert payload["max_bytes"] == MAX_ICON_BYTES
    assert payload["ref_prefix"] == "custom:"
    assert set(BUILTIN_ICONS) == set(payload["builtin"])

    created = icons.create_icon("  My Logo  ", data_url(raw))
    icon_id = created["id"]
    assert icon_id.startswith("icon-")
    assert created["ref"] == icon_ref(icon_id) == f"custom:{icon_id}"
    assert created["name"] == "My Logo"
    assert created["width"] == 96
    assert created["height"] == 96
    assert created["size_bytes"] == len(raw)
    assert "data_url" not in created

    listed = icons.list_icons()
    assert len(listed) == 1
    assert listed[0]["id"] == icon_id
    assert "data_url" not in listed[0]
    assert icons.get_icon(icon_id)["name"] == "My Logo"
    assert "data_url" not in icons.get_icon(icon_id)
    detail = icons.get_icon(icon_id, include_data=True)
    assert detail["data_url"] == data_url(raw)

    # Raw base64 (with line breaks) is accepted too.
    raw2 = make_png(32, 16)
    b64 = base64.b64encode(raw2).decode("ascii")
    wrapped = b64[:20] + "\n" + b64[20:]
    second = icons.create_icon("Second", wrapped)
    assert second["width"] == 32 and second["height"] == 16

    renamed = icons.rename_icon(icon_id, "Renamed Logo")
    assert renamed["name"] == "Renamed Logo"
    assert icons.get_icon(icon_id)["name"] == "Renamed Logo"
    with pytest.raises(KeyError):
        icons.rename_icon("icon-missing", "Nope")
    with pytest.raises(ValueError):
        icons.rename_icon(icon_id, "   ")
    with pytest.raises(ValueError):
        icons.rename_icon(icon_id, "x" * 81)

    assert icons.delete_icon(icon_id) is True
    assert icons.delete_icon(icon_id) is False
    assert icons.get_icon(icon_id) is None
    assert [item["id"] for item in icons.list_icons()] == [second["id"]]


def test_icon_validation_errors(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    icons = CustomIconStore(store)
    valid = data_url(make_png(96, 96))

    with pytest.raises(ValueError):
        icons.create_icon("", valid)
    with pytest.raises(ValueError):
        icons.create_icon(123, valid)
    with pytest.raises(ValueError):
        icons.create_icon("x" * 81, valid)
    with pytest.raises(ValueError):
        icons.create_icon("Bad", None)
    with pytest.raises(ValueError):
        icons.create_icon("Bad", "")
    with pytest.raises(ValueError):
        icons.create_icon("Bad", "not-base64!!!")
    with pytest.raises(ValueError):
        icons.create_icon("Bad", "data:image/jpeg;base64," + base64.b64encode(b"abc").decode())
    with pytest.raises(ValueError):
        icons.create_icon("Bad", base64.b64encode(b"\xff\xd8\xff\xe0jpegdata").decode())
    with pytest.raises(ValueError):
        icons.create_icon("Bad", base64.b64encode(PNG_SIGNATURE + b"short").decode())
    with pytest.raises(ValueError):
        icons.create_icon(
            "Bad",
            base64.b64encode(PNG_SIGNATURE + b"\x00" * (MAX_ICON_BYTES + 10)).decode(),
        )
    with pytest.raises(ValueError):
        icons.create_icon("Bad", data_url(make_png(1025, 1025)))
    with pytest.raises(ValueError):
        icons.create_icon("Bad", data_url(make_png(96, 0)))
    with pytest.raises(ValueError):
        decode_icon_data(12345)
    assert icons.list_icons() == []

    # 1024×1024 is still accepted at the upper boundary.
    big = icons.create_icon("Max", data_url(make_png(1024, 1024)))
    assert big["width"] == 1024 and big["height"] == 1024


def test_icon_card_reference_survives_delete(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = type(
        "Vault",
        (),
        {
            "values": {},
            "set_secret": lambda self, ref, value: self.values.__setitem__(ref, value),
            "get_secret": lambda self, ref: self.values.get(ref),
            "delete_secret": lambda self, ref: self.values.pop(ref, None),
        },
    )()
    icons = CustomIconStore(store)
    cards = AppProviderStore(store, vault=vault)
    icon = icons.create_icon("Card Icon", data_url(make_png()))
    card1 = cards.create_card(
        "claude",
        {"name": "One", "base_url": "https://one.example", "icon": icon["ref"]},
    )
    card2 = cards.create_card(
        "codex",
        {"name": "Two", "base_url": "https://two.example", "icon": icon["ref"]},
    )
    assert icons.count_usage(icon["id"]) == 2
    assert icons.delete_icon(icon["id"]) is True
    assert icons.get_icon(icon["id"]) is None
    assert cards.get_card(card1["id"])["icon"] == icon["ref"]
    assert cards.get_card(card2["id"])["icon"] == icon["ref"]
    assert icons.count_usage(icon["id"]) == 2


# ------------------------------------------------------------------- routes


class FakeHandler:
    def __init__(self, body=None, authed=True):
        self.body = body if body is not None else {}
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _body(self):
        return self.body

    def _send(self, code, payload):
        self.sent.append((code, payload))

    @property
    def last(self):
        return self.sent[-1]


class FakeDaemon:
    def __init__(self, store, tmp_path):
        self.store = store
        self.vault = None
        self.home = tmp_path / "home"
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


def test_icon_routes(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    daemon = FakeDaemon(store, tmp_path)
    raw_url = data_url(make_png())
    cards = AppProviderStore(store, vault=None)

    handler = FakeHandler(authed=False)
    assert m0_handle(daemon, handler, "GET", "/api/icons") is True
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/icons") is True
    assert handler.last[0] == 200
    assert handler.last[1]["icons"] == []
    assert "openai" in handler.last[1]["builtin"]

    handler = FakeHandler({"name": "Route Icon", "data": raw_url})
    assert m0_handle(daemon, handler, "POST", "/api/icons") is True
    assert handler.last[0] == 200
    icon = handler.last[1]["icon"]
    icon_id = icon["id"]
    assert icon["name"] == "Route Icon"
    assert icon["ref"] == f"custom:{icon_id}"
    assert "data_url" not in icon

    handler = FakeHandler({"name": "Alias", "data_url": raw_url})
    assert m0_handle(daemon, handler, "POST", "/api/icons") is True
    assert handler.last[0] == 200
    alias_id = handler.last[1]["icon"]["id"]
    assert m0_handle(daemon, FakeHandler(), "DELETE", f"/api/icons/{alias_id}") is True

    handler = FakeHandler({"name": "Bad", "data": "data:image/jpeg;base64,AAAA"})
    assert m0_handle(daemon, handler, "POST", "/api/icons") is True
    assert handler.last[0] == 400

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", f"/api/icons/{icon_id}") is True
    assert handler.last[0] == 200
    assert handler.last[1]["icon"]["data_url"] == raw_url
    assert handler.last[1]["icon"]["name"] == "Route Icon"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/icons/icon-missing") is True
    assert handler.last[0] == 404
    assert handler.last[1]["error"] == "icon_not_found"

    handler = FakeHandler({"name": "Renamed Route"})
    assert m0_handle(daemon, handler, "PUT", f"/api/icons/{icon_id}") is True
    assert handler.last[0] == 200
    assert handler.last[1]["icon"]["name"] == "Renamed Route"

    handler = FakeHandler({"name": ""})
    assert m0_handle(daemon, handler, "PUT", f"/api/icons/{icon_id}") is True
    assert handler.last[0] == 400

    handler = FakeHandler({"name": "X"})
    assert m0_handle(daemon, handler, "PUT", "/api/icons/icon-missing") is True
    assert handler.last[0] == 404

    card = cards.create_card(
        "claude",
        {"name": "Uses Icon", "base_url": "https://icon-card.example", "icon": f"custom:{icon_id}"},
    )
    handler = FakeHandler()
    assert m0_handle(daemon, handler, "DELETE", f"/api/icons/{icon_id}") is True
    assert handler.last[0] == 200
    assert handler.last[1]["usage_count"] == 1
    assert cards.get_card(card["id"])["icon"] == f"custom:{icon_id}"

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "DELETE", f"/api/icons/{icon_id}") is True
    assert handler.last[0] == 404

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/icons") is True
    assert handler.last[1]["icons"] == []
