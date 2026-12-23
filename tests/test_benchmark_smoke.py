"""Fast smoke tests for the reproducible quantitative benchmark suite."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from benchmarks import run_benchmark as rb  # noqa: E402


class TestBenchmarkSuiteSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.corpus = rb.load_corpus(rb.DEFAULT_CORPUS_PATH)
        cls.report = rb.run_full_benchmark(
            corpus_path=rb.DEFAULT_CORPUS_PATH,
            scales=[50],
            repro_cmd="PYTHONPATH=src python3 benchmarks/run_benchmark.py --scales 50",
        )

    def test_corpus_structure_and_zero_pii(self) -> None:
        self.assertGreaterEqual(len(self.corpus["notes"]), 40)
        self.assertGreaterEqual(len(self.corpus["queries"]), 50)
        self.assertIn("canary_note", self.corpus)
        self.assertTrue(self.corpus["canary_note"]["rel_path"].startswith("private-vault/"))

        raw_text = rb.DEFAULT_CORPUS_PATH.read_text(encoding="utf-8")
        # Zero email addresses, phone patterns, or local user home paths
        self.assertIsNone(re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", raw_text))
        self.assertIsNone(re.search(r"\b01[016789]-\d{3,4}-\d{4}\b", raw_text))
        self.assertNotIn("/Users/", raw_text)
        self.assertNotIn("C:\\Users\\", raw_text)
        self.assertNotIn("개인정보", raw_text)

    def test_retrieval_quality_and_zero_secret_leak(self) -> None:
        part_a = self.report["part_a_retrieval_quality"]
        self.assertEqual(part_a["corpus"]["total_searchable_notes"], 120)

        baseline_and = part_a["systems"]["baseline_unicode61_and"]
        baseline_or = part_a["systems"]["baseline_unicode61_or"]
        rag = part_a["systems"]["local_md_rag_fts5"]

        self.assertEqual(rag["overall"]["secret_leak_count"], 0)
        self.assertEqual(rag["secret_vault_count_in_db"], 0)
        self.assertEqual(rag["by_group"]["negative"]["negative_suppression_pct"], 100.0)

        base_and_ko_r3 = baseline_and["by_group"]["ko_inflected"]["recall_at_3"]
        base_or_ko_r3 = baseline_or["by_group"]["ko_inflected"]["recall_at_3"]
        rag_ko_r3 = rag["by_group"]["ko_inflected"]["recall_at_3"]
        self.assertGreater(
            rag_ko_r3,
            base_and_ko_r3,
            f"Expected local-md-rag KO Recall@3 ({rag_ko_r3}) > baseline unicode61 AND ({base_and_ko_r3})",
        )
        self.assertGreater(
            rag_ko_r3,
            base_or_ko_r3,
            f"Expected local-md-rag KO Recall@3 ({rag_ko_r3}) > baseline unicode61 AND->OR ({base_or_ko_r3})",
        )

    def test_chunk_token_savings(self) -> None:
        part_b = self.report["part_b_chunk_token_savings"]
        self.assertEqual(part_b["queries_evaluated"], 50)
        self.assertGreater(part_b["raw_reduction_overall_pct"], 50.0)
        self.assertGreater(part_b["capped_reduction_overall_pct"], 50.0)
        self.assertGreater(part_b["section_hint_hit_rate_pct"], 70.0)

    def test_scale_benchmark_n50_and_reports(self) -> None:
        part_c = self.report["part_c_scale_latency"]
        self.assertEqual(len(part_c), 1)
        row = part_c[0]
        self.assertEqual(row["notes"], 50)
        self.assertEqual(row["indexed_notes"], 50)
        self.assertEqual(row["incremental_updated_count"], 1)
        self.assertGreater(row["cold_index_s"], 0.0)
        self.assertGreater(row["incremental_sync_1file_ms"], 0.0)
        self.assertGreater(row["db_size_mb"], 0.0)
        self.assertGreater(row["search_p50_ms"], 0.0)
        self.assertGreaterEqual(row["search_p95_ms"], row["search_p50_ms"])
        self.assertGreater(row["vector_scan_384d_f16"]["python_stdlib_p50_ms"], 0.0)

        summary = rb.format_summary_text(self.report)
        md = rb.format_markdown_report(self.report)
        self.assertIn("Part A", summary)
        self.assertIn("# local-md-rag Quantitative Benchmark Report", md)
        self.assertIn("Reproduction Command", md)


if __name__ == "__main__":
    unittest.main()
