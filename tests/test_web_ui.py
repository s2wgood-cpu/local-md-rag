"""Tests for Local Observatory HTTP server (`md-rag-ui`)."""

from __future__ import annotations

import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock
from urllib.parse import quote

from local_md_rag import config, search, web_ui


class _MockEmbedHandler(BaseHTTPRequestHandler):
    captured_auth: List[str] = []
    request_count: int = 0

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        type(self).request_count += 1
        type(self).captured_auth.append(self.headers.get("Authorization", ""))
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
        self.assertIn("clients", mcp)
        for client in ("claude_desktop", "cursor", "windsurf", "claude_code", "antigravity"):
            self.assertIn(client, mcp)
            args = mcp[client]["mcpServers"]["local-md-rag"]["args"]
            self.assertIn(str(self.vault.resolve()), args)
            self.assertIn(client, mcp["clients"])
            client_info = mcp["clients"][client]
            self.assertTrue(client_info["label"])
            self.assertTrue(client_info["config_path_hint"])
            self.assertEqual(
                client_info["json"]["mcpServers"]["local-md-rag"]["args"],
                args,
            )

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

        # POST body > 128KB -> 413 (handle early server close on large send across macOS/Windows)
        oversized = b'{"x":"' + (b"a" * (130 * 1024)) + b'"}'
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.putrequest("POST", "/api/sync")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("X-MD-RAG-UI", "1")
            conn.putheader("Content-Length", str(len(oversized)))
            conn.endheaders()
            try:
                conn.send(oversized)
            except (BrokenPipeError, ConnectionResetError):
                pass
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 413)
        finally:
            conn.close()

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

            st, embed_ro = self._post_json(
                "/api/test-embed",
                {"url": "http://127.0.0.1:11434"},
                headers={"X-MD-RAG-UI": "1"},
                port=ro_port,
            )
            self.assertEqual(st, 403)
            self.assertFalse(embed_ro["ok"])
            self.assertIn("read-only", embed_ro["error"].lower())
        finally:
            ro_server.shutdown()
            ro_server.server_close()
            t.join(timeout=2.0)

    def test_auth_token_and_security_headers_and_non_loopback_warning(self) -> None:
        tok_backend = web_ui.VaultUIBackend(
            self.vault,
            self.db_path,
            read_only=False,
            auth_token="secret-xyz",
        )
        tok_srv = web_ui.create_server(tok_backend, host="127.0.0.1", port=0, ui_dir=self.ui_dir)
        tok_port = tok_srv.server_address[1]
        t = threading.Thread(target=tok_srv.serve_forever, daemon=True)
        t.start()
        try:
            # Static UI stays accessible and carries full security headers
            st, root_hdrs, _ = self._request("GET", "/", port=tok_port)
            self.assertEqual(st, 200)
            for h_name in (
                "x-content-type-options",
                "referrer-policy",
                "x-frame-options",
                "content-security-policy",
            ):
                self.assertIn(h_name, root_hdrs, f"Missing {h_name} on /")
            self.assertEqual(root_hdrs["x-content-type-options"], "nosniff")
            self.assertEqual(root_hdrs["referrer-policy"], "no-referrer")
            self.assertEqual(root_hdrs["x-frame-options"], "DENY")
            self.assertIn("frame-ancestors 'none'", root_hdrs["content-security-policy"])
            self.assertIn("default-src 'self'", root_hdrs["content-security-policy"])

            # Unauthenticated /api/* rejected with 401 + WWW-Authenticate: Bearer
            for api_path in ("/api/overview", "/api/stats"):
                st, hdrs, raw = self._request("GET", api_path, port=tok_port)
                self.assertEqual(st, 401, f"Expected 401 for unauthenticated {api_path}")
                self.assertEqual(hdrs.get("www-authenticate"), "Bearer")
                self.assertIn("Unauthorized", json.loads(raw.decode("utf-8"))["error"])

            # Wrong token rejected with 401
            st, _, _ = self._request(
                "GET",
                "/api/overview",
                headers={"Authorization": "Bearer wrong-token"},
                port=tok_port,
            )
            self.assertEqual(st, 401)
            st, _, _ = self._request(
                "GET",
                "/api/overview",
                headers={"X-MD-RAG-Token": "wrong-token"},
                port=tok_port,
            )
            self.assertEqual(st, 401)

            # Unauthenticated POST /api/* rejected with 401
            st, _ = self._post_json(
                "/api/sync",
                {"embed": False},
                headers={"X-MD-RAG-UI": "1"},
                port=tok_port,
            )
            self.assertEqual(st, 401)

            # Valid Bearer token accepted with 200 and security headers present
            st, api_hdrs, raw = self._request(
                "GET",
                "/api/overview",
                headers={"Authorization": "Bearer secret-xyz"},
                port=tok_port,
            )
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])
            for h_name in (
                "x-content-type-options",
                "referrer-policy",
                "x-frame-options",
                "content-security-policy",
            ):
                self.assertIn(h_name, api_hdrs, f"Missing {h_name} on /api/overview")

            # Valid X-MD-RAG-Token header accepted with 200
            st, _, raw = self._request(
                "GET",
                "/api/overview",
                headers={"X-MD-RAG-Token": "secret-xyz"},
                port=tok_port,
            )
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])
        finally:
            tok_srv.shutdown()
            tok_srv.server_close()
            t.join(timeout=2.0)

        # Binding non-loopback host without --token prints warning to stderr
        import io

        fake_srv = mock.MagicMock()
        fake_srv.server_address = ("0.0.0.0", 8765)
        fake_srv.serve_forever.side_effect = KeyboardInterrupt
        stderr_buf = io.StringIO()
        with (
            mock.patch.object(web_ui, "create_server", return_value=fake_srv),
            mock.patch.object(web_ui.sys, "stderr", stderr_buf),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("MD_RAG_UI_TOKEN", None)
            rc = web_ui.main(["--vault", str(self.vault), "--host", "0.0.0.0", "--port", "0", "--no-open"])
        self.assertEqual(rc, 0)
        self.assertIn("WARNING", stderr_buf.getvalue())
        self.assertIn("--token", stderr_buf.getvalue())

        # Binding non-loopback host WITH --token suppresses warning
        stderr_ok = io.StringIO()
        with (
            mock.patch.object(web_ui, "create_server", return_value=fake_srv),
            mock.patch.object(web_ui.sys, "stderr", stderr_ok),
        ):
            rc = web_ui.main(
                ["--vault", str(self.vault), "--host", "0.0.0.0", "--port", "0", "--token", "s3cr3t", "--no-open"]
            )
        self.assertEqual(rc, 0)
        self.assertNotIn("WARNING", stderr_ok.getvalue())

    def test_embed_endpoint_probe(self) -> None:
        _MockEmbedHandler.captured_auth = []
        _MockEmbedHandler.request_count = 0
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

            # Reject non-http(s) schemes with zero network requests
            prev_count = _MockEmbedHandler.request_count
            for bad_url in ("file:///etc/passwd", "ftp://example.com/v1", "gopher://127.0.0.1:6379/"):
                st_bad, bad_data = self._post_json(
                    "/api/test-embed",
                    {"url": bad_url},
                    headers={"X-MD-RAG-UI": "1"},
                )
                self.assertEqual(st_bad, 200)
                self.assertFalse(bad_data["ok"])
                self.assertIn("http/https", bad_data["error"])
            self.assertEqual(_MockEmbedHandler.request_count, prev_count)

            # Untrusted external URL must NOT receive MD_RAG_EMBED_API_KEY
            _MockEmbedHandler.captured_auth = []
            with mock.patch.dict(os.environ, {"MD_RAG_EMBED_API_KEY": "super-secret-api-key"}, clear=False):
                os.environ.pop("MD_RAG_EMBED_URL", None)
                os.environ.pop("MD_RAG_EMBED_URLS", None)
                with mock.patch.object(config, "is_loopback_url", return_value=False):
                    st_ext, ext_data = self._post_json(
                        "/api/test-embed",
                        {"url": f"http://127.0.0.1:{mock_port}"},
                        headers={"X-MD-RAG-UI": "1"},
                    )
            self.assertEqual(st_ext, 200)
            self.assertTrue(ext_data["ok"])
            self.assertEqual(_MockEmbedHandler.captured_auth, [""])
        finally:
            mock_srv.shutdown()
            mock_srv.server_close()
            t.join(timeout=2.0)

    def test_note_md_only_and_host_rebinding_and_demote_scope(self) -> None:
        (self.vault / ".env").write_text("SECRET=1\n", encoding="utf-8")
        (self.vault / ".md-rag.json").write_text('{"embed_url":"http://127.0.0.1:11434"}', encoding="utf-8")
        (self.vault / "knowledge" / "note.md").write_text("# Note\n\n### 2026-12-23 - Keep\n", encoding="utf-8")

        for non_md in (".env", ".md-rag.json", "missing.env"):
            st, _, _ = self._get_json(f"/api/note?path={quote(non_md)}")
            self.assertEqual(st, 403, f"Expected 403 for {non_md}")

        # Host header DNS rebinding protection on GET and POST
        st, _, _ = self._request("GET", "/api/overview", headers={"Host": "evil.example"})
        self.assertEqual(st, 403)
        st, _, _ = self._request(
            "POST",
            "/api/sync",
            body=b"{}",
            headers={"Host": "evil.example:8765", "Content-Type": "application/json", "X-MD-RAG-UI": "1"},
        )
        self.assertEqual(st, 403)
        for ok_host in ("localhost:8765", "[::1]:8765", "127.0.0.1:8765"):
            st_ok, _, _ = self._request("GET", "/api/overview", headers={"Host": ok_host})
            self.assertEqual(st_ok, 200, f"Expected 200 for Host={ok_host}")

        # demote_worklog must reject files outside worklog projects dir
        st, data = self._post_json(
            "/api/worklogs/demote",
            {"project": "knowledge/note.md", "pattern": "Keep"},
            headers={"X-MD-RAG-UI": "1"},
        )
        self.assertEqual(st, 403)
        self.assertFalse(data["ok"])

        # Internal 500 errors must mask exception details
        with mock.patch.object(self.backend, "get_audit", side_effect=RuntimeError("/secret/internal/path boom")):
            st500, _, raw500 = self._request("GET", "/api/audit")
        self.assertEqual(st500, 500)
        body500 = json.loads(raw500.decode("utf-8"))
        self.assertEqual(body500, {"ok": False, "error": "Internal server error"})

    def test_private_dir_full_propagation_and_read_only_empty_db_purity(self) -> None:
        secret_dir = self.vault / "custom_secret"
        secret_dir.mkdir()
        (secret_dir / "secret.md").write_text("# Secret\n\nCANARY_UI_CUSTOM_DIR\n", encoding="utf-8")

        priv_db = self.base / "priv_ui.db"
        priv_backend = web_ui.VaultUIBackend(
            self.vault,
            priv_db,
            private_dirs=["custom_secret"],
            read_only=False,
        )
        priv_srv = web_ui.create_server(priv_backend, host="127.0.0.1", port=0, ui_dir=self.ui_dir)
        priv_port = priv_srv.server_address[1]
        t = threading.Thread(target=priv_srv.serve_forever, daemon=True)
        t.start()
        try:
            st, _, ov = self._get_json("/api/overview", port=priv_port)
            self.assertEqual(st, 200)
            self.assertEqual(ov["stats"]["total_notes"], 3)

            conn = sqlite3.connect(str(priv_db))
            try:
                rows = [r[0] for r in conn.execute("SELECT rel_path FROM notes_meta").fetchall()]
            finally:
                conn.close()
            self.assertFalse(any("custom_secret" in rp for rp in rows))

            st, _, sr = self._get_json("/api/search?q=CANARY_UI_CUSTOM_DIR", port=priv_port)
            self.assertEqual(st, 200)
            self.assertEqual(sr["count"], 0)

            st, _, g = self._get_json("/api/graph?include_archive=1&semantic_bridges=0", port=priv_port)
            self.assertEqual(st, 200)
            self.assertFalse(any("custom_secret" in n["id"] for n in g["nodes"]))

            st, _, aud = self._get_json("/api/audit", port=priv_port)
            self.assertEqual(st, 200)
            self.assertEqual(aud["total_files"], 3)
        finally:
            priv_srv.shutdown()
            priv_srv.server_close()
            t.join(timeout=2.0)

        # --read-only on existing empty DB must NOT touch mtime or create tables/WAL
        empty_db = self.base / "existing_empty.db"
        sqlite3.connect(str(empty_db)).close()
        mtime_before = empty_db.stat().st_mtime_ns
        ro_backend = web_ui.VaultUIBackend(self.vault, empty_db, read_only=True)
        ro_srv = web_ui.create_server(ro_backend, host="127.0.0.1", port=0, ui_dir=self.ui_dir)
        ro_port = ro_srv.server_address[1]
        t_ro = threading.Thread(target=ro_srv.serve_forever, daemon=True)
        t_ro.start()
        try:
            st1, _, ov1 = self._get_json("/api/overview", port=ro_port)
            self.assertEqual(st1, 200)
            self.assertEqual(ov1["stats"]["total_notes"], 0)
            st2, _, sr2 = self._get_json("/api/search?q=postgres", port=ro_port)
            self.assertEqual(st2, 200)
            self.assertEqual(sr2["count"], 0)
        finally:
            ro_srv.shutdown()
            ro_srv.server_close()
            t_ro.join(timeout=2.0)

        self.assertEqual(empty_db.stat().st_mtime_ns, mtime_before)
        self.assertFalse(Path(f"{empty_db}-wal").exists())
        self.assertFalse(Path(f"{empty_db}-shm").exists())
        conn = sqlite3.connect(str(empty_db))
        try:
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        finally:
            conn.close()
        self.assertEqual(tables, [])

    def test_get_note_link_cache_and_invalidation(self) -> None:
        with mock.patch("local_md_rag.graph.build_vault_graph", wraps=web_ui.graph.build_vault_graph) as spy:
            self.backend.get_note("knowledge/guide.md")
            self.backend.get_note("work-logs/projects/api.md")
            self.assertEqual(spy.call_count, 1)
            self.backend.trigger_sync(embed=False)
            self.backend.get_note("knowledge/guide.md")
            self.assertEqual(spy.call_count, 2)

    def test_bundled_ui_assets_use_relative_subpath_urls(self) -> None:
        class _ScriptInspector(HTMLParser):
            def __init__(self) -> None:
                super().__init__()
                self.scripts: List[Dict[str, Optional[str]]] = []
                self.inline_bodies: List[str] = []
                self._in_script = False

            def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
                if tag.lower() == "script":
                    attr_map = {k.lower(): v for k, v in attrs}
                    self.scripts.append(attr_map)
                    self._in_script = True

            def handle_endtag(self, tag: str) -> None:
                if tag.lower() == "script":
                    self._in_script = False

            def handle_data(self, data: str) -> None:
                if self._in_script and data.strip():
                    self.inline_bodies.append(data)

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
            self.assertIn("script-src 'self'", hdrs.get("content-security-policy", ""))
            html = body.decode("utf-8")
            self.assertIn("./assets/theme-init.js", html)
            self.assertIn("./assets/app.css", html)
            self.assertIn("./assets/graph.js", html)
            self.assertIn("./assets/app.js", html)

            parser = _ScriptInspector()
            parser.feed(html)
            self.assertGreaterEqual(len(parser.scripts), 3)
            for script_attrs in parser.scripts:
                src = (script_attrs.get("src") or "").strip()
                self.assertTrue(src, f"Found inline <script> without src attribute: {script_attrs}")
            self.assertEqual(parser.inline_bodies, [], "Found inline <script> body in bundled index.html")

            expected_assets = (
                ("/assets/theme-init.js", "application/javascript"),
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

    def test_allowed_asset_names_include_modules(self) -> None:
        for name in ("graph-math.js", "graph-layout.js", "graph-render.js", "app-api.js"):
            self.assertIn(name, web_ui.ALLOWED_ASSET_NAMES)

    def test_embed_endpoint_rejects_metadata(self) -> None:
        res = self.backend.test_embed_endpoint("http://169.254.169.254/latest/meta-data")
        self.assertFalse(res["ok"])

    def _spawn(self, **kw: Any) -> Tuple[Any, threading.Thread]:
        srv = web_ui.create_server(
            self.backend, host="127.0.0.1", port=0, ui_dir=self.ui_dir, **kw
        )
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, t

    def test_rate_limit_429(self) -> None:
        srv, t = self._spawn(rate_limit_per_min=60, rate_limit_burst=3)
        try:
            port = srv.server_address[1]
            codes = []
            hdrs: Dict[str, str] = {}
            for _ in range(5):
                st, hdrs, _ = self._request("GET", "/api/health", port=port)
                codes.append(st)
            self.assertIn(429, codes)
            self.assertNotEqual(codes[0], 429)
            st, hdrs, _ = self._request("GET", "/api/health", port=port)
            self.assertEqual(st, 429)
            self.assertIn("retry-after", hdrs)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2.0)

    def test_concurrency_503(self) -> None:
        srv, t = self._spawn(max_concurrent_requests=1)
        try:
            port = srv.server_address[1]
            self.assertTrue(srv._conc_sem.acquire(blocking=False))
            st, _, body = self._request("GET", "/api/health", port=port)
            self.assertEqual(st, 503)
            self.assertFalse(json.loads(body)["ok"])
            srv._conc_sem.release()
            st, _, _ = self._request("GET", "/", port=port)
            self.assertEqual(st, 200)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2.0)

    def test_frontend_es_modules_browser_vm_no_global_reference_error(self) -> None:
        import shutil
        import subprocess

        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        ui_dir = Path(web_ui.UI_ASSETS_DIR).resolve()
        # Simulate browser ES module environment WITHOUT Node's `global` variable
        script = r"""
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const uiDir = process.argv[1];
function makeCtx() {
  const ctx2d = new Proxy({
    fillStyle: "",
    strokeStyle: "",
    lineWidth: 1,
    font: "",
    globalAlpha: 1,
    textAlign: "",
    textBaseline: "",
    measureText: () => ({ width: 20 }),
    createRadialGradient: () => ({ addColorStop(){} }),
  }, { get(t, k) { return k in t ? t[k] : () => {}; } });
  return { clientWidth: 800, clientHeight: 600, width: 800, height: 600, getContext: () => ctx2d, addEventListener(){}, removeEventListener(){}, style: {}, dataset: {}, parentElement: { clientWidth: 800, clientHeight: 600 } };
}
const win = {
  devicePixelRatio: 1,
  innerWidth: 800,
  innerHeight: 600,
  performance: { now: () => 42 },
  matchMedia: () => ({ matches: false }),
  addEventListener(){},
  removeEventListener(){},
  ResizeObserver: class { observe(){} disconnect(){} },
  requestAnimationFrame: () => 1,
  cancelAnimationFrame(){},
};
const ctx = vm.createContext({
  window: win,
  globalThis: win,
  document: { getElementById: () => null, createElement: () => makeCtx() },
  performance: win.performance,
  Math, Number, String, Array, Object, Set, Map, Date, JSON, Error, RegExp, console,
  setTimeout, clearTimeout, requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
});
ctx.globalThis = ctx;
const cache = new Map();
async function load(modPath) {
  if (cache.has(modPath)) return cache.get(modPath);
  const code = fs.readFileSync(modPath, "utf8");
  const mod = new vm.SourceTextModule(code, { context: ctx, identifier: modPath });
  cache.set(modPath, mod);
  await mod.link(async (spec, ref) => load(path.resolve(path.dirname(ref.identifier), spec)));
  await mod.evaluate();
  return mod;
}
await load(path.join(uiDir, "graph.js"));
const GraphCls = ctx.window.ObservatoryGraph;
if (typeof GraphCls !== "function" || ctx.window.VaultGraph !== GraphCls) {
  throw new Error("Missing ObservatoryGraph/VaultGraph export");
}
const g = new GraphCls(makeCtx(), {});
g.loadData({ nodes: [{ id: "a", label: "A", tier: "active_core", category: "docs", degree: 1, x: 1, y: 2, z: 0 }], edges: [], categories: ["docs"] });
g.setProjection("2d");
g.resetCamera();
g.fitView(true);
g.destroy();
"""
        proc = subprocess.run(
            [node, "--experimental-vm-modules", "--input-type=module", "-e", script, str(ui_dir)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Browser VM failed: {proc.stderr}\n{proc.stdout}")


if __name__ == "__main__":
    unittest.main()
