"""DearSoft Skills Model Context Protocol (MCP) Server.

Exposes all skills as dynamic tools to any MCP-compliant agent (Claude Desktop, Cursor, Antigravity, OpenClaw, Codex).
Uses standard JSON-RPC 2.0 over stdio.
"""

from __future__ import annotations
import sys
import json
from typing import Any, Dict, Optional
from .core import SkillsHub
from .ingest import ingest
from .router import resolve_task


_hub: Optional[SkillsHub] = None


def _get_hub() -> SkillsHub:
    global _hub
    if _hub is None:
        _hub = SkillsHub()
    return _hub


class _LazyHubProxy:
    """Delays scanning all SKILL.md files until a tool actually queries the hub."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_get_hub(), name)


hub: Any = _LazyHubProxy()


def handle_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params", {})

    # JSON-RPC 2.0 notifications (e.g., notifications/initialized) must not receive a response
    if req_id is None or (method and method.startswith("notifications/")) or ("id" not in req):
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {
                    "tools": {}
                },
                "serverInfo": {
                    "name": "dearsoft-skills-mcp",
                    "version": "1.0.0"
                }
            }
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "list_skills",
                        "description": "List all DearSoft skills with their category, description, and status.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "category": {
                                    "type": "string",
                                    "description": "Optional category filter (e.g. 'SEO & Growth', 'Product Management', 'Code & CI/CD Review')"
                                }
                            }
                        }
                    },
                    {
                        "name": "search_skills",
                        "description": "Search for skills by keyword or topic.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "Keyword or topic to search for"
                                }
                            },
                            "required": ["query"]
                        }
                    },
                    {
                        "name": "get_skill_prompt",
                        "description": "Get the complete instructions and system prompt for a specific skill.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "skill_name": {
                                    "type": "string",
                                    "description": "Name of the skill to fetch (e.g., 'seo-audit', 'code-reviewer')"
                                },
                                "target_llm": {
                                    "type": "string",
                                    "description": "Target LLM format ('plain', 'openai', 'gemini', 'anthropic')",
                                    "default": "plain"
                                }
                            },
                            "required": ["skill_name"]
                        }
                    },
                    {
                        "name": "resolve_task",
                        "description": "Zero-token skill-first check: resolve a task against local DearSoft skills before calling an external AI provider.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "The user task or problem description"
                                },
                                "top_k": {
                                    "type": "integer",
                                    "description": "Maximum number of matched skills to return",
                                    "default": 3
                                }
                            },
                            "required": ["query"]
                        }
                    },
                    {
                        "name": "upsert_skill",
                        "description": "Auto-detect any skill input (markdown, JSON, plain text, or file/dir path), test/validate it, and add if new or update if existing (never duplicates).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "source": {
                                    "type": "string",
                                    "description": "Skill content (SKILL.md markdown, JSON, plain text) or local path"
                                },
                                "dry_run": {
                                    "type": "boolean",
                                    "description": "If true, validate and preview action without writing files",
                                    "default": False
                                },
                                "auto_sync": {
                                    "type": "boolean",
                                    "description": "Sync updated skill to all agent directories",
                                    "default": True
                                }
                            },
                            "required": ["source"]
                        }
                    }
                ]
            }
        }

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})

        if name == "list_skills":
            cat = args.get("category")
            skills = hub.list_skills(category=cat)
            total = len(skills)
            shown = skills[:40]
            lines = [f"- **{s.name}** ({s.category}): {s.description[:140]}" for s in shown]
            more = f"\n\n...showing {len(shown)} of {total} skills. Use `search_skills` or `resolve_task` to find specific skills." if total > len(shown) else ""
            text = "\n".join(lines) + more
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Found {total} skills:\n\n{text}"}]
                }
            }

        elif name == "search_skills":
            q = args.get("query", "")
            skills = hub.search(q)
            total = len(skills)
            shown = skills[:25]
            lines = [f"- **{s.name}** ({s.category}): {s.description[:160]}" for s in shown]
            more = f"\n\n...showing {len(shown)} of {total} matches." if total > len(shown) else ""
            text = "\n".join(lines) + more
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Found {total} matching skills:\n\n{text}"}]
                }
            }

        elif name == "get_skill_prompt":
            s_name = args.get("skill_name", "")
            target_llm = args.get("target_llm", "plain")
            skill = hub.get_skill(s_name)
            if not skill:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "isError": True,
                    "result": {
                        "content": [{"type": "text", "text": f"Skill '{s_name}' not found."}]
                    }
                }
            prompt = skill.to_system_prompt(target_llm=target_llm)
            if isinstance(prompt, dict):
                prompt_str = json.dumps(prompt, indent=2)
            else:
                prompt_str = str(prompt)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": prompt_str}]
                }
            }

        elif name == "resolve_task":
            q = args.get("query", "")
            top_k = int(args.get("top_k", 3))
            decision = resolve_task(q, hub=hub, top_k=top_k)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{
                        "type": "text",
                        "text": json.dumps(decision.to_dict(), indent=2)
                    }]
                }
            }

        elif name == "upsert_skill":
            source = args.get("source", "")
            dry_run = bool(args.get("dry_run", False))
            auto_sync = bool(args.get("auto_sync", True))
            try:
                res, vr = ingest(source, dry_run=dry_run, auto_sync=auto_sync)
            except ValueError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "isError": True,
                    "result": {"content": [{"type": "text", "text": f"Detection error: {exc}"}]}
                }
            if not dry_run and res.action in ("added", "updated"):
                hub.reload()
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "isError": not vr.valid,
                "result": {
                    "content": [{
                        "type": "text",
                        "text": json.dumps({
                            "action": res.action,
                            "skill_name": res.skill_name,
                            "skill_dir": str(res.skill_dir),
                            "changed_files": res.changed_files,
                            "valid": vr.valid,
                            "errors": vr.errors,
                            "warnings": vr.warnings,
                        }, indent=2)
                    }]
                }
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": -32601,
            "message": f"Method '{method}' not implemented."
        }
    }


def run_mcp_server() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()
        except Exception as e:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": str(e)}
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
