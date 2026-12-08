"""DearSoft Skills CLI.

Unified command-line interface for listing, syncing, fetching, and running API/MCP servers with profile auth.
Includes `ingest` command for auto-detecting and upsert-ing any skill (add new / update existing).
"""

from __future__ import annotations
import argparse
import sys
import json
from pathlib import Path
from .core import SkillsHub
from .sync import sync_skills
from .api_server import run_api_server
from .mcp_server import run_mcp_server
from .auth import AuthManager
from .ingest import ingest, batch_ingest
from .router import resolve_task
from .enforce import enforce_all


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="dearsoft-skills",
        description="DearSoft Universal Skills Hub — Manage, sync, and serve AI skills across all platforms."
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # list
    p_list = subparsers.add_parser("list", help="List all installed skills")
    p_list.add_argument("--category", "-c", help="Filter by category")
    p_list.add_argument("--profile", "-p", help="Filter by authorized profile")
    p_list.add_argument("--json", action="store_true", help="Output as JSON")

    # status — fast probe for launchers/guards (no skill parsing)
    p_status = subparsers.add_parser("status", help="Report the skills folder and count without parsing skills")
    p_status.add_argument("--json", action="store_true", help="Output as JSON")

    # get
    p_get = subparsers.add_parser("get", help="Get prompt or details for a skill")
    p_get.add_argument("skill_name", help="Name of the skill")
    p_get.add_argument("--format", "-f", choices=["plain", "openai", "gemini", "anthropic"], default="plain", help="LLM prompt format")

    # search
    p_search = subparsers.add_parser("search", help="Search skills by keyword")
    p_search.add_argument("query", help="Keyword to search for")

    # resolve — zero-token local skill-first router
    p_resolve = subparsers.add_parser(
        "resolve",
        help="Zero-token local skill-first check: match task to local skills before calling a provider",
    )
    p_resolve.add_argument("query", help="Task description or prompt")
    p_resolve.add_argument("--top", "-k", type=int, default=3, help="Max matched skills to return")
    p_resolve.add_argument("--json", action="store_true", help="Output decision as JSON")

    # profiles
    subparsers.add_parser("profiles", help="List configured account profiles and RBAC permissions")

    # sync
    p_sync = subparsers.add_parser("sync", help="Sync skills to other AI agents (Claude, Codex, Cursor, etc.)")
    p_sync.add_argument("--target", "-t", choices=["all", "claude", "codex", "agents"], default="all", help="Target AI agent platform")
    p_sync.add_argument("--dest", "-d", help="Custom destination directory (e.g. project workspace)")
    p_sync.add_argument("--mode", "-m", choices=["symlink", "copy"], default="symlink", help="Sync mode: symlink or copy")

    # serve (REST API)
    p_serve = subparsers.add_parser("serve", help="Run the HTTP REST API server with login & auth")
    p_serve.add_argument("--port", "-p", type=int, default=8765, help="Port to listen on (default: 8765)")
    p_serve.add_argument("--host", default="127.0.0.1", help="Host interface (default: 127.0.0.1)")

    # mcp (MCP Server)
    subparsers.add_parser("mcp", help="Run the Model Context Protocol (MCP) stdio server")

    # ingest — auto-detect + upsert any skill
    p_ingest = subparsers.add_parser(
        "ingest",
        help="Auto-detect and store a skill (add new / update existing — never duplicate)",
    )
    p_ingest.add_argument(
        "source",
        nargs="?",
        help=(
            "Skill source: a SKILL.md file path, a skill directory path, "
            "or leave empty to read from stdin (paste markdown or plain text)."
        ),
    )
    p_ingest.add_argument(
        "--dir", "-d",
        help="Custom skills directory to write to (default: dearsoft-skills-private).",
    )
    p_ingest.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="Show what would be added/updated without writing any files.",
    )
    p_ingest.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip auto-syncing to agent directories after ingest.",
    )
    p_ingest.add_argument(
        "--json",
        action="store_true",
        help="Output result as JSON.",
    )

    # batch-ingest — ingest all skills from a directory
    p_batch = subparsers.add_parser(
        "batch-ingest",
        help="Ingest all SKILL.md files from a directory (upsert each one).",
    )
    p_batch.add_argument("directory", help="Directory containing skill sub-directories.")
    p_batch.add_argument("--dir", "-d", help="Custom skills directory to write to.")
    p_batch.add_argument("--dry-run", "-n", action="store_true")
    p_batch.add_argument("--no-sync", action="store_true")
    p_batch.add_argument("--json", action="store_true")

    # enforce — permanently guard zero-token skill-first integrations across all AI interfaces & VS Code
    p_enforce = subparsers.add_parser(
        "enforce",
        help="Ensure dearsoft-skills MCP, zero-token rules, and synced skills stay active across VS Code & all AI apps.",
    )
    p_enforce.add_argument("--dry-run", "-n", action="store_true", help="Report changes without modifying files.")
    p_enforce.add_argument("--json", action="store_true", help="Output result as JSON.")

    args = parser.parse_args()

    if not args.subcommand or args.subcommand == "list":
        hub = SkillsHub()
        cat = getattr(args, "category", None)
        prof_id = getattr(args, "profile", None)
        as_json = getattr(args, "json", False)
        skills = hub.list_skills(category=cat)

        if prof_id:
            auth = AuthManager()
            prof = auth.get_profile(prof_id)
            if not prof:
                sys.exit(f"Error: Profile '{prof_id}' not found.")
            skills = [s for s in skills if prof.can_access_category(s.category)]

        if as_json:
            print(json.dumps([s.to_dict() for s in skills], indent=2))
        else:
            print(f"\n✨ DearSoft Skills Hub ({len(skills)} skills available)\n" + "=" * 55)
            curr_cat = None
            for s in skills:
                if s.category != curr_cat:
                    curr_cat = s.category
                    print(f"\n📁 [{curr_cat}]")
                print(f"  • {s.name:<28} - {s.description[:60]}...")
            print("\nRun 'dearsoft-skills get <name>' to view full instructions or prompt.")

    elif args.subcommand == "status":
        from .core import get_default_skills_dirs

        skills_dir = get_default_skills_dirs()[0]
        count = 0
        if skills_dir.is_dir():
            count = sum(
                1
                for entry in skills_dir.iterdir()
                if entry.is_dir() and (entry / "SKILL.md").is_file()
            )
        payload = {"skills_dir": str(skills_dir), "count": count}
        if getattr(args, "json", False):
            print(json.dumps(payload))
        else:
            print(f"DearSoft Skills Hub: {count} skills in {skills_dir}")

    elif args.subcommand == "profiles":
        auth = AuthManager()
        profiles = auth.list_profiles()
        print(f"\n🔐 Configured DearSoft Account Profiles ({len(profiles)} profiles)\n" + "=" * 60)
        for p in profiles:
            cats = ", ".join(p["allowed_categories"])
            print(f"\n👤 Profile: {p['name']} (`{p['id']}`)")
            print(f"   Role:       {p['role']}")
            print(f"   Identity:   {p['user_identity']}")
            print(f"   Categories: {cats}")
            print(f"   Info:       {p['description']}")
        print("\nAll profiles require login or Bearer tokens to access skills via API.")

    elif args.subcommand == "get":
        hub = SkillsHub()
        skill = hub.get_skill(args.skill_name)
        if not skill:
            sys.exit(f"Error: Skill '{args.skill_name}' not found.")
        prompt = skill.to_system_prompt(target_llm=args.format)
        if isinstance(prompt, dict):
            print(json.dumps(prompt, indent=2))
        else:
            print(prompt)

    elif args.subcommand == "search":
        hub = SkillsHub()
        results = hub.search(args.query)
        print(f"\n🔍 Search results for '{args.query}' ({len(results)} found):\n" + "-" * 50)
        for s in results:
            print(f"• {s.name:<26} [{s.category}]\n  {s.description}\n")

    elif args.subcommand == "resolve":
        decision = resolve_task(args.query, top_k=args.top)
        if args.json:
            print(json.dumps(decision.to_dict(), indent=2))
        else:
            print(f"\n⚡ DearSoft Skill-First Router")
            print(f"  Mode:         {decision.mode}")
            print(f"  Token cost:   {decision.token_cost_estimate}")
            print(f"  Auto-capture: {decision.auto_capture}")
            print(f"  Next step:    {decision.next_step}")
            if decision.matched_skills:
                print("\n  Matched Skills:")
                for m in decision.matched_skills:
                    scripts_info = f" (scripts: {', '.join(m.scripts)})" if m.scripts else ""
                    print(f"    • {m.name} [score={m.score}, {m.category}]{scripts_info}")
                    print(f"      {m.description[:100]}")

    elif args.subcommand == "sync":
        print(f"🔄 Syncing skills (target={args.target}, mode={args.mode})...")
        res = sync_skills(
            targets=[args.target],
            mode=args.mode,
            dest_dir=Path(args.dest) if args.dest else None
        )
        for path, count in res.items():
            print(f"  ✓ {path}: {count} skills synced")
        print("✅ Sync complete! All target AI agents can now use the skills.")

    elif args.subcommand == "serve":
        run_api_server(port=args.port, host=args.host)

    elif args.subcommand == "mcp":
        run_mcp_server()

    elif args.subcommand == "ingest":
        source = args.source
        if not source:
            if sys.stdin.isatty():
                sys.exit("Error: Provide a skill file/dir path or pipe skill content via stdin.")
            source = sys.stdin.read()

        target_dir = Path(args.dir) if args.dir else None
        try:
            res, vr = ingest(
                source,
                skills_dir=target_dir,
                dry_run=args.dry_run,
                auto_sync=not args.no_sync,
            )
        except ValueError as exc:
            sys.exit(f"Error: {exc}")

        payload = {
            "action": res.action,
            "skill_name": res.skill_name,
            "skill_dir": str(res.skill_dir),
            "changed_files": res.changed_files,
            "valid": vr.valid,
            "errors": vr.errors,
            "warnings": vr.warnings,
            "dry_run": args.dry_run,
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            icons = {"added": "✅ ADDED", "updated": "🔄 UPDATED", "unchanged": "⏭️ UNCHANGED", "rejected": "❌ REJECTED"}
            tag = icons.get(res.action, res.action.upper())
            prefix = "[DRY-RUN] " if args.dry_run else ""
            print(f"{prefix}{tag}: {res.skill_name} -> {res.skill_dir}")
            if res.changed_files:
                print(f"  Changed files: {', '.join(res.changed_files)}")
            for w in vr.warnings:
                print(f"  ⚠️  {w}")
            for e in vr.errors:
                print(f"  ❌ {e}")
        if not vr.valid:
            sys.exit(1)

    elif args.subcommand == "batch-ingest":
        target_dir = Path(args.dir) if args.dir else None
        try:
            results = batch_ingest(
                args.directory,
                skills_dir=target_dir,
                dry_run=args.dry_run,
                auto_sync=not args.no_sync,
            )
        except ValueError as exc:
            sys.exit(f"Error: {exc}")

        if args.json:
            out = [
                {
                    "action": r.action,
                    "skill_name": r.skill_name,
                    "skill_dir": str(r.skill_dir),
                    "changed_files": r.changed_files,
                    "valid": vr.valid,
                    "errors": vr.errors,
                    "warnings": vr.warnings,
                }
                for r, vr in results
            ]
            print(json.dumps(out, indent=2))
        else:
            counts = {"added": 0, "updated": 0, "unchanged": 0, "rejected": 0}
            for r, vr in results:
                counts[r.action] = counts.get(r.action, 0) + 1
                print(f"  [{r.action.upper():<9}] {r.skill_name}")
                for e in vr.errors:
                    print(f"      ❌ {e}")
            print(
                f"\nSummary: {counts['added']} added, {counts['updated']} updated, "
                f"{counts['unchanged']} unchanged, {counts['rejected']} rejected"
            )

    elif args.subcommand == "enforce":
        rep = enforce_all(dry_run=args.dry_run)
        if args.json:
            print(json.dumps(rep.to_dict(), indent=2))
        else:
            prefix = "[DRY-RUN] " if args.dry_run else ""
            print(f"{prefix}🛡️ DearSoft Skills-First Guard: {len(rep.updated)} updated, {len(rep.ok)} ok, {len(rep.errors)} errors")
            for item in rep.updated:
                print(f"  🔄 Updated: {item}")
            for err in rep.errors:
                print(f"  ❌ Error: {err}")
        if rep.errors:
            sys.exit(1)


if __name__ == "__main__":
    main()
