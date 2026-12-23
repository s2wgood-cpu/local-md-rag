"""Tests for bilingual (EN+KO) FTS5 search, tier weighting, privacy isolation, and security."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from local_md_rag import config, search


class TestSearchEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.db = Path(self._tmp.name) / "index.db"
        (self.vault / "work-logs" / "projects").mkdir(parents=True)
        (self.vault / "work-logs" / "archive").mkdir(parents=True)
        (self.vault / "knowledge").mkdir(parents=True)
        (self.vault / "private-vault").mkdir(parents=True)
        (self.vault / "custom-secret").mkdir(parents=True)

        (self.vault / "work-logs" / "projects" / "alpha-api.md").write_text(
            "---\n"
            "title: Alpha API Service\n"
            "tags: [api, docker, memory]\n"
            "updated: 2026-12-20\n"
            "---\n\n"
            "# Alpha API\n\n"
            "Fixed camelCaseWorkerPool OOM crash by tuning snake_case_limit and kebab-case-cap.\n"
            "도커 컨테이너에서 메모리 부족 오류를 해결했습니다.\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "archive" / "alpha-api_prev.md").write_text(
            "---\n"
            "title: Alpha API Legacy Archive\n"
            "tags: [archive, legacy, docker]\n"
            "updated: 2025-01-10\n"
            "---\n\n"
            "# Legacy Alpha\n\n"
            "Old deprecated docker memory limit notes for historical comparison.\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "auth-guide.md").write_text(
            "---\n"
            "title: Authentication Guide\n"
            "aliases: [login flow, 인증 가이드]\n"
            "tags: [auth, security]\n"
            "updated: 2026-12-18\n"
            "---\n\n"
            "# Authentication Guide\n\n"
            "Use short-lived Bearer tokens for API authentication.\n",
            encoding="utf-8",
        )
        (self.vault / "private-vault" / "secret.md").write_text(
            "# Secret\n\nCANARY_PRIVATE_DEFAULT_TOKEN\n",
            encoding="utf-8",
        )
        (self.vault / "custom-secret" / "hidden.md").write_text(
            "# Custom Secret\n\nCANARY_CUSTOM_ENV_SECRET\n",
            encoding="utf-8",
        )
        # Symlink inside knowledge pointing into private-vault must be blocked
        symlink_path = self.vault / "knowledge" / "sneaky_link.md"
        try:
            symlink_path.symlink_to(self.vault / "private-vault" / "secret.md")
            self.has_symlink = True
        except OSError:
            self.has_symlink = False

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_bilingual_tokenization_and_identifier_splitting(self) -> None:
        toks = search.tokenize_ko_hybrid("camelCaseWorkerPool snake_case_limit kebab-case-cap 컨테이너에서")
        for expected in ("camel", "case", "worker", "pool", "snake", "limit", "kebab", "cap", "컨테이너", "테이"):
            self.assertIn(expected, toks)
        self.assertEqual(search.strip_ko_particle("컨테이너에서"), "컨테이너")
        self.assertEqual(search.strip_ko_particle("메모리를"), "메모리")

    def test_bm25_tier_weighting_and_active_only(self) -> None:
        res_all = search.search_vault("docker memory", vault_dir=self.vault, db_path=self.db, log_query=False)
        self.assertGreaterEqual(res_all["count"], 2)
        self.assertEqual(res_all["results"][0]["rel_path"], "work-logs/projects/alpha-api.md")
        self.assertEqual(res_all["results"][0]["tier"], "active_core")

        res_active = search.search_vault(
            "docker memory", vault_dir=self.vault, db_path=self.db, active_only=True, log_query=False
        )
        paths = [r["rel_path"] for r in res_active["results"]]
        self.assertIn("work-logs/projects/alpha-api.md", paths)
        self.assertNotIn("work-logs/archive/alpha-api_prev.md", paths)

    def test_archive_intent_and_folder_filter(self) -> None:
        res_arch = search.search_vault(
            "legacy previous docker", vault_dir=self.vault, db_path=self.db, log_query=False
        )
        self.assertGreaterEqual(res_arch["count"], 1)
        self.assertIn("work-logs/archive/alpha-api_prev.md", [r["rel_path"] for r in res_arch["results"]])

        res_folder = search.search_vault(
            "authentication", vault_dir=self.vault, db_path=self.db, folder="knowledge", log_query=False
        )
        self.assertEqual(res_folder["count"], 1)
        self.assertEqual(res_folder["results"][0]["rel_path"], "knowledge/auth-guide.md")

    def test_korean_query_and_synonym_match(self) -> None:
        res_ko = search.search_vault("인증 로그인", vault_dir=self.vault, db_path=self.db, log_query=False)
        self.assertGreaterEqual(res_ko["count"], 1)
        self.assertEqual(res_ko["results"][0]["rel_path"], "knowledge/auth-guide.md")

        res_camel = search.search_vault("worker pool", vault_dir=self.vault, db_path=self.db, log_query=False)
        self.assertGreaterEqual(res_camel["count"], 1)
        self.assertEqual(res_camel["results"][0]["rel_path"], "work-logs/projects/alpha-api.md")

    def test_private_vault_hard_exclusion_lexical_and_symlink(self) -> None:
        with mock.patch.dict(os.environ, {"MD_RAG_PRIVATE_DIRS": "custom-secret"}):
            search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
            stats = search.get_index_stats(self.db, vault_dir=self.vault)
            self.assertEqual(stats["secret_vault_count"], 0)
            self.assertEqual(stats["total_notes"], 3)

            r1 = search.search_vault("CANARY_PRIVATE_DEFAULT_TOKEN", vault_dir=self.vault, db_path=self.db, log_query=False)
            r2 = search.search_vault("CANARY_CUSTOM_ENV_SECRET", vault_dir=self.vault, db_path=self.db, log_query=False)
            self.assertEqual(r1["count"], 0)
            self.assertEqual(r2["count"], 0)
            # Defaults remain excluded even when custom dir is set
            self.assertIn("private-vault", config.get_private_dirs())
            self.assertIn("custom-secret", config.get_private_dirs())

    def test_db_permissions_chmod_600_on_posix(self) -> None:
        search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
        self.assertTrue(self.db.exists())
        if os.name != "nt":
            mode = stat.S_IMODE(self.db.stat().st_mode)
            self.assertEqual(mode & 0o077, 0, f"Expected 0600 permissions, got {oct(mode)}")

    def test_adversarial_sql_and_fts5_injection(self) -> None:
        search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
        payloads = [
            "'; DROP TABLE notes_meta; --",
            '" OR 1=1 --',
            "NOT NEAR/5 (foo* bar) ^baz",
            "(((unclosed",
            "a\"\"\"b'c*d:e",
        ]
        for q in payloads:
            res = search.search_vault(q, vault_dir=self.vault, db_path=self.db, log_query=False)
            self.assertTrue(res["ok"])
        stats = search.get_index_stats(self.db, vault_dir=self.vault)
        self.assertEqual(stats["total_notes"], 4)  # custom-secret not set in this test

    def test_chunks_fts_fallback_offline(self) -> None:
        with mock.patch.dict(os.environ, {"MD_RAG_EMBED_URL": ""}):
            res = search.search_vault(
                "docker memory", vault_dir=self.vault, db_path=self.db, chunks=True, log_query=False
            )
            self.assertEqual(res["mode"], "chunks_fts_fallback")
            self.assertGreaterEqual(res["count"], 1)
            self.assertTrue(res["results"][0]["line_range"].startswith("L"))


if __name__ == "__main__":
    unittest.main()
