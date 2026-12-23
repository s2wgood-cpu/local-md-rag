"""Environment configuration, path resolution, and privacy exclusion rules."""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Set, Tuple, Union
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

DEFAULT_EMBED_TIMEOUT_MS = 950
DEFAULT_WORKLOG_DIRNAME = "work-logs"
KO_WORKLOG_DIRNAME = "작업-로그"
VAULT_CONFIG_FILENAME = ".md-rag.json"
VALID_PROMPT_STYLES: frozenset[str] = frozenset({"plain", "embeddinggemma", "e5"})


def norm_nfc(text: str) -> str:
    """Normalize text to Unicode NFC (fixes macOS NFD vs Linux/Windows NFC)."""
    return unicodedata.normalize("NFC", text or "")


def load_vault_config(vault_dir: Optional[Union[str, Path]]) -> Dict[str, Any]:
    """Load optional ``<vault>/.md-rag.json`` config (returns {} if missing or invalid)."""
    if vault_dir is None or not str(vault_dir).strip():
        return {}
    cfg_path = Path(vault_dir) / VAULT_CONFIG_FILENAME
    try:
        if not cfg_path.is_file():
            return {}
        raw = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, TypeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def get_private_dirs(
    extra: Optional[Collection[str]] = None,
    *,
    vault_dir: Optional[Union[str, Path]] = None,
) -> frozenset[str]:
    """Return hard-excluded directory names (defaults are ALWAYS included)."""
    merged: Set[str] = set(DEFAULT_PRIVATE_DIRS)
    vault_cfg = load_vault_config(vault_dir)
    cfg_private = vault_cfg.get("private_dirs")
    if isinstance(cfg_private, (list, tuple, set)):
        for part in cfg_private:
            cleaned = norm_nfc(str(part).strip()).strip("/\\")
            if cleaned:
                merged.add(cleaned)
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
    """Return True if any path component matches a hard-excluded directory (case-insensitive)."""
    excluded = private_dirs if private_dirs is not None else get_private_dirs()
    excluded_folded = {norm_nfc(x).casefold() for x in excluded}
    for part in parts:
        if norm_nfc(part).casefold() in excluded_folded:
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
    cfg_dir = load_vault_config(root).get("worklog_dir")
    if isinstance(cfg_dir, str) and cfg_dir.strip():
        cand = Path(cfg_dir.strip()).expanduser()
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
    """Normalize base URL or /v1 URL into a clean http(s) /v1/embeddings endpoint."""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if "://" not in cleaned and (not parsed.scheme or not parsed.netloc):
        # Allow bare host:port (e.g. "localhost:11434"), but reject schemes like file:/ or javascript:
        if parsed.scheme and not re.match(r"^[0-9]+(?:/|$)", parsed.path or ""):
            return ""
        parsed = urlsplit(f"http://{cleaned}")
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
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
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, new_path, parsed.query, ""))


def is_loopback_url(url: str) -> bool:
    """Return True if URL is a valid http(s) URL pointing to a loopback host."""
    ep = normalize_embed_endpoint(url)
    if not ep:
        return False
    host = (urlsplit(ep).hostname or "").lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def url_origin(url: str) -> Tuple[str, str, int]:
    """Return normalized (scheme, hostname, port) origin tuple, or ('', '', 0) if invalid."""
    ep = normalize_embed_endpoint(url)
    if not ep:
        return ("", "", 0)
    parsed = urlsplit(ep)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    if not scheme or not hostname:
        return ("", "", 0)
    try:
        port = parsed.port
    except ValueError:
        return ("", "", 0)
    eff_port = port if port is not None else (443 if scheme == "https" else 80)
    return (scheme, hostname, eff_port)


def get_trusted_embed_origins(
    embed_urls: Optional[Sequence[str]] = None,
) -> Set[Tuple[str, str, int]]:
    """Return origins from explicit embed_urls arg or env vars ONLY (never .md-rag.json)."""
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

    origins: Set[Tuple[str, str, int]] = set()
    for item in raw_items:
        origin = url_origin(item)
        if origin[0] and origin[1]:
            origins.add(origin)
    return origins


def should_send_embed_api_key(
    url: str,
    *,
    trusted_origins: Optional[Set[Tuple[str, str, int]]] = None,
) -> bool:
    """Return True only for loopback URLs or explicitly trusted (env/CLI) origins."""
    if is_loopback_url(url):
        return True
    origin = url_origin(url)
    if not origin[0] or not origin[1]:
        return False
    allowed = trusted_origins if trusted_origins is not None else get_trusted_embed_origins()
    return origin in allowed


def get_embed_urls(
    embed_urls: Optional[Sequence[str]] = None,
    preferred_url: str = "",
    *,
    vault_dir: Optional[Union[str, Path]] = None,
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
        else:
            vault_cfg = load_vault_config(vault_dir)
            cfg_multi = vault_cfg.get("embed_urls")
            cfg_single = vault_cfg.get("embed_url")
            if isinstance(cfg_multi, (list, tuple, set)):
                raw_items.extend(str(u).strip() for u in cfg_multi if str(u).strip())
            elif isinstance(cfg_multi, str) and cfg_multi.strip():
                raw_items.extend(part.strip() for part in cfg_multi.split(",") if part.strip())
            elif isinstance(cfg_single, str) and cfg_single.strip():
                raw_items.append(cfg_single.strip())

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


def get_embed_model(
    override: Optional[str] = None,
    *,
    vault_dir: Optional[Union[str, Path]] = None,
) -> str:
    if override is not None and str(override).strip():
        return str(override).strip()
    env_model = os.environ.get("MD_RAG_EMBED_MODEL", "").strip()
    if env_model:
        return env_model
    cfg_model = load_vault_config(vault_dir).get("embed_model")
    if isinstance(cfg_model, str) and cfg_model.strip():
        return cfg_model.strip()
    return ""


def get_embed_prompt_style(
    override: Optional[str] = None,
    *,
    vault_dir: Optional[Union[str, Path]] = None,
) -> str:
    if override is not None and str(override).strip():
        raw = str(override)
    else:
        env_style = os.environ.get("MD_RAG_EMBED_PROMPT_STYLE", "").strip()
        if env_style:
            raw = env_style
        else:
            cfg_style = load_vault_config(vault_dir).get("embed_prompt_style")
            raw = cfg_style if isinstance(cfg_style, str) and cfg_style.strip() else "plain"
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
