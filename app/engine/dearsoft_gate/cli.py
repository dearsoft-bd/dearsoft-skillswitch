#!/usr/bin/env python3
"""DearSoft-Gate CLI & App Launcher (Standalone, No CC-Switch)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

_PKG_PARENT = str(Path(__file__).resolve().parent.parent)
if _PKG_PARENT not in sys.path:
    sys.path.insert(0, _PKG_PARENT)

from dearsoft_gate import __version__
from dearsoft_gate.gateway import enforce_permanent_fix

APP_NAME = "dearsoft-gate"
SERVICE_NAME = "dearsoft-gate.service"
DEFAULT_PORT = 8088
DEFAULT_API_URL = "https://api.dearsoft.bd"
DEFAULT_API_KEY = "sk-ryzen-local"
DEFAULT_API_MODEL = "dearsoft-ai"
DEFAULT_LOCAL_URL = "http://127.0.0.1:8082"
DEFAULT_LOCAL_MODEL = "qwen3-4b-instruct"


def _config_dir() -> Path:
    return Path.home() / ".config" / APP_NAME


def _config_file() -> Path:
    return _config_dir() / "config.json"


def _systemd_user_dir() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def _pid_file() -> Path:
    return _config_dir() / "gateway.pid"


def _log_file() -> Path:
    return _config_dir() / "gateway.log"


def _gateway_script() -> Path:
    return Path(__file__).resolve().parent / "gateway.py"


def load_config() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": DEFAULT_PORT,
        "upstream_base_url": DEFAULT_API_URL,
        "upstream_api_key": DEFAULT_API_KEY,
        "default_model": DEFAULT_API_MODEL,
        "fallback_enabled": True,
        "fallback_base_url": DEFAULT_LOCAL_URL,
        "fallback_api_key": DEFAULT_API_KEY,
        "fallback_model": DEFAULT_LOCAL_MODEL,
        "auto_heal": True,
        "manage_gemini": True,
        "manage_codex": True,
        "manage_claude": True,
        "agent_name": "DearSoft AI",
        "welcome_message": "Hello! I'm {agent_name}, your custom AI assistant. How can I help you today?",
        "persona_enabled": True,
        "user_agent": "claude-code/0.1.0",
        "max_context_tokens": 32768,
        "max_output_tokens": 4096,
        "upstream_timeout": 60,
        "retries": 1,
    }
    p = _config_file()
    if p.exists():
        try:
            loaded = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                defaults.update(loaded)
        except Exception:
            pass
    return defaults


def save_config(cfg: dict[str, Any]) -> None:
    _config_dir().mkdir(parents=True, exist_ok=True)
    _config_file().write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(_config_file(), 0o600)


def _has_systemd_user() -> bool:
    if shutil.which("systemctl") is None:
        return False
    try:
        import pwd
        if Path.home().resolve() != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve():
            return False
    except Exception:
        pass
    res = subprocess.run(["systemctl", "--user", "status"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return res.returncode in (0, 1, 3)


def start_or_restart_service(cfg: dict[str, Any]) -> str:
    if _has_systemd_user():
        sdir = _systemd_user_dir()
        sdir.mkdir(parents=True, exist_ok=True)
        # Disable legacy dearsoft-gemini-adapter if present so port 8088 has no conflict
        subprocess.run(["systemctl", "--user", "disable", "--now", "dearsoft-gemini-adapter.service"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        unit_path = sdir / SERVICE_NAME
        unit_path.write_text(
            "[Unit]\n"
            "Description=DearSoft-Gate Standalone AI Gateway (Gemini + Codex + Claude)\n"
            "After=network-online.target\n"
            "Wants=network-online.target\n\n"
            "[Service]\n"
            "Type=simple\n"
            f"ExecStart={sys.executable} {_gateway_script()}\n"
            f"Environment=DEARSOFT_GATE_CONFIG={_config_file()}\n"
            "Restart=on-failure\n"
            "RestartSec=3\n\n"
            "[Install]\n"
            "WantedBy=default.target\n",
            encoding="utf-8",
        )
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
        subprocess.run(["systemctl", "--user", "enable", "--now", SERVICE_NAME], check=False)
        subprocess.run(["systemctl", "--user", "restart", SERVICE_NAME], check=False)
        return "systemd"

    stop_service()
    _config_dir().mkdir(parents=True, exist_ok=True)
    log_f = open(_log_file(), "ab")
    env = os.environ.copy()
    env["DEARSOFT_GATE_CONFIG"] = str(_config_file())
    proc = subprocess.Popen(
        [sys.executable, str(_gateway_script())],
        stdout=log_f,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        env=env,
    )
    _pid_file().write_text(str(proc.pid), encoding="utf-8")
    return "daemon"


def stop_service() -> None:
    if _has_systemd_user():
        subprocess.run(["systemctl", "--user", "disable", "--now", SERVICE_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    pf = _pid_file()
    if pf.exists():
        try:
            os.kill(int(pf.read_text(encoding="utf-8").strip()), 15)
        except Exception:
            pass
        pf.unlink(missing_ok=True)


def check_health(port: int) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def run_test(port: int, kind: str = "all") -> tuple[bool, list[str]]:
    kinds = ["gemini", "codex", "claude"] if kind == "all" else [kind]
    lines: list[str] = []
    all_ok = True
    for k in kinds:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/_control/test",
            data=json.dumps({"kind": k}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=70) as r:
                res = json.loads(r.read().decode("utf-8"))
            lines.append(res.get("message", ""))
            if not res.get("ok"):
                all_ok = False
        except Exception as exc:
            lines.append(f"FAIL [{k}]: {exc}")
            all_ok = False
    return all_ok, lines


def cmd_setup(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.upstream:
        cfg["upstream_base_url"] = args.upstream.rstrip("/")
    if args.key:
        cfg["upstream_api_key"] = args.key
    if args.model:
        cfg["default_model"] = args.model
    if args.port:
        cfg["port"] = args.port
    if args.fallback_url is not None:
        cfg["fallback_base_url"] = args.fallback_url.rstrip("/")
    if args.fallback_key is not None:
        cfg["fallback_api_key"] = args.fallback_key
    if args.fallback_model is not None:
        cfg["fallback_model"] = args.fallback_model
    if args.no_fallback:
        cfg["fallback_enabled"] = False

    save_config(cfg)
    actions = enforce_permanent_fix(cfg, clean_oauth=True)
    mode = start_or_restart_service(cfg)
    time.sleep(0.8)
    health = check_health(cfg["port"])
    print(f"DearSoft-Gate v{__version__} setup complete!")
    print(f"  Gate URL   : http://127.0.0.1:{cfg['port']} ({mode})")
    print(f"  Control UI : http://127.0.0.1:{cfg['port']}/ui")
    print(f"  Health     : {'OK' if health else 'NOT RESPONDING'}")
    print(f"  Primary    : {cfg['upstream_base_url']} (model={cfg['default_model']})")
    print(f"  Fallback   : {cfg['fallback_base_url']} (enabled={cfg['fallback_enabled']})")
    print(f"  Synced     : {', '.join(actions) if actions else 'already synced'}")
    return 0 if health else 1


def cmd_fix(_args: argparse.Namespace) -> int:
    cfg = load_config()
    save_config(cfg)
    actions = enforce_permanent_fix(cfg, clean_oauth=True)
    mode = start_or_restart_service(cfg)
    time.sleep(0.8)
    ok, lines = run_test(cfg["port"], "all")
    print(f"DearSoft-Gate Permanent Fix ({mode}): {', '.join(actions) if actions else 'already synced'}")
    for line in lines:
        print(" ", line)
    return 0 if ok else 1


def cmd_status(_args: argparse.Namespace) -> int:
    cfg = load_config()
    health = check_health(cfg["port"])
    print(f"DearSoft-Gate v{__version__}")
    print(f"  Config   : {_config_file()}")
    print(f"  Gate URL : http://127.0.0.1:{cfg['port']}")
    print(f"  Primary  : {cfg['upstream_base_url']} (model={cfg['default_model']})")
    print(f"  Fallback : {cfg['fallback_base_url']} (enabled={cfg['fallback_enabled']})")
    print(f"  Health   : {json.dumps(health) if health else 'OFFLINE'}")
    return 0 if health else 1


def cmd_test(args: argparse.Namespace) -> int:
    cfg = load_config()
    ok, lines = run_test(cfg["port"], args.kind)
    for line in lines:
        print(line)
    return 0 if ok else 1


def cmd_app(_args: argparse.Namespace) -> int:
    cfg = load_config()
    if check_health(cfg["port"]) is None:
        start_or_restart_service(cfg)
        time.sleep(0.8)
    url = f"http://127.0.0.1:{cfg['port']}/ui"
    for browser in ("vivaldi", "google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"):
        exe = shutil.which(browser)
        if exe:
            subprocess.Popen([exe, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            print(f"Opened DearSoft-Gate App: {url}")
            return 0
    webbrowser.open(url)
    print(f"Opened DearSoft-Gate UI: {url}")
    return 0


def cmd_uninstall(_args: argparse.Namespace) -> int:
    stop_service()
    unit = _systemd_user_dir() / SERVICE_NAME
    if unit.exists():
        unit.unlink()
        if shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    print("Stopped and removed DearSoft-Gate service.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dearsoft-gate", description=f"DearSoft-Gate v{__version__} — Standalone Local AI Gateway (Gemini + Codex + Claude)")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("setup", help="Configure Gemini, Codex & Claude and start DearSoft-Gate")
    s.add_argument("--upstream", default=None)
    s.add_argument("--key", default=None)
    s.add_argument("--model", default=None)
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--fallback-url", default=None)
    s.add_argument("--fallback-key", default=None)
    s.add_argument("--fallback-model", default=None)
    s.add_argument("--no-fallback", action="store_true")
    s.set_defaults(func=cmd_setup)

    sub.add_parser("fix", help="Permanent fix for Gemini, Codex & Claude + live test").set_defaults(func=cmd_fix)
    sub.add_parser("status", help="Show DearSoft-Gate status").set_defaults(func=cmd_status)

    t = sub.add_parser("test", help="Test gemini, codex, claude, or all")
    t.add_argument("kind", nargs="?", default="all", choices=["all", "gemini", "codex", "claude"])
    t.set_defaults(func=cmd_test)

    sub.add_parser("app", aliases=["gui"], help="Open DearSoft-Gate Control Center app").set_defaults(func=cmd_app)
    sub.add_parser("uninstall", help="Stop and remove DearSoft-Gate service").set_defaults(func=cmd_uninstall)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
