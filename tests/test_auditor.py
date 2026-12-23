"""Tests for read-only vault hygiene auditor."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from local_md_rag import auditor


class TestAuditor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        (self.vault / "work-logs" / "projects").mkdir(parents=True)
        (self.vault / "knowledge").mkdir(parents=True)
        (self.vault / "private-vault").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_healthy_vault_and_read_only_guarantee(self) -> None:
        idx = self.vault / "work-logs" / "00_INDEX.md"
        idx.write_text("# Index\n\n- [[knowledge/good]]\n- [[work-logs/projects/app]]\n", encoding="utf-8")
        good = self.vault / "knowledge" / "good.md"
        good.write_text(
            "# Good Note\n\n"
            "Example ignored in code: `[[not-a-real-link]]`\n\n"
            "```md\n[[also-ignored-in-fence]]\n```\n",
            encoding="utf-8",
        )
        app = self.vault / "work-logs" / "projects" / "app.md"
        app.write_text(
            "# App\n\n## Active State\n\n- **OK**: true\n\n<!-- LOG_TOP -->\n\n"
            "### 2026-12-20 10:00 - Latest\n- done\n\n"
            "### 2026-12-19 10:00 - Earlier\n- done\n",
            encoding="utf-8",
        )
        priv = self.vault / "private-vault" / "secret.md"
        priv.write_text("# Secret\n\n[[broken-private-link]]\n", encoding="utf-8")

        before = {p: p.read_bytes() for p in (idx, good, app, priv)}
        report = auditor.audit_vault(self.vault)
        after = {p: p.read_bytes() for p in (idx, good, app, priv)}

        self.assertEqual(before, after)
        self.assertTrue(report["is_healthy"], f"Unexpected issues: {report}")
        self.assertEqual(report["total_files"], 3)  # private-vault excluded completely
        self.assertEqual(report["broken_links"], [])
        self.assertEqual(report["orphan_nodes"], [])

    def test_detects_orphan_broken_oversized_fragmented_and_order(self) -> None:
        (self.vault / "work-logs" / "00_INDEX.md").write_text("# Index\n\n- [[knowledge/broken]]\n", encoding="utf-8")
        (self.vault / "knowledge" / "orphan.md").write_text("# Lonely Orphan\n\nNo links.\n", encoding="utf-8")
        (self.vault / "knowledge" / "broken.md").write_text("# Broken\n\nSee [[does-not-exist]].\n", encoding="utf-8")
        (self.vault / "knowledge" / "big.md").write_text(
            "# Big\n\n" + ("x" * 600) + "\n[[work-logs/00_INDEX]]\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "2026-12-20_stray.md").write_text("# Stray\n", encoding="utf-8")
        (self.vault / "work-logs" / "projects" / "badorder.md").write_text(
            "# Bad\n\n<!-- LOG_TOP -->\n\n"
            "### 2026-12-10 09:00 - Older First\n- a\n\n"
            "### 2026-12-15 09:00 - Newer Second\n- b\n",
            encoding="utf-8",
        )

        report = auditor.audit_vault(self.vault, oversized_bytes=500)
        self.assertFalse(report["is_healthy"])
        self.assertIn("knowledge/orphan.md", report["orphan_nodes"])
        self.assertTrue(any("does-not-exist" in s for s in report["broken_links"]))
        self.assertTrue(any("knowledge/big.md" in s for s in report["oversized_masters"]))
        self.assertIn("work-logs/2026-12-20_stray.md", report["fragmented_files"])
        self.assertTrue(any("badorder.md" in s for s in report["worklog_order_warnings"]))

    def test_mixed_date_and_datetime_same_day_order(self) -> None:
        (self.vault / "work-logs" / "00_INDEX.md").write_text(
            "# Index\n\n- [[work-logs/projects/mixed]]\n- [[work-logs/projects/badtime]]\n",
            encoding="utf-8",
        )
        mixed = self.vault / "work-logs" / "projects" / "mixed.md"
        mixed.write_text(
            "# Mixed\n\n<!-- LOG_TOP -->\n\n"
            "### 2026-12-01 - Date-only on top\n- a\n\n"
            "### 2026-12-01 09:00 - Timed same day below\n- b\n\n"
            "### 2026-12-01 - Another date-only same day\n- c\n\n"
            "### 2026-11-30 23:59 - Older date\n- d\n",
            encoding="utf-8",
        )
        badtime = self.vault / "work-logs" / "projects" / "badtime.md"
        badtime.write_text(
            "# BadTime\n\n<!-- LOG_TOP -->\n\n"
            "### 2026-12-01 09:00 - Earlier time first\n- a\n\n"
            "### 2026-12-01 14:30 - Later time below\n- b\n",
            encoding="utf-8",
        )

        report = auditor.audit_vault(self.vault)
        warnings = report["worklog_order_warnings"]
        self.assertFalse(any("mixed.md" in s for s in warnings), f"False warning: {warnings}")
        self.assertTrue(any("badtime.md" in s for s in warnings), f"Missed time order warning: {warnings}")

    def test_vault_config_private_dirs(self) -> None:
        (self.vault / ".md-rag.json").write_text(
            '{"private_dirs": ["my-secret-dir"]}',
            encoding="utf-8",
        )
        (self.vault / "my-secret-dir").mkdir()
        (self.vault / "my-secret-dir" / "hidden.md").write_text(
            "# Hidden\n\n[[broken-secret]]\n",
            encoding="utf-8",
        )
        (self.vault / "work-logs" / "00_INDEX.md").write_text("# Index\n", encoding="utf-8")

        report = auditor.audit_vault(self.vault)
        self.assertTrue(report["is_healthy"], f"Unexpected issues: {report}")
        self.assertEqual(report["total_files"], 1)


    def test_private_dirs_arg_casefold_symlink_dedup_and_code_fence_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            case_vault = Path(tmpdir) / "vault"
            (case_vault / "work-logs" / "projects").mkdir(parents=True)
            (case_vault / "knowledge").mkdir(parents=True)

            (case_vault / "work-logs" / "00_INDEX.md").write_text(
                "# Index\n\n- [[knowledge/GoodNote]]\n- [[work-logs/projects/fenced]]\n",
                encoding="utf-8",
            )
            good = case_vault / "knowledge" / "goodnote.md"
            good.write_text("# Good Note\n\nLinked case-insensitively.\n", encoding="utf-8")
            try:
                (case_vault / "knowledge" / "dup_link.md").symlink_to(good)
            except OSError:
                pass

            # Uppercase Private-Vault must be excluded
            upper_priv = case_vault / "Private-Vault"
            upper_priv.mkdir()
            (upper_priv / "secret.md").write_text("# Secret\n\n[[missing-priv]]\n", encoding="utf-8")

            # Extra private_dirs arg
            extra_priv = case_vault / "extra_secret"
            extra_priv.mkdir()
            (extra_priv / "hidden.md").write_text("# Hidden\n\n[[missing-extra]]\n", encoding="utf-8")

            # Out-of-order timestamps inside fenced code block must NOT warn
            (case_vault / "work-logs" / "projects" / "fenced.md").write_text(
                "# Fenced\n\n<!-- LOG_TOP -->\n\n"
                "### 2026-12-20 10:00 - Valid Entry\n"
                "```md\n"
                "### 2025-01-01 09:00 - Example Old\n"
                "### 2026-01-01 09:00 - Example Newer\n"
                "```\n",
                encoding="utf-8",
            )

            report = auditor.audit_vault(case_vault, private_dirs=frozenset({"extra_secret"}))
            self.assertTrue(report["is_healthy"], f"Unexpected issues: {report}")
            self.assertEqual(report["total_files"], 3)
            self.assertEqual(report["broken_links"], [])
            self.assertEqual(report["worklog_order_warnings"], [])


if __name__ == "__main__":
    unittest.main()
