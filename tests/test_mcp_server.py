"""Subprocess integration tests for the zero-dependency stdio MCP server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List


class TestMcpServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        (self.vault / "work-logs" / "projects").mkdir(parents=True)
        (self.vault / "knowledge").mkdir(parents=True)
        (self.vault / "private-vault").mkdir(parents=True)

        (self.vault / "work-logs" / "00_INDEX.md").write_text(
            "# Index\n\n- [[knowledge/oom]]\n- [[work-logs/projects/demo]]\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "oom.md").write_text(
            "---\ntitle: OOM Guide\ntags: [oom, docker]\n---\n\n"
            "# OOM Guide\n\n## Worker Sizing\n\nLimit worker count to prevent Docker OOM killer.\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "projects" / "demo.md").write_text(
            "# Demo\n\n## Active State\n\n- **Status**: running\n\n<!-- LOG_TOP -->\n\n"
            "### 2026-12-20 09:00 - Init\n- **Change**: started demo\n",
            encoding="utf-8",
        )
        (self.vault / "private-vault" / "secret.md").write_text(
            "# Secret\n\nPRIVATE_MCP_CANARY\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_stdio_jsonrpc_full_roundtrip(self) -> None:
        messages: List[Dict[str, Any]] = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "vault_stats", "arguments": {}}},
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "append_worklog",
                    "arguments": {
                        "project": "demo",
                        "title": "Add redis cache",
                        "body": "- **Change**: added Redis LRU cache\n- **Gotcha**: normalize keys\n- **Verify**: 84% hit rate",
                        "state_add": ["- **Cache**: redis-lru"],
                        "agent": "mcp-tester",
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "search_memory", "arguments": {"query": "redis cache"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "search_chunks", "arguments": {"query": "worker docker oom"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "audit_vault", "arguments": {}},
            },
        ]

        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        env = dict(os.environ)
        env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["MD_RAG_EMBED_URL"] = ""

        stdin_payload = "\n".join(json.dumps(m) for m in messages) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "local_md_rag.mcp_server", "--vault", str(self.vault)],
            input=stdin_payload,
            text=True,
            capture_output=True,
            env=env,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")

        # Every single stdout line must be valid JSON (zero stdout pollution)
        out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(out_lines), 8, f"Expected 8 responses (no response for notification), got: {out_lines}")
        by_id = {}
        for ln in out_lines:
            parsed = json.loads(ln)
            by_id[parsed["id"]] = parsed

        # 1. initialize
        init_res = by_id[1]["result"]
        self.assertEqual(init_res["protocolVersion"], "2024-11-05")
        self.assertEqual(init_res["serverInfo"]["name"], "local-md-rag")

        # 2. ping
        self.assertEqual(by_id[2]["result"], {})

        # 3. tools/list
        tool_names = {t["name"] for t in by_id[3]["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {"search_memory", "search_chunks", "append_worklog", "audit_vault", "vault_stats"},
        )

        # 4. vault_stats
        stats_payload = json.loads(by_id[4]["result"]["content"][0]["text"])
        self.assertFalse(by_id[4]["result"]["isError"])
        self.assertEqual(stats_payload["secret_vault_count"], 0)
        self.assertEqual(stats_payload["total_notes"], 3)

        # 5. append_worklog
        append_payload = json.loads(by_id[5]["result"]["content"][0]["text"])
        self.assertTrue(append_payload["ok"])
        self.assertIn("Cache", (self.vault / "work-logs" / "projects" / "demo.md").read_text(encoding="utf-8"))

        # 6. search_memory
        mem_payload = json.loads(by_id[6]["result"]["content"][0]["text"])
        self.assertGreaterEqual(mem_payload["count"], 1)
        self.assertEqual(mem_payload["results"][0]["rel_path"], "work-logs/projects/demo.md")

        # 7. search_chunks
        chk_payload = json.loads(by_id[7]["result"]["content"][0]["text"])
        self.assertGreaterEqual(chk_payload["count"], 1)
        self.assertEqual(chk_payload["results"][0]["rel_path"], "knowledge/oom.md")
        self.assertTrue(chk_payload["results"][0]["line_range"].startswith("L"))

        # 8. audit_vault
        audit_payload = json.loads(by_id[8]["result"]["content"][0]["text"])
        self.assertTrue(audit_payload["is_healthy"], f"audit={audit_payload}")

    def test_limit_zero_clamped_and_utf8_reconfigure_safe(self) -> None:
        from io import StringIO
        from unittest import mock

        from local_md_rag import mcp_server

        (self.vault / "knowledge" / "extra.md").write_text(
            "---\ntitle: Worker Scaling\ntags: [worker, docker]\n---\n\n"
            "# Worker Scaling\n\n## Limits\n\nScale worker count safely under Docker.\n",
            encoding="utf-8",
        )
        db_path = self.vault / ".local-md-rag" / "index.db"

        # limit=0 must clamp to 1 (NOT fall back to 8)
        res_mem = mcp_server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "search_memory", "arguments": {"query": "worker docker", "limit": 0}},
            },
            vault_dir=self.vault,
            db_path=db_path,
        )
        mem_payload = json.loads(res_mem["result"]["content"][0]["text"])
        self.assertEqual(len(mem_payload["results"]), 1)

        res_chk = mcp_server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "search_chunks", "arguments": {"query": "worker docker", "limit": 0}},
            },
            vault_dir=self.vault,
            db_path=db_path,
        )
        chk_payload = json.loads(res_chk["result"]["content"][0]["text"])
        self.assertEqual(len(chk_payload["results"]), 1)

        # serve_stdio must handle redirected StringIO streams without crashing on reconfigure
        fake_in = StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
        fake_out = StringIO()
        with mock.patch.object(sys, "stdin", fake_in), mock.patch.object(sys, "stdout", fake_out):
            rc = mcp_server.serve_stdio(self.vault, db_path)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(fake_out.getvalue())["result"], {})


if __name__ == "__main__":
    unittest.main()
