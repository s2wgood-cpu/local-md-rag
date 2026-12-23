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

    def test_stdio_malformed_params_null_id_and_boundary_errors(self) -> None:
        outside = Path(self._tmp.name) / "existing_outside.md"
        outside_orig = "# Outside\n\nKEEP_INTACT\n"
        outside.write_text(outside_orig, encoding="utf-8")

        priv_readme = self.vault / "private-vault" / "README.md"
        priv_orig = "# Private\n\nKEEP_PRIVATE_INTACT\n"
        priv_readme.write_text(priv_orig, encoding="utf-8")

        messages: List[Dict[str, Any]] = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26"},
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": None, "method": "ping"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": []},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": "bad"},
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "search_memory", "arguments": "bad"},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "", "arguments": {}},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "append_worklog",
                    "arguments": {
                        "project": str(outside),
                        "title": "Escape",
                        "body": "- **Change**: blocked",
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "append_worklog",
                    "arguments": {
                        "project": "private-vault/README.md",
                        "title": "Private",
                        "body": "- **Change**: blocked",
                    },
                },
            },
            {"jsonrpc": "2.0", "id": 8, "method": "ping"},
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "vault_stats", "arguments": {}},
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

        out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        # 11 messages total: 1 true notification (no id) -> 10 responses (including id: None)
        self.assertEqual(len(out_lines), 10, f"out_lines={out_lines}")
        responses = [json.loads(ln) for ln in out_lines]
        by_id = {r["id"]: r for r in responses}

        # Echoed protocolVersion
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-03-26")

        # id: null is a Request and MUST receive response with id: None
        self.assertIn(None, by_id)
        self.assertEqual(by_id[None]["result"], {})

        # Malformed params / arguments / name return -32602
        for bad_id in (2, 3, 4, 5):
            self.assertIn("error", by_id[bad_id], f"Expected error for id={bad_id}")
            self.assertEqual(by_id[bad_id]["error"]["code"], -32602)

        # Boundary / private-dir append_worklog MUST return tool error (isError: True)
        self.assertTrue(by_id[6]["result"]["isError"])
        self.assertTrue(by_id[7]["result"]["isError"])
        self.assertEqual(outside.read_text(encoding="utf-8"), outside_orig)
        self.assertEqual(priv_readme.read_text(encoding="utf-8"), priv_orig)

        # Server stayed alive and handled subsequent valid requests
        self.assertEqual(by_id[8]["result"], {})
        stats_payload = json.loads(by_id[9]["result"]["content"][0]["text"])
        self.assertFalse(by_id[9]["result"]["isError"])
        self.assertEqual(stats_payload["secret_vault_count"], 0)

    def test_protocol_version_negotiation_and_optional_tool_args(self) -> None:
        from local_md_rag import mcp_server

        db_path = self.vault / ".local-md-rag" / "index.db"

        # Supported protocol versions are echoed; unknown falls back to 2024-11-05
        for client_ver, expected_ver in (
            ("2025-03-26", "2025-03-26"),
            ("2025-06-18", "2025-06-18"),
            ("9999-01-01", "2024-11-05"),
        ):
            with self.subTest(client_ver=client_ver):
                resp = mcp_server.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {"protocolVersion": client_ver},
                    },
                    vault_dir=self.vault,
                    db_path=db_path,
                )
                self.assertEqual(resp["result"]["protocolVersion"], expected_ver)

        # search_chunks forwards semantic: false cleanly
        from unittest import mock

        from local_md_rag import search as search_mod

        with mock.patch.object(search_mod, "search_vault", wraps=search_mod.search_vault) as spy:
            chk_resp = mcp_server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "search_chunks",
                        "arguments": {"query": "worker docker oom", "semantic": False},
                    },
                },
                vault_dir=self.vault,
                db_path=db_path,
            )
        chk_payload = json.loads(chk_resp["result"]["content"][0]["text"])
        self.assertFalse(chk_resp["result"]["isError"])
        self.assertIs(spy.call_args.kwargs.get("semantic"), False)
        self.assertEqual(chk_payload["semantic_status"], "fallback:disabled")

        # append_worklog forwards host cleanly
        app_resp = mcp_server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "append_worklog",
                    "arguments": {
                        "project": "demo",
                        "title": "Host forwarding check",
                        "body": "- **Change**: verified host label",
                        "agent": "mcp-bot",
                        "host": "build-box-01",
                    },
                },
            },
            vault_dir=self.vault,
            db_path=db_path,
        )
        self.assertFalse(app_resp["result"]["isError"])
        demo_txt = (self.vault / "work-logs" / "projects" / "demo.md").read_text(encoding="utf-8")
        self.assertIn("**[Host]**: build-box-01", demo_txt)

    def test_read_only_mode_hides_and_blocks_append_worklog(self) -> None:
        from unittest import mock

        from local_md_rag import mcp_server
        from local_md_rag import search as search_mod

        demo_path = self.vault / "work-logs" / "projects" / "demo.md"
        demo_orig = demo_path.read_text(encoding="utf-8")
        missing_db = self.vault / ".local-md-rag" / "readonly_missing.db"

        # tools/list omits append_worklog
        list_resp = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            vault_dir=self.vault,
            db_path=missing_db,
            read_only=True,
        )
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {"search_memory", "search_chunks", "audit_vault", "vault_stats"},
        )
        self.assertNotIn("append_worklog", tool_names)

        # tools/call for append_worklog rejected with isError: True and 0 bytes written
        app_resp = mcp_server.handle_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "append_worklog",
                    "arguments": {
                        "project": "demo",
                        "title": "Should not write",
                        "body": "- **Change**: blocked",
                    },
                },
            },
            vault_dir=self.vault,
            db_path=missing_db,
            read_only=True,
        )
        self.assertTrue(app_resp["result"]["isError"])
        err_text = app_resp["result"]["content"][0]["text"]
        self.assertIn("--read-only", err_text)
        self.assertEqual(demo_path.read_text(encoding="utf-8"), demo_orig)
        self.assertFalse(missing_db.exists())

        # vault_stats must NOT create DB in read_only mode
        stats_resp = mcp_server.handle_request(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "vault_stats", "arguments": {}}},
            vault_dir=self.vault,
            db_path=missing_db,
            read_only=True,
        )
        self.assertFalse(stats_resp["result"]["isError"])
        self.assertFalse(missing_db.exists())

        # search_memory and search_chunks forward read_only=True
        with mock.patch.object(search_mod, "search_vault", wraps=search_mod.search_vault) as spy:
            for tool_name in ("search_memory", "search_chunks"):
                resp = mcp_server.handle_request(
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {"name": tool_name, "arguments": {"query": "oom"}},
                    },
                    vault_dir=self.vault,
                    db_path=missing_db,
                    read_only=True,
                )
                self.assertFalse(resp["result"]["isError"])
                self.assertIs(spy.call_args.kwargs.get("read_only"), True)
        self.assertFalse(missing_db.exists())

        # Subprocess CLI --read-only integration check
        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        env = dict(os.environ)
        env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["MD_RAG_EMBED_URL"] = ""
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "append_worklog",
                    "arguments": {"project": "demo", "title": "CLI RO", "body": "blocked"},
                },
            },
        ]
        proc = subprocess.run(
            [sys.executable, "-m", "local_md_rag.mcp_server", "--vault", str(self.vault), "--read-only"],
            input="\n".join(json.dumps(m) for m in msgs) + "\n",
            text=True,
            capture_output=True,
            env=env,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
        by_id = {json.loads(ln)["id"]: json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()}
        self.assertNotIn("append_worklog", {t["name"] for t in by_id[1]["result"]["tools"]})
        self.assertTrue(by_id[2]["result"]["isError"])
        self.assertEqual(demo_path.read_text(encoding="utf-8"), demo_orig)


if __name__ == "__main__":
    unittest.main()
