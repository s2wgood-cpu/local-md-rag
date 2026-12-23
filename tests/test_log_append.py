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

    def test_vault_boundary_and_private_dir_enforcement(self) -> None:
        outside = Path(self._tmp.name) / "outside.md"
        outside_orig = "# Outside\n\nUNTOUCHED_OUTSIDE\n"
        outside.write_text(outside_orig, encoding="utf-8")

        priv_dir = self.vault / "private-vault"
        priv_dir.mkdir(parents=True, exist_ok=True)
        priv_file = priv_dir / "README.md"
        priv_orig = "# Private\n\nUNTOUCHED_PRIVATE\n"
        priv_file.write_text(priv_orig, encoding="utf-8")

        proj_dir = self.vault / "work-logs" / "projects"
        proj_dir.mkdir(parents=True, exist_ok=True)
        sym_outside = proj_dir / "sym_escape.md"
        sym_outside.symlink_to(outside)

        sym_priv = proj_dir / "sym_priv.md"
        sym_priv.symlink_to(priv_file)

        bad_targets = [
            str(outside),
            "private-vault/README.md",
            "../outside.md",
            str(sym_outside),
            "sym_escape",
            str(sym_priv),
            "sym_priv",
        ]
        for target in bad_targets:
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    log_append.resolve_master(target, vault_dir=self.vault)
                with self.assertRaises(ValueError):
                    log_append.append_entry(
                        target,
                        "Injected",
                        "- **Change**: should fail",
                        vault_dir=self.vault,
                        init_if_missing=True,
                    )

        # init_project_log must reject path separators and '..'
        for bad_slug in ("../escape", "sub/name", "sub\\name", "a..b"):
            with self.subTest(bad_slug=bad_slug):
                with self.assertRaises(ValueError):
                    log_append.init_project_log(bad_slug, vault_dir=self.vault)

        # Target files must be completely untouched
        self.assertEqual(outside.read_text(encoding="utf-8"), outside_orig)
        self.assertEqual(priv_file.read_text(encoding="utf-8"), priv_orig)

        # Unified lockfile naming between init_project_log and append_entry
        master = log_append.init_project_log("lock-check", vault_dir=self.vault)
        expected_lock = master.parent / f".{master.name}.lock"
        self.assertEqual(log_append._lock_path_for(master), expected_lock)
        seen_locks = []
        orig_lock = log_append.file_lock

        def _spy_lock(path: Path, *args, **kwargs):
            seen_locks.append(Path(path))
            return orig_lock(path, *args, **kwargs)

        with mock.patch.object(log_append, "file_lock", side_effect=_spy_lock):
            log_append.init_project_log("lock-check-2", vault_dir=self.vault)
            log_append.append_entry(
                "lock-check-2",
                "Entry",
                "- **Change**: unified lock",
                vault_dir=self.vault,
            )
        m2 = (self.vault / "work-logs" / "projects" / "lock-check-2.md").resolve()
        self.assertTrue(len(seen_locks) >= 2)
        for lp in seen_locks:
            self.assertEqual(lp.resolve(), m2.parent / f".{m2.name}.lock")

    def test_atomic_lf_writes_and_no_tmp_leftovers(self) -> None:
        master = log_append.init_project_log("lf-check", vault_dir=self.vault)
        log_append.append_entry(
            "lf-check",
            "CRLF entry 1",
            "- **Change**: line1\r\n- **Verify**: line2\r\n",
            vault_dir=self.vault,
            timestamp="2026-12-01 10:00",
        )
        log_append.append_entry(
            "lf-check",
            "CRLF entry 2",
            "- **Change**: line3\r\n- **Verify**: line4\r\n",
            vault_dir=self.vault,
            timestamp="2026-12-02 10:00",
            demote=["CRLF entry 1"],
        )
        arch = self.vault / "work-logs" / "archive" / "lf-check_prev.md"
        self.assertTrue(master.exists())
        self.assertTrue(arch.exists())

        master_bytes = master.read_bytes()
        arch_bytes = arch.read_bytes()
        self.assertNotIn(b"\r\n", master_bytes)
        self.assertNotIn(b"\r", master_bytes)
        self.assertNotIn(b"\r\n", arch_bytes)
        self.assertNotIn(b"\r", arch_bytes)
        self.assertIn(b"\n", master_bytes)
        self.assertIn(b"\n", arch_bytes)

        tmp_files = list(self.vault.rglob("*.tmp"))
        self.assertEqual(tmp_files, [])

    def test_resolve_master_ignores_same_name_file_in_external_cwd(self) -> None:
        expected = log_append.init_project_log("sample-api", vault_dir=self.vault)
        ext_cwd = Path(self._tmp.name) / "external-cwd"
        ext_cwd.mkdir(parents=True)
        (ext_cwd / "sample-api.md").write_text("# CWD shadow file\n", encoding="utf-8")
        (ext_cwd / "only-in-cwd.md").write_text("# CWD only file\n", encoding="utf-8")
        root_note = self.vault / "root-log.md"
        root_note.write_text("# Root Log\n", encoding="utf-8")

        orig_cwd = os.getcwd()
        try:
            os.chdir(ext_cwd)
            resolved_with_ext = log_append.resolve_master("sample-api.md", vault_dir=self.vault)
            resolved_slug = log_append.resolve_master("sample-api", vault_dir=self.vault)
            self.assertEqual(resolved_with_ext.resolve(), expected.resolve())
            self.assertEqual(resolved_slug.resolve(), expected.resolve())

            # File only in external CWD must never resolve
            with self.assertRaises(FileNotFoundError):
                log_append.resolve_master("only-in-cwd.md", vault_dir=self.vault)

            # File inside vault root still resolves when not in proj_dir
            resolved_root = log_append.resolve_master("root-log.md", vault_dir=self.vault)
            self.assertEqual(resolved_root.resolve(), root_note.resolve())
        finally:
            os.chdir(orig_cwd)

    def test_msvcrt_non_contention_raises_immediately_and_eacces_retries(self) -> None:
        import errno
        from types import SimpleNamespace

        lock_path = self.vault / ".win.lock"

        # 1. Non-contention errno (EBADF) must raise immediately without spinning
        calls_bad = 0

        def _lock_ebadf(fd: int, mode: int, nbytes: int) -> None:
            nonlocal calls_bad
            calls_bad += 1
            raise OSError(errno.EBADF, "bad file descriptor")

        fake_msvcrt_bad = SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=_lock_ebadf)
        t0 = time.monotonic()
        with mock.patch.object(locking, "_fcntl", None), mock.patch.object(
            locking, "_msvcrt", fake_msvcrt_bad
        ):
            with self.assertRaises(OSError) as ctx:
                with locking.file_lock(lock_path, timeout_s=2.0):
                    pass
        elapsed = time.monotonic() - t0
        self.assertEqual(ctx.exception.errno, errno.EBADF)
        self.assertEqual(calls_bad, 1)
        self.assertLess(elapsed, 0.5)

        # 2. Contention errno (EACCES) retries and succeeds
        calls_retry = 0
        unlocked = False

        def _lock_retry(fd: int, mode: int, nbytes: int) -> None:
            nonlocal calls_retry, unlocked
            if mode == 0:
                unlocked = True
                return
            calls_retry += 1
            if calls_retry < 3:
                raise OSError(errno.EACCES, "locked")

        fake_msvcrt_retry = SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=_lock_retry)
        with mock.patch.object(locking, "_fcntl", None), mock.patch.object(
            locking, "_msvcrt", fake_msvcrt_retry
        ):
            with locking.file_lock(lock_path, shared=True, timeout_s=2.0):
                pass
        self.assertEqual(calls_retry, 3)
        self.assertTrue(unlocked)


if __name__ == "__main__":
    unittest.main()
