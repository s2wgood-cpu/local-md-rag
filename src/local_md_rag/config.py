"""Environment configuration, path resolution, and privacy exclusion rules."""

from __future__ import annotations

import os
import stat
import unicodedata
from pathlib import Path
from typing import Collection, List, Optional, Sequence, Set, Union
from urllib.parse import urlsplit, urlunsplit

DEFAULT_PRIVATE_DIRS: frozenset[str] = frozenset(
    unicodedata.normalize("NFC", name)
    for name in (
        "private-vault",
        ".private",
        ".local-md-rag",
        ".obsidian",
        ".trash",
        ".git",
        "node_modules",
        "__pycache__",
    )
)

DEFAULT_EMBED_TIMEOUT_MS = 800
DEFAULT_WORKLOG_DIRNAME = "work-logs"
KO_WORKLOG_DIRNAME = "작업-로그"
VALID_PROMPT_STYLES: frozenset[str] = frozenset({"plain", "embeddinggemma", "e5"})


def norm_nfc(text: str) -> str:
    """Normalize text to Unicode NFC (fixes macOS NFD vs Linux/Windows NFC)."""
    return unicodedata.normalize("NFC", text or "")


def get_private_dirs(extra: Optional[Collection[str]] = None) -> frozenset[str]:
    """Return hard-excluded directory names (defaults are ALWAYS included)."""
    merged: Set[str] = set(DEFAULT_PRIVATE_DIRS)
    env_raw = os.environ.get("MD_RAG_PRIVATE_DIRS", "")
    if env_raw.strip():
        for part in env_raw.split(","):
            cleaned = norm_nfc(part.strip()).strip("/\\")
            if cleaned:
                merged.add(cleaned)
    if extra:
        for part in extra:
            cleaned = norm_nfc(str(part).strip()).strip("/\\")
            if cleaned:
                merged.add(cleaned)
    return frozenset(merged)


def is_excluded_parts(
    parts: Sequence[str],
    *,
    private_dirs: Optional[Collection[str]] = None,
) -> bool:
    """Return True if any path component matches a hard-excluded directory."""
    excluded = private_dirs if private_dirs is not None else get_private_dirs()
    for part in parts:
        if norm_nfc(part) in excluded:
            return True
    return False


def resolve_vault_dir(override: Optional[Union[str, Path]] = None) -> Path:
    """Resolve vault directory: CLI override > MD_RAG_VAULT > ./starter-vault > CWD."""
    if override is not None and str(override).strip():
        return Path(override).expanduser()
    env_vault = os.environ.get("MD_RAG_VAULT", "").strip()
    if env_vault:
        return Path(env_vault).expanduser()
    starter = Path.cwd() / "starter-vault"
    if starter.exists() and starter.is_dir():
        return starter
    return Path.cwd()


def resolve_db_path(
    vault_dir: Path,
    override: Optional[Union[str, Path]] = None,
) -> Path:
    """Resolve SQLite index path: CLI override > MD_RAG_DB > <vault>/.local-md-rag/index.db."""
    if override is not None and str(override).strip():
        return Path(override).expanduser()
    env_db = os.environ.get("MD_RAG_DB", "").strip()
    if env_db:
        return Path(env_db).expanduser()
    return Path(vault_dir) / ".local-md-rag" / "index.db"


