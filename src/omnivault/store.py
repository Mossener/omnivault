"""SQLite FTS5 knowledge store & daily search log for OmniVault.

Designed to be zero-dependency (uses Python stdlib `sqlite3`) while providing:
- Fast full-text search (FTS5 with BM25 ranking) over local documents & notes
- Daily search / web-clipping archival (for both human searches and AI Agent searches)
- Agent write-back (`save_agent_finding`) so valuable agent discoveries are persisted locally
- Incremental folder indexing for Markdown, text, JSON, and source code files
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

INDEXABLE_EXTENSIONS = {
    ".md",
    ".markdown",
    ".txt",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".rs",
    ".go",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".html",
    ".css",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


@dataclass
class SearchHit:
    id: int
    title: str
    source_type: str  # local_file | agent_finding | web_clip | daily_note
    source_ref: str
    snippet: str
    tags: list[str]
    created_at: str
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "snippet": self.snippet,
            "tags": self.tags,
            "created_at": self.created_at,
            "score": self.score,
        }


class VaultStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'daily_note',
                    source_ref TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    content_hash TEXT NOT NULL,
                    day TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_docs_source_ref
                    ON documents(source_type, source_ref)
                    WHERE source_ref != '';

                CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                    title,
                    content,
                    tags,
                    tokenize='unicode61'
                );

                CREATE TRIGGER IF NOT EXISTS docs_ai AFTER INSERT ON documents BEGIN
                    INSERT INTO documents_fts(rowid, title, content, tags)
                    VALUES (new.id, new.title, new.content, new.tags_json);
                END;

                CREATE TRIGGER IF NOT EXISTS docs_ad AFTER DELETE ON documents BEGIN
                    DELETE FROM documents_fts WHERE rowid = old.id;
                END;

                CREATE TRIGGER IF NOT EXISTS docs_au AFTER UPDATE ON documents BEGIN
                    DELETE FROM documents_fts WHERE rowid = old.id;
                    INSERT INTO documents_fts(rowid, title, content, tags)
                    VALUES (new.id, new.title, new.content, new.tags_json);
                END;

                CREATE TABLE IF NOT EXISTS search_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'human',
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    day TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def upsert_document(
        self,
        *,
        title: str,
        content: str,
        source_type: str = "daily_note",
        source_ref: str = "",
        tags: list[str] | None = None,
    ) -> int:
        tags = tags or []
        tags_json = json.dumps(tags, ensure_ascii=False)
        content_hash = hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()
        now = _now_iso()
        day = _today_str()

        with self._connect() as conn:
            if source_ref:
                row = conn.execute(
                    "SELECT id, content_hash FROM documents WHERE source_type = ? AND source_ref = ?",
                    (source_type, source_ref),
                ).fetchone()
                if row:
                    if row["content_hash"] == content_hash:
                        return int(row["id"])
                    conn.execute(
                        """
                        UPDATE documents
                        SET title = ?, content = ?, tags_json = ?, content_hash = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (title, content, tags_json, content_hash, now, row["id"]),
                    )
                    return int(row["id"])

            cur = conn.execute(
                """
                INSERT INTO documents (title, content, source_type, source_ref, tags_json, content_hash, day, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (title, content, source_type, source_ref, tags_json, content_hash, day, now, now),
            )
            return int(cur.lastrowid)

    def index_folder(self, folder: str | Path, *, max_file_bytes: int = 1_000_000) -> dict[str, int]:
        root = Path(folder).resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Folder not found: {root}")
        indexed = 0
        skipped = 0
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            if any(part.startswith(".") or part in {"node_modules", "__pycache__", "dist", "build"} for part in p.parts):
                continue
            if p.suffix.lower() not in INDEXABLE_EXTENSIONS:
                continue
            if p.stat().st_size > max_file_bytes:
                skipped += 1
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except Exception:
                skipped += 1
                continue
            self.upsert_document(
                title=p.name,
                content=text,
                source_type="local_file",
                source_ref=str(p),
                tags=[p.suffix.lstrip("."), root.name],
            )
            indexed += 1
        return {"indexed": indexed, "skipped": skipped}

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        source_type: str = "",
        actor: str = "human",
    ) -> list[SearchHit]:
        q = query.strip()
        if not q:
            return []

        # Sanitize FTS5 query while supporting multi-term and CJK substrings cleanly.
        tokens = [t.replace('"', "") for t in q.split() if t.strip()]
        fts_expr = " ".join(f'"{t}"' for t in tokens)

        hits: list[SearchHit] = []
        with self._connect() as conn:
            sql = """
                SELECT d.id, d.title, d.source_type, d.source_ref, d.tags_json, d.created_at,
                       snippet(documents_fts, 1, '[', ']', '...', 24) AS snip,
                       bm25(documents_fts) AS rank
                FROM documents_fts
                JOIN documents d ON d.id = documents_fts.rowid
                WHERE documents_fts MATCH ?
            """
            params: list[Any] = [fts_expr]
            if source_type:
                sql += " AND d.source_type = ?"
                params.append(source_type)
            sql += " ORDER BY rank LIMIT ?"
            params.append(limit)

            rows = conn.execute(sql, params).fetchall()
            if not rows:
                # Fallback LIKE search for CJK partial substrings not tokenized by unicode61
                like_sql = """
                    SELECT id, title, source_type, source_ref, tags_json, created_at,
                           substr(content, 1, 180) AS snip, 0.0 AS rank
                    FROM documents
                    WHERE (title LIKE ? OR content LIKE ?)
                """
                like_params: list[Any] = [f"%{q}%", f"%{q}%"]
                if source_type:
                    like_sql += " AND source_type = ?"
                    like_params.append(source_type)
                like_sql += " ORDER BY updated_at DESC LIMIT ?"
                like_params.append(limit)
                rows = conn.execute(like_sql, like_params).fetchall()

            for r in rows:
                hits.append(
                    SearchHit(
                        id=int(r["id"]),
                        title=str(r["title"]),
                        source_type=str(r["source_type"]),
                        source_ref=str(r["source_ref"]),
                        snippet=str(r["snip"]),
                        tags=json.loads(r["tags_json"] or "[]"),
                        created_at=str(r["created_at"]),
                        score=float(r["rank"]),
                    )
                )

            conn.execute(
                "INSERT INTO search_logs (query, actor, hit_count, day, created_at) VALUES (?, ?, ?, ?, ?)",
                (q, actor, len(hits), _today_str(), _now_iso()),
            )
        return hits

    def daily_digest(self, day: str | None = None) -> dict[str, Any]:
        target_day = day or _today_str()
        with self._connect() as conn:
            docs = conn.execute(
                """
                SELECT id, title, source_type, source_ref, tags_json, created_at, substr(content, 1, 160) AS preview
                FROM documents
                WHERE day = ?
                ORDER BY updated_at DESC
                LIMIT 50
                """,
                (target_day,),
            ).fetchall()
            logs = conn.execute(
                """
                SELECT query, actor, hit_count, created_at
                FROM search_logs
                WHERE day = ?
                ORDER BY id DESC
                LIMIT 50
                """,
                (target_day,),
            ).fetchall()
            total_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]

        return {
            "day": target_day,
            "total_documents": int(total_docs),
            "today_documents": [
                {
                    "id": int(r["id"]),
                    "title": r["title"],
                    "source_type": r["source_type"],
                    "source_ref": r["source_ref"],
                    "tags": json.loads(r["tags_json"] or "[]"),
                    "preview": r["preview"],
                    "created_at": r["created_at"],
                }
                for r in docs
            ],
            "today_searches": [dict(r) for r in logs],
        }

    def get_document(self, doc_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute(
                "SELECT id, title, content, source_type, source_ref, tags_json, day, created_at, updated_at FROM documents WHERE id = ?",
                (doc_id,),
            ).fetchone()
        if not r:
            return None
        return {
            "id": int(r["id"]),
            "title": r["title"],
            "content": r["content"],
            "source_type": r["source_type"],
            "source_ref": r["source_ref"],
            "tags": json.loads(r["tags_json"] or "[]"),
            "day": r["day"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def delete_document(self, doc_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            return cur.rowcount > 0

    def list_tags(self) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        with self._connect() as conn:
            for r in conn.execute("SELECT tags_json FROM documents"):
                for t in json.loads(r["tags_json"] or "[]"):
                    counts[t] = counts.get(t, 0) + 1
        return [{"tag": k, "count": v} for k, v in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]

    def export_daily_markdown(self, day: str | None = None) -> str:
        d = self.daily_digest(day)
        lines = [
            f"# OmniVault 每日知识与搜索日报 ({d['day']})",
            "",
            f"- 知识库总文档：{d['total_documents']}",
            f"- 今日新增沉淀：{len(d['today_documents'])}",
            f"- 今日检索次数：{len(d['today_searches'])}",
            "",
            "## 今日新增沉淀",
        ]
        for doc in d["today_documents"]:
            tags = ", ".join(doc["tags"]) if doc["tags"] else "untagged"
            lines.append(f"- **[{doc['source_type']}] {doc['title']}** (`{tags}`)")
            lines.append(f"  > {doc['preview'].replace(chr(10), ' ')}")
        if not d["today_documents"]:
            lines.append("- （今日暂无新增）")
        lines.append("")
        lines.append("## 今日检索记录（人类 + Agent）")
        for log in d["today_searches"]:
            icon = "Agent" if log["actor"] == "agent" else "Human"
            lines.append(f"- `[{icon}]` {log['query']} — {log['hit_count']} 命中")
        if not d["today_searches"]:
            lines.append("- （今日暂无检索）")
        return chr(10).join(lines) + chr(10)
