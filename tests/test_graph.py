"""Tests for the knowledge graph extractor (src/local_md_rag/graph.py)."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from local_md_rag import graph, search, semantic


def _insert_chunk_embedding(
    conn: sqlite3.Connection,
    rel_path: str,
    chunk_idx: int,
    heading: str,
    vec: list[float],
    *,
    tier: str = "active_knowledge",
    top_category: str = "dev",
) -> None:
    blob = semantic.pack_f16(vec)
    conn.execute(
        """
        INSERT INTO chunk_embeddings
        (rel_path, chunk_idx, heading, line_start, line_end, content, content_hash,
         tier, tier_weight, updated, dim, vec, top_category, cat_scores_json)
        VALUES (?, ?, ?, 1, 10, 'sample text', ?, ?, 1.0, '2026-12-23', ?, ?, ?, '{}')
        """,
        (rel_path, chunk_idx, heading, f"hash-{rel_path}-{chunk_idx}", tier, len(vec), blob, top_category),
    )


class TestVaultGraph(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.db_path = self.vault / ".local-md-rag" / "index.db"
        (self.vault / "work-logs" / "projects").mkdir(parents=True)
        (self.vault / "work-logs" / "archive").mkdir(parents=True)
        (self.vault / "knowledge").mkdir(parents=True)
        (self.vault / "private-vault").mkdir(parents=True)

        # Notes
        (self.vault / "work-logs" / "00_INDEX.md").write_text(
            "---\ntitle: Worklog Index\nupdated: 2026-12-23\n---\n\n# Index\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "projects" / "sample-api.md").write_text(
            "---\n"
            "title: Sample API\n"
            "updated: 2026-12-23\n"
            "---\n\n"
            "# Sample API\n\n"
            "## Active State\n\n"
            "- **Status**: Running\n\n"
            "Links: [[knowledge/alpha|Alpha Guide]], [[knowledge/alpha#Details]], [[sample-api]], "
            "[[work-logs/archive/old_prev]], [[diagram.png]]\n\n"
            "Inline fake: `[[fake-inline]]`\n\n"
            "```md\n[[fake-fenced-bt]]\n```\n\n"
            "~~~md\n[[fake-fenced-tilde]]\n~~~\n\n"
            "Private ref: [[secret]]\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "alpha.md").write_text(
            "# Alpha Guide\n\nSee [[beta]] for details.\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "beta.md").write_text(
            "# Beta Note\n\nStandalone target linked by alpha.\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "gamma.md").write_text(
            "# Gamma Note\n\n## 📌 현재 유효 상태\n\n- **OK**: true\n\nSemantically close to alpha.\n",
            encoding="utf-8",
        )
        (self.vault / "knowledge" / "lonely.md").write_text(
            "# Lonely Orphan\n\nNo incoming or outgoing links.\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "archive" / "old_prev.md").write_text(
            "---\ntitle: Old Archive\nupdated: 2026-11-01\n---\n\n# Old Archive\n\nHistorical notes.\n",
            encoding="utf-8",
        )
        (self.vault / "private-vault" / "secret.md").write_text(
            "# Top Secret\n\nNever expose this note!\n",
            encoding="utf-8",
        )
        # Symlink pointing inside private-vault
        (self.vault / "knowledge" / "sneaky_symlink.md").symlink_to(
            self.vault / "private-vault" / "secret.md"
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_db_with_vectors(self) -> None:
        search.sync_index(self.vault, self.db_path, force=True, auto_sync_ttl=0.0)
        conn = sqlite3.connect(str(self.db_path))
        try:
            semantic.ensure_semantic_schema(conn)
            # alpha & beta: already wikilinked, identical vectors -> MUST skip semantic bridge
            # alpha & gamma: NOT wikilinked, very similar vectors -> MUST create semantic bridge
            # lonely: orthogonal vector -> MUST NOT bridge
            _insert_chunk_embedding(
                conn, "knowledge/alpha.md", 0, "Alpha", [1.0, 0.0, 0.0, 0.0], top_category="infra"
            )
            _insert_chunk_embedding(
                conn, "knowledge/alpha.md", 1, "Alpha 2", [0.98, 0.2, 0.0, 0.0], top_category="infra"
            )
            _insert_chunk_embedding(
                conn, "knowledge/beta.md", 0, "Beta", [1.0, 0.0, 0.0, 0.0], top_category="dev"
            )
            _insert_chunk_embedding(
                conn, "knowledge/gamma.md", 0, "Gamma", [0.97, 0.24, 0.0, 0.0], top_category="infra"
            )
            _insert_chunk_embedding(
                conn, "knowledge/lonely.md", 0, "Lonely", [0.0, 0.0, 1.0, 0.0], top_category="docs"
            )
            conn.commit()
        finally:
            conn.close()

    def test_graph_privacy_links_orphans_and_metadata(self) -> None:
        self._build_db_with_vectors()
        g = graph.build_vault_graph(
            self.vault,
            self.db_path,
            include_archive=True,
            include_semantic_bridges=True,
            bridge_min_sim=0.78,
        )

        self.assertTrue(g["ok"])
        self.assertTrue(g["private_excluded_verified"])
        self.assertEqual(g["vault_name"], "vault")
        self.assertIsInstance(g["generated_ms"], float)

        node_map = {n["id"]: n for n in g["nodes"]}
        # Private note and symlink to private note NEVER appear
        for bad in ("private-vault/secret.md", "knowledge/sneaky_symlink.md"):
            self.assertNotIn(bad, node_map)
        for edge in g["edges"]:
            self.assertNotIn("private-vault", edge["source"])
            self.assertNotIn("private-vault", edge["target"])
            self.assertNotIn("sneaky_symlink", edge["source"])
            self.assertNotIn("sneaky_symlink", edge["target"])

        # Metadata checks
        sample = node_map["work-logs/projects/sample-api.md"]
        self.assertEqual(sample["title"], "Sample API")
        self.assertEqual(sample["updated"], "2026-12-23")
        self.assertTrue(sample["has_active_state"])
        self.assertEqual(sample["tier"], "active_core")
        self.assertFalse(sample["is_archive"])
        self.assertEqual(sample["out_degree"], 2)  # alpha (deduped), old_prev; self-loop & fakes ignored

        gamma = node_map["knowledge/gamma.md"]
        self.assertFalse(gamma["has_active_state"])  # Korean heading inactive under default preset
        self.assertEqual(gamma["category"], "infra")
        self.assertEqual(gamma["chunks"], 1)

        # Under opt-in Korean preset, Korean Active State heading is recognized
        old_preset = os.environ.get("MD_RAG_LOCALE_PRESET")
        try:
            os.environ["MD_RAG_LOCALE_PRESET"] = "ko"
            g_ko = graph.build_vault_graph(
                self.vault,
                self.db_path,
                include_archive=True,
                include_semantic_bridges=False,
            )
            ko_map = {n["id"]: n for n in g_ko["nodes"]}
            self.assertTrue(ko_map["knowledge/gamma.md"]["has_active_state"])
        finally:
            if old_preset is None:
                os.environ.pop("MD_RAG_LOCALE_PRESET", None)
            else:
                os.environ["MD_RAG_LOCALE_PRESET"] = old_preset

        alpha = node_map["knowledge/alpha.md"]
        self.assertEqual(alpha["chunks"], 2)
        self.assertEqual(alpha["category"], "infra")
        self.assertEqual(alpha["in_degree"], 1)
        self.assertEqual(alpha["out_degree"], 1)
        self.assertEqual(alpha["degree"], 2)

        # Orphan detection (lonely is orphan, 00_INDEX is not, archive is not)
        self.assertTrue(node_map["knowledge/lonely.md"]["is_orphan"])
        self.assertFalse(node_map["work-logs/00_INDEX.md"]["is_orphan"])
        self.assertFalse(node_map["work-logs/archive/old_prev.md"]["is_orphan"])
        self.assertTrue(node_map["work-logs/archive/old_prev.md"]["is_archive"])
        self.assertEqual(g["stats"]["orphans"], 2)  # gamma (0 wikilinks) + lonely (0 wikilinks)

        # Wikilink edges: no self-loops, deduplicated, no fake code-fenced links
        wl_edges = [(e["source"], e["target"]) for e in g["edges"] if e["type"] == "wikilink"]
        self.assertEqual(
            set(wl_edges),
            {
                ("work-logs/projects/sample-api.md", "knowledge/alpha.md"),
                ("work-logs/projects/sample-api.md", "work-logs/archive/old_prev.md"),
                ("knowledge/alpha.md", "knowledge/beta.md"),
            },
        )

        # Semantic bridges: alpha <-> gamma created; alpha <-> beta skipped (already wikilinked)
        sem_edges = [e for e in g["edges"] if e["type"] == "semantic"]
        sem_pairs = {(e["source"], e["target"]) for e in sem_edges}
        self.assertIn(("knowledge/alpha.md", "knowledge/gamma.md"), sem_pairs)
        self.assertNotIn(("knowledge/alpha.md", "knowledge/beta.md"), sem_pairs)
        self.assertNotIn(("knowledge/beta.md", "knowledge/alpha.md"), sem_pairs)
        # gamma <-> beta also has high similarity and is NOT wikilinked -> allowed bridge
        self.assertIn(("knowledge/beta.md", "knowledge/gamma.md"), sem_pairs)
        # lonely has orthogonal vector -> must not have any bridge
        for src, tgt in sem_pairs:
            self.assertNotEqual(src, "knowledge/lonely.md")
            self.assertNotEqual(tgt, "knowledge/lonely.md")
        self.assertEqual(g["stats"]["semantic_bridges"], len(sem_edges))
        self.assertEqual(g["stats"]["wikilinks"], 3)
        self.assertEqual(g["stats"]["nodes"], len(g["nodes"]))
        self.assertEqual(g["stats"]["categories"]["infra"], 2)

    def test_include_archive_false_filters_nodes_and_edges(self) -> None:
        g = graph.build_vault_graph(
            self.vault,
            db_path=None,
            include_archive=False,
            include_semantic_bridges=False,
        )
        node_ids = {n["id"] for n in g["nodes"]}
        self.assertNotIn("work-logs/archive/old_prev.md", node_ids)
        for edge in g["edges"]:
            self.assertNotEqual(edge["source"], "work-logs/archive/old_prev.md")
            self.assertNotEqual(edge["target"], "work-logs/archive/old_prev.md")
        self.assertEqual(g["stats"]["semantic_bridges"], 0)
        self.assertEqual(g["stats"]["wikilinks"], 2)

    def test_extra_private_dirs_and_missing_vault(self) -> None:
        (self.vault / "extra-hidden").mkdir()
        (self.vault / "extra-hidden" / "nope.md").write_text("# Nope\n", encoding="utf-8")

        g = graph.build_vault_graph(
            self.vault,
            private_dirs=frozenset({"extra-hidden"}),
            include_semantic_bridges=False,
        )
        node_ids = {n["id"] for n in g["nodes"]}
        self.assertNotIn("extra-hidden/nope.md", node_ids)

        missing = graph.build_vault_graph(self.vault / "does-not-exist")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["nodes"], [])


    def test_casefold_private_dir_and_corrupt_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            case_vault = Path(tmpdir) / "vault"
            (case_vault / "knowledge").mkdir(parents=True)
            (case_vault / "knowledge" / "ok.md").write_text("# OK\n", encoding="utf-8")
            upper_priv = case_vault / "Private-Vault"
            upper_priv.mkdir()
            (upper_priv / "upper.md").write_text("# Upper Secret\n", encoding="utf-8")

            corrupt_db = Path(tmpdir) / "corrupt.db"
            corrupt_db.write_bytes(b"not a valid sqlite database")

            g = graph.build_vault_graph(
                case_vault,
                corrupt_db,
                include_semantic_bridges=True,
            )
            self.assertTrue(g["ok"])
            node_ids = {n["id"] for n in g["nodes"]}
            self.assertEqual(node_ids, {"knowledge/ok.md"})
            self.assertEqual(g["stats"]["semantic_bridges"], 0)
            self.assertFalse(g["stats"]["bridges_truncated"])
            self.assertEqual(g["stats"]["bridge_candidate_count"], 0)

    def test_max_bridge_nodes_truncates_and_prioritizes_tiers(self) -> None:
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            v = Path(tmpdir) / "vault"
            db = v / ".local-md-rag" / "index.db"
            (v / "work-logs" / "projects").mkdir(parents=True)
            (v / "work-logs" / "archive").mkdir(parents=True)
            (v / "knowledge").mkdir(parents=True)

            # 5 unlinked notes across tiers with identical vectors:
            # Priority expected:
            # 1. work-logs/00_INDEX.md (active_core)
            # 2. work-logs/projects/proj.md (active_project)
            # 3. knowledge/new_know.md (active_knowledge, newer mtime)
            # Excluded from top 3:
            # 4. knowledge/old_know.md (active_knowledge, older mtime)
            # 5. work-logs/archive/arch_prev.md (archive)
            notes = {
                "work-logs/00_INDEX.md": ("# Core Index\n", 1000.0, "active_core"),
                "work-logs/projects/proj.md": ("# Project\n", 1000.0, "active_project"),
                "knowledge/new_know.md": ("# New Know\n", 5000.0, "active_knowledge"),
                "knowledge/old_know.md": ("# Old Know\n", 2000.0, "active_knowledge"),
                "work-logs/archive/arch_prev.md": ("# Arch\n", 9000.0, "archive"),
            }
            for rp, (txt, mtime, _) in notes.items():
                p = v / rp
                p.write_text(txt, encoding="utf-8")
                os.utime(p, (mtime, mtime))

            search.sync_index(v, db, force=True, auto_sync_ttl=0.0)
            conn = sqlite3.connect(str(db))
            try:
                semantic.ensure_semantic_schema(conn)
                for rp, (_, _, tier) in notes.items():
                    _insert_chunk_embedding(
                        conn, rp, 0, "Sec", [1.0, 0.0, 0.0, 0.0], tier=tier, top_category="dev"
                    )
                conn.commit()
            finally:
                conn.close()

            g = graph.build_vault_graph(
                v,
                db,
                include_archive=True,
                include_semantic_bridges=True,
                bridge_min_sim=0.78,
                max_bridge_nodes=3,
            )
            self.assertTrue(g["ok"])
            self.assertTrue(g["stats"]["bridges_truncated"])
            self.assertEqual(g["stats"]["bridge_candidate_count"], 5)

            sem_nodes = set()
            for e in g["edges"]:
                if e["type"] == "semantic":
                    sem_nodes.add(e["source"])
                    sem_nodes.add(e["target"])
            self.assertEqual(
                sem_nodes,
                {
                    "work-logs/00_INDEX.md",
                    "work-logs/projects/proj.md",
                    "knowledge/new_know.md",
                },
            )
            self.assertNotIn("knowledge/old_know.md", sem_nodes)
            self.assertNotIn("work-logs/archive/arch_prev.md", sem_nodes)

            # Env var MD_RAG_MAX_BRIDGE_NODES is clamped >= 50
            with mock.patch.dict(os.environ, {"MD_RAG_MAX_BRIDGE_NODES": "5"}):
                self.assertEqual(graph._resolve_max_bridge_nodes(None), 50)
            with mock.patch.dict(os.environ, {"MD_RAG_MAX_BRIDGE_NODES": "200"}):
                self.assertEqual(graph._resolve_max_bridge_nodes(None), 200)
            with mock.patch.dict(os.environ, {"MD_RAG_MAX_BRIDGE_NODES": "not-an-int"}):
                self.assertEqual(graph._resolve_max_bridge_nodes(None), graph.DEFAULT_MAX_BRIDGE_NODES)


if __name__ == "__main__":
    unittest.main()