def resolve_worklog_dir(
    vault_dir: Path,
    override: Optional[str] = None,
) -> Path:
    """Resolve worklog directory inside vault; auto-detects Korean folder when needed."""
    root = Path(vault_dir)
    if override and str(override).strip():
        cand = Path(override).expanduser()
        return cand if cand.is_absolute() else root / cand
    env_dir = os.environ.get("MD_RAG_WORKLOG_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        return cand if cand.is_absolute() else root / cand
    en_dir = root / DEFAULT_WORKLOG_DIRNAME
    if en_dir.exists():
        return en_dir
    ko_dir = root / KO_WORKLOG_DIRNAME
    if ko_dir.exists():
        return ko_dir
    return en_dir


def resolve_worklog_subdirs(vault_dir: Path, worklog_dir: Optional[Path] = None) -> tuple[Path, Path, Path]:
    """Return (worklog_root, projects_dir, archive_dir), auto-detecting EN or KO layout."""
    root = worklog_dir if worklog_dir is not None else resolve_worklog_dir(vault_dir)
    if root.name == KO_WORKLOG_DIRNAME or (
        not (root / "projects").exists() and (root / "프로젝트").exists()
    ):
        proj_dir = root / "프로젝트"
    else:
        proj_dir = root / "projects"

    if root.name == KO_WORKLOG_DIRNAME or (
        not (root / "archive").exists() and (root / "아카이브").exists()
    ):
        arch_dir = root / "아카이브"
    else:
        arch_dir = root / "archive"

    return root, proj_dir, arch_dir


def normalize_embed_endpoint(raw_url: str) -> str:
    """Normalize base URL or /v1 URL into a clean /v1/embeddings endpoint without duplication."""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if not parsed.scheme or not parsed.netloc:
        # Handle bare host:port gracefully by assuming http://
        parsed = urlsplit(f"http://{cleaned}")
    path = parsed.path.rstrip("/")
    low = path.lower()
    if low.endswith("/v1/embeddings"):
        new_path = path
    elif low.endswith("/embeddings"):
        new_path = path
    elif low.endswith("/v1"):
        new_path = f"{path}/embeddings"
    else:
        new_path = f"{path}/v1/embeddings" if path else "/v1/embeddings"
    return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))


def get_embed_urls(
    embed_urls: Optional[Sequence[str]] = None,
    preferred_url: str = "",
) -> List[str]:
    """Return ordered, deduplicated list of normalized embedding endpoint URLs."""
    raw_items: List[str] = []
    if embed_urls is not None:
        raw_items.extend(str(u) for u in embed_urls if str(u).strip())
    else:
        env_multi = os.environ.get("MD_RAG_EMBED_URLS", "").strip()
        env_single = os.environ.get("MD_RAG_EMBED_URL", "").strip()
        if env_multi:
            raw_items.extend(part.strip() for part in env_multi.split(",") if part.strip())
        elif env_single:
            raw_items.append(env_single)

    normalized: List[str] = []
    seen: Set[str] = set()
    for item in raw_items:
        ep = normalize_embed_endpoint(item)
        if ep and ep not in seen:
            seen.add(ep)
            normalized.append(ep)

    pref = normalize_embed_endpoint(preferred_url) if preferred_url else ""
    if pref and pref in seen:
        return [pref] + [u for u in normalized if u != pref]
    return normalized


def get_embed_api_key() -> str:
    return os.environ.get("MD_RAG_EMBED_API_KEY", "").strip()


def get_embed_model() -> str:
    return os.environ.get("MD_RAG_EMBED_MODEL", "").strip()


def get_embed_prompt_style(override: Optional[str] = None) -> str:
    raw = (override if override is not None else os.environ.get("MD_RAG_EMBED_PROMPT_STYLE", "plain"))
    style = str(raw or "plain").strip().lower()
    return style if style in VALID_PROMPT_STYLES else "plain"


def get_embed_timeout_ms(override: Optional[int] = None) -> int:
    if override is not None:
        return max(1, int(override))
    raw = os.environ.get("MD_RAG_EMBED_TIMEOUT_MS", "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return DEFAULT_EMBED_TIMEOUT_MS


def is_semantic_disabled(semantic_flag: Optional[bool] = None) -> bool:
    if semantic_flag is False:
        return True
    raw = os.environ.get("MD_RAG_NO_SEMANTIC", "").strip().lower()
    return raw in {"1", "true", "yes"}


def is_query_log_disabled(log_flag: bool = True) -> bool:
    if not log_flag:
        return True
    raw = os.environ.get("MD_RAG_NO_LOG", "").strip().lower()
    return raw in {"1", "true", "yes"}


def secure_db_permissions(db_path: Path, *, newly_created: bool = False) -> None:
    """Best-effort restrict SQLite DB permissions to 0600 on POSIX."""
    if os.name == "nt":
        return
    try:
        if not db_path.exists():
            return
        if newly_created:
            os.chmod(db_path, 0o600)
            return
        mode = stat.S_IMODE(db_path.stat().st_mode)
        if mode & 0o077:
            os.chmod(db_path, mode & 0o600)
    except OSError:
        pass
