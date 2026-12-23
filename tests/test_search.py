"""Tests for bilingual (EN+KO) FTS5 search, tier weighting, privacy isolation, and security.

Covers the split retrieval modules (tokenizer / index / ranking / chunking) as well as the
backward-compatible ``local_md_rag.search`` facade.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from local_md_rag import chunking, config, search, search_index, search_ranking, search_tokenizer
from local_md_rag import semantic as sem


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

    def test_preferred_embed_url_ttl_and_log_query_false_purity(self) -> None:
        import sqlite3
        import time

        from local_md_rag import semantic

        search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
        conn = sqlite3.connect(str(self.db))
        try:
            semantic.ensure_semantic_schema(conn)
            # Insert a dummy chunk so has_chunk_embeddings() returns True
            conn.execute(
                """
                INSERT INTO chunk_embeddings
                (rel_path, chunk_idx, heading, line_start, line_end, content, content_hash,
                 tier, tier_weight, updated, dim, vec, top_category, cat_scores_json)
                VALUES (?, 0, 'H', 1, 2, 'docker memory', 'h1', 'active_core', 3.4, '2026-12-20', 2, ?, 'infra', '{}')
                """,
                ("work-logs/projects/alpha-api.md", semantic.pack_f16([1.0, 0.0])),
            )
            conn.commit()

            # log_query=False must write 0 last_embed_url entries
            with mock.patch.object(
                semantic,
                "embed_query_fast",
                return_value=([1.0, 0.0], "http://127.0.0.1:18002/v1/embeddings"),
            ):
                res = search.search_vault(
                    "docker memory",
                    vault_dir=self.vault,
                    db_path=self.db,
                    semantic=True,
                    embed_urls=["http://127.0.0.1:18001", "http://127.0.0.1:18002"],
                    log_query=False,
                )
            self.assertTrue(res["ok"])
            row = conn.execute("SELECT value FROM meta_info WHERE key = 'last_embed_url'").fetchone()
            self.assertIsNone(row)

            # Sticky failover URL within TTL is returned; after 600s TTL it expires back to primary
            primary = "http://127.0.0.1:18001/v1/embeddings"
            backup = "http://127.0.0.1:18002/v1/embeddings"
            search._persist_preferred_embed_url(conn, backup)
            self.assertEqual(search._get_preferred_embed_url(conn, primary), backup)

            conn.execute(
                "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_embed_url_ts', ?)",
                (str(time.time() - (search.PREFERRED_URL_TTL_S + 5.0)),),
            )
            conn.commit()
            self.assertEqual(search._get_preferred_embed_url(conn, primary), "")
            # Same as primary does not expire
            search._persist_preferred_embed_url(conn, primary)
            conn.execute(
                "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_embed_url_ts', ?)",
                (str(time.time() - (search.PREFERRED_URL_TTL_S + 5.0)),),
            )
            conn.commit()
            self.assertEqual(search._get_preferred_embed_url(conn, primary), primary)
        finally:
            conn.close()


    def test_case_insensitive_private_dir_exclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            case_vault = Path(tmpdir) / "vault"
            case_db = Path(tmpdir) / "index.db"
            (case_vault / "knowledge").mkdir(parents=True)
            (case_vault / "knowledge" / "ok.md").write_text("# OK\n\nVisible note.\n", encoding="utf-8")
            upper_priv = case_vault / "Private-Vault"
            upper_priv.mkdir()
            (upper_priv / "secret.md").write_text("# Upper Secret\n\nCANARY_UPPER_PRIVATE\n", encoding="utf-8")

            self.assertTrue(config.is_excluded_parts(["Private-Vault", "secret.md"]))
            search.sync_index(case_vault, case_db, force=True, auto_sync_ttl=0.0)
            res = search.search_vault("CANARY_UPPER_PRIVATE", vault_dir=case_vault, db_path=case_db, log_query=False)
            self.assertEqual(res["count"], 0)
            stats = search.get_index_stats(case_db, vault_dir=case_vault)
            self.assertEqual(stats["total_notes"], 1)
            self.assertEqual(stats["secret_vault_count"], 0)

    def test_snippet_refuses_symlink_into_private_vault_when_preindexed(self) -> None:
        victim = self.vault / "knowledge" / "preindexed.md"
        victim.write_text("# Preindexed Note\n\nPublic placeholder content for token alpha.\n", encoding="utf-8")
        search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)

        # Replace previously indexed file with symlink into private-vault after indexing
        victim.unlink()
        try:
            victim.symlink_to(self.vault / "private-vault" / "secret.md")
        except OSError:
            self.skipTest("Symlinks not supported on this filesystem")

        # Search in read_only mode (no re-sync) must NOT read snippet from private-vault target
        res = search.search_vault(
            "Preindexed Note",
            vault_dir=self.vault,
            db_path=self.db,
            log_query=False,
            read_only=True,
        )
        self.assertGreaterEqual(res["count"], 1)
        for item in res["results"]:
            self.assertNotIn("CANARY_PRIVATE_DEFAULT_TOKEN", item.get("snippet", ""))

    def test_read_only_empty_db_untouched(self) -> None:
        import sqlite3

        empty_db = Path(self._tmp.name) / "empty.db"
        sqlite3.connect(str(empty_db)).close()
        mtime_before = empty_db.stat().st_mtime_ns

        stats = search.get_index_stats(empty_db, vault_dir=self.vault, read_only=True)
        self.assertTrue(stats["exists"])
        self.assertEqual(stats["total_notes"], 0)

        res = search.search_vault("docker", vault_dir=self.vault, db_path=empty_db, read_only=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 0)
        self.assertEqual(empty_db.stat().st_mtime_ns, mtime_before)
        self.assertFalse(Path(f"{empty_db}-wal").exists())
        self.assertFalse(Path(f"{empty_db}-shm").exists())


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_symlink(link: Path, target: Path) -> bool:
    try:
        link.symlink_to(target)
        return True
    except (OSError, NotImplementedError):
        return False


class TestSearchFacadeReexports(unittest.TestCase):
    """Every symbol importable before the split must remain importable from ``search``."""

    NAMES = (
        "DEFAULT_AUTO_SYNC_TTL",
        "DEFAULT_SYNONYMS",
        "MAX_QUERY_LOG_ROWS",
        "PREFERRED_URL_TTL_S",
        "ARCHIVE_QUERY_KEYWORDS",
        "KO_STOPWORDS",
        "PHRASE_SYNONYMS",
        "SYNONYMS",
        "_build_query_plan",
        "_connect_readonly",
        "_ensure_query_log_schema",
        "_ensure_schema",
        "_expand_synonym_exprs",
        "_format_usage_report",
        "_fts_quote",
        "_get_category_allowed_paths",
        "_get_category_chunk_keys",
        "_get_preferred_embed_url",
        "_hangul_tok_str",
        "_index_single_file",
        "_parse_recent_bonus",
        "_parse_yaml_val",
        "_persist_preferred_embed_url",
        "_resolve_private_dirs",
        "_score_and_rank_rows",
        "_split_camel_case",
        "_strip_internal_fields",
        "_strip_unquoted_comment",
        "_unquote",
        "_walk_vault_markdown",
        "classify_tier",
        "clear_query_log",
        "extract_snippet",
        "get_index_stats",
        "get_usage_stats",
        "main",
        "parse_frontmatter_and_fields",
        "record_query_log",
        "search_vault",
        "strip_ko_particle",
        "sync_index",
        "tokenize_ko_hybrid",
    )

    def test_every_legacy_symbol_is_exported(self) -> None:
        for name in self.NAMES:
            self.assertTrue(hasattr(search, name), f"search.{name} missing")

    def test_facade_symbols_are_the_submodule_objects(self) -> None:
        self.assertIs(search.tokenize_ko_hybrid, search_tokenizer.tokenize_ko_hybrid)
        self.assertIs(search.classify_tier, search_tokenizer.classify_tier)
        self.assertIs(search.sync_index, search_index.sync_index)
        self.assertIs(search._walk_vault_markdown, search_index._walk_vault_markdown)
        self.assertIs(search._score_and_rank_rows, search_ranking._score_and_rank_rows)
        self.assertIs(search.record_query_log, search_ranking.record_query_log)
        self.assertIs(search.DEFAULT_SYNONYMS, search.SYNONYMS)

    def test_semantic_reexports_chunking(self) -> None:
        for name in (
            "chunk_markdown_sections",
            "extract_fts_chunks",
            "_safe_resolve_vault_file",
            "_strip_noise_for_embed",
            "_trim_blank_pairs",
            "_split_oversized_section",
            "resolve_category",
        ):
            self.assertIs(getattr(sem, name), getattr(chunking, name), name)

    def test_search_module_stays_small(self) -> None:
        src = Path(search.__file__).read_text(encoding="utf-8")
        self.assertLessEqual(len(src.splitlines()), 900)


class TestTokenizerEdgeCases(unittest.TestCase):
    def test_split_camel_case_boundaries(self) -> None:
        self.assertEqual(search_tokenizer._split_camel_case("camelCaseWorker"), "camel Case Worker")
        self.assertEqual(search_tokenizer._split_camel_case("HTTPServerError"), "HTTP Server Error")
        self.assertEqual(search_tokenizer._split_camel_case("utf8Decoder"), "utf8 Decoder")
        self.assertEqual(search_tokenizer._split_camel_case("lowercase"), "lowercase")
        self.assertEqual(search_tokenizer._split_camel_case(""), "")

    def test_snake_and_kebab_split(self) -> None:
        toks = search.tokenize_ko_hybrid("max_retry_count http-request-timeout").split()
        for expected in ("max", "retry", "count", "http", "request", "timeout"):
            self.assertIn(expected, toks)

    def test_camel_case_split_adds_lowercase_parts(self) -> None:
        toks = search.tokenize_ko_hybrid("getUserProfileById").split()
        for expected in ("get", "user", "profile", "by", "id"):
            self.assertIn(expected, toks)

    def test_english_tokens_are_deduplicated(self) -> None:
        toks = search.tokenize_ko_hybrid("docker Docker DOCKER docker").split()
        self.assertEqual(toks.count("docker"), 1)

    def test_empty_and_symbol_only_input(self) -> None:
        self.assertEqual(search.tokenize_ko_hybrid(""), "")
        self.assertEqual(search.tokenize_ko_hybrid("!!! --- ???"), "")

    def test_nfd_input_normalizes_to_nfc_tokens(self) -> None:
        nfc = "도커 컨테이너를"
        nfd = unicodedata.normalize("NFD", nfc)
        self.assertNotEqual(nfc, nfd)
        self.assertEqual(search.tokenize_ko_hybrid(nfd), search.tokenize_ko_hybrid(nfc))

    def test_particle_stripping_variants(self) -> None:
        cases = {
            "메모리에서": "메모리",
            "도커를": "도커",
            "서버로": "서버",
            "데이터베이스는": "데이터베이스",
            "컨테이너까지": "컨테이너",
            "서울과": "서울",
            "배포부터": "배포",
        }
        for word, stem in cases.items():
            self.assertEqual(search.strip_ko_particle(word), stem, word)

    def test_particle_stripping_keeps_short_or_particle_only_words(self) -> None:
        for word in ("은", "는", "서버", "나는", "도커", "ab", ""):
            self.assertEqual(search.strip_ko_particle(word), word)
        # Stem would be a single character -> must not strip
        self.assertEqual(search.strip_ko_particle("사이"), "사이")
        self.assertEqual(search.strip_ko_particle("집에서"), "집에서")

    def test_hangul_tokens_include_word_stem_and_bigrams(self) -> None:
        toks = search.tokenize_ko_hybrid("메모리에서").split()
        self.assertEqual(toks[0], "메모리에서")
        self.assertIn("메모리", toks)
        for bigram in ("메모", "모리", "리에", "에서"):
            self.assertIn(bigram, toks)

    def test_short_hangul_words_are_not_expanded(self) -> None:
        self.assertEqual(search.tokenize_ko_hybrid("램 도커").split(), ["램", "도커"])

    def test_mixed_script_chunks_split_on_boundary(self) -> None:
        toks = search.tokenize_ko_hybrid("docker컨테이너v2").split()
        for expected in ("docker", "컨테이너", "v2"):
            self.assertIn(expected, toks)

    def test_classify_tier_defaults_and_archive_markers(self) -> None:
        tier, weight = search.classify_tier("random/area/note.md")
        self.assertEqual(tier, "other")
        self.assertAlmostEqual(weight, 1.0)
        tier_arch, w_arch = search.classify_tier("anything/.archive-2020/old.md")
        self.assertEqual(tier_arch, "archive")
        self.assertLess(w_arch, 1.0)

    def test_classify_tier_accepts_custom_conventions(self) -> None:
        conv = {
            "raw_archive_markers": ["dump"],
            "standard_archive_markers": ["old"],
            "archive_prefixes": [],
            "core_prefixes": ["ops/"],
            "core_index_paths": [],
            "core_top_dirs": ["core"],
            "knowledge_top_dirs": ["kb"],
            "catalog_subdirs": ["index"],
            "project_top_dirs": ["proj"],
        }
        expectations = {
            "x/dump/a.md": "raw_archive",
            "x/old/a.md": "archive",
            "ops/runbook.md": "active_core",
            "core/a.md": "active_core",
            "kb/topic.md": "active_knowledge",
            "kb/index/map.md": "catalog",
            "moc/home.md": "moc",
            "proj/a.md": "active_project",
            "misc/a.md": "other",
        }
        for rel, tier in expectations.items():
            self.assertEqual(search.classify_tier(rel, conventions=conv)[0], tier, rel)

    def test_classify_tier_raw_archive_beats_archive(self) -> None:
        conv = {"raw_archive_markers": ["raw"], "standard_archive_markers": ["old"]}
        self.assertEqual(search.classify_tier("raw/old/a.md", conventions=conv)[0], "raw_archive")


class TestFrontmatterParser(unittest.TestCase):
    def test_quoted_value_keeps_hash_and_trailing_comment_is_dropped(self) -> None:
        raw = '---\ntitle: "Release #42 notes"  # trailing comment\nupdated: 2026-01-02 # when\n---\nBody\n'
        parsed = search.parse_frontmatter_and_fields(raw, stem="fallback")
        self.assertEqual(parsed["title"], "Release #42 notes")
        self.assertEqual(parsed["updated"], "2026-01-02")

    def test_single_quote_escape_and_unquote_helpers(self) -> None:
        self.assertEqual(search._strip_unquoted_comment("'it''s # ok' # tail"), "'it''s # ok'")
        self.assertEqual(search._strip_unquoted_comment('"a \\" # b" # c'), '"a \\" # b"')
        self.assertEqual(search._strip_unquoted_comment("plain # comment"), "plain")
        self.assertEqual(search._strip_unquoted_comment("plain#nocomment"), "plain#nocomment")
        self.assertEqual(search._strip_unquoted_comment(""), "")
        self.assertEqual(search._unquote(' "x" '), "x")
        self.assertEqual(search._unquote("'x'"), "x")
        self.assertEqual(search._unquote("x'"), "x'")

    def test_parse_yaml_val_scalars_and_flow_lists(self) -> None:
        self.assertEqual(search._parse_yaml_val("[]"), [])
        self.assertEqual(search._parse_yaml_val("[a, 'b c', \"d\"]"), ["a", "b c", "d"])
        self.assertEqual(search._parse_yaml_val("[a, b] # comment"), ["a", "b"])
        self.assertEqual(search._parse_yaml_val("  plain value  "), "plain value")
        self.assertEqual(search._parse_yaml_val(""), "")

    def test_flow_list_and_block_list_tags(self) -> None:
        flow = search.parse_frontmatter_and_fields("---\ntags: [#alpha, beta, 'gamma delta']\n---\nx\n")
        self.assertEqual(flow["tags"], ["alpha", "beta", "gamma delta"])
        block = search.parse_frontmatter_and_fields(
            "---\ntags:\n  - alpha\n  - \"beta # kept\"\n  - '#gamma'\naliases:\n  - Alias One\n---\nx\n"
        )
        self.assertEqual(block["tags"], ["alpha", "beta # kept", "gamma"])
        self.assertEqual(block["aliases"], ["Alias One"])

    def test_comma_separated_scalar_tags(self) -> None:
        parsed = search.parse_frontmatter_and_fields("---\ntags: one, two ,three\n---\nx\n")
        self.assertEqual(parsed["tags"], ["one", "two", "three"])

    def test_missing_closing_fence_does_not_swallow_document(self) -> None:
        raw = "---\ntitle: Ghost\ntags: [a]\n\n# Real Heading\n\nBody text remains searchable.\n"
        parsed = search.parse_frontmatter_and_fields(raw, stem="stem")
        self.assertEqual(parsed["title"], "Real Heading")
        self.assertEqual(parsed["tags"], [])
        self.assertIn("Body text remains searchable", parsed["body_clean"])

    def test_empty_frontmatter_block_and_stem_fallback(self) -> None:
        parsed = search.parse_frontmatter_and_fields("---\n---\nJust body\n", stem="my-note")
        self.assertEqual(parsed["title"], "my-note")
        self.assertIn("Just body", parsed["body_clean"])

    def test_crlf_bom_and_dots_terminator(self) -> None:
        raw = "\ufeff---\r\ntitle: Windows Note\r\ndate: 2026-02-03\r\ndescription: crlf summary\r\n...\r\n# H1\r\nbody\r\n"
        parsed = search.parse_frontmatter_and_fields(raw, stem="s")
        self.assertEqual(parsed["title"], "Windows Note")
        self.assertEqual(parsed["updated"], "2026-02-03")
        self.assertEqual(parsed["summary"], "crlf summary")

    def test_title_falls_back_to_h1_then_stem(self) -> None:
        self.assertEqual(search.parse_frontmatter_and_fields("# Top\n\nbody", stem="s")["title"], "Top")
        self.assertEqual(search.parse_frontmatter_and_fields("no headings", stem="the-stem")["title"], "the-stem")

    def test_headings_skip_fenced_code_and_collect_h2_h3(self) -> None:
        raw = "# Title\n\n## Real Section\n\n```\n## Not A Heading\n```\n\n### Sub Section\n\n#### Too Deep\n"
        parsed = search.parse_frontmatter_and_fields(raw, stem="s")
        self.assertEqual(parsed["headings_text"], "Real Section Sub Section")

    def test_urls_stripped_from_clean_body_but_link_text_kept(self) -> None:
        raw = "See [the docs](https://example.com/secret/path) and https://example.org/x?y=1 now."
        parsed = search.parse_frontmatter_and_fields(raw, stem="s")
        self.assertIn("the docs", parsed["body_clean"])
        self.assertNotIn("example.com", parsed["body_clean"])
        self.assertNotIn("example.org", parsed["body_clean"])
        self.assertIn("example.org", parsed["body_raw"])

    def test_nfd_title_and_tags_are_nfc_normalized(self) -> None:
        nfd_title = unicodedata.normalize("NFD", "한글 제목")
        parsed = search.parse_frontmatter_and_fields(f"---\ntitle: {nfd_title}\ntags: [{nfd_title}]\n---\nx\n")
        self.assertEqual(parsed["title"], "한글 제목")
        self.assertEqual(parsed["tags"], ["한글 제목"])

    def test_list_valued_title_is_ignored(self) -> None:
        parsed = search.parse_frontmatter_and_fields("---\ntitle: [a, b]\n---\n# Heading\n", stem="s")
        self.assertEqual(parsed["title"], "Heading")


class TestScandirWalker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.vault = self.root / "vault"
        self.outside = self.root / "outside"
        self.outside.mkdir()
        _write(self.vault / "notes" / "a.md", "# A\n\nalpha\n")
        _write(self.vault / "notes" / "deep" / "er" / "b.md", "# B\n\nbeta\n")
        _write(self.vault / "private-vault" / "secret.md", "# S\n\nsecret\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_walker_returns_nfc_relpaths_with_mtime_and_size(self) -> None:
        found = search._walk_vault_markdown(self.vault)
        self.assertEqual(set(found), {"notes/a.md", "notes/deep/er/b.md"})
        path, mtime, size = found["notes/a.md"]
        self.assertEqual(path, (self.vault / "notes" / "a.md").resolve())
        self.assertIsInstance(mtime, float)
        self.assertEqual(size, (self.vault / "notes" / "a.md").stat().st_size)

    def test_missing_or_file_vault_returns_empty(self) -> None:
        self.assertEqual(search._walk_vault_markdown(self.root / "nope"), {})
        self.assertEqual(search._walk_vault_markdown(self.vault / "notes" / "a.md"), {})

    def test_non_markdown_files_are_ignored_and_uppercase_extension_kept(self) -> None:
        _write(self.vault / "notes" / "plain.txt", "x")
        _write(self.vault / "notes" / "page.markdown", "x")
        _write(self.vault / "notes" / "a.md.bak", "x")
        _write(self.vault / "notes" / "noext", "x")
        _write(self.vault / "notes" / "LOUD.MD", "# loud\n")
        found = search._walk_vault_markdown(self.vault)
        self.assertIn("notes/LOUD.MD", found)
        for bad in ("notes/plain.txt", "notes/page.markdown", "notes/a.md.bak", "notes/noext"):
            self.assertNotIn(bad, found)

    def test_case_insensitive_private_dirs_at_any_depth(self) -> None:
        _write(self.vault / "PRIVATE-VAULT" / "x.md", "# x\n")
        _write(self.vault / "notes" / "Private-Vault" / "nested.md", "# n\n")
        _write(self.vault / "notes" / "deep" / "PrIvAtE-vAuLt" / "z.md", "# z\n")
        found = search._walk_vault_markdown(self.vault)
        self.assertEqual(set(found), {"notes/a.md", "notes/deep/er/b.md"})

    def test_extra_private_dirs_argument_and_env(self) -> None:
        _write(self.vault / "Custom-Hidden" / "h.md", "# h\n")
        found = search._walk_vault_markdown(self.vault, private_dirs=frozenset({"custom-hidden"}))
        self.assertNotIn("Custom-Hidden/h.md", found)
        self.assertIn("notes/a.md", found)
        with mock.patch.dict(os.environ, {"MD_RAG_PRIVATE_DIRS": "custom-hidden"}):
            found_env = search._walk_vault_markdown(self.vault)
        self.assertNotIn("Custom-Hidden/h.md", found_env)

    def test_markdown_file_named_like_private_dir_is_excluded(self) -> None:
        _write(self.vault / "notes" / "private-vault", "not md")
        folded = search._walk_vault_markdown(self.vault, private_dirs=frozenset({"a.md"}))
        self.assertNotIn("notes/a.md", folded)

    def test_symlink_pointing_into_private_dir_is_blocked(self) -> None:
        if not _make_symlink(self.vault / "notes" / "sneaky.md", self.vault / "private-vault" / "secret.md"):
            self.skipTest("symlinks unsupported")
        found = search._walk_vault_markdown(self.vault)
        self.assertNotIn("notes/sneaky.md", found)
        self.assertNotIn("private-vault/secret.md", found)

    def test_symlink_inside_excluded_dir_is_never_visited(self) -> None:
        _write(self.vault / "notes" / "ok.md", "# ok\n")
        if not _make_symlink(self.vault / "private-vault" / "link.md", self.vault / "notes" / "ok.md"):
            self.skipTest("symlinks unsupported")
        found = search._walk_vault_markdown(self.vault)
        self.assertFalse([k for k in found if k.startswith("private-vault")])

    def test_symlink_escaping_vault_is_blocked(self) -> None:
        target = _write(self.outside / "evil.md", "# evil\n\nOUTSIDE_CANARY\n")
        if not _make_symlink(self.vault / "notes" / "escape.md", target):
            self.skipTest("symlinks unsupported")
        found = search._walk_vault_markdown(self.vault)
        self.assertNotIn("notes/escape.md", found)
        for rel in found:
            self.assertFalse(rel.startswith(".."))

    def test_symlinked_directory_is_not_followed(self) -> None:
        if not _make_symlink(self.vault / "linkdir", self.vault / "notes"):
            self.skipTest("symlinks unsupported")
        if not _make_symlink(self.vault / "outlink", self.outside):
            self.skipTest("symlinks unsupported")
        _write(self.outside / "o.md", "# o\n")
        found = search._walk_vault_markdown(self.vault)
        self.assertEqual(set(found), {"notes/a.md", "notes/deep/er/b.md"})

    def test_symlink_to_in_vault_file_resolves_to_target_key(self) -> None:
        if not _make_symlink(self.vault / "alias.md", self.vault / "notes" / "a.md"):
            self.skipTest("symlinks unsupported")
        found = search._walk_vault_markdown(self.vault)
        self.assertNotIn("alias.md", found)
        self.assertIn("notes/a.md", found)
        self.assertEqual(len(found), 2)

    def test_dangling_symlink_and_directory_named_md_are_skipped(self) -> None:
        if not _make_symlink(self.vault / "notes" / "dangling.md", self.vault / "gone.md"):
            self.skipTest("symlinks unsupported")
        (self.vault / "notes" / "folder.md").mkdir()
        found = search._walk_vault_markdown(self.vault)
        self.assertNotIn("notes/dangling.md", found)
        self.assertNotIn("notes/folder.md", found)

    def test_markdown_inside_directory_named_md_is_found(self) -> None:
        _write(self.vault / "notes" / "folder.md" / "inside.md", "# inside\n")
        found = search._walk_vault_markdown(self.vault)
        self.assertIn("notes/folder.md/inside.md", found)

    def test_nfd_filenames_are_normalized_to_nfc_keys(self) -> None:
        nfd_name = unicodedata.normalize("NFD", "한글노트") + ".md"
        _write(self.vault / "notes" / nfd_name, "# 한글\n")
        found = search._walk_vault_markdown(self.vault)
        self.assertIn("notes/" + unicodedata.normalize("NFC", "한글노트") + ".md", found)
        for rel in found:
            self.assertEqual(rel, unicodedata.normalize("NFC", rel))

    def test_walker_uses_scandir_not_os_walk(self) -> None:
        with mock.patch.object(search_index.os, "walk", side_effect=AssertionError("os.walk used")):
            found = search._walk_vault_markdown(self.vault)
        self.assertIn("notes/a.md", found)

    def test_walker_does_not_call_path_stat_for_regular_files(self) -> None:
        real_stat = Path.stat
        calls = []

        def _spy(self_path, *args, **kwargs):  # type: ignore[no-untyped-def]
            if str(self_path).endswith(".md"):
                calls.append(str(self_path))
            return real_stat(self_path, *args, **kwargs)

        with mock.patch.object(Path, "stat", _spy):
            found = search._walk_vault_markdown(self.vault)
        self.assertEqual(len(found), 2)
        self.assertEqual(calls, [])

    def test_unreadable_directory_is_skipped_gracefully(self) -> None:
        real_scandir = os.scandir
        bad = str((self.vault / "notes" / "deep").resolve())

        def _fake(path):  # type: ignore[no-untyped-def]
            if str(path) == bad:
                raise PermissionError("denied")
            return real_scandir(path)

        with mock.patch.object(search_index.os, "scandir", _fake):
            found = search._walk_vault_markdown(self.vault)
        self.assertEqual(set(found), {"notes/a.md"})


class TestIncrementalSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.vault = self.root / "vault"
        self.db = self.root / "index.db"
        self.a = _write(self.vault / "notes" / "a.md", "# Alpha\n\nzebrafish original body\n")
        self.b = _write(self.vault / "notes" / "b.md", "# Beta\n\nsecond note\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _sync(self, **kw):  # type: ignore[no-untyped-def]
        return search.sync_index(self.vault, self.db, auto_sync_ttl=0.0, **kw)

    def _find(self, q: str) -> list:
        res = search.search_vault(
            q, vault_dir=self.vault, db_path=self.db, log_query=False, semantic=False, auto_sync_ttl=0.0
        )
        return [r["rel_path"] for r in res["results"]]

    def test_initial_sync_adds_everything(self) -> None:
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (2, 0, 0))
        self.assertEqual(info["total"], 2)

    def test_noop_sync_changes_nothing(self) -> None:
        self._sync()
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (0, 0, 0))

    def test_new_file_is_added(self) -> None:
        self._sync()
        _write(self.vault / "notes" / "c.md", "# Gamma\n\nquokka sighting\n")
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (1, 0, 0))
        self.assertEqual(self._find("quokka"), ["notes/c.md"])

    def test_size_change_triggers_update_and_reindex(self) -> None:
        self._sync()
        self.assertEqual(self._find("zebrafish"), ["notes/a.md"])
        self.a.write_text("# Alpha\n\naxolotl replacement body that is longer\n", encoding="utf-8")
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (0, 1, 0))
        self.assertEqual(self._find("zebrafish"), [])
        self.assertEqual(self._find("axolotl"), ["notes/a.md"])

    def test_mtime_only_change_triggers_update(self) -> None:
        self._sync()
        st = self.b.stat()
        os.utime(self.b, (st.st_atime + 500, st.st_mtime + 500))
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (0, 1, 0))

    def test_deleted_file_is_removed_from_index(self) -> None:
        self._sync()
        self.a.unlink()
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (0, 0, 1))
        self.assertEqual(self._find("zebrafish"), [])
        stats = search.get_index_stats(self.db, vault_dir=self.vault)
        self.assertEqual(stats["total_notes"], 1)

    def test_mixed_add_update_delete_in_one_pass(self) -> None:
        self._sync()
        self.a.unlink()
        self.b.write_text("# Beta\n\nchanged contents of the second note\n", encoding="utf-8")
        _write(self.vault / "notes" / "d.md", "# Delta\n\nnew\n")
        info = self._sync()
        self.assertEqual((info["added"], info["updated"], info["deleted"]), (1, 1, 1))
        self.assertEqual(info["total"], 2)

    def test_ttl_skips_rescan_but_force_rebuilds(self) -> None:
        self._sync()
        _write(self.vault / "notes" / "late.md", "# Late\n\nlate arrival\n")
        skipped = search.sync_index(self.vault, self.db, auto_sync_ttl=3600.0)
        self.assertTrue(skipped["skipped"])
        self.assertEqual(skipped["total"], 2)
        forced = search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=3600.0)
        self.assertEqual(forced["total"], 3)
        self.assertFalse(forced.get("skipped", False))

    def test_file_moved_into_private_dir_is_purged(self) -> None:
        self._sync()
        (self.vault / "private-vault").mkdir()
        self.a.rename(self.vault / "private-vault" / "a.md")
        info = self._sync()
        self.assertEqual(info["deleted"], 1)
        self.assertEqual(self._find("zebrafish"), [])

    def test_stats_report_tier_counts(self) -> None:
        self._sync()
        stats = search.get_index_stats(self.db, vault_dir=self.vault)
        self.assertTrue(stats["exists"])
        self.assertEqual(stats["total_notes"], 2)

    def test_index_single_file_builds_meta_and_fts_rows(self) -> None:
        meta, fts = search._index_single_file("notes/a.md", self.a, 1.5, 12)
        self.assertEqual(meta[0], "notes/a.md")
        self.assertEqual(meta[1:3], (1.5, 12))
        self.assertEqual(meta[5], "Alpha")
        self.assertEqual(len(fts), 8)
        self.assertEqual(fts[0], "notes/a.md")
        self.assertIn("zebrafish", fts[7])

    def test_schema_is_idempotent_and_readonly_connection_rejects_writes(self) -> None:
        conn = sqlite3.connect(str(self.db))
        try:
            search._ensure_schema(conn)
            search._ensure_schema(conn)
            conn.commit()
        finally:
            conn.close()
        ro = search._connect_readonly(self.db)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                ro.execute("CREATE TABLE should_fail (x INTEGER)")
        finally:
            ro.close()

    def test_resolve_private_dirs_merges_extra_names(self) -> None:
        resolved = search._resolve_private_dirs(self.vault, frozenset({" Extra-Dir/ ", ""}))
        self.assertIn("private-vault", resolved)
        self.assertIn("Extra-Dir", resolved)


class TestChunkFtsFallbackAccuracy(unittest.TestCase):
    NOTE = (
        "---\n"
        "title: Ops Handbook\n"
        "---\n\n"
        "# Ops Handbook\n\n"
        "Welcome to the general operations overview which mentions many assorted topics briefly.\n\n"
        "## 네트워크 설정\n\n"
        "방화벽 규칙과 포트 정책을 설명합니다. 충분히 긴 문장으로 작성된 본문입니다.\n\n"
        "## 메모리 튜닝\n\n"
        "컨테이너에서 힙 크기와 제한을 조정하여 OOM 을 방지하는 방법을 설명합니다.\n\n"
        "## 도커 배포\n\n"
        "도커를 사용한 배포 절차와 롤백 방법을 순서대로 정리합니다. 충분한 길이입니다.\n"
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.db = Path(self._tmp.name) / "index.db"
        _write(self.vault / "ops.md", self.NOTE)
        self.fts = [{"rel_path": "ops.md", "title": "Ops Handbook", "tier": "other", "score": 5.0}]

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _top(self, terms, **kw):  # type: ignore[no-untyped-def]
        return sem.extract_fts_chunks(self.vault, self.fts, terms, **kw)

    def test_korean_inflected_query_prefers_matching_section_over_preamble(self) -> None:
        out = self._top(["메모리에서"])
        self.assertEqual(out[0]["heading"], "메모리 튜닝")
        self.assertEqual(out[0]["match_mode"], "fts_chunk_fallback")
        preamble = [c for c in out if c["heading"] == "Ops Handbook"]
        for item in preamble:
            self.assertLess(item["score"], out[0]["score"])

    def test_object_particle_query_matches_docker_section(self) -> None:
        self.assertEqual(self._top(["도커를"])[0]["heading"], "도커 배포")

    def test_inflected_query_matches_unaffixed_heading_stem(self) -> None:
        self.assertEqual(self._top(["네트워크를"])[0]["heading"], "네트워크 설정")

    def test_multi_term_query_returns_both_sections_above_preamble(self) -> None:
        out = self._top(["도커를", "메모리에서"], limit=8)
        headings = [c["heading"] for c in out]
        self.assertEqual(set(headings[:2]), {"도커 배포", "메모리 튜닝"})

    def test_zero_hit_chunks_receive_reduced_note_bonus(self) -> None:
        out = self._top(["nonexistentterm"], limit=8)
        note_bonus = 5.0 * 0.15 + 1.0
        self.assertTrue(out)
        for item in out:
            self.assertLess(item["score"], note_bonus)
            expected_mult = 0.35 if item["heading"] == "Ops Handbook" else 0.85
            self.assertAlmostEqual(item["score"], round(expected_mult * note_bonus, 4), places=3)

    def test_hit_chunks_receive_full_note_bonus(self) -> None:
        out = self._top(["메모리"])
        note_bonus = 5.0 * 0.15 + 1.0
        self.assertGreater(out[0]["score"], note_bonus)

    def test_heading_match_outweighs_body_only_match(self) -> None:
        note = (
            "# Guide\n\n"
            "## Tuning Overview\n\nGeneric words about tuning appear in this section body for sure.\n\n"
            "## Other Topic\n\nThis other section mentions the tuning parameter once in passing text.\n"
        )
        _write(self.vault / "guide.md", note)
        fts = [{"rel_path": "guide.md", "title": "Guide", "tier": "other", "score": 1.0}]
        out = sem.extract_fts_chunks(self.vault, fts, ["tuning"], limit=8)
        by_heading = {c["heading"]: c["score"] for c in out}
        self.assertGreater(by_heading["Tuning Overview"], by_heading["Other Topic"])
        self.assertEqual(out[0]["heading"], "Tuning Overview")

    def test_multi_group_coverage_bonus(self) -> None:
        note = (
            "# Guide\n\n"
            "## Both Terms\n\nThe docker daemon limits memory for every container started here.\n\n"
            "## Only Docker\n\nDocker docker docker docker appears here with no other relevant word.\n"
        )
        _write(self.vault / "g2.md", note)
        fts = [{"rel_path": "g2.md", "title": "Guide", "tier": "other", "score": 1.0}]
        out = sem.extract_fts_chunks(self.vault, fts, ["docker", "memory"], limit=8)
        scores = {c["heading"]: c["score"] for c in out}
        self.assertGreater(scores["Both Terms"], scores["Only Docker"])

    def test_camel_case_heading_matches_split_query_token(self) -> None:
        note = "# Guide\n\n## WorkerPoolSizing\n\nTune the pool of workers carefully for each deployment.\n\n## Misc\n\nUnrelated filler text that is long enough to be a chunk.\n"
        _write(self.vault / "camel.md", note)
        fts = [{"rel_path": "camel.md", "title": "Guide", "tier": "other", "score": 1.0}]
        out = sem.extract_fts_chunks(self.vault, fts, ["worker"], limit=8)
        self.assertEqual(out[0]["heading"], "WorkerPoolSizing")

    def test_private_and_traversal_paths_are_refused(self) -> None:
        _write(self.vault / "private-vault" / "s.md", "# S\n\n## Sec\n\nCANARY_CHUNK_SECRET content long enough to chunk.\n")
        fts = [
            {"rel_path": "private-vault/s.md", "title": "S", "tier": "other", "score": 1.0},
            {"rel_path": "../outside.md", "title": "X", "tier": "other", "score": 1.0},
        ]
        self.assertEqual(sem.extract_fts_chunks(self.vault, fts, ["canary_chunk_secret"]), [])

    def test_limit_and_per_note_cap(self) -> None:
        out = self._top(["도커를", "메모리에서", "네트워크를"], limit=2)
        self.assertEqual(len(out), 2)
        many = self._top(["도커를", "메모리에서", "네트워크를"], limit=8)
        self.assertLessEqual(len([c for c in many if c["rel_path"] == "ops.md"]), 3)

    def test_search_vault_chunks_fallback_is_section_accurate(self) -> None:
        res = search.search_vault(
            "메모리에서 컨테이너",
            vault_dir=self.vault,
            db_path=self.db,
            chunks=True,
            semantic=False,
            log_query=False,
        )
        self.assertEqual(res["mode"], "chunks_fts_fallback")
        self.assertTrue(res["results"])
        self.assertEqual(res["results"][0]["heading"], "메모리 튜닝")
        self.assertTrue(res["results"][0]["line_range"].startswith("L"))

    def test_chunk_markdown_sections_line_numbers_and_split(self) -> None:
        chunks = chunking.chunk_markdown_sections(self.NOTE, title="Ops Handbook")
        headings = [c["heading"] for c in chunks]
        self.assertEqual(headings[0], "Ops Handbook")
        self.assertIn("메모리 튜닝", headings)
        lines = self.NOTE.splitlines()
        mem = next(c for c in chunks if c["heading"] == "메모리 튜닝")
        self.assertTrue(lines[mem["line_start"] - 1].startswith("## 메모리 튜닝"))

    def test_safe_resolve_vault_file_guards(self) -> None:
        root = self.vault.resolve()
        self.assertEqual(chunking._safe_resolve_vault_file(root, "ops.md"), (root / "ops.md").resolve())
        self.assertIsNone(chunking._safe_resolve_vault_file(root, "missing.md"))
        self.assertIsNone(chunking._safe_resolve_vault_file(root, "../etc/passwd"))
        self.assertIsNone(chunking._safe_resolve_vault_file(root, "private-vault/anything.md"))
        self.assertIsNone(chunking._safe_resolve_vault_file(root, ""))

    def test_safe_resolve_blocks_symlink_into_private_dir(self) -> None:
        _write(self.vault / "private-vault" / "s.md", "# S\n")
        if not _make_symlink(self.vault / "link.md", self.vault / "private-vault" / "s.md"):
            self.skipTest("symlinks unsupported")
        self.assertIsNone(chunking._safe_resolve_vault_file(self.vault.resolve(), "link.md"))


class TestCategoryAndQueryLog(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.vault = self.root / "vault"
        self.db = self.root / "index.db"
        _write(self.vault / "notes" / "infra.md", "# Infra\n\ndocker host runbook for servers\n")
        _write(self.vault / "notes" / "dev.md", "# Dev\n\ndocker compose python tooling\n")
        search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop("MD_RAG_NO_LOG", None)

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def _tag_chunk(self, rel_path: str, category: str, heading: str = "H", line_start: int = 1) -> None:
        conn = sqlite3.connect(str(self.db))
        try:
            sem.ensure_semantic_schema(conn)
            conn.execute(
                """
                INSERT INTO chunk_embeddings
                (rel_path, chunk_idx, heading, line_start, line_end, content, content_hash,
                 tier, tier_weight, updated, dim, vec, top_category, cat_scores_json)
                VALUES (?, 0, ?, ?, 3, 'docker', ?, 'other', 1.0, '2026-01-01', 2, ?, ?, '{}')
                """,
                (rel_path, heading, line_start, "h-" + rel_path, sem.pack_f16([1.0, 0.0]), category),
            )
            conn.commit()
        finally:
            conn.close()

    def _search(self, q: str, **kw):  # type: ignore[no-untyped-def]
        kw.setdefault("semantic", False)
        kw.setdefault("log_query", False)
        return search.search_vault(q, vault_dir=self.vault, db_path=self.db, auto_sync_ttl=0.0, **kw)

    def test_resolve_category_aliases(self) -> None:
        self.assertEqual(sem.resolve_category("INFRA"), "infra")
        self.assertEqual(sem.resolve_category(" dev "), "dev")
        self.assertIsNone(sem.resolve_category("definitely-not-a-category"))
        self.assertIsNone(sem.resolve_category(""))

    def test_category_helpers_read_chunk_table(self) -> None:
        self._tag_chunk("notes/infra.md", "infra", heading="Servers", line_start=7)
        conn = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(search._get_category_allowed_paths(conn, "infra"), {"notes/infra.md"})
            self.assertEqual(search._get_category_allowed_paths(conn, "dev"), set())
            heads, lines = search._get_category_chunk_keys(conn, "infra")
            self.assertEqual(heads, {("notes/infra.md", "Servers")})
            self.assertEqual(lines, {("notes/infra.md", 7)})
        finally:
            conn.close()

    def test_category_helpers_tolerate_missing_table(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            self.assertEqual(search._get_category_allowed_paths(conn, "infra"), set())
            self.assertEqual(search._get_category_chunk_keys(conn, "infra"), (set(), set()))
        finally:
            conn.close()

    def test_category_only_filters_to_tagged_notes(self) -> None:
        self._tag_chunk("notes/infra.md", "infra")
        res = self._search("docker", category="infra", category_only=True)
        self.assertEqual([r["rel_path"] for r in res["results"]], ["notes/infra.md"])
        unfiltered = self._search("docker")
        self.assertEqual({r["rel_path"] for r in unfiltered["results"]}, {"notes/infra.md", "notes/dev.md"})

    def test_category_only_with_unpopulated_category_is_empty(self) -> None:
        self._tag_chunk("notes/infra.md", "infra")
        res = self._search("docker", category="dev", category_only=True)
        self.assertEqual(res["count"], 0)
        self.assertTrue(res["ok"])

    def test_category_only_intersects_with_allowed_paths(self) -> None:
        self._tag_chunk("notes/infra.md", "infra")
        self._tag_chunk("notes/dev.md", "infra")
        res = self._search("docker", category="infra", category_only=True, allowed_paths=["notes/dev.md"])
        self.assertEqual([r["rel_path"] for r in res["results"]], ["notes/dev.md"])

    def test_unknown_category_without_category_only_does_not_filter(self) -> None:
        res = self._search("docker", category="not-a-category", category_only=True)
        self.assertEqual(res["count"], 2)

    def test_folder_and_active_only_filters_combine(self) -> None:
        _write(self.vault / "work-logs" / "archive" / "old.md", "# Old\n\ndocker legacy\n")
        res = self._search("docker", folder="notes", active_only=True)
        self.assertTrue(all(r["rel_path"].startswith("notes/") for r in res["results"]))
        res_none = self._search("docker", folder="does-not-exist")
        self.assertEqual(res_none["count"], 0)

    def test_query_log_records_and_aggregates(self) -> None:
        self._search("docker", log_query=True, source="unittest")
        self._search("docker compose", log_query=True, source="unittest")
        self._search("zzzzqqqq", log_query=True, source="unittest")
        usage = search.get_usage_stats(self.db, days=30)
        self.assertTrue(usage["exists"])
        self.assertEqual(usage["total_all_time"], 3)
        self.assertEqual(usage["queries_in_window"], 3)
        self.assertEqual(usage["zero_hit_count"], 1)
        self.assertEqual(usage["by_source"].get("unittest"), 3)
        self.assertTrue(usage["top_queries"])
        self.assertTrue(usage["recent"])
        self.assertIn("zzzzqqqq", [q["query"] if isinstance(q, dict) else q for q in usage["zero_hit_queries"]])
        report = search._format_usage_report(usage)
        self.assertIsInstance(report, str)
        self.assertIn("docker", report)

    def test_log_query_false_and_env_opt_out_write_nothing(self) -> None:
        self._search("docker", log_query=False)
        with mock.patch.dict(os.environ, {"MD_RAG_NO_LOG": "1"}):
            self._search("docker", log_query=True)
            self.assertFalse(search.record_query_log(self.db, query="docker"))
        self.assertEqual(search.get_usage_stats(self.db)["total_all_time"], 0)

    def test_read_only_search_never_logs(self) -> None:
        self._search("docker", log_query=True, read_only=True)
        self.assertEqual(search.get_usage_stats(self.db)["total_all_time"], 0)

    def test_record_query_log_rejects_blank_query_and_truncates(self) -> None:
        self.assertFalse(search.record_query_log(self.db, query="   "))
        self.assertTrue(search.record_query_log(self.db, query="x" * 500, folder="/a\\b/", hit_count=2, top1_path="n.md"))
        conn = sqlite3.connect(str(self.db))
        try:
            q, folder = conn.execute("SELECT query, folder FROM query_log").fetchone()
        finally:
            conn.close()
        self.assertEqual(len(q), 200)
        self.assertEqual(folder, "a/b")

    def test_query_log_sliding_cap(self) -> None:
        for i in range(6):
            self.assertTrue(search.record_query_log(self.db, query=f"query {i}", max_rows=3))
        self.assertEqual(search.get_usage_stats(self.db)["total_all_time"], 3)

    def test_clear_query_log_returns_deleted_count(self) -> None:
        for i in range(4):
            search.record_query_log(self.db, query=f"q{i}")
        self.assertEqual(search.clear_query_log(self.db), 4)
        self.assertEqual(search.clear_query_log(self.db), 0)
        self.assertEqual(search.get_usage_stats(self.db)["total_all_time"], 0)
        self.assertEqual(search.clear_query_log(self.root / "missing.db"), 0)

    def test_usage_stats_for_missing_db_is_empty_and_report_renders(self) -> None:
        usage = search.get_usage_stats(self.root / "missing.db")
        self.assertFalse(usage["exists"])
        self.assertEqual(usage["total_all_time"], 0)
        self.assertIn("(none)", search._format_usage_report(usage))

    def test_low_coverage_notes_are_damped_below_full_matches(self) -> None:
        _write(self.vault / "cov" / "full.md", "# Full\n\nkafka and zookeeper coordinate the cluster.\n")
        _write(self.vault / "cov" / "partial.md", "# Partial\n\nkafka kafka kafka kafka kafka topics only.\n")
        res = self._search("kafka zookeeper", folder="cov")
        paths = [r["rel_path"] for r in res["results"]]
        self.assertEqual(paths[0], "cov/full.md")
        self.assertIn("cov/partial.md", paths)
        scores = {r["rel_path"]: r["score"] for r in res["results"]}
        self.assertGreater(scores["cov/full.md"], scores["cov/partial.md"])

    def test_results_do_not_leak_internal_fields(self) -> None:
        res = self._search("docker")
        for item in res["results"]:
            self.assertFalse([k for k in item if k.startswith("_")])
        stripped = search._strip_internal_fields([{"a": 1, "_b": 2}])
        self.assertEqual(stripped, [{"a": 1}])

    def test_extract_snippet_prefers_best_line_and_truncates(self) -> None:
        raw = "---\ntitle: T\n---\n\nunrelated line\n" + ("filler " * 80) + "needle target here " + ("tail " * 80) + "\n"
        snip = search.extract_snippet(raw, ["needle"], "needle", max_len=60)
        self.assertLessEqual(len(snip), 62)
        self.assertIn("needle", snip)
        self.assertEqual(search.extract_snippet("", ["x"], "x"), "")

    def test_snippet_never_reads_symlink_target_outside_vault(self) -> None:
        outside = _write(self.root / "outside.md", "# O\n\nOUTSIDE_SNIPPET_CANARY docker\n")
        victim = self.vault / "notes" / "victim.md"
        _write(victim, "# Victim\n\ndocker placeholder text\n")
        search.sync_index(self.vault, self.db, force=True, auto_sync_ttl=0.0)
        victim.unlink()
        if not _make_symlink(victim, outside):
            self.skipTest("symlinks unsupported")
        res = self._search("victim docker", read_only=True)
        for item in res["results"]:
            self.assertNotIn("OUTSIDE_SNIPPET_CANARY", item.get("snippet", ""))

    def test_query_plan_synonyms_phrases_and_archive_intent(self) -> None:
        plan = search._build_query_plan("out of memory legacy")
        self.assertTrue(plan["is_archival_query"])
        self.assertTrue(plan["groups"])
        self.assertEqual(search._build_query_plan("   ")["groups"], [])
        exprs = search._expand_synonym_exprs("docker")
        self.assertTrue(any("도커" in e for e in exprs))

    def test_fts_quote_escapes_embedded_quotes(self) -> None:
        self.assertEqual(search._fts_quote('a"b'), '"a""b"')
        self.assertEqual(search._fts_quote("plain"), '"plain"')

    def test_parse_recent_bonus_monotonic(self) -> None:
        now = time.time()
        fresh = search._parse_recent_bonus(time.strftime("%Y-%m-%d"), now)
        stale = search._parse_recent_bonus("2001-01-01", now - 86400 * 365 * 20)
        self.assertGreaterEqual(fresh, stale)
        self.assertGreater(search._parse_recent_bonus("", 0.0), 0.0)


if __name__ == "__main__":
    unittest.main()
