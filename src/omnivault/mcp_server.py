"""Native Model Context Protocol (MCP) stdio server for OmniVault.

Allows any AI Agent (Claude Desktop, Cursor, Antigravity, Codex, etc.) to:
- `search_vault`: Search local documents, notes, and cached daily research.
- `save_agent_finding`: Persist valuable discoveries from an Agent's web/code search
  back into OmniVault so future sessions and humans can reuse them.
- `get_daily_digest`: Read today's search history and newly archived knowledge.

Uses pure Python stdlib JSON-RPC 2.0 over stdio (zero external MCP SDK required).
"""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__
from .store import VaultStore

TOOLS_SPEC = [
    {
        "name": "search_vault",
        "description": "Search the user's local OmniVault knowledge base (notes, indexed files, and prior agent search findings).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query keywords"},
                "limit": {"type": "integer", "default": 8},
                "source_type": {
                    "type": "string",
                    "description": "Optional filter: local_file | agent_finding | web_clip | daily_note",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "save_agent_finding",
        "description": "Persist a high-value search result or summary discovered by an AI Agent into the user's local OmniVault.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short descriptive title"},
                "content": {"type": "string", "description": "Markdown summary or extracted knowledge"},
                "source_url": {"type": "string", "description": "Optional URL or reference path"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Topic tags",
                },
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "get_daily_digest",
        "description": "Get today's search log (both human and agent) and newly added documents.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "day": {"type": "string", "description": "Optional YYYY-MM-DD date"},
            },
        },
    },
    {
        "name": "get_document",
        "description": "Fetch full content of a document by its ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
    {
        "name": "list_tags",
        "description": "List all tags in the local OmniVault with document counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "export_daily_markdown",
        "description": "Generate a Markdown daily summary of human + agent searches and archived knowledge.",
        "inputSchema": {
            "type": "object",
            "properties": {"day": {"type": "string"}},
        },
    },
]


def handle_rpc_request(store: VaultStore, req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "omnivault", "version": __version__},
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS_SPEC},
        }

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "search_vault":
                hits = store.search(
                    str(args.get("query", "")),
                    limit=int(args.get("limit", 8)),
                    source_type=str(args.get("source_type", "")),
                    actor="agent",
                )
                payload = json.dumps([h.to_dict() for h in hits], ensure_ascii=False, indent=2)
            elif name == "save_agent_finding":
                doc_id = store.upsert_document(
                    title=str(args["title"]),
                    content=str(args["content"]),
                    source_type="agent_finding",
                    source_ref=str(args.get("source_url", "")),
                    tags=list(args.get("tags") or ["agent"]),
                )
                payload = json.dumps({"saved_id": doc_id, "status": "ok"}, ensure_ascii=False)
            elif name == "get_daily_digest":
                digest = store.daily_digest(args.get("day"))
                payload = json.dumps(digest, ensure_ascii=False, indent=2)
            elif name == "get_document":
                doc = store.get_document(int(args["id"]))
                payload = json.dumps(doc or {"error": "not found"}, ensure_ascii=False, indent=2)
            elif name == "list_tags":
                payload = json.dumps(store.list_tags(), ensure_ascii=False, indent=2)
            elif name == "export_daily_markdown":
                payload = store.export_daily_markdown(args.get("day"))
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": payload}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_mcp_stdio(store: VaultStore) -> None:
    """Runs the MCP JSON-RPC loop on stdin/stdout."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_rpc_request(store, req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + chr(10))
            sys.stdout.flush()
