"""Tests for cross-platform locked 2-Tier Auto-Rotating worklog CLI."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from local_md_rag import config, locking, log_append


class TestLogAppend(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self.vault.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_init_prepend_state_add_and_demote(self) -> None:
        master = log_append.init_project_log("demo-svc", vault_dir=self.vault, title="Demo Service")
        self.assertTrue(master.exists())
        self.assertIn("## Active State", master.read_text(encoding="utf-8"))
        self.assertIn("<!-- LOG_TOP -->", master.read_text(encoding="utf-8"))

        log_append.append_entry(
            "demo-svc",
            "Old v1 config",
            "- **Change**: Set initial pool=5\n- **Verify**: ok",
            vault_dir=self.vault,
            timestamp="2026-12-01 10:00",
            state_add=["- **Pool**: 5", "- **Cache**: enabled"],
            agent="agent-a",
        )
        log_append.append_entry(
            "demo-svc",
            "New v2 config",
            "- **Change**: Upgraded pool=20\n- **Verify**: ok",
            vault_dir=self.vault,
            timestamp="2026-12-02 10:00",
            state_add=["- **Pool**: 20"],
            demote=["Old v1 config"],
            agent="agent-b",
        )

        txt = master.read_text(encoding="utf-8")
        # Partial state update replaced Pool and preserved Cache
        self.assertIn("- **Pool**: 20", txt)
        self.assertNotIn("- **Pool**: 5", txt)
        self.assertIn("- **Cache**: enabled", txt)
        # Demoted entry moved out of master into _prev.md
        self.assertIn("New v2 config", txt)
        self.assertNotIn("Old v1 config", txt)

        prev_path = self.vault / "work-logs" / "archive" / "demo-svc_prev.md"
        self.assertTrue(prev_path.exists())
        self.assertIn("Old v1 config", prev_path.read_text(encoding="utf-8"))

    def test_tier1_auto_rotate_count_and_bytes(self) -> None:
        log_append.init_project_log("rot-count", vault_dir=self.vault)
        for i in range(1, 12):
            log_append.append_entry(
                "rot-count",
                f"Entry {i:02d}",
                f"- **Change**: step {i}\n- **Verify**: passed",
                vault_dir=self.vault,
                timestamp=f"2026-12-{i:02d} 09:00",
            )
        master = self.vault / "work-logs" / "projects" / "rot-count.md"
        prev = self.vault / "work-logs" / "archive" / "rot-count_prev.md"
        active_headings = re.findall(r"^### .*$", master.read_text(encoding="utf-8"), re.MULTILINE)
        prev_headings = re.findall(r"^### .*$", prev.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertEqual(len(active_headings), 8)
        self.assertEqual(len(prev_headings), 3)
        self.assertIn("Entry 11", active_headings[0])
        self.assertIn("Entry 01", prev.read_text(encoding="utf-8"))

        # Byte-triggered Tier-1 rotation
        log_append.init_project_log("rot-bytes", vault_dir=self.vault)
        big_body = "- **Change**: " + ("A" * 700)
        for i in range(1, 5):
            log_append.append_entry(
                "rot-bytes",
                f"Big {i}",
                big_body,
                vault_dir=self.vault,
                timestamp=f"2026-12-0{i} 12:00",
                max_active_bytes=1800,
            )
        prev_big = self.vault / "work-logs" / "archive" / "rot-bytes_prev.md"
        self.assertTrue(prev_big.exists())
        self.assertIn("Big 1", prev_big.read_text(encoding="utf-8"))

    def test_tier2_monthly_auto_rotate(self) -> None:
        log_append.init_project_log("monthly", vault_dir=self.vault)
        for i in range(1, 65):
            month = "10" if i <= 25 else ("11" if i <= 50 else "12")
            day = ((i - 1) % 25) + 1
            log_append.append_entry(
                "monthly",
                f"Task {i:03d}",
                f"- **Change**: task {i}",
                vault_dir=self.vault,
                timestamp=f"2026-{month}-{day:02d} 08:00",
            )
        arch_dir = self.vault / "work-logs" / "archive"
        prev = arch_dir / "monthly_prev.md"
        oct_file = arch_dir / "monthly_2026-10.md"
        self.assertTrue(prev.exists())
        self.assertTrue(oct_file.exists())
        self.assertIn("Task 001", oct_file.read_text(encoding="utf-8"))
        self.assertIn("monthly_2026-10", prev.read_text(encoding="utf-8"))

    def test_concurrent_thread_writes_via_file_lock(self) -> None:
        log_append.init_project_log("conc", vault_dir=self.vault)
        errors = []

        def worker(idx: int) -> None:
            try:
                log_append.append_entry(
                    "conc",
                    f"ThreadEntry-{idx:02d}",
                    f"- **Change**: concurrent write {idx}",
                    vault_dir=self.vault,
                    timestamp=f"2026-12-20 10:{idx:02d}",
                )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        master = (self.vault / "work-logs" / "projects" / "conc.md").read_text(encoding="utf-8")
        prev_path = self.vault / "work-logs" / "archive" / "conc_prev.md"
        combined = master + ("\n" + prev_path.read_text(encoding="utf-8") if prev_path.exists() else "")
        for i in range(12):
            self.assertIn(f"ThreadEntry-{i:02d}", combined)

    def test_fallback_lockfile_recovers_dead_pid_and_stale_timestamp(self) -> None:
        lock_path = self.vault / ".fallback.lock"
        with mock.patch.object(locking, "_fcntl", None), mock.patch.object(locking, "_msvcrt", None):
            # 1. Dead PID lockfile
            lock_path.write_text(json.dumps({"pid": 999999, "ts": time.time()}), encoding="utf-8")
            with locking.file_lock(lock_path, timeout_s=1.0, stale_seconds=300.0):
                self.assertTrue(lock_path.exists())
                data = json.loads(lock_path.read_text(encoding="utf-8"))
                self.assertEqual(data["pid"], os.getpid())
                self.assertIsInstance(data["ts"], (int, float))
            self.assertFalse(lock_path.exists())

            # 2. Stale timestamp lockfile even with current alive PID
            lock_path.write_text(json.dumps({"pid": os.getpid(), "ts": time.time() - 600.0}), encoding="utf-8")
            with locking.file_lock(lock_path, timeout_s=1.0, stale_seconds=300.0):
                self.assertTrue(lock_path.exists())
            self.assertFalse(lock_path.exists())

    def test_vault_config_malformed_and_worklog_dir_precedence(self) -> None:
        # Malformed JSON ignored gracefully
        cfg_file = self.vault / ".md-rag.json"
        cfg_file.write_text("{not valid json", encoding="utf-8")
        self.assertEqual(config.load_vault_config(self.vault), {})

        # Valid config provides defaults when env/override absent
        cfg_file.write_text(
            json.dumps(
                {
                    "private_dirs": ["team-secrets"],
                    "worklog_dir": "custom-logs",
                    "embed_model": "cfg-model",
                    "embed_prompt_style": "e5",
                }
            ),
            encoding="utf-8",
        )
        pdirs = config.get_private_dirs(vault_dir=self.vault)
        self.assertIn("team-secrets", pdirs)
        self.assertIn("private-vault", pdirs)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MD_RAG_WORKLOG_DIR", None)
            os.environ.pop("MD_RAG_EMBED_MODEL", None)
            os.environ.pop("MD_RAG_EMBED_PROMPT_STYLE", None)
            self.assertEqual(config.resolve_worklog_dir(self.vault), self.vault / "custom-logs")
            self.assertEqual(config.get_embed_model(vault_dir=self.vault), "cfg-model")
            self.assertEqual(config.get_embed_prompt_style(vault_dir=self.vault), "e5")
        with mock.patch.dict(
            os.environ,
            {
                "MD_RAG_WORKLOG_DIR": "env-logs",
                "MD_RAG_EMBED_MODEL": "env-model",
                "MD_RAG_EMBED_PROMPT_STYLE": "embeddinggemma",
            },
        ):
            self.assertEqual(config.resolve_worklog_dir(self.vault), self.vault / "env-logs")
            self.assertEqual(config.get_embed_model(vault_dir=self.vault), "env-model")
            self.assertEqual(config.get_embed_prompt_style(vault_dir=self.vault), "embeddinggemma")


if __name__ == "__main__":
    unittest.main()
