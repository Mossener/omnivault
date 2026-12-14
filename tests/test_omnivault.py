"""Unit tests for OmniVault store, folder indexing, and MCP server."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from omnivault.mcp_server import handle_rpc_request
from omnivault.store import VaultStore


class TestOmniVault(unittest.TestCase):
    def test_upsert_search_and_daily_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = VaultStore(Path(tmp) / "vault.db")
            doc_id = store.upsert_document(
                title="Eason Vocal Mixing Notes",
                content="Boost 1.8kHz and 6kHz air band to highlight breathiness.",
                source_type="daily_note",
                tags=["audio", "eason"],
            )
            self.assertGreater(doc_id, 0)

            hits = store.search("breathiness", actor="human")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].title, "Eason Vocal Mixing Notes")

            digest = store.daily_digest()
            self.assertEqual(digest["total_documents"], 1)
            self.assertEqual(len(digest["today_searches"]), 1)

    def test_folder_indexing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "notes"
            root.mkdir()
            (root / "ai.md").write_text("# Agent Search" + chr(10) + "MCP makes local search composable.", encoding="utf-8")
            store = VaultStore(Path(tmp) / "vault.db")
            stats = store.index_folder(root)
            self.assertEqual(stats["indexed"], 1)

            hits = store.search("composable", source_type="local_file")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].title, "ai.md")

    def test_mcp_agent_search_and_writeback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = VaultStore(Path(tmp) / "vault.db")
            init_resp = handle_rpc_request(store, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "omnivault")

            save_resp = handle_rpc_request(
                store,
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "save_agent_finding",
                        "arguments": {
                            "title": "MDX-Net Vocal Separation",
                            "content": "UVR-MDX-NET-Inst_HQ_3 preserves vocal timbre cleanly.",
                            "tags": ["ai", "audio"],
                        },
                    },
                },
            )
            self.assertFalse(save_resp["result"].get("isError", False))

            search_resp = handle_rpc_request(
                store,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "search_vault",
                        "arguments": {"query": "MDX-Net"},
                    },
                },
            )
            hits = json.loads(search_resp["result"]["content"][0]["text"])
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["source_type"], "agent_finding")

            doc_id = hits[0]["id"]
            full_doc = store.get_document(doc_id)
            self.assertIsNotNone(full_doc)
            self.assertIn("UVR-MDX-NET", full_doc["content"])

            tags = store.list_tags()
            self.assertTrue(any(t["tag"] == "audio" for t in tags))

            md = store.export_daily_markdown()
            self.assertIn("OmniVault 每日知识与搜索日报", md)
            self.assertIn("MDX-Net Vocal Separation", md)

            self.assertTrue(store.delete_document(doc_id))
            self.assertIsNone(store.get_document(doc_id))


if __name__ == "__main__":
    unittest.main()
