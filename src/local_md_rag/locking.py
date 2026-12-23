"""Cross-platform advisory file locking (POSIX flock / Windows msvcrt / lockfile fallback)."""

from __future__ import annotations

import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

try:
    import fcntl as _fcntl  # type: ignore[import-not-found]
except ImportError:
    _fcntl = None  # type: ignore[assignment]

try:
    import msvcrt as _msvcrt  # type: ignore[import-not-found]
except ImportError:
    _msvcrt = None  # type: ignore[assignment]


@contextmanager
def file_lock(
    lock_path: Path,
    *,
    shared: bool = False,
    timeout_s: float = 30.0,
) -> Iterator[None]:
    """Acquire an advisory cross-platform lock on ``lock_path``.

    - POSIX: ``fcntl.flock`` (``LOCK_SH`` when ``shared=True`` else ``LOCK_EX``).
    - Windows: ``msvcrt.locking`` on byte 0 of the lock file.
    - Fallback: atomic exclusive lockfile creation using ``os.O_CREAT | os.O_EXCL``.
    """
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.1, float(timeout_s))

    if _fcntl is not None:
        fh = open(path, "a+b")
        try:
            mode = _fcntl.LOCK_SH if shared else _fcntl.LOCK_EX
            try:
                _fcntl.flock(fh.fileno(), mode | _fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"Timed out waiting for lock: {path}") from exc
                    try:
                        _fcntl.flock(fh.fileno(), mode | _fcntl.LOCK_NB)
                        break
                    except OSError as retry_exc:
                        if retry_exc.errno not in (errno.EAGAIN, errno.EACCES):
                            raise
                        time.sleep(min(0.02, remaining))
            try:
                yield
            finally:
                try:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            fh.close()
        return

    if _msvcrt is not None:
        fh = open(path, "a+b")
        try:
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\0")
                fh.flush()
            fh.seek(0)
            while True:
                try:
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"Timed out waiting for lock: {path}") from exc
                    time.sleep(min(0.02, remaining))
            try:
                yield
            finally:
                try:
                    fh.seek(0)
                    _msvcrt.locking(fh.fileno(), _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        finally:
            fh.close()
        return

    # Pure-Python portable fallback using atomic lockfile creation
    fd = -1
    while True:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            os.write(fd, str(os.getpid()).encode("ascii", errors="ignore"))
            break
        except FileExistsError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for lock: {path}")
            time.sleep(min(0.02, remaining))
    try:
        yield
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            path.unlink()
        except OSError:
            pass
