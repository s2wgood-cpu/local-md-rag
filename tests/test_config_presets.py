"""Tests for opt-in locale presets keeping default OSS behavior 100% English."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from local_md_rag import auditor, config, graph, log_append, search, web_ui

PERSONAL_MARKERS = (
    "작업-로그",
    "📌 현재 유효 상태",
    ".raw_archives",
    "_legacy_drafts",
    "00_작업로그_종합_인덱스",
)


def _flatten_values(mapping: dict[str, object]) -> list[str]:
    items: list[str] = []
    for val in mapping.values():
        if isinstance(val, (tuple, list, set, frozenset)):
            items.extend(str(x) for x in val)
        else:
            items.append(str(val))
    return items


class TestLocalePresets(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.vault.mkdir(parents=True)
        self._env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self._env_patch.start()
        os.environ.pop("MD_RAG_LOCALE_PRESET", None)
        os.environ.pop("MD_RAG_WORKLOG_DIR", None)

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_default_preset_has_zero_personal_or_korean_markers(self) -> None:
        self.assertEqual(config.get_locale_preset(self.vault), "default")
        conv = config.get_vault_conventions(self.vault)
        flat = _flatten_values(conv)
        for marker in PERSONAL_MARKERS:
            self.assertFalse(any(marker in item for item in flat), f"Found {marker!r} in default preset")

        # Returned dict is a copy; mutating it must not mutate LOCALE_PRESETS
        conv["worklog_dirs"] = ("mutated",)
        self.assertEqual(config.LOCALE_PRESETS["default"]["worklog_dirs"], ("work-logs",))

        # Exact default values
        default_conv = config.LOCALE_PRESETS["default"]
        self.assertEqual(default_conv["worklog_dirs"], ("work-logs",))
        self.assertEqual(default_conv["project_subpath"], "projects")
        self.assertEqual(default_conv["archive_subpath"], "archive")
        self.assertEqual(default_conv["archive_dir_markers"], ("_archive", "archive", "archives"))
        self.assertEqual(default_conv["index_stems"], ("readme", "index", "00_index"))
        self.assertEqual(default_conv["active_state_headings"], ("Active State",))
        self.assertEqual(default_conv["project_top_dirs"], ("projects", "work-logs"))

        # Module-level defaults in auditor and log_append are pure English
        for marker in PERSONAL_MARKERS:
            self.assertNotIn(marker, auditor.DEFAULT_ARCHIVE_MARKERS)
            self.assertNotIn(marker, auditor.ARCHIVE_DIR_NAMES)
            self.assertNotIn(marker, auditor.INDEX_STEMS)
        self.assertIsNone(log_append.STATE_SECTION_RE.search("## 📌 현재 유효 상태\n- **A**: 1\n"))
        self.assertIsNotNone(log_append.STATE_SECTION_RE.search("## Active State\n- **A**: 1\n"))

        # Korean FTS5 tokenization remains intact even under default preset
        toks = search.tokenize_ko_hybrid("컨테이너에서 메모리 부족")
        self.assertIn("컨테이너", toks)
        self.assertIn("메모리", toks)

    def test_auto_detection_and_resolution_precedence(self) -> None:
        # Empty vault -> default
        self.assertEqual(config.get_locale_preset(self.vault), "default")
        self.assertEqual(config.resolve_worklog_dir(self.vault), self.vault / "work-logs")

        # File (not dir) named 작업-로그 -> default
        ko_file = self.vault / "작업-로그"
        ko_file.write_text("not a dir", encoding="utf-8")
        self.assertEqual(config.get_locale_preset(self.vault), "default")
        ko_file.unlink()

        # Only 작업-로그/ dir -> auto-detect ko
        (self.vault / "작업-로그").mkdir()
        self.assertEqual(config.get_locale_preset(self.vault), "ko")
        self.assertEqual(config.resolve_worklog_dir(self.vault), self.vault / "작업-로그")
        wl, proj, arch = config.resolve_worklog_subdirs(self.vault)
        self.assertEqual((wl.name, proj.name, arch.name), ("작업-로그", "프로젝트", "아카이브"))

        # .md-rag.json overrides auto-detect
        cfg_file = self.vault / ".md-rag.json"
        cfg_file.write_text(json.dumps({"locale_preset": "default"}), encoding="utf-8")
        self.assertEqual(config.get_locale_preset(self.vault), "default")
        self.assertEqual(config.resolve_worklog_dir(self.vault), self.vault / "work-logs")

        # Env overrides .md-rag.json
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "KO"}):
            self.assertEqual(config.get_locale_preset(self.vault), "ko")
            # Explicit arg overrides env
            self.assertEqual(config.get_locale_preset(self.vault, explicit="default"), "default")

        # Unknown preset falls back cleanly to default
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "fr"}):
            self.assertEqual(config.get_locale_preset(self.vault), "default")
        self.assertEqual(config.get_locale_preset(self.vault, explicit="unknown"), "default")

        # Both work-logs/ and 작업-로그/ present -> default (no auto-detect)
        cfg_file.unlink()
        (self.vault / "work-logs").mkdir()
        self.assertEqual(config.get_locale_preset(self.vault), "default")
        self.assertEqual(config.resolve_worklog_dir(self.vault), self.vault / "work-logs")
        wl2, proj2, arch2 = config.resolve_worklog_subdirs(self.vault)
        self.assertEqual((wl2.name, proj2.name, arch2.name), ("work-logs", "projects", "archive"))

    def test_auditor_default_vs_ko_preset(self) -> None:
        (self.vault / "work-logs").mkdir()
        (self.vault / "work-logs" / "00_INDEX.md").write_text("# Index\n", encoding="utf-8")
        (self.vault / "work-logs" / "00_작업로그_종합_인덱스.md").write_text("# KO Index\n", encoding="utf-8")
        (self.vault / ".raw_archives").mkdir()
        (self.vault / ".raw_archives" / "old.md").write_text("# Old\n", encoding="utf-8")
        (self.vault / "_legacy_drafts").mkdir()
        (self.vault / "_legacy_drafts" / "draft.md").write_text("# Draft\n", encoding="utf-8")
        (self.vault / "아카이브").mkdir()
        (self.vault / "아카이브" / "ko_arch.md").write_text("# KO Arch\n", encoding="utf-8")

        # Under default, personal archive/index markers are NOT treated as archive/index
        report_default = auditor.audit_vault(self.vault)
        self.assertEqual(report_default["archived_files"], 0)
        self.assertIn("work-logs/00_작업로그_종합_인덱스.md", report_default["orphan_nodes"])
        self.assertIn(".raw_archives/old.md", report_default["orphan_nodes"])
        self.assertIn("_legacy_drafts/draft.md", report_default["orphan_nodes"])
        self.assertIn("아카이브/ko_arch.md", report_default["orphan_nodes"])

        # Under MD_RAG_LOCALE_PRESET=ko, all Korean/legacy markers are active
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "ko"}):
            report_env = auditor.audit_vault(self.vault)
        self.assertEqual(report_env["archived_files"], 3)
        self.assertEqual(report_env["orphan_nodes"], [])
        self.assertTrue(report_env["is_healthy"], f"Unexpected issues: {report_env}")

        # Under .md-rag.json {"locale_preset": "ko"}, same behavior
        (self.vault / ".md-rag.json").write_text(json.dumps({"locale_preset": "ko"}), encoding="utf-8")
        report_cfg = auditor.audit_vault(self.vault)
        self.assertEqual(report_cfg["archived_files"], 3)
        self.assertEqual(report_cfg["orphan_nodes"], [])
        self.assertTrue(report_cfg["is_healthy"], f"Unexpected issues: {report_cfg}")

    def test_log_append_default_vs_ko_active_state_heading(self) -> None:
        ko_text = (
            "---\ntitle: Demo\nupdated: 2026-12-01\n---\n\n"
            "## 📌 현재 유효 상태\n\n"
            "- **Pool**: 5\n\n"
            "---\n\n"
            "<!-- LOG_TOP -->\n"
        )
        # Under default, Korean heading is NOT matched
        self.assertEqual(log_append.inspect_state_block(ko_text)["bullets"], 0)
        self.assertEqual(
            log_append.upsert_state_lines(ko_text, ["- **Pool**: 20"]),
            ko_text,
        )

        # Under MD_RAG_LOCALE_PRESET=ko, Korean heading IS matched
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "ko"}):
            self.assertEqual(log_append.inspect_state_block(ko_text)["bullets"], 1)
            updated = log_append.upsert_state_lines(ko_text, ["- **Pool**: 20"])
            self.assertIn("- **Pool**: 20", updated)
            self.assertNotIn("- **Pool**: 5", updated)

        # Under .md-rag.json {"locale_preset": "ko"}, append_entry updates Korean Active State
        (self.vault / ".md-rag.json").write_text(json.dumps({"locale_preset": "ko"}), encoding="utf-8")
        proj_dir = self.vault / "work-logs" / "projects"
        proj_dir.mkdir(parents=True)
        master = proj_dir / "ko-app.md"
        master.write_text(ko_text, encoding="utf-8")

        log_append.append_entry(
            "ko-app",
            "Bump pool",
            "- **Change**: raised pool",
            vault_dir=self.vault,
            timestamp="2026-12-02 10:00",
            state_add=["- **Pool**: 30"],
        )
        after = master.read_text(encoding="utf-8")
        self.assertIn("- **Pool**: 30", after)
        self.assertNotIn("- **Pool**: 5", after)

        # Pattern helper is LRU-cached
        p1 = log_append._build_active_state_patterns(("Active State",))
        p2 = log_append._build_active_state_patterns(("Active State",))
        self.assertIs(p1, p2)

    def test_search_classify_tier_and_sync_default_vs_ko(self) -> None:
        cases = [
            (".raw_archives/old.md", "other", "raw_archive"),
            ("_legacy_drafts/draft.md", "other", "raw_archive"),
            ("작업-로그/아카이브/proj_prev.md", "other", "archive"),
            ("작업-로그/프로젝트/app.md", "other", "active_core"),
            ("작업-로그/00_작업로그_종합_인덱스.md", "other", "active_core"),
            ("규칙-및-가이드/rule.md", "other", "active_core"),
            ("지식노트/guide.md", "other", "active_knowledge"),
            ("지식노트/카탈로그/list.md", "other", "catalog"),
            ("프로젝트/demo.md", "other", "active_project"),
            ("작업-로그/misc.md", "other", "active_project"),
        ]
        # Default preset does not apply personal/KO tier rules
        for rel, default_tier, _ in cases:
            with self.subTest(mode="default", rel=rel):
                tier, weight = search.classify_tier(rel, vault_dir=self.vault)
                self.assertEqual(tier, default_tier)
                self.assertEqual(weight, 1.0)

        # Standard English tiers still work under default
        self.assertEqual(search.classify_tier("work-logs/projects/app.md")[0], "active_core")
        self.assertEqual(search.classify_tier("work-logs/archive/app_prev.md")[0], "archive")
        self.assertEqual(search.classify_tier("_archive/raw.md")[0], "raw_archive")

        # MD_RAG_LOCALE_PRESET=ko enables all KO tier rules
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "ko"}):
            for rel, _, ko_tier in cases:
                with self.subTest(mode="env_ko", rel=rel):
                    self.assertEqual(search.classify_tier(rel)[0], ko_tier)

        # .md-rag.json {"locale_preset": "ko"} propagates into sync_index
        (self.vault / ".md-rag.json").write_text(json.dumps({"locale_preset": "ko"}), encoding="utf-8")
        (self.vault / "작업-로그" / "프로젝트").mkdir(parents=True)
        (self.vault / "작업-로그" / "아카이브").mkdir(parents=True)
        (self.vault / ".raw_archives").mkdir(parents=True)
        (self.vault / "작업-로그" / "프로젝트" / "app.md").write_text("# App\n", encoding="utf-8")
        (self.vault / "작업-로그" / "아카이브" / "old.md").write_text("# Old\n", encoding="utf-8")
        (self.vault / ".raw_archives" / "raw.md").write_text("# Raw\n", encoding="utf-8")

        db_path = Path(self._tmp.name) / "index.db"
        search.sync_index(self.vault, db_path, force=True, auto_sync_ttl=0.0)
        conn = sqlite3.connect(str(db_path))
        try:
            tiers = dict(conn.execute("SELECT rel_path, tier FROM notes_meta").fetchall())
        finally:
            conn.close()
        self.assertEqual(tiers["작업-로그/프로젝트/app.md"], "active_core")
        self.assertEqual(tiers["작업-로그/아카이브/old.md"], "archive")
        self.assertEqual(tiers[".raw_archives/raw.md"], "raw_archive")

    def test_graph_and_web_ui_default_vs_ko_preset(self) -> None:
        (self.vault / "아카이브").mkdir(parents=True)
        (self.vault / "아카이브" / "ko_arch.md").write_text("# KO Arch\n", encoding="utf-8")
        (self.vault / ".raw_archives").mkdir(parents=True)
        (self.vault / ".raw_archives" / "raw.md").write_text("# Raw\n", encoding="utf-8")
        (self.vault / "_legacy_drafts").mkdir(parents=True)
        (self.vault / "_legacy_drafts" / "draft.md").write_text("# Draft\n", encoding="utf-8")
        (self.vault / "작업-로그" / "프로젝트").mkdir(parents=True)
        (self.vault / "작업-로그" / "00_작업로그_종합_인덱스.md").write_text("# KO Index\n", encoding="utf-8")
        (self.vault / "작업-로그" / "프로젝트" / "ko_app.md").write_text(
            "---\n"
            "title: KO App Log\n"
            "updated: 2026-12-23\n"
            "---\n\n"
            "# KO App\n\n"
            "## 📌 현재 유효 상태\n\n"
            "- **Pool**: 16\n\n"
            "---\n\n"
            "<!-- LOG_TOP -->\n\n"
            "### 2026-12-23 10:00 - Init\n"
            "- Initialized service.\n",
            encoding="utf-8",
        )
        (self.vault / "지식노트").mkdir(parents=True)
        (self.vault / "지식노트" / "guide.md").write_text("# Guide\n", encoding="utf-8")

        db_path = Path(self._tmp.name) / "ui_preset.db"
        backend = web_ui.VaultUIBackend(self.vault, db_path, read_only=True)

        # Default preset must stay strictly English-only
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "default"}):
            g_def = graph.build_vault_graph(
                self.vault, None, include_archive=True, include_semantic_bridges=False
            )
            nodes_def = {n["id"]: n for n in g_def["nodes"]}
            self.assertFalse(nodes_def["아카이브/ko_arch.md"]["is_archive"])
            self.assertFalse(nodes_def[".raw_archives/raw.md"]["is_archive"])
            self.assertFalse(nodes_def["_legacy_drafts/draft.md"]["is_archive"])
            self.assertTrue(nodes_def["작업-로그/00_작업로그_종합_인덱스.md"]["is_orphan"])
            self.assertFalse(nodes_def["작업-로그/프로젝트/ko_app.md"]["has_active_state"])

            note_def = backend.get_note("작업-로그/프로젝트/ko_app.md")
            self.assertEqual(note_def["active_state"], [])
            self.assertEqual(note_def["tier"], "other")

        # Opt-in ko preset recognizes archives, index stem, Active State heading, and tiers
        with mock.patch.dict(os.environ, {"MD_RAG_LOCALE_PRESET": "ko"}):
            g_ko = graph.build_vault_graph(
                self.vault, None, include_archive=True, include_semantic_bridges=False
            )
            nodes_ko = {n["id"]: n for n in g_ko["nodes"]}
            self.assertTrue(nodes_ko["아카이브/ko_arch.md"]["is_archive"])
            self.assertTrue(nodes_ko[".raw_archives/raw.md"]["is_archive"])
            self.assertTrue(nodes_ko["_legacy_drafts/draft.md"]["is_archive"])
            self.assertFalse(nodes_ko["작업-로그/00_작업로그_종합_인덱스.md"]["is_orphan"])
            self.assertTrue(nodes_ko["작업-로그/프로젝트/ko_app.md"]["has_active_state"])

            note_ko = backend.get_note("작업-로그/프로젝트/ko_app.md")
            self.assertEqual(note_ko["active_state"], ["**Pool**: 16"])
            self.assertEqual(note_ko["tier"], "active_core")

            guide_ko = backend.get_note("지식노트/guide.md")
            self.assertEqual(guide_ko["tier"], "active_knowledge")

            wl_ko = backend.list_worklogs()
            self.assertEqual(len(wl_ko["worklogs"]), 1)
            self.assertEqual(wl_ko["worklogs"][0]["slug"], "ko_app")
            self.assertEqual(wl_ko["worklogs"][0]["active_state"], ["**Pool**: 16"])


class TestEmbedSSRF(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name)
        (self.vault / ".md-rag.json").write_text(
            json.dumps({"embed_url": "http://10.0.0.5:8080/v1/embeddings"}), encoding="utf-8"
        )
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        for k in ("MD_RAG_EMBED_URL", "MD_RAG_EMBED_URLS", "MD_RAG_TRUST_VAULT_CONFIG"):
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_vault_embed_url_ignored_by_default(self) -> None:
        self.assertEqual(config.get_embed_urls(vault_dir=self.vault), [])

    def test_vault_embed_url_trusted(self) -> None:
        self.assertEqual(len(config.get_embed_urls(vault_dir=self.vault, trust_vault_config=True)), 1)
        os.environ["MD_RAG_TRUST_VAULT_CONFIG"] = "1"
        self.assertEqual(len(config.get_embed_urls(vault_dir=self.vault)), 1)
        self.assertEqual(config.get_embed_urls(vault_dir=self.vault, trust_vault_config=False), [])

    def test_metadata_hosts_blocked(self) -> None:
        bad = [
            "http://169.254.169.254/latest",
            "http://[::ffff:169.254.169.254]/latest",
            "http://[fd00:ec2::254]/latest",
            "http://[fe80::1]:8080/x",
            "http://0.0.0.0:8080/x",
            "http://metadata.google.internal/x",
        ]
        for u in bad:
            self.assertTrue(config.is_disallowed_embed_url(u), u)
        self.assertTrue(config.is_disallowed_embed_url(""))
        self.assertFalse(config.is_disallowed_embed_url("http://127.0.0.1:8080/v1/embeddings"))
        self.assertFalse(config.is_disallowed_embed_url("http://93.184.216.34:8080/v1/embeddings"))
        self.assertEqual(config.get_embed_urls(embed_urls=bad), [])
        os.environ["MD_RAG_EMBED_URLS"] = ",".join(bad)
        self.assertEqual(config.get_embed_urls(), [])
        (self.vault / ".md-rag.json").write_text(
            json.dumps({"embed_urls": bad}), encoding="utf-8"
        )
        self.assertEqual(config.get_embed_urls(vault_dir=self.vault, trust_vault_config=True), [])

    def test_dns_resolved_ssrf_and_rebinding(self) -> None:
        import socket

        def _fake_gai(ip: str):
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            return [(fam, socket.SOCK_STREAM, 6, "", (ip, 8080))]

        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("169.254.169.254")):
            self.assertTrue(config.is_disallowed_embed_url("http://evil-meta.example/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("::ffff:169.254.169.254")):
            self.assertTrue(config.is_disallowed_embed_url("http://evil-v6map.example/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("fd00:ec2::254")):
            self.assertTrue(config.is_disallowed_embed_url("http://evil-aws.example/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("127.0.0.1")):
            self.assertTrue(config.is_disallowed_embed_url("http://rebind.attacker.example/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("::1")):
            self.assertTrue(config.is_disallowed_embed_url("http://rebind-v6.attacker.example/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", side_effect=AssertionError("should skip localhost")):
            self.assertFalse(config.is_disallowed_embed_url("http://localhost:11434/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("192.168.0.210")):
            self.assertFalse(config.is_disallowed_embed_url("http://poco-lan:18082/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", return_value=_fake_gai("93.184.216.34")):
            self.assertFalse(config.is_disallowed_embed_url("https://api.example.com/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", side_effect=socket.gaierror("offline")):
            self.assertFalse(config.is_disallowed_embed_url("http://offline-host.example/v1/embeddings"))
        with mock.patch("local_md_rag.config.socket.getaddrinfo", side_effect=AssertionError("should skip dns")):
            self.assertFalse(config.is_disallowed_embed_url("http://skip-dns.example/v1/embeddings", resolve_dns=False))


if __name__ == "__main__":
    unittest.main()
