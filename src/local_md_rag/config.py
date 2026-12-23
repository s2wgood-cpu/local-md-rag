"""Environment configuration, path resolution, and privacy exclusion rules."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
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
VAULT_CONFIG_FILENAME = ".md-rag.json"
VALID_PROMPT_STYLES: frozenset[str] = frozenset({"plain", "embeddinggemma", "e5"})

# Locale presets keep the default OSS experience 100% standard English while
# allowing opt-in Korean Obsidian vault conventions via explicit arg,
# MD_RAG_LOCALE_PRESET, .md-rag.json ("locale_preset"), or auto-detection.
LOCALE_PRESETS: Dict[str, Dict[str, Any]] = {
    "default": {
        "worklog_dirs": ("work-logs",),
        "project_subpath": "projects",
        "archive_subpath": "archive",
        "archive_dir_markers": ("_archive", "archive", "archives"),
        "raw_archive_markers": ("_archive",),
        "standard_archive_markers": ("archive", "archives"),
        "archive_prefixes": ("work-logs/archive/",),
        "core_prefixes": ("work-logs/projects/",),
        "core_index_paths": ("work-logs/00_index.md", "work-logs/index.md"),
        "core_top_dirs": ("rules", "memory", "admin", "dashboard"),
        "knowledge_top_dirs": ("knowledge", "notes", "docs"),
        "catalog_subdirs": ("catalog",),
        "index_stems": ("readme", "index", "00_index"),
        "active_state_headings": ("Active State",),
        "project_top_dirs": ("projects", "work-logs"),
    },
    "ko": {
        "worklog_dirs": ("work-logs", "작업-로그"),
        "project_subpath": "프로젝트",
        "archive_subpath": "아카이브",
        "archive_dir_markers": (
            "_archive",
            "archive",
            "archives",
            ".raw_archives",
            "_legacy_drafts",
        ),
        "raw_archive_markers": ("_archive", ".raw_archives", "_legacy_drafts"),
        "standard_archive_markers": ("archive", "archives", "아카이브"),
        "archive_prefixes": ("work-logs/archive/", "작업-로그/아카이브/"),
        "core_prefixes": ("work-logs/projects/", "작업-로그/프로젝트/"),
        "core_index_paths": (
            "work-logs/00_index.md",
            "work-logs/index.md",
            "작업-로그/00_작업로그_종합_인덱스.md",
        ),
        "core_top_dirs": ("rules", "memory", "admin", "dashboard", "규칙-및-가이드"),
        "knowledge_top_dirs": ("knowledge", "notes", "docs", "지식노트", "00_지식노트"),
        "catalog_subdirs": ("catalog", "카탈로그"),
        "index_stems": ("readme", "index", "00_index", "00_작업로그_종합_인덱스"),
        "active_state_headings": ("Active State", "📌 현재 유효 상태"),
        "project_top_dirs": ("projects", "work-logs", "프로젝트", "작업-로그"),
    },
}

DEFAULT_WORKLOG_DIRNAME: str = LOCALE_PRESETS["default"]["worklog_dirs"][0]
KO_WORKLOG_DIRNAME: str = LOCALE_PRESETS["ko"]["worklog_dirs"][1]


def get_locale_preset(
    vault_dir: Optional[Union[str, Path]] = None,
    explicit: Optional[str] = None,
) -> str:
    """Resolve locale preset: explicit arg > MD_RAG_LOCALE_PRESET > .md-rag.json > auto-detect > 'default'."""
    if explicit is not None and str(explicit).strip():
        cand = str(explicit).strip().lower()
        return cand if cand in LOCALE_PRESETS else "default"

    env_preset = os.environ.get("MD_RAG_LOCALE_PRESET", "").strip().lower()
    if env_preset:
        return env_preset if env_preset in LOCALE_PRESETS else "default"

    if vault_dir is not None and str(vault_dir).strip():
        cfg_preset = load_vault_config(vault_dir).get("locale_preset")
        if isinstance(cfg_preset, str) and cfg_preset.strip():
            cand = cfg_preset.strip().lower()
            return cand if cand in LOCALE_PRESETS else "default"

        root = Path(vault_dir)
        if (
            root.exists()
            and (root / KO_WORKLOG_DIRNAME).is_dir()
            and not (root / DEFAULT_WORKLOG_DIRNAME).is_dir()
        ):
            return "ko"

    return "default"


def get_vault_conventions(
    vault_dir: Optional[Union[str, Path]] = None,
    preset: Optional[str] = None,
) -> Dict[str, Any]:
    """Return a copy of the resolved locale preset conventions (immutable tuple/str values)."""
    resolved = get_locale_preset(vault_dir=vault_dir, explicit=preset)
    return dict(LOCALE_PRESETS[resolved])


def get_active_state_headings(
    vault_dir: Optional[Union[str, Path]] = None,
    preset: Optional[str] = None,
) -> Tuple[str, ...]:
    """Return Active State heading labels for the resolved locale preset."""
    return tuple(get_vault_conventions(vault_dir=vault_dir, preset=preset)["active_state_headings"])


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
    """Resolve worklog directory inside vault using the active locale preset."""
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
    worklog_dirs = get_vault_conventions(root)["worklog_dirs"]
    for dirname in worklog_dirs:
        cand = root / dirname
        if cand.exists():
            return cand
    return root / worklog_dirs[0]


def resolve_worklog_subdirs(vault_dir: Path, worklog_dir: Optional[Path] = None) -> tuple[Path, Path, Path]:
    """Return (worklog_root, projects_dir, archive_dir) using the resolved locale preset."""
    root_vault = Path(vault_dir)
    preset = get_locale_preset(root_vault)
    conventions = LOCALE_PRESETS[preset]
    root = worklog_dir if worklog_dir is not None else resolve_worklog_dir(root_vault)

    default_proj = str(LOCALE_PRESETS["default"]["project_subpath"])
    default_arch = str(LOCALE_PRESETS["default"]["archive_subpath"])
    proj_sub = str(conventions["project_subpath"])
    arch_sub = str(conventions["archive_subpath"])

    if preset != "default":
        alt_wl = str(conventions["worklog_dirs"][-1])
        if root.name == alt_wl or (
            not (root / default_proj).exists() and (root / proj_sub).exists()
        ):
            proj_dir = root / proj_sub
        else:
            proj_dir = root / default_proj

        if root.name == alt_wl or (
            not (root / default_arch).exists() and (root / arch_sub).exists()
        ):
            arch_dir = root / arch_sub
        else:
            arch_dir = root / default_arch
    else:
        proj_dir = root / default_proj
        arch_dir = root / default_arch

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


_BLOCKED_EMBED_HOSTS = frozenset({"metadata.google.internal", "metadata.goog"})
_AWS_IPV6_IMDS = ipaddress.ip_address("fd00:ec2::254")


def _unwrap_ip(addr: Union[ipaddress.IPv4Address, ipaddress.IPv6Address]) -> Union[ipaddress.IPv4Address, ipaddress.IPv6Address]:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def _is_blocked_embed_ip(
    addr: Union[ipaddress.IPv4Address, ipaddress.IPv6Address],
    *,
    block_loopback: bool = False,
) -> bool:
    unwrapped = _unwrap_ip(addr)
    if unwrapped.is_link_local or unwrapped.is_unspecified or unwrapped.is_multicast:
        return True
    if unwrapped == _AWS_IPV6_IMDS:
        return True
    if block_loopback and unwrapped.is_loopback:
        return True
    return False


def is_disallowed_embed_url(url: str, *, resolve_dns: bool = True) -> bool:
    """True for empty/invalid URLs, metadata/link-local/unspecified/multicast hosts, and DNS-resolved blocked targets."""
    ep = normalize_embed_endpoint(url)
    if not ep:
        return True
    parsed = urlsplit(ep)
    host = (parsed.hostname or "").strip().strip(".").lower()
    if not host:
        return True
    if host in _BLOCKED_EMBED_HOSTS:
        return True
    try:
        addr = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        if not resolve_dns or host == "localhost":
            return False
        try:
            port = parsed.port
        except ValueError:
            return True
        eff_port = port if port is not None else (443 if parsed.scheme.lower() == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, eff_port, type=socket.SOCK_STREAM)
        except (socket.gaierror, OSError, ValueError):
            return False
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            raw_ip = str(sockaddr[0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(raw_ip)
            except ValueError:
                continue
            if _is_blocked_embed_ip(resolved_ip, block_loopback=True):
                return True
        return False
    return _is_blocked_embed_ip(addr, block_loopback=False)


def is_vault_config_trusted(trust_vault_config: Optional[bool] = None) -> bool:
    if trust_vault_config is not None:
        return bool(trust_vault_config)
    return os.environ.get("MD_RAG_TRUST_VAULT_CONFIG", "").strip().lower() in {"1", "true", "yes"}


def get_embed_urls(
    embed_urls: Optional[Sequence[str]] = None,
    preferred_url: str = "",
    *,
    vault_dir: Optional[Union[str, Path]] = None,
    trust_vault_config: Optional[bool] = None,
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
        elif is_vault_config_trusted(trust_vault_config):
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
        if ep and ep not in seen and not is_disallowed_embed_url(ep):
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
