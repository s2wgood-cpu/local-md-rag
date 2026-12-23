"""Cross-platform advisory file locking (POSIX flock / Windows msvcrt / lockfile fallback)."""

from __future__ import annotations

import errno
import importlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

_fcntl: Any = None
try:
    _fcntl = importlib.import_module("fcntl")
except ImportError:
    pass

_msvcrt: Any = None
try:
    _msvcrt = importlib.import_module("msvcrt")
except ImportError:
    pass


_WINDOWS_LOCK_CONTENTION_ERRNOS = (errno.EACCES, errno.EDEADLK, errno.EAGAIN)
_WINDOWS_LOCK_CONTENTION_WINERRORS = (32, 33)


def _is_windows_lock_contention(exc: OSError) -> bool:
    if exc.errno in _WINDOWS_LOCK_CONTENTION_ERRNOS:
        return True
    if getattr(exc, "winerror", None) in _WINDOWS_LOCK_CONTENTION_WINERRORS:
        return True
    return False


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            process_query_limited_information = 0x1000
            process_query_information = 0x0400
            still_active = 259
            error_access_denied = 5

            ctypes_mod: Any = ctypes
            kernel32 = ctypes_mod.WinDLL("kernel32", use_last_error=True)
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
            if not handle:
                err = ctypes_mod.get_last_error()
                if err == error_access_denied:
                    return True
                handle = kernel32.OpenProcess(process_query_information, False, int(pid))
                if not handle:
                    return bool(ctypes_mod.get_last_error() == error_access_denied)
            try:
                exit_code = wintypes.DWORD()
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == still_active)
            finally:
                kernel32.CloseHandle(handle)
        except (AttributeError, OSError):
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _is_stale_lockfile(path: Path, stale_seconds: float) -> bool:
    now = time.time()
    max_age = max(0.0, float(stale_seconds))
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False

    if raw:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict):
            pid_val = data.get("pid")
            if isinstance(pid_val, int) and not isinstance(pid_val, bool):
                if not _is_pid_alive(pid_val):
                    return True
            ts_val = data.get("ts")
            if isinstance(ts_val, (int, float)) and not isinstance(ts_val, bool):
                if (now - float(ts_val)) >= max_age:
                    return True
        else:
            try:
                bare_pid = int(raw)
            except ValueError:
                bare_pid = 0
            if bare_pid > 0 and not _is_pid_alive(bare_pid):
                return True

    try:
        mtime = path.stat().st_mtime
        if (now - mtime) >= max_age:
            return True
    except OSError:
        return False
    return False


@contextmanager
def file_lock(
    lock_path: Path,
    *,
    shared: bool = False,
    timeout_s: float = 30.0,
    stale_seconds: float = 300.0,
) -> Iterator[None]:
    """Acquire an advisory cross-platform lock on ``lock_path``.

    - POSIX: ``fcntl.flock`` (``LOCK_SH`` when ``shared=True`` else ``LOCK_EX``).
    - Windows: ``msvcrt.locking`` on byte 0 of the lock file (always exclusive
      even when ``shared=True``, which is strictly safe).
    - Fallback: atomic exclusive lockfile creation using ``os.O_CREAT | os.O_EXCL``
      with dead-PID and stale-timestamp recovery.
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
        fd = os.open(str(path), os.O_CREAT | os.O_RDWR)
        try:
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if not _is_windows_lock_contention(exc):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"Timed out waiting for lock: {path}") from exc
                    time.sleep(min(0.02, remaining))
            try:
                yield
            finally:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
        return

    # Pure-Python portable fallback using atomic lockfile creation with stale recovery
    fd = -1
    while True:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            payload = json.dumps({"pid": os.getpid(), "ts": time.time()}).encode("utf-8")
            os.write(fd, payload)
            break
        except FileExistsError as exc:
            if _is_stale_lockfile(path, stale_seconds):
                try:
                    path.unlink()
                    continue
                except OSError:
                    pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for lock: {path}") from exc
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
