"""Tests for Local Observatory HTTP server (`md-rag-ui`)."""

from __future__ import annotations

import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

from local_md_rag import search, web_ui


class _MockEmbedHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        payload = {
            "data": [
                {"index": 0, "embedding": [0.5, 0.5, 0.5, 0.5]},
            ]
        }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestWebUI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.vault = self.base / "vault"
        self.db_path = self.vault / ".local-md-rag" / "index.db"
        self.ui_dir = self.base / "ui_assets"
        self.ui_dir.mkdir(parents=True)
        (self.ui_dir / "index.html").write_text("<html><body>Observatory</body></html>", encoding="utf-8")
        (self.ui_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")
        (self.base / "secret.txt").write_text("outside", encoding="utf-8")

        (self.vault / "work-logs" / "projects").mkdir(parents=True)
        (self.vault / "work-logs" / "archive").mkdir(parents=True)
        (self.vault / "knowledge").mkdir(parents=True)
        (self.vault / "private-vault").mkdir(parents=True)

        (self.vault / "work-logs" / "00_INDEX.md").write_text(
            "# Index\n\n- [[knowledge/guide]]\n- [[work-logs/projects/api]]\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "guide.md").write_text(
            "---\n"
            "title: Postgres Tuning Guide\n"
            "updated: 2026-12-23\n"
            "status: active\n"
            "tags: [db, postgres]\n"
            "---\n\n"
            "# Postgres Tuning Guide\n\n"
            "## Active State\n\n"
            "- **Version**: PostgreSQL 16\n\n"
            "## Memory Configuration\n\n"
            "Set `shared_buffers` to 25% of RAM for optimal postgres throughput and predictable cache hits.\n\n"
            "## Padding Section\n\n"
            + ("Extra background documentation line for realistic token savings calculation.\n" * 20)
            + "\nSee [[work-logs/projects/api]].\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "projects" / "api.md").write_text(
            "---\n"
            "title: Sample API Work Log\n"
            "updated: 2026-12-23\n"
            "---\n\n"
            "# Sample API\n\n"
            "## Active State\n\n"
            "- **Deploy**: Green\n\n"
            "<!-- LOG_TOP -->\n\n"
            "### 2026-12-23 10:00 - Enable Connection Pooler\n"
            "- Added pgbouncer in transaction mode.\n\n"
            "### 2026-12-20 09:00 - Legacy Auth Patch\n"
            "- Superseded token rotation patch.\n",
            encoding="utf-8",
        )
        (self.vault / "private-vault" / "secret.md").write_text(
            "# Secret\n\nClassified payload.\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "bad_sym.md").symlink_to(
            self.vault / "private-vault" / "secret.md"
        )

        search.sync_index(self.vault, self.db_path, force=True, auto_sync_ttl=0.0)

        self.backend = web_ui.VaultUIBackend(
            self.vault,
            self.db_path,
            read_only=False,
        )
        self.server = web_ui.create_server(
            self.backend,
            host="127.0.0.1",
            port=0,
            ui_dir=self.ui_dir,
        )
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)
        self._tmp.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        port: Optional[int] = None,
    ) -> Tuple[int, Dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=5.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, data
        finally:
            conn.close()

    def _get_json(self, path: str, *, port: Optional[int] = None) -> Tuple[int, Dict[str, str], Dict[str, Any]]:
        status, headers, raw = self._request("GET", path, port=port)
        return status, headers, json.loads(raw.decode("utf-8"))

    def _post_json(
        self,
        path: str,
        payload: Dict[str, Any],
        *,
        headers: Optional[Dict[str, str]] = None,
        port: Optional[int] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        raw_body = json.dumps(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/json"}
        if headers is not None:
            req_headers.update(headers)
        status, _, raw = self._request("POST", path, body=raw_body, headers=req_headers, port=port)
        return status, json.loads(raw.decode("utf-8"))

    def test_static_and_api_endpoints(self) -> None:
        # Static root + asset + security headers
        st, hdrs, body = self._request("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"Observatory", body)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")

        st, _, body = self._request("GET", "/assets/app.js")
        self.assertEqual(st, 200)
        self.assertIn(b"console.log", body)

        st, _, _ = self._request("GET", "/assets/../secret.txt")
        self.assertEqual(st, 404)
        st, _, _ = self._request("GET", "/assets/secret.txt")
        self.assertEqual(st, 404)

        # /api/overview
        st, hdrs, data = self._get_json("/api/overview")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertTrue(data["ok"])
        self.assertEqual(data["app_label"], "local-md-rag")
        self.assertEqual(data["health"]["status"], "100% HEALTHY")
        self.assertEqual(data["stats"]["secret_vault_count"], 0)
        self.assertFalse(data["embed"]["configured"])

        # /api/graph
        st, _, g = self._get_json("/api/graph?include_archive=1&semantic_bridges=0")
        self.assertEqual(st, 200)
        self.assertTrue(g["ok"])
        node_ids = {n["id"] for n in g["nodes"]}
        self.assertIn("knowledge/guide.md", node_ids)
        self.assertNotIn("private-vault/secret.md", node_ids)
        self.assertNotIn("knowledge/bad_sym.md", node_ids)

        # /api/search with token_savings and zero query_log pollution
        st, _, s = self._get_json("/api/search?q=shared_buffers&chunks=1")
        self.assertEqual(st, 200)
        self.assertTrue(s["ok"])
        self.assertGreaterEqual(s["count"], 1)
        ts = s["token_savings"]
        self.assertGreater(ts["full_chars"], ts["returned_chars"])
        self.assertGreater(ts["saved_pct"], 0.0)
        self.assertEqual(ts["est_full_tokens"], int(round(ts["full_chars"] / 3.2)))

        conn = sqlite3.connect(str(self.db_path))
        try:
            log_cnt = conn.execute("SELECT COUNT(*) FROM query_log").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(log_cnt, 0)

        # /api/note
        st, _, note = self._get_json(f"/api/note?path={quote('knowledge/guide.md')}")
        self.assertEqual(st, 200)
        self.assertEqual(note["title"], "Postgres Tuning Guide")
        self.assertEqual(note["status"], "active")
        self.assertIn("postgres", note["tags"])
        self.assertEqual(note["active_state"], ["**Version**: PostgreSQL 16"])
        self.assertGreaterEqual(len(note["sections"]), 2)
        self.assertIn("work-logs/projects/api.md", note["outlinks"])
        self.assertIn("work-logs/00_INDEX.md", note["backlinks"])
        self.assertFalse(note["truncated"])

        # /api/worklogs
        st, _, wl = self._get_json("/api/worklogs")
        self.assertEqual(st, 200)
        self.assertEqual(len(wl["worklogs"]), 1)
        item = wl["worklogs"][0]
        self.assertEqual(item["slug"], "api")
        self.assertEqual(item["entry_count"], 2)
        self.assertEqual(item["max_bytes"], 18432)
        self.assertEqual(item["max_entries"], 8)
        self.assertFalse(item["needs_rotation"])
        self.assertEqual(len(item["entries"]), 2)

        # /api/audit
        st, _, aud = self._get_json("/api/audit")
        self.assertEqual(st, 200)
        self.assertTrue(aud["is_healthy"])
        self.assertEqual(aud["total_files"], 3)

        # /api/mcp-config
        st, _, mcp = self._get_json("/api/mcp-config")
        self.assertEqual(st, 200)
        for client in ("claude_desktop", "cursor", "windsurf", "claude_code", "antigravity"):
            self.assertIn(client, mcp)
            args = mcp[client]["mcpServers"]["local-md-rag"]["args"]
            self.assertIn(str(self.vault.resolve()), args)

    def test_security_and_csrf_guards(self) -> None:
        # Private & traversal note access -> 403
        for bad_path in (
            "private-vault/secret.md",
            "knowledge/bad_sym.md",
            "../../etc/passwd",
            "/etc/passwd",
        ):
            st, _, data = self._get_json(f"/api/note?path={quote(bad_path)}")
            self.assertEqual(st, 403, f"Expected 403 for {bad_path}, got {st}: {data}")

        # Missing note -> 404
        st, _, _ = self._get_json(f"/api/note?path={quote('knowledge/missing.md')}")
        self.assertEqual(st, 404)

        # POST without X-MD-RAG-UI: 1 -> 403
        st, _ = self._post_json("/api/sync", {"embed": False})
        self.assertEqual(st, 403)

        # POST with wrong Origin -> 403
        st, _ = self._post_json(
            "/api/sync",
            {"embed": False},
            headers={"X-MD-RAG-UI": "1", "Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403)

        # POST body > 128KB -> 413
        oversized = b'{"x":"' + (b"a" * (130 * 1024)) + b'"}'
        st, _, _ = self._request(
            "POST",
            "/api/sync",
            body=oversized,
            headers={"Content-Type": "application/json", "X-MD-RAG-UI": "1"},
        )
        self.assertEqual(st, 413)

        # POST with valid header + localhost Origin -> 200
        st, data = self._post_json(
            "/api/sync",
            {"embed": False},
            headers={"X-MD-RAG-UI": "1", "Origin": "http://127.0.0.1:8765"},
        )
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertIn("fts", data)

    def test_demote_worklog_moves_entry_to_prev(self) -> None:
        st, data = self._post_json(
            "/api/worklogs/demote",
            {"project": "api", "pattern": "Legacy Auth Patch"},
            headers={"X-MD-RAG-UI": "1"},
        )
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["demoted"], 1)
        self.assertEqual(data["project"], "api")

        master_txt = (self.vault / "work-logs" / "projects" / "api.md").read_text(encoding="utf-8")
        prev_txt = (self.vault / "work-logs" / "archive" / "api_prev.md").read_text(encoding="utf-8")
        self.assertNotIn("Legacy Auth Patch", master_txt)
        self.assertIn("Enable Connection Pooler", master_txt)
        self.assertIn("Legacy Auth Patch", prev_txt)

    def test_read_only_mode_blocks_mutations(self) -> None:
        ro_db = self.base / "missing_ro.db"
        ro_backend = web_ui.VaultUIBackend(self.vault, ro_db, read_only=True)
        ro_server = web_ui.create_server(ro_backend, host="127.0.0.1", port=0, ui_dir=self.ui_dir)
        ro_port = ro_server.server_address[1]
        t = threading.Thread(target=ro_server.serve_forever, daemon=True)
        t.start()
        try:
            st, _, ov = self._get_json("/api/overview", port=ro_port)
            self.assertEqual(st, 200)
            self.assertTrue(ov["read_only"])
            self.assertFalse(ro_db.exists())

            st, _, sr = self._get_json("/api/search?q=postgres", port=ro_port)
            self.assertEqual(st, 200)
            self.assertEqual(sr["count"], 0)
            self.assertFalse(ro_db.exists())

            st, _ = self._post_json(
                "/api/sync",
                {"embed": False},
                headers={"X-MD-RAG-UI": "1"},
                port=ro_port,
            )
            self.assertEqual(st, 403)

            st, _ = self._post_json(
                "/api/worklogs/demote",
                {"project": "api", "pattern": "Legacy Auth Patch"},
                headers={"X-MD-RAG-UI": "1"},
                port=ro_port,
            )
            self.assertEqual(st, 403)
        finally:
            ro_server.shutdown()
            ro_server.server_close()
            t.join(timeout=2.0)

    def test_embed_endpoint_probe(self) -> None:
        mock_srv = HTTPServer(("127.0.0.1", 0), _MockEmbedHandler)
        mock_port = mock_srv.server_address[1]
        t = threading.Thread(target=mock_srv.serve_forever, daemon=True)
        t.start()
        try:
            st, data = self._post_json(
                "/api/test-embed",
                {"url": f"http://127.0.0.1:{mock_port}", "model": "test-model"},
                headers={"X-MD-RAG-UI": "1"},
            )
            self.assertEqual(st, 200)
            self.assertTrue(data["ok"])
            self.assertEqual(data["dim"], 4)
            self.assertEqual(data["model"], "test-model")
            self.assertTrue(data["url"].endswith("/v1/embeddings"))
        finally:
            mock_srv.shutdown()
            mock_srv.server_close()
            t.join(timeout=2.0)

    def test_bundled_ui_assets_use_relative_subpath_urls(self) -> None:
        real_server = web_ui.create_server(
            self.backend,
            host="127.0.0.1",
            port=0,
            ui_dir=web_ui.UI_ASSETS_DIR,
        )
        real_port = real_server.server_address[1]
        t = threading.Thread(target=real_server.serve_forever, daemon=True)
        t.start()
        try:
            st, hdrs, body = self._request("GET", "/", port=real_port)
            self.assertEqual(st, 200)
            self.assertIn("text/html", hdrs.get("content-type", ""))
            html = body.decode("utf-8")
            self.assertIn("./assets/app.css", html)
            self.assertIn("./assets/graph.js", html)
            self.assertIn("./assets/app.js", html)

            expected_assets = (
                ("/assets/app.css", "text/css"),
                ("/assets/graph.js", "application/javascript"),
                ("/assets/app.js", "application/javascript"),
            )
            for asset_path, expected_ctype in expected_assets:
                st, hdrs, asset_body = self._request("GET", asset_path, port=real_port)
                self.assertEqual(st, 200, f"Expected 200 for {asset_path}")
                self.assertIn(expected_ctype, hdrs.get("content-type", ""))
                self.assertGreater(len(asset_body), 0)
        finally:
            real_server.shutdown()
            real_server.server_close()
            t.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
