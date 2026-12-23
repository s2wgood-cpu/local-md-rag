"""Tests for cross-platform advisory file locking (src/local_md_rag/locking.py)."""

from __future__ import annotations

import errno
import json
import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import List, Tuple
from unittest import mock

from local_md_rag import locking


class TestFileLocking(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.lock_path = Path(self._tmp.name) / "test.lock"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_posix_concurrent_threads_mutual_exclusion(self) -> None:
        if locking._fcntl is None:
            self.skipTest("fcntl unavailable on this platform")

        active_holders = 0
        max_concurrent = 0
        shared_counter = 0
        guard = threading.Lock()
        errors: List[Exception] = []

        def worker() -> None:
            nonlocal active_holders, max_concurrent, shared_counter
            try:
                for _ in range(15):
                    with locking.file_lock(self.lock_path, timeout_s=5.0):
                        with guard:
                            active_holders += 1
                            if active_holders > max_concurrent:
                                max_concurrent = active_holders
                        cur = shared_counter
                        time.sleep(0.001)
                        shared_counter = cur + 1
                        with guard:
                            active_holders -= 1
            except Exception as exc:  # pragma: no cover - surfaced by assertion
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)

        self.assertEqual(errors, [])
        self.assertEqual(max_concurrent, 1)
        self.assertEqual(shared_counter, 8 * 15)

    def test_windows_msvcrt_zero_byte_contention_retry(self) -> None:
        calls: List[Tuple[int, int, int]] = []
        attempts = 0

        def fake_locking(fd: int, mode: int, nbytes: int) -> None:
            nonlocal attempts
            calls.append((fd, mode, nbytes))
            if mode == 1:  # LK_NBLCK
                attempts += 1
                if attempts == 1:
                    raise PermissionError(errno.EACCES, "lock violation on byte 0")

        fake_msvcrt = types.SimpleNamespace(
            LK_NBLCK=1,
            LK_UNLCK=0,
            locking=fake_locking,
        )

        with (
            mock.patch.object(locking, "_fcntl", None),
            mock.patch.object(locking, "_msvcrt", fake_msvcrt),
            mock.patch.object(locking.time, "sleep") as sleep_spy,
        ):
            entered = False
            with locking.file_lock(self.lock_path, timeout_s=2.0):
                entered = True
                # File must remain 0 bytes (no unguarded initial write race)
                self.assertEqual(self.lock_path.stat().st_size, 0)

        self.assertTrue(entered)
        self.assertEqual(attempts, 2)
        self.assertEqual(sleep_spy.call_count, 1)
        self.assertEqual([c[1] for c in calls], [1, 1, 0])

    def test_windows_msvcrt_timeout_on_persistent_contention(self) -> None:
        def always_locked(fd: int, mode: int, nbytes: int) -> None:
            if mode == 1:
                raise OSError(errno.EAGAIN, "busy")

        fake_msvcrt = types.SimpleNamespace(
            LK_NBLCK=1,
            LK_UNLCK=0,
            locking=always_locked,
        )

        with (
            mock.patch.object(locking, "_fcntl", None),
            mock.patch.object(locking, "_msvcrt", fake_msvcrt),
        ):
            with self.assertRaises(TimeoutError):
                with locking.file_lock(self.lock_path, timeout_s=0.12):
                    self.fail("Should not acquire persistently locked file")

    def test_windows_msvcrt_non_contention_oserror_fails_fast(self) -> None:
        attempts = 0

        def bad_fd(fd: int, mode: int, nbytes: int) -> None:
            nonlocal attempts
            attempts += 1
            raise OSError(errno.EBADF, "bad file descriptor")

        fake_msvcrt = types.SimpleNamespace(
            LK_NBLCK=1,
            LK_UNLCK=0,
            locking=bad_fd,
        )

        with (
            mock.patch.object(locking, "_fcntl", None),
            mock.patch.object(locking, "_msvcrt", fake_msvcrt),
            mock.patch.object(locking.time, "sleep") as sleep_spy,
        ):
            with self.assertRaises(OSError) as ctx:
                with locking.file_lock(self.lock_path, timeout_s=5.0):
                    self.fail("Should not enter context on EBADF")

        self.assertEqual(ctx.exception.errno, errno.EBADF)
        self.assertEqual(attempts, 1)
        self.assertEqual(sleep_spy.call_count, 0)

    def test_windows_msvcrt_winerror_32_33_contention_retry(self) -> None:
        for winerr in (32, 33):
            with self.subTest(winerror=winerr):
                attempts = 0

                def fake_locking(fd: int, mode: int, nbytes: int, _code: int = winerr) -> None:
                    nonlocal attempts
                    if mode == 1:  # LK_NBLCK
                        attempts += 1
                        if attempts == 1:
                            exc = OSError(errno.EINVAL, f"sharing/lock violation {_code}")
                            setattr(exc, "winerror", _code)
                            raise exc

                fake_msvcrt = types.SimpleNamespace(
                    LK_NBLCK=1,
                    LK_UNLCK=0,
                    locking=fake_locking,
                )

                with (
                    mock.patch.object(locking, "_fcntl", None),
                    mock.patch.object(locking, "_msvcrt", fake_msvcrt),
                    mock.patch.object(locking.time, "sleep") as sleep_spy,
                ):
                    with locking.file_lock(self.lock_path, timeout_s=2.0):
                        pass

                self.assertEqual(attempts, 2)
                self.assertEqual(sleep_spy.call_count, 1)

    def test_fallback_stale_pid_recovery(self) -> None:
        dead_pid = 99999999
        for payload in (
            json.dumps({"pid": dead_pid, "ts": time.time()}),
            str(dead_pid),
        ):
            with self.subTest(payload=payload):
                self.lock_path.write_text(payload, encoding="utf-8")
                with (
                    mock.patch.object(locking, "_fcntl", None),
                    mock.patch.object(locking, "_msvcrt", None),
                    mock.patch.object(
                        locking,
                        "_is_pid_alive",
                        side_effect=lambda pid: pid != dead_pid,
                    ),
                ):
                    with locking.file_lock(self.lock_path, timeout_s=1.0, stale_seconds=3600.0):
                        cur = json.loads(self.lock_path.read_text(encoding="utf-8"))
                        self.assertEqual(cur["pid"], os.getpid())
                self.assertFalse(self.lock_path.exists())


if __name__ == "__main__":
    unittest.main()
