"""CLI for OmniVault (Web UI, Folder Indexer, Search, and MCP Server)."""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .mcp_server import serve_mcp_stdio
from .server import create_server
from .store import VaultStore

DEFAULT_DB = Path.cwd() / ".omnivault" / "vault.db"


def _cmd_serve(args: argparse.Namespace) -> int:
    server, _ = create_server(Path(args.db), host=args.host, port=args.port)
    url = f"http://{args.host}:{server.server_address[1]}"
    print(f"OmniVault v{__version__} running at {url}")
    print(f"Database: {Path(args.db).resolve()}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Shutting down OmniVault...")
    finally:
        server.server_close()
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    store = VaultStore(Path(args.db))
    serve_mcp_stdio(store)
    return 0


def _cmd_index(args: argparse.Namespace) -> int:
    store = VaultStore(Path(args.db))
    stats = store.index_folder(args.folder)
    print(f"Indexed {stats['indexed']} files (skipped {stats['skipped']}) into {args.db}")
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    store = VaultStore(Path(args.db))
    hits = store.search(args.query, limit=args.limit, actor=args.actor)
    if args.json:
        print(json.dumps([h.to_dict() for h in hits], ensure_ascii=False, indent=2))
    else:
        for i, h in enumerate(hits, 1):
            print(f"{i}. [{h.source_type}] {h.title} ({h.source_ref or h.created_at})")
            print(f"   {h.snippet.replace(chr(10), ' ')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omnivault",
        description="Local knowledge & daily search aggregator for humans and AI Agents.",
    )
    parser.add_argument("--version", action="version", version=f"omnivault {__version__}")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite database path")
    sub = parser.add_subparsers(dest="command")

    p_serve = sub.add_parser("serve", help="Start local Web UI + REST API (default)")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8766)
    p_serve.add_argument("--no-browser", action="store_true")
    p_serve.set_defaults(func=_cmd_serve)

    p_mcp = sub.add_parser("mcp", help="Start stdio MCP Server for AI Agents")
    p_mcp.set_defaults(func=_cmd_mcp)

    p_idx = sub.add_parser("index", help="Index a local folder into OmniVault")
    p_idx.add_argument("folder", help="Folder path to scan")
    p_idx.set_defaults(func=_cmd_index)

    p_s = sub.add_parser("search", help="Search OmniVault from terminal")
    p_s.add_argument("query", help="Search query")
    p_s.add_argument("-n", "--limit", type=int, default=8)
    p_s.add_argument("--actor", default="human")
    p_s.add_argument("--json", action="store_true")
    p_s.set_defaults(func=_cmd_search)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = parser.parse_args(["serve", *(argv or [])])
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
