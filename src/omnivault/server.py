"""Local HTTP server for OmniVault Web UI and REST API."""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .store import VaultStore

WEB_DIR = Path(__file__).parent / "web"


def make_handler(store: VaultStore) -> type[BaseHTTPRequestHandler]:
    class OmniVaultHandler(BaseHTTPRequestHandler):
        server_version = f"OmniVault/{__version__}"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                html = (WEB_DIR / "index.html").read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if path == "/api/health":
                self._send_json({"status": "ok", "version": __version__, "db": str(store.db_path)})
                return

            if path == "/api/search":
                q = qs.get("q", [""])[0]
                source_type = qs.get("source_type", [""])[0]
                actor = qs.get("actor", ["human"])[0]
                limit = int(qs.get("limit", ["15"])[0])
                hits = store.search(q, limit=limit, source_type=source_type, actor=actor)
                self._send_json({"query": q, "hits": [h.to_dict() for h in hits]})
                return

            if path == "/api/digest":
                day = qs.get("day", [None])[0]
                self._send_json(store.daily_digest(day))
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"error": f"Invalid JSON: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/notes":
                title = str(body.get("title", "")).strip()
                content = str(body.get("content", "")).strip()
                if not title or not content:
                    self._send_json({"error": "title and content are required"}, HTTPStatus.BAD_REQUEST)
                    return
                doc_id = store.upsert_document(
                    title=title,
                    content=content,
                    source_type=str(body.get("source_type", "daily_note")),
                    source_ref=str(body.get("source_ref", "")),
                    tags=list(body.get("tags") or []),
                )
                self._send_json({"id": doc_id, "status": "saved"}, HTTPStatus.CREATED)
                return

            if path == "/api/index":
                folder = str(body.get("folder", "")).strip()
                if not folder:
                    self._send_json({"error": "folder is required"}, HTTPStatus.BAD_REQUEST)
                    return
                try:
                    stats = store.index_folder(folder)
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(stats)
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    return OmniVaultHandler


def create_server(
    db_path: Path,
    host: str = "127.0.0.1",
    port: int = 8766,
) -> tuple[ThreadingHTTPServer, VaultStore]:
    store = VaultStore(db_path)
    server = ThreadingHTTPServer((host, port), make_handler(store))
    return server, store
