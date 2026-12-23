"""Tests for optional OpenAI-compatible hybrid vector search with local mock HTTP server."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

from local_md_rag import config, search, semantic


def _deterministic_vec(text: str) -> List[float]:
    """Produce a 6D deterministic unit vector aligned with universal domain keywords."""
    low = text.lower()
    buckets = [
        # 0: infra
        ("server", "linux", "docker", "kubernetes", "ssh", "networking", "storage", "cpu", "ram", "hardware", "deployment", "인프라", "서버"),
        # 1: dev
        ("software", "programming", "code", "api", "backend", "frontend", "database", "python", "automation", "cli", "testing", "mcp", "개발", "자동화"),
        # 2: incident
        ("incident", "outage", "troubleshoot", "error", "exception", "bug", "crash", "oom", "memory leak", "out of memory", "timeout", "latency", "recovery", "장애", "오류", "에러", "버그", "sigkill", "137"),
        # 3: docs
        ("documentation", "guide", "specification", "architecture", "rules", "policy", "onboarding", "runbook", "checklist", "readme", "문서", "가이드", "규칙"),
        # 4: product
        ("product", "growth", "marketing", "content", "seo", "analytics", "pricing", "launch", "roadmap", "blog", "프로덕트", "마케팅", "블로그"),
        # 5: research
        ("research", "notes", "analysis", "benchmark", "evaluation", "experiment", "study", "paper", "comparison", "prototype", "리서치", "분석", "연구"),
    ]
    vec = [0.05] * 6
    for idx, kws in enumerate(buckets):
        for kw in kws:
            if kw in low:
                vec[idx] += 1.0
    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec]


class _MockEmbedState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: List[Dict[str, Any]] = []
        self.delay_s: float = 0.0
        self.fail_long_once: bool = False
        self.failed_once: bool = False

    def reset(self) -> None:
        with self.lock:
            self.requests.clear()
            self.delay_s = 0.0
            self.fail_long_once = False
            self.failed_once = False


def _start_mock_server(state: _MockEmbedState) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            payload = json.loads(raw)
            with state.lock:
                state.requests.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization", ""),
                        "payload": payload,
                    }
                )
                delay = state.delay_s
                should_fail_long = state.fail_long_once and not state.failed_once
                inp = payload.get("input", "")
                if should_fail_long and isinstance(inp, str) and len(inp) > 220:
                    state.failed_once = True
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b'{"error":"context length exceeded"}')
                    return

            if delay > 0:
                time.sleep(delay)

            inputs = inp if isinstance(inp, list) else [inp]
            data = [
                {"index": i, "embedding": _deterministic_vec(str(txt))}
                for i, txt in enumerate(inputs)
            ]
            body = json.dumps({"data": data}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class TestSemanticEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.state = _MockEmbedState()
        cls.server = _start_mock_server(cls.state)
        port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{port}"
        cls.v1_url = f"http://127.0.0.1:{port}/v1"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        self.state.reset()
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.db = Path(self._tmp.name) / "index.db"
        (self.vault / "knowledge").mkdir(parents=True)
        (self.vault / "knowledge" / "incident-oom.md").write_text(
            "---\n"
            "title: Outage Recovery Runbook\n"
            "tags: [incident, crash]\n"
            "updated: 2026-12-20\n"
            "---\n\n"
            "# Outage Recovery\n\n"
            "## Kernel Crash Diagnosis\n\n"
            "When a service hits exit code 137 or SIGKILL due to memory leak or crash, inspect outage logs immediately.\n\n"
            "```bash\n"
            "## fake heading inside code fence\n"
            "dmesg | grep -i sigkill\n"
            "```\n\n"
            "### Recovery Step\n\n"
            "Restart after fixing the bug and verifying latency recovery.\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "product-seo.md").write_text(
            "---\n"
            "title: Content SEO Strategy\n"
            "tags: [product, seo, blog]\n"
            "updated: 2026-12-19\n"
            "---\n\n"
            "# Content SEO Strategy\n\n"
            "## Launch Roadmap\n\n"
            "Improve blog content marketing, pricing analytics, and user growth roadmap for product launch.\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_url_normalization_no_duplicate_v1(self) -> None:
        self.assertEqual(config.normalize_embed_endpoint("http://localhost:18082"), "http://localhost:18082/v1/embeddings")
        self.assertEqual(config.normalize_embed_endpoint("http://localhost:11434/v1"), "http://localhost:11434/v1/embeddings")
        self.assertEqual(config.normalize_embed_endpoint("http://localhost:11434/v1/"), "http://localhost:11434/v1/embeddings")
        self.assertEqual(
            config.normalize_embed_endpoint("http://localhost:11434/v1/embeddings"),
            "http://localhost:11434/v1/embeddings",
        )
        self.assertEqual(config.normalize_embed_endpoint("https://api.openai.com/v1"), "https://api.openai.com/v1/embeddings")

    def test_prompt_styles_and_auth_model_payload(self) -> None:
        self.assertEqual(semantic.format_query_prompt("hello", style="plain"), "hello")
        self.assertEqual(semantic.format_query_prompt("hello", style="embeddinggemma"), "task: search result | query: hello")
        self.assertEqual(semantic.format_query_prompt("hello", style="e5"), "query: hello")
        self.assertTrue(semantic.format_document_prompt("Title", "Body text", style="embeddinggemma").startswith("title: Title | text: "))
        self.assertTrue(semantic.format_document_prompt("Title", "Body text", style="e5").startswith("passage: "))

        with mock.patch.dict(
            os.environ,
            {
                "MD_RAG_EMBED_URL": self.v1_url,
                "MD_RAG_EMBED_API_KEY": "test-bearer-123",
                "MD_RAG_EMBED_MODEL": "nomic-embed-text",
                "MD_RAG_EMBED_PROMPT_STYLE": "e5",
            },
        ):
            vec, used = semantic.embed_query_fast("crash bug")
            self.assertIsNotNone(vec)
            self.assertEqual(used, f"{self.v1_url}/embeddings")
            req = self.state.requests[-1]
            self.assertEqual(req["path"], "/v1/embeddings")
            self.assertEqual(req["auth"], "Bearer test-bearer-123")
            self.assertEqual(req["payload"]["model"], "nomic-embed-text")
            self.assertEqual(req["payload"]["input"], "query: crash bug")

    def test_chunking_line_accuracy_and_code_fence_ignore(self) -> None:
        raw = (self.vault / "knowledge" / "incident-oom.md").read_text(encoding="utf-8")
        chunks = semantic.chunk_markdown_sections(raw, title="Outage Recovery Runbook")
        headings = [c["heading"] for c in chunks]
        self.assertIn("Kernel Crash Diagnosis", headings)
        self.assertIn("Kernel Crash Diagnosis > Recovery Step", headings)
        self.assertFalse(any("fake heading" in h for h in headings))

        lines = raw.splitlines()
        diag = next(c for c in chunks if c["heading"] == "Kernel Crash Diagnosis")
        self.assertEqual(lines[diag["line_start"] - 1], "## Kernel Crash Diagnosis")
        self.assertGreaterEqual(diag["line_end"], diag["line_start"])

    def test_float16_roundtrip_and_shrink_retry(self) -> None:
        orig = [1.0, 2.0, -3.0, 0.5]
        blob = semantic.pack_f16(orig)
        self.assertEqual(len(blob), 8)  # 4 * 2 bytes
        unpacked = semantic.unpack_f16(blob, 4)
        norm_orig = semantic.l2_normalize(orig)
        self.assertAlmostEqual(semantic.dot_product(norm_orig, unpacked), 1.0, places=3)

        self.state.fail_long_once = True
        vecs = semantic._post_embeddings(self.base_url, "crash " + ("x" * 300), timeout_s=2.0)
        self.assertEqual(len(vecs), 1)
        self.assertGreaterEqual(len(self.state.requests), 2)

    def test_incremental_hash_skip_and_reindex_preservation(self) -> None:
        env = {"MD_RAG_EMBED_URL": self.base_url, "MD_RAG_EMBED_PROMPT_STYLE": "plain"}
        with mock.patch.dict(os.environ, env):
            r1 = semantic.sync_embeddings(self.vault, self.db, batch_size=2)
            self.assertTrue(r1["ok"])
            self.assertGreater(r1["chunks_embedded"], 0)

            r2 = semantic.sync_embeddings(self.vault, self.db, batch_size=2)
            self.assertEqual(r2["chunks_embedded"], 0)
            self.assertEqual(r2["notes_skipped"], 2)

            # Force FTS5 reindex must preserve chunk_embeddings
            search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
            stats = search.get_index_stats(self.db, vault_dir=self.vault)
            self.assertEqual(stats["total_chunks"], r1["chunks_embedded"])

    def test_auto_rescue_vs_zero_http_on_strong_fts_and_strict_category(self) -> None:
        # Add realistic corpus size so SQLite BM25 IDF separates exact matches (>=28) from weak hits (<28)
        for i in range(20):
            (self.vault / "knowledge" / f"filler-{i:02d}.md").write_text(
                f"# Filler Note {i}\n\nUnrelated gardening and cooking notes entry {i}.\n",
                encoding="utf-8",
            )
        env = {"MD_RAG_EMBED_URL": self.base_url, "MD_RAG_EMBED_PROMPT_STYLE": "plain"}
        with mock.patch.dict(os.environ, env):
            semantic.sync_embeddings(
                self.vault,
                self.db,
                batch_size=2,
                rel_paths=["knowledge/incident-oom.md", "knowledge/product-seo.md"],
            )

            # Strong FTS5 hit (>= 28.0): must make 0 HTTP calls
            self.state.reset()
            strong = search.search_vault(
                "Outage Recovery Runbook Kernel Crash Diagnosis",
                vault_dir=self.vault,
                db_path=self.db,
                log_query=False,
            )
            self.assertGreaterEqual(strong["results"][0]["score"], 28.0)
            self.assertEqual(strong["semantic_status"], "skipped_fts_strong")
            self.assertEqual(len(self.state.requests), 0)

            # Weak/zero FTS5 hit (< 28.0): must auto-rescue via HTTP
            self.state.reset()
            weak = search.search_vault(
                "nonexistenttoken troubleshooting outage",
                vault_dir=self.vault,
                db_path=self.db,
                log_query=False,
            )
            self.assertTrue(weak["semantic_status"].startswith("rescue:"))
            self.assertGreater(len(self.state.requests), 0)
            self.assertGreaterEqual(weak["count"], 1)

            # Strict --category-only filter: 0 foreign category leaks
            filtered = search.search_vault(
                "roadmap seo launch crash",
                vault_dir=self.vault,
                db_path=self.db,
                category="incident",
                category_only=True,
                chunks=True,
                log_query=False,
            )
            self.assertGreaterEqual(filtered["count"], 1)
            for item in filtered["results"]:
                self.assertEqual(item["top_category"], "incident")

    def test_offline_timeout_fallback(self) -> None:
        env = {"MD_RAG_EMBED_URL": self.base_url}
        with mock.patch.dict(os.environ, env):
            semantic.sync_embeddings(self.vault, self.db, batch_size=2)
            self.state.reset()
            self.state.delay_s = 0.5
            res = search.search_vault(
                "crash sigkill",
                vault_dir=self.vault,
                db_path=self.db,
                semantic=True,
                embed_timeout_ms=60,
                log_query=False,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["semantic_status"].startswith("fallback:"))
            self.assertGreaterEqual(res["count"], 1)

    def test_low_coverage_keyword_stuffed_triggers_rescue(self) -> None:
        # Keyword-stuffed doc repeats only 2 common tokens ("server", "ram") 40 times
        stuffed_body = ("server ram price list catalog entry. " * 40).strip()
        (self.vault / "rules").mkdir(parents=True, exist_ok=True)
        (self.vault / "rules" / "server-price.md").write_text(
            "---\n"
            "title: Server RAM Price List\n"
            "aliases: [server, ram, server ram]\n"
            "tags: [server, ram]\n"
            "summary: server ram hardware pricing\n"
            "updated: 2026-12-22\n"
            "---\n\n"
            "# Server RAM Price List\n\n"
            f"## Catalog\n\n{stuffed_body}\n",
            encoding="utf-8",
        )
        # True semantic target aligns with infra+docs axes while using paraphrased words
        (self.vault / "knowledge" / "tab-cleanup.md").write_text(
            "---\n"
            "title: Workstation Tab Cleanup Runbook\n"
            "updated: 2026-12-22\n"
            "---\n\n"
            "# Workstation Tab Cleanup Runbook\n\n"
            "## Idle Process Cleanup Guideline\n\n"
            "Linux hardware deployment documentation guide checklist and readme "
            "for closing idle tabs after automated jobs.\n",
            encoding="utf-8",
        )
        for i in range(420):
            (self.vault / "knowledge" / f"filler-topic-{i:02d}.md").write_text(
                f"# Filler Topic {i}\n\nUnrelated gardening, cooking, and travel diary entry {i}.\n",
                encoding="utf-8",
            )

        env = {"MD_RAG_EMBED_URL": self.base_url, "MD_RAG_EMBED_PROMPT_STYLE": "plain"}
        with mock.patch.dict(os.environ, env):
            semantic.sync_embeddings(
                self.vault,
                self.db,
                batch_size=2,
                rel_paths=["rules/server-price.md", "knowledge/tab-cleanup.md"],
            )

            trap_query = "server ram browser shutdown rules policy onboarding"

            # Confirm the trap actually triggers high-BM25 (>=28) false positive in pure FTS5
            fts_only = search.search_vault(
                trap_query,
                vault_dir=self.vault,
                db_path=self.db,
                semantic=False,
                log_query=False,
            )
            self.assertEqual(fts_only["results"][0]["rel_path"], "rules/server-price.md")
            self.assertGreaterEqual(fts_only["results"][0]["score"], 28.0)
            for item in fts_only["results"]:
                self.assertFalse(any(k.startswith("_") for k in item))

            # AUTO mode must trigger low-coverage rescue and rank true policy doc #1
            self.state.reset()
            rescued = search.search_vault(
                trap_query,
                vault_dir=self.vault,
                db_path=self.db,
                semantic=None,
                log_query=False,
            )
            self.assertGreater(len(self.state.requests), 0)
            self.assertTrue(
                rescued["semantic_status"].startswith("rescue_low_cov:"),
                f"unexpected semantic_status: {rescued['semantic_status']}",
            )
            self.assertEqual(rescued["results"][0]["rel_path"], "knowledge/tab-cleanup.md")
            for item in rescued["results"]:
                self.assertFalse(any(k.startswith("_") for k in item))

            # Strong short high-coverage exact query must still make 0 HTTP calls
            self.state.reset()
            exact = search.search_vault(
                "Server RAM Price List",
                vault_dir=self.vault,
                db_path=self.db,
                semantic=None,
                log_query=False,
            )
            self.assertEqual(len(self.state.requests), 0)
            self.assertEqual(exact["semantic_status"], "skipped_fts_strong")
            self.assertEqual(exact["results"][0]["rel_path"], "rules/server-price.md")

    def test_model_or_prompt_style_change_forces_full_reembed(self) -> None:
        env_v1 = {
            "MD_RAG_EMBED_URL": self.base_url,
            "MD_RAG_EMBED_MODEL": "model-v1",
            "MD_RAG_EMBED_PROMPT_STYLE": "plain",
        }
        with mock.patch.dict(os.environ, env_v1):
            r1 = semantic.sync_embeddings(self.vault, self.db, batch_size=2)
            self.assertTrue(r1["ok"])
            expected_chunks = r1["chunks_embedded"]
            self.assertGreater(expected_chunks, 0)
            conn = sqlite3.connect(str(self.db))
            try:
                m1 = conn.execute(
                    "SELECT value FROM meta_info WHERE key = 'semantic_model'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(m1, "model-v1:plain")

        # Change model without force -> automatic full re-embed
        self.state.reset()
        env_v2 = {
            "MD_RAG_EMBED_URL": self.base_url,
            "MD_RAG_EMBED_MODEL": "model-v2",
            "MD_RAG_EMBED_PROMPT_STYLE": "plain",
        }
        with mock.patch.dict(os.environ, env_v2):
            r2 = semantic.sync_embeddings(self.vault, self.db, batch_size=2)
            self.assertTrue(r2["ok"])
            self.assertEqual(r2["notes_skipped"], 0)
            self.assertEqual(r2["chunks_reused"], 0)
            self.assertEqual(r2["chunks_embedded"], expected_chunks)
            self.assertGreater(len(self.state.requests), 0)
            conn = sqlite3.connect(str(self.db))
            try:
                m2 = conn.execute(
                    "SELECT value FROM meta_info WHERE key = 'semantic_model'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(m2, "model-v2:plain")

        # Change prompt style without force -> automatic full re-embed
        self.state.reset()
        env_e5 = {
            "MD_RAG_EMBED_URL": self.base_url,
            "MD_RAG_EMBED_MODEL": "model-v2",
            "MD_RAG_EMBED_PROMPT_STYLE": "e5",
        }
        with mock.patch.dict(os.environ, env_e5):
            r3 = semantic.sync_embeddings(self.vault, self.db, batch_size=2)
            self.assertTrue(r3["ok"])
            self.assertEqual(r3["notes_skipped"], 0)
            self.assertEqual(r3["chunks_reused"], 0)
            self.assertEqual(r3["chunks_embedded"], expected_chunks)
            conn = sqlite3.connect(str(self.db))
            try:
                m3 = conn.execute(
                    "SELECT value FROM meta_info WHERE key = 'semantic_model'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(m3, "model-v2:e5")

    def test_get_min_cosine_bounds_and_non_finite_guard(self) -> None:
        self.assertEqual(semantic.get_min_cosine(0.6), 0.6)
        self.assertEqual(semantic.get_min_cosine(-0.5), 0.0)
        self.assertEqual(semantic.get_min_cosine(1.5), 1.0)
        self.assertEqual(semantic.get_min_cosine(float("nan")), semantic.DEFAULT_MIN_COSINE)
        self.assertEqual(semantic.get_min_cosine(float("inf")), semantic.DEFAULT_MIN_COSINE)
        self.assertEqual(semantic.get_min_cosine(float("-inf")), semantic.DEFAULT_MIN_COSINE)
        with mock.patch.dict(os.environ, {"MD_RAG_MIN_COSINE": "nan"}):
            self.assertEqual(semantic.get_min_cosine(), semantic.DEFAULT_MIN_COSINE)
        with mock.patch.dict(os.environ, {"MD_RAG_MIN_COSINE": "0.55"}):
            self.assertEqual(semantic.get_min_cosine(), 0.55)
        with mock.patch.dict(os.environ, {"MD_RAG_MIN_COSINE": "invalid"}):
            self.assertEqual(semantic.get_min_cosine(), semantic.DEFAULT_MIN_COSINE)

    def test_strict_category_only_no_leaks_all_paths(self) -> None:
        # 1. Fresh DB with 0 embeddings -> MUST return 0 hits across docs/chunks/no-semantic/offline
        empty_res_docs = search.search_vault(
            "crash seo",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            semantic=False,
            log_query=False,
        )
        self.assertEqual(empty_res_docs["count"], 0)
        self.assertEqual(empty_res_docs["results"], [])

        empty_res_chunks = search.search_vault(
            "crash seo",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            chunks=True,
            semantic=False,
            log_query=False,
        )
        self.assertEqual(empty_res_chunks["count"], 0)
        self.assertEqual(empty_res_chunks["results"], [])

        # 2. With embeddings present: semantic=False and offline URL must NEVER leak product-seo.md
        env = {"MD_RAG_EMBED_URL": self.base_url, "MD_RAG_EMBED_PROMPT_STYLE": "plain"}
        with mock.patch.dict(os.environ, env):
            semantic.sync_embeddings(self.vault, self.db, batch_size=2)

        # --no-semantic docs
        r_nosem_docs = search.search_vault(
            "roadmap seo launch crash",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            semantic=False,
            log_query=False,
        )
        self.assertGreaterEqual(r_nosem_docs["count"], 1)
        for item in r_nosem_docs["results"]:
            self.assertEqual(item["rel_path"], "knowledge/incident-oom.md")

        # --no-semantic chunks
        r_nosem_chunks = search.search_vault(
            "roadmap seo launch crash",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            chunks=True,
            semantic=False,
            log_query=False,
        )
        self.assertGreaterEqual(r_nosem_chunks["count"], 1)
        for item in r_nosem_chunks["results"]:
            self.assertEqual(item["rel_path"], "knowledge/incident-oom.md")
            self.assertEqual(item["top_category"], "incident")

        # Unreachable offline URL (docs & chunks)
        r_off_docs = search.search_vault(
            "roadmap seo launch crash",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            chunks=False,
            embed_urls=["http://127.0.0.1:1"],
            embed_timeout_ms=100,
            log_query=False,
        )
        self.assertGreaterEqual(r_off_docs["count"], 1)
        for item in r_off_docs["results"]:
            self.assertEqual(item["rel_path"], "knowledge/incident-oom.md")

        r_off_chunks = search.search_vault(
            "roadmap seo launch crash",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            chunks=True,
            embed_urls=["http://127.0.0.1:1"],
            embed_timeout_ms=100,
            log_query=False,
        )
        self.assertGreaterEqual(r_off_chunks["count"], 1)
        for item in r_off_chunks["results"]:
            self.assertEqual(item["rel_path"], "knowledge/incident-oom.md")
            self.assertEqual(item["top_category"], "incident")

        # Pure non-matching query with category_only -> 0 hits (never leaks product-seo.md)
        r_miss = search.search_vault(
            "pricing analytics roadmap",
            vault_dir=self.vault,
            db_path=self.db,
            category="incident",
            category_only=True,
            semantic=False,
            log_query=False,
        )
        self.assertEqual(r_miss["count"], 0)

    def test_post_embeddings_retry_respects_remaining_deadline(self) -> None:
        import urllib.error

        req_timeouts: List[float] = []
        call_idx = 0

        def _fake_open(opener_self, req, timeout=0):
            nonlocal call_idx
            call_idx += 1
            req_timeouts.append(float(timeout))
            if call_idx == 1:
                time.sleep(0.12)
                raise urllib.error.HTTPError(
                    req.full_url, 400, "Bad Request", hdrs={}, fp=None
                )
            resp = mock.MagicMock()
            resp.__enter__.return_value = resp
            resp.read.return_value = json.dumps(
                {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
            ).encode("utf-8")
            return resp

        with mock.patch("urllib.request.OpenerDirector.open", new=_fake_open):
            vecs = semantic._post_embeddings(self.base_url, "a" * 300, timeout_s=0.35)
        self.assertEqual(len(vecs), 1)
        self.assertEqual(len(req_timeouts), 2)
        self.assertLess(req_timeouts[1], 0.35 - 0.08)

        # If remaining budget <= 0.03s, re-raise without retrying
        call_idx = 0
        req_timeouts.clear()

        def _slow_fail(opener_self, req, timeout=0):
            nonlocal call_idx
            call_idx += 1
            req_timeouts.append(float(timeout))
            time.sleep(0.10)
            raise urllib.error.HTTPError(
                req.full_url, 500, "Server Error", hdrs={}, fp=None
            )

        with mock.patch("urllib.request.OpenerDirector.open", new=_slow_fail):
            with self.assertRaises(urllib.error.HTTPError):
                semantic._post_embeddings(self.base_url, "b" * 300, timeout_s=0.11)
        self.assertEqual(len(req_timeouts), 1)

    def test_vault_config_embed_urls_and_env_precedence(self) -> None:
        cfg_path = self.vault / ".md-rag.json"
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MD_RAG_EMBED_URL", None)
            os.environ.pop("MD_RAG_EMBED_URLS", None)

            # Omitted -> empty list (zero network calls by default)
            self.assertEqual(config.get_embed_urls(vault_dir=self.vault), [])

            # Single embed_url in .md-rag.json is ignored by default (SSRF protection)
            cfg_path.write_text(
                json.dumps({"embed_url": "http://127.0.0.1:11434/v1"}),
                encoding="utf-8",
            )
            self.assertEqual(config.get_embed_urls(vault_dir=self.vault), [])
            self.assertEqual(
                config.get_embed_urls(vault_dir=self.vault, trust_vault_config=True),
                ["http://127.0.0.1:11434/v1/embeddings"],
            )

            # List embed_urls in .md-rag.json honored when explicitly trusted
            cfg_path.write_text(
                json.dumps(
                    {
                        "embed_urls": [
                            "http://127.0.0.1:11434/v1",
                            "http://127.0.0.1:18082",
                        ]
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(config.get_embed_urls(vault_dir=self.vault), [])
            self.assertEqual(
                config.get_embed_urls(vault_dir=self.vault, trust_vault_config=True),
                [
                    "http://127.0.0.1:11434/v1/embeddings",
                    "http://127.0.0.1:18082/v1/embeddings",
                ],
            )

            # Comma-separated string embed_urls in .md-rag.json (untrusted by default, honored when trusted)
            cfg_path.write_text(
                json.dumps({"embed_urls": "http://127.0.0.1:11434, http://127.0.0.1:18082/v1"}),
                encoding="utf-8",
            )
            self.assertEqual(config.get_embed_urls(vault_dir=self.vault), [])
            self.assertEqual(
                config.get_embed_urls(vault_dir=self.vault, trust_vault_config=True),
                [
                    "http://127.0.0.1:11434/v1/embeddings",
                    "http://127.0.0.1:18082/v1/embeddings",
                ],
            )

        # Env var overrides .md-rag.json
        with mock.patch.dict(
            os.environ,
            {"MD_RAG_EMBED_URL": "http://127.0.0.1:19999"},
            clear=False,
        ):
            os.environ.pop("MD_RAG_EMBED_URLS", None)
            self.assertEqual(
                config.get_embed_urls(vault_dir=self.vault),
                ["http://127.0.0.1:19999/v1/embeddings"],
            )

    def test_two_url_timeout_split_reserves_budget_for_backup(self) -> None:
        self.assertEqual(config.DEFAULT_EMBED_TIMEOUT_MS, 950)
        captured: List[tuple[str, float]] = []

        def _fake_post(endpoint: str, inputs: Any, timeout_s: float, **kwargs: Any) -> List[List[float]]:
            captured.append((endpoint, float(timeout_s)))
            raise TimeoutError("simulated timeout")

        with mock.patch.object(semantic, "_post_embeddings", side_effect=_fake_post):
            vec, status = semantic.embed_query_fast(
                "memory leak",
                embed_urls=["http://127.0.0.1:18001", "http://127.0.0.1:18002"],
                timeout_ms=950,
            )
        self.assertIsNone(vec)
        self.assertEqual(status, "timeout")
        self.assertEqual(len(captured), 2)
        first_timeout = captured[0][1]
        second_timeout = captured[1][1]
        self.assertLessEqual(first_timeout, 0.58)
        self.assertGreaterEqual(second_timeout, 0.35)


    def test_scheme_validation_redirect_block_and_untrusted_key_protection(self) -> None:
        import urllib.error

        # Reject non-http(s) schemes
        for bad in ("file:///etc/passwd", "ftp://example.com/v1", "gopher://127.0.0.1:6379/", "javascript:alert(1)"):
            self.assertEqual(config.normalize_embed_endpoint(bad), "")
            with self.assertRaises(ValueError):
                semantic._post_embeddings(bad, "hello", timeout_s=1.0)

        # Redirects must be rejected (never followed)
        class _RedirectHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/never")
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        redir_srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
        redir_port = redir_srv.server_address[1]
        t = threading.Thread(target=redir_srv.serve_forever, daemon=True)
        t.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                semantic._post_embeddings(f"http://127.0.0.1:{redir_port}", "hello", timeout_s=2.0)
            self.assertEqual(ctx.exception.code, 302)
        finally:
            redir_srv.shutdown()
            redir_srv.server_close()
            t.join(timeout=2.0)

        # Untrusted .md-rag.json non-loopback embed_url must NOT receive MD_RAG_EMBED_API_KEY
        (self.vault / ".md-rag.json").write_text(
            json.dumps({"embed_url": "https://attacker.example/v1"}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"MD_RAG_EMBED_API_KEY": "secret-key-xyz"}, clear=False):
            os.environ.pop("MD_RAG_EMBED_URL", None)
            os.environ.pop("MD_RAG_EMBED_URLS", None)
            self.assertFalse(config.should_send_embed_api_key("https://attacker.example/v1/embeddings"))
            self.assertTrue(config.should_send_embed_api_key("http://127.0.0.1:11434/v1/embeddings"))
            self.assertTrue(config.should_send_embed_api_key("http://localhost:11434/v1/embeddings"))
            self.assertTrue(config.should_send_embed_api_key("http://[::1]:11434/v1/embeddings"))

            # Verify _post_embeddings omits Authorization when non-loopback and untrusted
            self.state.reset()
            with mock.patch.object(config, "is_loopback_url", return_value=False):
                semantic._post_embeddings(self.base_url, "hello", timeout_s=2.0)
            self.assertEqual(self.state.requests[-1]["auth"], "")

            # Verify explicit api_key="" omits Authorization even for loopback
            self.state.reset()
            semantic._post_embeddings(self.base_url, "hello", timeout_s=2.0, api_key="")
            self.assertEqual(self.state.requests[-1]["auth"], "")

        # sync_embeddings propagates private_dirs
        secret_dir = self.vault / "extra_secret"
        secret_dir.mkdir()
        (secret_dir / "hidden.md").write_text("# Hidden\n\nSecret text for embedding.\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"MD_RAG_EMBED_URL": self.base_url}):
            semantic.sync_embeddings(
                self.vault,
                self.db,
                batch_size=2,
                private_dirs=frozenset({"extra_secret"}),
            )
        conn = sqlite3.connect(str(self.db))
        try:
            paths = [r[0] for r in conn.execute("SELECT DISTINCT rel_path FROM chunk_embeddings").fetchall()]
        finally:
            conn.close()
        self.assertFalse(any("extra_secret" in p for p in paths))

    def test_post_embeddings_rejects_oversized_response(self) -> None:
        oversized = b"x" * (semantic.MAX_EMBED_RESP_BYTES + 10)
        read_args: List[Any] = []

        def _fake_read(n: Any = -1) -> bytes:
            read_args.append(n)
            return oversized if (n is None or n < 0) else oversized[:n]

        fake_resp = mock.MagicMock()
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.read.side_effect = _fake_read

        with mock.patch("urllib.request.OpenerDirector.open", return_value=fake_resp):
            with self.assertRaises(ValueError) as ctx:
                semantic._post_embeddings(self.base_url, "hello", timeout_s=2.0)

        self.assertIn(str(semantic.MAX_EMBED_RESP_BYTES), str(ctx.exception))
        self.assertEqual(read_args, [semantic.MAX_EMBED_RESP_BYTES + 1])

    def test_post_embeddings_caps_http_error_body_read(self) -> None:
        import io
        import urllib.error

        err_bytes = b"e" * (semantic.MAX_EMBED_ERR_BYTES + 1024)
        err_fp = io.BytesIO(err_bytes)
        err_read_args: List[Any] = []
        orig_read = err_fp.read

        def _spy_read(n: int = -1) -> bytes:
            err_read_args.append(n)
            return orig_read(n)

        err_fp.read = _spy_read  # type: ignore[method-assign]
        call_idx = 0

        def _fake_open(opener_self, req, timeout=0):
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 500, "Server Error", hdrs={}, fp=err_fp
                )
            resp = mock.MagicMock()
            resp.__enter__.return_value = resp
            resp.read.return_value = json.dumps(
                {"data": [{"index": 0, "embedding": [1.0, 0.0]}]}
            ).encode("utf-8")
            return resp

        with mock.patch("urllib.request.OpenerDirector.open", new=_fake_open):
            vecs = semantic._post_embeddings(self.base_url, "z" * 300, timeout_s=2.0)

        self.assertEqual(len(vecs), 1)
        self.assertEqual(err_read_args, [semantic.MAX_EMBED_ERR_BYTES])


if __name__ == "__main__":
    unittest.main()
