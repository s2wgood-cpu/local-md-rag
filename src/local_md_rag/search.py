"""Zero-dependency bilingual (EN + KO) SQLite FTS5 search engine with optional hybrid vector rescue."""

from __future__ import annotations

import argparse
import datetime as _dt
import functools
import json
import math
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Set, Tuple

from . import config
from . import semantic as sem

DEFAULT_AUTO_SYNC_TTL = 10.0
MAX_QUERY_LOG_ROWS = 2000

_TRAILING_PARTICLES: Tuple[str, ...] = (
    "에서",
    "으로",
    "까지",
    "부터",
    "에게",
    "한테",
    "처럼",
    "보다",
    "이랑",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "의",
    "에",
    "로",
    "와",
    "과",
    "도",
    "만",
)

KO_STOPWORDS: frozenset[str] = frozenset(
    {
        "이유",
        "방법",
        "알려줘",
        "알려",
        "뭐였지",
        "뭐야",
        "뭔가",
        "어디",
        "어디에",
        "무엇",
        "어떻게",
        "관련",
        "정리",
        "내용",
        "대해",
        "대한",
        "있는",
        "하는",
        "되는",
        "있어",
        "있나",
        "찾아줘",
        "보여줘",
        "확인",
        "위해",
        "통해",
        "및",
        "등",
        "수",
        "것",
        "때",
        "중",
        "후",
        "전",
    }
)

ARCHIVE_QUERY_KEYWORDS: Tuple[str, ...] = (
    "archive",
    "archived",
    "previous",
    "legacy",
    "deprecated",
    "이전",
    "아카이브",
    "구버전",
    "폐기",
    "예전",
    "과거",
)

# Universal bilingual tech/dev synonym map
SYNONYMS: Dict[str, Tuple[str, ...]] = {
    "oom": ("memory", "ram", "메모리", "램"),
    "memory": ("oom", "ram", "메모리", "램"),
    "ram": ("memory", "oom", "메모리", "램"),
    "메모리": ("memory", "ram", "oom", "램"),
    "램": ("ram", "memory", "oom", "메모리"),
    "docker": ("도커", "container"),
    "도커": ("docker", "container"),
    "k8s": ("kubernetes", "쿠버네티스"),
    "kubernetes": ("k8s", "쿠버네티스"),
    "쿠버네티스": ("kubernetes", "k8s"),
    "auth": ("authentication", "login", "인증", "로그인"),
    "authentication": ("auth", "login", "인증", "로그인"),
    "login": ("auth", "인증", "로그인"),
    "인증": ("auth", "authentication", "login", "로그인"),
    "로그인": ("login", "auth", "인증"),
    "db": ("database", "데이터베이스"),
    "database": ("db", "데이터베이스"),
    "데이터베이스": ("database", "db"),
    "cache": ("캐시", "redis"),
    "캐시": ("cache",),
    "error": ("오류", "에러", "장애", "bug", "exception"),
    "오류": ("error", "에러", "장애", "bug"),
    "에러": ("error", "오류", "장애", "bug"),
    "장애": ("error", "outage", "incident", "오류", "에러"),
    "deploy": ("deployment", "배포"),
    "deployment": ("deploy", "배포"),
    "배포": ("deploy", "deployment"),
    "backup": ("백업",),
    "백업": ("backup",),
    "config": ("configuration", "settings", "설정"),
    "설정": ("config", "configuration", "settings"),
    "timeout": ("타임아웃",),
    "타임아웃": ("timeout",),
}

PHRASE_SYNONYMS: Dict[Tuple[str, ...], Tuple[str, ...]] = {
    ("out", "of", "memory"): ("oom", "memory"),
    ("메모리", "부족"): ("oom", "memory"),
    ("램", "부족"): ("oom", "ram", "memory"),
}

_CAMEL_BOUNDARY_1_RE = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_BOUNDARY_2_RE = re.compile(r"([A-Z]+)([A-Z][a-z])")
_WORD_SPAN_RE = re.compile(r"[0-9a-z가-힣_-]+")
_SCRIPT_CHUNK_RE = re.compile(r"[a-z0-9]+|[가-힣]+")
_URL_RE = re.compile(r"(?:https?|file)://[^\s)>\]\"']+", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?|file)://[^)]+\)")
_FM_START_RE = re.compile(r"^---[ \t]*\r?\n")
_FM_END_RE = re.compile(r"(?:^|\r?\n)(?:---|\.\.\.)[ \t]*(?:\r?\n|$)")
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


def _split_camel_case(text: str) -> str:
    """Insert spaces at camelCase boundaries while keeping the original token nearby."""
    if not text:
        return ""
    s = _CAMEL_BOUNDARY_2_RE.sub(r"\1 \2", text)
    s = _CAMEL_BOUNDARY_1_RE.sub(r"\1 \2", s)
    return s


def strip_ko_particle(word: str) -> str:
    """Strip one common trailing Korean particle if the stem has length >= 2."""
    if len(word) < 3:
        return word
    for particle in _TRAILING_PARTICLES:
        if word.endswith(particle):
            stem = word[: -len(particle)]
            if len(stem) >= 2:
                return stem
    return word


@functools.lru_cache(maxsize=32768)
def _hangul_tok_str(word: str) -> str:
    wlen = len(word)
    if wlen <= 2:
        return word
    out: List[str] = [word]
    seen: Set[str] = {word}
    stem = strip_ko_particle(word)
    if stem != word and stem not in seen:
        seen.add(stem)
        out.append(stem)
    for i in range(wlen - 1):
        bg = word[i : i + 2]
        if bg not in seen:
            seen.add(bg)
            out.append(bg)
    return " ".join(out)


def tokenize_ko_hybrid(text: str) -> str:
    """Normalize NFC, split snake/kebab/camel identifiers, strip KO particles, emit 2-grams."""
    if not text:
        return ""
    nfc = config.norm_nfc(text)
    expanded = f"{nfc} {_split_camel_case(nfc)}"
    clean = expanded.lower()
    tokens: List[str] = []
    seen_en: Set[str] = set()
    append = tokens.append
    for chunk in _SCRIPT_CHUNK_RE.findall(clean):
        if "가" <= chunk[0] <= "힣":
            append(chunk if len(chunk) <= 2 else _hangul_tok_str(chunk))
        else:
            if chunk not in seen_en:
                seen_en.add(chunk)
                append(chunk)
    return " ".join(tokens)


def _strip_unquoted_comment(val: str) -> str:
    if not val:
        return ""
    if val[0] in {'"', "'"}:
        q = val[0]
        i = 1
        while i < len(val):
            ch = val[i]
            if q == '"' and ch == "\\":
                i += 2
                continue
            if ch == q:
                if q == "'" and i + 1 < len(val) and val[i + 1] == "'":
                    i += 2
                    continue
                return val[: i + 1].strip()
            i += 1
        return val.strip()
    if val.startswith("["):
        end_bracket = val.rfind("]")
        if end_bracket != -1:
            return val[: end_bracket + 1].strip()
    idx = val.find(" #")
    if idx != -1:
        return val[:idx].strip()
    idx_tab = val.find("\t#")
    if idx_tab != -1:
        return val[:idx_tab].strip()
    return val.strip()


def _unquote(val: str) -> str:
    val = val.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in {'"', "'"}:
        return val[1:-1].strip()
    return val


def _parse_yaml_val(raw_val: str) -> Any:
    val = _strip_unquoted_comment(raw_val.strip())
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"') and len(val) >= 2) or (
        val.startswith("'") and val.endswith("'") and len(val) >= 2
    ):
        return val[1:-1].strip()
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        items: List[str] = []
        for part in inner.split(","):
            item = _unquote(part)
            if item:
                items.append(item)
        return items
    return val


def parse_frontmatter_and_fields(raw_text: str, stem: str = "") -> Dict[str, Any]:
    """Parse YAML frontmatter (stdlib only), H1/H2/H3 headings, and URL-stripped body."""
    clean = (raw_text or "").lstrip("\ufeff")
    fm_block = ""
    body = clean

    m_start = _FM_START_RE.match(clean)
    if m_start:
        rest = clean[m_start.end() :]
        if rest.startswith("---") and (len(rest) == 3 or rest[3:4] in {"\r", "\n"}):
            body = rest[3:].lstrip("\r\n")
        else:
            m_end = _FM_END_RE.search(rest)
            if m_end:
                fm_block = rest[: m_end.start()]
                body = rest[m_end.end() :].lstrip("\r\n")

    fm: Dict[str, Any] = {}
    if fm_block:
        current_list_key: Optional[str] = None
        for raw_line in fm_block.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if current_list_key is not None and stripped.startswith("- "):
                item_val = _parse_yaml_val(stripped[2:])
                existing = fm.get(current_list_key)
                if isinstance(existing, list) and item_val != "":
                    if isinstance(item_val, list):
                        existing.extend(str(x) for x in item_val if str(x).strip())
                    else:
                        existing.append(str(item_val))
                continue
            current_list_key = None
            if raw_line[:1].isspace() or ":" not in raw_line:
                continue
            key_part, val_part = raw_line.split(":", 1)
            key = _unquote(key_part).lower()
            if not key or " " in key:
                continue
            val_clean = _strip_unquoted_comment(val_part.strip())
            if not val_clean or val_clean in {"|", "|-", "|+", ">", ">-", ">+"}:
                fm[key] = []
                current_list_key = key
            else:
                fm[key] = _parse_yaml_val(val_clean)

    def _as_list(val: Any, strip_hash: bool = False) -> List[str]:
        if isinstance(val, list):
            raw_items = val
        elif isinstance(val, str) and val.strip():
            raw_items = [p.strip() for p in re.split(r"[,]+", val) if p.strip()]
        else:
            raw_items = []
        items: List[str] = []
        for it in raw_items:
            s = str(it).strip()
            if strip_hash and s.startswith("#"):
                s = s[1:].strip()
            if s:
                items.append(config.norm_nfc(s))
        return items

    fm_title = (
        config.norm_nfc(str(fm.get("title") or "").strip())
        if not isinstance(fm.get("title"), list)
        else ""
    )
    tags = _as_list(fm.get("tags"), strip_hash=True)
    aliases = _as_list(fm.get("aliases"), strip_hash=False)
    summary_raw = fm.get("summary") if fm.get("summary") not in (None, "", []) else fm.get("description")
    summary = config.norm_nfc(str(summary_raw or "").strip()) if not isinstance(summary_raw, list) else ""
    updated_raw = fm.get("updated") if fm.get("updated") not in (None, "", []) else fm.get("date")
    updated = config.norm_nfc(str(updated_raw or "").strip()) if not isinstance(updated_raw, list) else ""
    status = config.norm_nfc(str(fm.get("status") or "").strip()) if not isinstance(fm.get("status"), list) else ""

    h1_title = ""
    headings: List[str] = []
    in_fence = False
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("```") or s.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if s.startswith("# "):
            h_txt = config.norm_nfc(s[2:].strip())
            if h_txt and not h1_title:
                h1_title = h_txt
        elif s.startswith("## "):
            h_txt = config.norm_nfc(s[3:].strip())
            if h_txt:
                headings.append(h_txt)
        elif s.startswith("### "):
            h_txt = config.norm_nfc(s[4:].strip())
            if h_txt:
                headings.append(h_txt)

    title = fm_title or h1_title or config.norm_nfc(stem)
    body_no_md_urls = _MD_LINK_RE.sub(r"\1", body)
    body_clean = _URL_RE.sub(" ", body_no_md_urls)

    return {
        "title": title,
        "tags": tags,
        "aliases": aliases,
        "summary": summary,
        "updated": updated,
        "status": status,
        "headings_text": " ".join(headings),
        "body_clean": body_clean,
        "body_raw": body,
        "char_len": len(body),
    }


def classify_tier(
    rel_path: str,
    *,
    vault_dir: Optional[Path] = None,
    preset: Optional[str] = None,
    conventions: Optional[Dict[str, Any]] = None,
) -> Tuple[str, float]:
    """Assign canonical tier and weight using the resolved locale preset conventions."""
    conv = conventions if conventions is not None else config.get_vault_conventions(vault_dir, preset=preset)
    rel = config.norm_nfc(rel_path).replace("\\", "/").lstrip("/")
    rel_low = rel.lower()
    parts = rel.split("/")
    dir_parts = parts[:-1]
    dir_parts_low = [p.lower() for p in dir_parts]
    top = dir_parts[0] if dir_parts else ""
    top_low = top.lower()

    raw_archive_markers = {config.norm_nfc(str(m)).lower() for m in conv.get("raw_archive_markers", ())}
    standard_archive_markers = {
        config.norm_nfc(str(m)).lower() for m in conv.get("standard_archive_markers", ())
    }
    archive_prefixes = tuple(config.norm_nfc(str(p)).lower() for p in conv.get("archive_prefixes", ()))
    core_prefixes = tuple(config.norm_nfc(str(p)).lower() for p in conv.get("core_prefixes", ()))
    core_index_paths = {config.norm_nfc(str(p)).lower() for p in conv.get("core_index_paths", ())}
    core_top_dirs = {config.norm_nfc(str(d)).lower() for d in conv.get("core_top_dirs", ())}
    knowledge_top_dirs = {config.norm_nfc(str(d)).lower() for d in conv.get("knowledge_top_dirs", ())}
    catalog_subdirs = {config.norm_nfc(str(d)).lower() for d in conv.get("catalog_subdirs", ())}
    project_top_dirs = {config.norm_nfc(str(d)).lower() for d in conv.get("project_top_dirs", ())}

    # 1. Raw archives
    if any(p in raw_archive_markers for p in dir_parts_low):
        return ("raw_archive", 0.15)

    # 2. Standard archives
    if (
        (archive_prefixes and rel_low.startswith(archive_prefixes))
        or any(p in standard_archive_markers for p in dir_parts_low)
        or any(p == ".archive" or p.startswith(".archive") for p in dir_parts_low)
    ):
        return ("archive", 0.45)

    # 3. Active core canonical logs, rules, memory, docs index
    if (
        (core_prefixes and rel_low.startswith(core_prefixes))
        or rel_low in core_index_paths
        or top_low in core_top_dirs
    ):
        return ("active_core", 3.4)

    # 4. Curated knowledge & MOC
    if top_low in knowledge_top_dirs:
        if len(dir_parts) >= 2 and dir_parts[1].lower() in catalog_subdirs:
            return ("catalog", 1.0)
        return ("active_knowledge", 2.8)
    if top_low == "moc":
        return ("moc", 2.0)

    # 5. Active project workspaces
    if top_low in project_top_dirs:
        return ("active_project", 1.8)

    return ("other", 1.0)


def _now_local_str() -> str:
    return _dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _ensure_query_log_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS query_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'cli',
            query TEXT NOT NULL,
            active_only INTEGER NOT NULL DEFAULT 0,
            folder TEXT NOT NULL DEFAULT '',
            hit_count INTEGER NOT NULL DEFAULT 0,
            top1_path TEXT NOT NULL DEFAULT '',
            top1_score REAL NOT NULL DEFAULT 0.0,
            elapsed_ms REAL NOT NULL DEFAULT 0.0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_query_log_ts ON query_log(ts)")


def _ensure_schema(conn: sqlite3.Connection, db_path: Optional[Path] = None) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta_info (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notes_meta (
            rel_path TEXT PRIMARY KEY,
            mtime REAL,
            size INTEGER,
            tier TEXT,
            tier_weight REAL,
            title TEXT,
            summary TEXT,
            tags_json TEXT,
            aliases_json TEXT,
            updated TEXT,
            char_len INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
            rel_path UNINDEXED,
            path_tok,
            title_tok,
            aliases_tok,
            tags_tok,
            summary_tok,
            headings_tok,
            body_tok,
            tokenize='unicode61'
        )
        """
    )
    _ensure_query_log_schema(conn)
    if db_path is not None:
        config.secure_db_permissions(db_path)


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    """Open an existing SQLite DB in cross-platform read-only URI mode."""
    uri = db_path.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=15.0)


def _resolve_private_dirs(
    vault_dir: Path,
    private_dirs: Optional[Collection[str]] = None,
) -> frozenset[str]:
    base = config.get_private_dirs(vault_dir=vault_dir)
    if not private_dirs:
        return base
    return frozenset(
        set(base)
        | {config.norm_nfc(str(p).strip()).strip("/\\") for p in private_dirs if str(p).strip()}
    )


def _walk_vault_markdown(
    vault_dir: Path,
    *,
    private_dirs: Optional[frozenset[str]] = None,
) -> Dict[str, Tuple[Path, float, int]]:
    """Return {rel_path_nfc: (resolved_path, mtime, size)} honoring hard exclusions."""
    results: Dict[str, Tuple[Path, float, int]] = {}
    if not vault_dir.exists() or not vault_dir.is_dir():
        return results
    resolved_private = _resolve_private_dirs(vault_dir, private_dirs)
    private_folded = {config.norm_nfc(p).casefold() for p in resolved_private}
    root_resolved = vault_dir.resolve()

    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dirnames[:] = [d for d in dirnames if config.norm_nfc(d).casefold() not in private_folded]
        for fname in filenames:
            if not fname.lower().endswith(".md"):
                continue
            if config.norm_nfc(fname).casefold() in private_folded:
                continue
            fpath = Path(dirpath) / fname
            try:
                if fpath.is_symlink():
                    resolved = fpath.resolve()
                    rel_obj = resolved.relative_to(root_resolved)
                else:
                    resolved = fpath
                    rel_obj = fpath.relative_to(root_resolved)
            except (OSError, ValueError):
                continue

            parts = [config.norm_nfc(p) for p in rel_obj.parts]
            if not parts or config.is_excluded_parts(parts, private_dirs=resolved_private):
                continue
            # Double-check lexical path parts in case a symlink sits inside an excluded dir
            try:
                lex_parts = [config.norm_nfc(p) for p in fpath.relative_to(root_resolved).parts]
                if config.is_excluded_parts(lex_parts, private_dirs=resolved_private):
                    continue
            except ValueError:
                continue

            try:
                st = resolved.stat()
            except OSError:
                continue
            if not resolved.is_file():
                continue

            rel_path = "/".join(parts)
            results[rel_path] = (resolved, float(st.st_mtime), int(st.st_size))

    return results


def _index_single_file(
    rel_path: str,
    resolved: Path,
    mtime: float,
    size: int,
    *,
    conventions: Optional[Dict[str, Any]] = None,
) -> Tuple[Tuple[Any, ...], Tuple[Any, ...]]:
    raw = resolved.read_text(encoding="utf-8", errors="replace")
    parsed = parse_frontmatter_and_fields(raw, stem=resolved.stem)
    tier, tier_weight = classify_tier(rel_path, conventions=conventions)

    meta_row = (
        rel_path,
        mtime,
        size,
        tier,
        tier_weight,
        parsed["title"],
        parsed["summary"],
        json.dumps(parsed["tags"], ensure_ascii=False),
        json.dumps(parsed["aliases"], ensure_ascii=False),
        parsed["updated"],
        parsed["char_len"],
    )
    fts_row = (
        rel_path,
        tokenize_ko_hybrid(rel_path),
        tokenize_ko_hybrid(parsed["title"]),
        tokenize_ko_hybrid(" ".join(parsed["aliases"])),
        tokenize_ko_hybrid(" ".join(parsed["tags"])),
        tokenize_ko_hybrid(parsed["summary"]),
        tokenize_ko_hybrid(parsed["headings_text"]),
        tokenize_ko_hybrid(parsed["body_clean"]),
    )
    return meta_row, fts_row


def sync_index(
    vault_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    *,
    force: bool = False,
    auto_sync_ttl: float = DEFAULT_AUTO_SYNC_TTL,
    private_dirs: Optional[frozenset[str]] = None,
) -> Dict[str, Any]:
    """Incrementally sync vault markdown files into SQLite FTS5."""
    t0 = time.perf_counter()
    resolved_vault = config.resolve_vault_dir(vault_dir)
    resolved_db = config.resolve_db_path(resolved_vault, db_path)
    existed_before = resolved_db.exists()
    resolved_db.parent.mkdir(parents=True, exist_ok=True)
    if existed_before:
        config.secure_db_permissions(resolved_db, newly_created=False)

    resolved_private = _resolve_private_dirs(resolved_vault, private_dirs)
    conn = sqlite3.connect(str(resolved_db), timeout=15.0)
    try:
        try:
            _ensure_schema(conn, db_path=resolved_db)
        except sqlite3.OperationalError as exc:
            if not force and existed_before and "readonly" in str(exc).lower():
                row_cnt = conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()
                return {
                    "skipped": True,
                    "readonly": True,
                    "total": int(row_cnt[0]) if row_cnt else 0,
                    "added": 0,
                    "updated": 0,
                    "deleted": 0,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
            raise

        config.secure_db_permissions(resolved_db, newly_created=not existed_before)
        now = time.time()

        if not force and auto_sync_ttl > 0:
            row_ts = conn.execute("SELECT value FROM meta_info WHERE key = 'last_sync_ts'").fetchone()
            row_cnt = conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()
            if row_ts and row_cnt and int(row_cnt[0]) > 0:
                try:
                    last_ts = float(row_ts[0])
                    if (now - last_ts) < auto_sync_ttl:
                        return {
                            "skipped": True,
                            "total": int(row_cnt[0]),
                            "added": 0,
                            "updated": 0,
                            "deleted": 0,
                            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                        }
                except ValueError:
                    pass

        disk_files = _walk_vault_markdown(resolved_vault, private_dirs=resolved_private)
        try:
            if force:
                conn.execute("DROP TABLE IF EXISTS notes_fts")
                conn.execute("DROP TABLE IF EXISTS notes_meta")
                _ensure_schema(conn, db_path=resolved_db)
                existing: Dict[str, Tuple[float, int]] = {}
            else:
                existing = {
                    row[0]: (float(row[1]), int(row[2]))
                    for row in conn.execute("SELECT rel_path, mtime, size FROM notes_meta")
                }

            to_delete = [rp for rp in existing if rp not in disk_files]
            for rp in list(existing.keys()):
                if config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private) and rp not in to_delete:
                    to_delete.append(rp)

            to_upsert: List[str] = []
            added = 0
            updated = 0
            for rp, (_, mtime, size) in disk_files.items():
                prev = existing.get(rp)
                if prev is None:
                    added += 1
                    to_upsert.append(rp)
                elif abs(prev[0] - mtime) > 1e-6 or prev[1] != size:
                    updated += 1
                    to_upsert.append(rp)

            if to_delete:
                for chunk_start in range(0, len(to_delete), 200):
                    chunk = to_delete[chunk_start : chunk_start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    conn.execute(f"DELETE FROM notes_meta WHERE rel_path IN ({placeholders})", chunk)
                    conn.execute(f"DELETE FROM notes_fts WHERE rel_path IN ({placeholders})", chunk)

            # Prune orphaned/excluded semantic chunks while preserving valid chunk_embeddings
            has_chunk_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_embeddings'"
            ).fetchone()
            if has_chunk_tbl:
                emb_paths = [
                    str(r[0]) for r in conn.execute("SELECT DISTINCT rel_path FROM chunk_embeddings")
                ]
                emb_prune = [
                    rp
                    for rp in emb_paths
                    if rp not in disk_files
                    or config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private)
                ]
                if emb_prune:
                    for chunk_start in range(0, len(emb_prune), 200):
                        chunk = emb_prune[chunk_start : chunk_start + 200]
                        placeholders = ",".join("?" for _ in chunk)
                        conn.execute(
                            f"DELETE FROM chunk_embeddings WHERE rel_path IN ({placeholders})",
                            chunk,
                        )

            if to_upsert:
                upsert_existing = [rp for rp in to_upsert if rp in existing]
                if upsert_existing:
                    for chunk_start in range(0, len(upsert_existing), 200):
                        chunk = upsert_existing[chunk_start : chunk_start + 200]
                        placeholders = ",".join("?" for _ in chunk)
                        conn.execute(f"DELETE FROM notes_fts WHERE rel_path IN ({placeholders})", chunk)

                meta_rows: List[Tuple[Any, ...]] = []
                fts_rows: List[Tuple[Any, ...]] = []
                conventions = config.get_vault_conventions(resolved_vault)
                for rp in to_upsert:
                    resolved, mtime, size = disk_files[rp]
                    try:
                        m_row, f_row = _index_single_file(
                            rp, resolved, mtime, size, conventions=conventions
                        )
                    except OSError:
                        continue
                    meta_rows.append(m_row)
                    fts_rows.append(f_row)

                if meta_rows:
                    conn.executemany(
                        """
                        INSERT OR REPLACE INTO notes_meta
                        (rel_path, mtime, size, tier, tier_weight, title, summary, tags_json, aliases_json, updated, char_len)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        meta_rows,
                    )
                    conn.executemany(
                        """
                        INSERT INTO notes_fts
                        (rel_path, path_tok, title_tok, aliases_tok, tags_tok, summary_tok, headings_tok, body_tok)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        fts_rows,
                    )

            conn.execute(
                "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_sync_ts', ?)",
                (str(time.time()),),
            )
            conn.commit()
            total = conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()[0]
        except sqlite3.OperationalError as exc:
            if not force and existed_before and "readonly" in str(exc).lower():
                row_cnt = conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()
                return {
                    "skipped": True,
                    "readonly": True,
                    "total": int(row_cnt[0]) if row_cnt else 0,
                    "added": 0,
                    "updated": 0,
                    "deleted": 0,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
            raise
    finally:
        conn.close()
        config.secure_db_permissions(resolved_db, newly_created=not existed_before)

    return {
        "skipped": False,
        "total": int(total),
        "added": added,
        "updated": updated,
        "deleted": len(to_delete),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _fts_quote(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def _expand_synonym_exprs(term: str) -> List[str]:
    exprs: List[str] = []
    for syn in SYNONYMS.get(term, ()):
        raw_words = [w for w in _WORD_SPAN_RE.findall(config.norm_nfc(syn).lower()) if w]
        if len(raw_words) > 1:
            part_expr = " AND ".join(_fts_quote(w) for w in raw_words)
            exprs.append(f"({part_expr})")
        elif raw_words:
            exprs.append(_fts_quote(raw_words[0]))
    return exprs


def _build_query_plan(query: str) -> Dict[str, Any]:
    """Build concept groups, exact/synonym/bigram matchers, and safe quoted FTS5 expressions."""
    q_nfc = config.norm_nfc(query).strip()
    q_low = q_nfc.lower()
    is_archival_query = any(kw in q_low for kw in ARCHIVE_QUERY_KEYWORDS)

    # Split camelCase before lowercasing so camelCase queries match split tokens
    q_expanded = _split_camel_case(q_nfc).lower()
    raw_spans = _WORD_SPAN_RE.findall(q_expanded)
    base_words: List[str] = []
    for raw in raw_spans:
        stripped = raw.strip("_-")
        if not stripped:
            continue
        for part in re.split(r"[-_]+", stripped):
            if not part:
                continue
            for chunk in _SCRIPT_CHUNK_RE.findall(part):
                base_words.append(chunk)

    content_words = [w for w in base_words if w not in KO_STOPWORDS]
    if not content_words:
        content_words = list(base_words)

    phrase_extras: Dict[int, Tuple[int, List[str]]] = {}
    for i in range(len(content_words)):
        if i + 3 <= len(content_words):
            tri = (content_words[i], content_words[i + 1], content_words[i + 2])
            if tri in PHRASE_SYNONYMS:
                phrase_extras[i] = (3, list(PHRASE_SYNONYMS[tri]))
                continue
        if i + 2 <= len(content_words):
            pair = (content_words[i], content_words[i + 1])
            if pair in PHRASE_SYNONYMS:
                phrase_extras[i] = (2, list(PHRASE_SYNONYMS[pair]))

    groups: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(content_words):
        if idx in phrase_extras:
            span_len, alts = phrase_extras[idx]
            phrase_words = content_words[idx : idx + span_len]
            stems = [strip_ko_particle(w) if "가" <= w[0] <= "힣" else w for w in phrase_words]
            fts_alts = ["(" + " AND ".join(_fts_quote(s) for s in stems) + ")"]
            match_tokens: Set[str] = set(phrase_words) | set(stems)
            or_terms: List[str] = list(stems)
            for a in alts:
                for ap in re.split(r"[\s_-]+", a.lower()):
                    if ap:
                        fts_alts.append(_fts_quote(ap))
                        match_tokens.add(ap)
                        or_terms.append(ap)
            groups.append(
                {
                    "primary": set(stems),
                    "all_tokens": match_tokens,
                    "bigrams": set(),
                    "fts_expr": "(" + " OR ".join(dict.fromkeys(fts_alts)) + ")",
                    "or_terms": list(dict.fromkeys(or_terms)),
                }
            )
            idx += span_len
            continue

        w = content_words[idx]
        is_ko = bool(w and "가" <= w[0] <= "힣")
        stem = strip_ko_particle(w) if is_ko else w
        fts_alts = [_fts_quote(w)]
        primary: Set[str] = {w}
        all_tokens: Set[str] = {w}
        bigrams: Set[str] = set()
        or_terms = [w]

        if stem != w:
            fts_alts.append(_fts_quote(stem))
            primary.add(stem)
            all_tokens.add(stem)
            or_terms.append(stem)

        if is_ko and len(stem) >= 3:
            bgs = [stem[j : j + 2] for j in range(len(stem) - 1)]
            bigrams.update(bgs)
            all_tokens.update(bgs)
            bg_and = " AND ".join(_fts_quote(b) for b in bgs)
            fts_alts.append(f"({bg_and})")
            if len(stem) >= 4:
                fts_alts.append(f"({_fts_quote(bgs[0])} AND {_fts_quote(bgs[-1])})")
            or_terms.extend(bgs)

        for syn_expr in _expand_synonym_exprs(stem):
            fts_alts.append(syn_expr)
        for syn in SYNONYMS.get(stem, ()):
            for sp in re.split(r"[\s_-]+", config.norm_nfc(syn).lower()):
                if sp:
                    all_tokens.add(sp)
                    or_terms.append(sp)

        groups.append(
            {
                "primary": primary,
                "all_tokens": all_tokens,
                "bigrams": bigrams,
                "fts_expr": "(" + " OR ".join(dict.fromkeys(fts_alts)) + ")",
                "or_terms": list(dict.fromkeys(or_terms)),
            }
        )
        idx += 1

    strict_fts = " AND ".join(g["fts_expr"] for g in groups) if groups else ""
    flat_or_terms: List[str] = []
    for g in groups:
        flat_or_terms.extend(g["or_terms"])
    relaxed_fts = " OR ".join(_fts_quote(t) for t in dict.fromkeys(flat_or_terms))

    adj_phrases = [
        f"{content_words[i]} {content_words[i + 1]}"
        for i in range(len(content_words) - 1)
        if len(content_words[i]) >= 2 and len(content_words[i + 1]) >= 2
    ]

    return {
        "q_nfc": q_nfc,
        "q_low": q_low,
        "is_archival_query": is_archival_query,
        "groups": groups,
        "strict_fts": strict_fts,
        "relaxed_fts": relaxed_fts,
        "adj_phrases": adj_phrases,
        "highlight_terms": list(
            dict.fromkeys(
                t for g in groups for t in sorted(g["all_tokens"], key=len, reverse=True) if len(t) >= 2
            )
        )
        or list(dict.fromkeys(content_words)),
    }


def _parse_recent_bonus(updated: str, mtime: float) -> float:
    today = _dt.date.today()
    if updated:
        m = _DATE_RE.search(updated)
        if m:
            try:
                d = _dt.date.fromisoformat(m.group(1))
                if (today - d).days <= 30:
                    return 1.15
                return 1.0
            except ValueError:
                pass
    if mtime > 0:
        age_days = (time.time() - mtime) / 86400.0
        if age_days <= 30.0:
            return 1.08
    return 1.0


def extract_snippet(raw_text: str, terms: Sequence[str], q_low: str, max_len: int = 180) -> str:
    """Extract a clean ~180-char excerpt around the best matching line."""
    parsed = parse_frontmatter_and_fields(raw_text)
    body = parsed["body_clean"]
    if not body.strip():
        body = parsed["summary"] or parsed["title"]

    best_line = ""
    best_score = -1
    best_pos = 0

    for line in body.splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s or set(s) <= {"-", "=", "*", "#", "|", " "}:
            continue
        s_low = config.norm_nfc(s).lower()
        score = 0
        pos = -1
        if q_low and len(q_low) >= 2 and q_low in s_low:
            score += 10
            pos = s_low.find(q_low)
        for term in terms:
            if term and term in s_low:
                score += 2 if len(term) >= 2 else 1
                if pos == -1:
                    pos = s_low.find(term)
        if score > best_score:
            best_score = score
            best_line = s
            best_pos = max(0, pos)

    if not best_line:
        best_line = re.sub(r"\s+", " ", body).strip()
        best_pos = 0

    if len(best_line) <= max_len:
        return best_line

    start = max(0, best_pos - max_len // 3)
    if start + max_len > len(best_line):
        start = max(0, len(best_line) - max_len)
    excerpt = best_line[start : start + max_len].strip()
    if start > 0:
        excerpt = "…" + excerpt.lstrip()
    if start + max_len < len(best_line):
        excerpt = excerpt.rstrip() + "…"
    return excerpt


def _strip_internal_fields(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove internal underscore-prefixed scoring fields before returning public results."""
    return [{k: v for k, v in item.items() if not k.startswith("_")} for item in items]


def _score_and_rank_rows(
    conn: sqlite3.Connection,
    plan: Dict[str, Any],
    vault_dir: Path,
    *,
    limit: int,
    active_only: bool,
    folder_prefix: str,
    allowed_paths: Optional[Set[str]],
    private_dirs: Optional[frozenset[str]] = None,
) -> List[Dict[str, Any]]:
    groups = plan["groups"]
    if not groups:
        return []

    resolved_private = _resolve_private_dirs(vault_dir, private_dirs)
    root_resolved = vault_dir.resolve()
    where_extra: List[str] = []
    params_extra: List[Any] = []
    if active_only:
        where_extra.append("m.tier NOT IN ('archive', 'raw_archive')")
    if folder_prefix:
        where_extra.append("(m.rel_path = ? OR m.rel_path LIKE ?)")
        params_extra.extend([folder_prefix, f"{folder_prefix}/%"])
    extra_sql = (" AND " + " AND ".join(where_extra)) if where_extra else ""

    base_select = f"""
        SELECT
            notes_fts.rel_path,
            bm25(notes_fts, 0.0, 4.0, 8.0, 10.0, 6.0, 5.0, 4.0, 1.0) AS raw_bm25,
            m.mtime,
            m.tier,
            m.tier_weight,
            m.title,
            m.summary,
            m.tags_json,
            m.aliases_json,
            m.updated,
            notes_fts.path_tok || ' ' || notes_fts.title_tok || ' ' || notes_fts.aliases_tok || ' ' ||
            notes_fts.tags_tok || ' ' || notes_fts.summary_tok || ' ' || notes_fts.headings_tok || ' ' ||
            notes_fts.body_tok AS all_tok,
            notes_fts.path_tok || ' ' || notes_fts.title_tok || ' ' || notes_fts.aliases_tok || ' ' ||
            notes_fts.tags_tok AS header_tok
        FROM notes_fts
        JOIN notes_meta m ON notes_fts.rel_path = m.rel_path
        WHERE notes_fts MATCH ? {extra_sql}
        ORDER BY raw_bm25 ASC
        LIMIT ?
    """

    candidates: Dict[str, sqlite3.Row] = {}
    strict_fts = plan["strict_fts"]
    relaxed_fts = plan["relaxed_fts"]

    def _collect(fts_query: str, fetch_limit: int) -> None:
        if not fts_query:
            return
        try:
            rows = conn.execute(base_select, [fts_query, *params_extra, fetch_limit]).fetchall()
        except sqlite3.OperationalError:
            return
        for row in rows:
            rp = row["rel_path"]
            if config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private):
                continue
            if allowed_paths is not None and rp not in allowed_paths:
                continue
            prev = candidates.get(rp)
            if prev is None or float(row["raw_bm25"]) < float(prev["raw_bm25"]):
                candidates[rp] = row

    _collect(strict_fts, max(120, limit * 10))
    if len(candidates) < max(limit * 4, 40) and relaxed_fts and relaxed_fts != strict_fts:
        _collect(relaxed_fts, 220)

    if not candidates:
        return []

    q_low = plan["q_low"]
    is_archival_query = plan["is_archival_query"]
    total_groups = len(groups)
    scored: List[Dict[str, Any]] = []

    for rp, row in candidates.items():
        all_tok_set = set((row["all_tok"] or "").split())
        header_tok_set = set((row["header_tok"] or "").split())

        matched_groups = 0
        primary_hits = 0
        header_hits = 0
        for g in groups:
            if g["primary"] & all_tok_set:
                matched_groups += 1
                primary_hits += 1
            elif g["bigrams"] and g["bigrams"].issubset(all_tok_set):
                matched_groups += 1
            elif g["all_tokens"] & all_tok_set:
                matched_groups += 1
            if g["all_tokens"] & header_tok_set:
                header_hits += 1

        if matched_groups == 0:
            continue

        bm25_mag = max(0.05, -float(row["raw_bm25"]))
        tier = str(row["tier"])
        eff_weight = float(row["tier_weight"])
        if is_archival_query:
            if tier == "archive":
                eff_weight = 4.2
            elif tier == "raw_archive":
                eff_weight = 1.2
            elif tier in ("active_core", "moc"):
                eff_weight *= 0.65

        cov_ratio = matched_groups / total_groups
        primary_ratio = primary_hits / total_groups
        coverage_factor = (0.20 + 0.80 * cov_ratio) ** 2
        primary_bonus = 1.0 + 0.15 * primary_ratio
        header_bonus = 1.0 + 0.25 * (header_hits / total_groups)
        recency_factor = _parse_recent_bonus(str(row["updated"] or ""), float(row["mtime"] or 0.0))

        title = str(row["title"] or "")
        aliases_list = json.loads(row["aliases_json"] or "[]")
        exact_phrase_bonus = 1.0
        if q_low and (
            q_low in rp.lower()
            or q_low in title.lower()
            or any(q_low in str(a).lower() for a in aliases_list)
        ):
            exact_phrase_bonus = 1.35

        score = (
            bm25_mag
            * eff_weight
            * coverage_factor
            * primary_bonus
            * header_bonus
            * recency_factor
            * exact_phrase_bonus
        )

        scored.append(
            {
                "rel_path": rp,
                "score": score,
                "tier": tier,
                "title": title,
                "updated": str(row["updated"] or ""),
                "mtime": float(row["mtime"] or 0.0),
                "summary": str(row["summary"] or ""),
                "_had_phrase_in_meta": exact_phrase_bonus > 1.0,
                "_cov_ratio": round(cov_ratio, 4),
                "_primary_ratio": round(primary_ratio, 4),
            }
        )

    scored.sort(key=lambda x: (-x["score"], -x["mtime"], x["rel_path"]))

    top_pool = scored[: max(limit * 3, 24)]
    adj_phrases = plan.get("adj_phrases") or []
    for item in top_pool:
        fpath = sem._safe_resolve_vault_file(
            root_resolved,
            item["rel_path"],
            private_dirs=resolved_private,
        )
        raw_text = ""
        if fpath is not None:
            try:
                raw_text = fpath.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
        if raw_text:
            body_low = config.norm_nfc(raw_text).lower()
            if q_low and not item["_had_phrase_in_meta"] and q_low in body_low:
                item["score"] *= 1.35
            elif adj_phrases:
                adj_hits = sum(1 for ph in adj_phrases if ph in body_low)
                if adj_hits > 0:
                    item["score"] *= min(1.30, 1.0 + 0.15 * adj_hits)
        item["snippet"] = (
            extract_snippet(raw_text, plan["highlight_terms"], q_low, max_len=180)
            if raw_text
            else (item["summary"][:180] if item["summary"] else "")
        )

    top_pool.sort(key=lambda x: (-x["score"], -x["mtime"], x["rel_path"]))
    return [
        {
            "rel_path": item["rel_path"],
            "score": round(float(item["score"]), 4),
            "tier": item["tier"],
            "title": item["title"],
            "updated": item["updated"],
            "snippet": item["snippet"],
            "_cov_ratio": round(float(item["_cov_ratio"]), 4),
            "_primary_ratio": round(float(item["_primary_ratio"]), 4),
        }
        for item in top_pool[:limit]
    ]


def record_query_log(
    db_path: Path,
    *,
    source: str = "cli",
    query: str = "",
    active_only: bool = False,
    folder: str = "",
    hit_count: int = 0,
    top1_path: str = "",
    top1_score: float = 0.0,
    elapsed_ms: float = 0.0,
    max_rows: int = MAX_QUERY_LOG_ROWS,
) -> bool:
    """Non-blocking sliding-cap telemetry logger for searches."""
    if config.is_query_log_disabled(True):
        return False
    q_clean = config.norm_nfc(str(query or "")).strip()[:200]
    if not q_clean:
        return False

    src_clean = (str(source or "cli").strip() or "cli")[:64]
    folder_clean = config.norm_nfc(str(folder or "").strip().strip("/\\").replace("\\", "/"))[:200]
    top1_clean = config.norm_nfc(str(top1_path or "").strip())[:500]
    active_int = 1 if active_only else 0
    hits_int = max(0, int(hit_count or 0))
    score_val = round(float(top1_score or 0.0), 4)
    elapsed_val = round(float(elapsed_ms or 0.0), 2)
    cap = max(1, int(max_rows or MAX_QUERY_LOG_ROWS))
    ts_str = _now_local_str()

    try:
        db_path = Path(db_path)
        existed_before = db_path.exists()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=2.0)
        try:
            conn.execute("PRAGMA busy_timeout=1500")
            _ensure_query_log_schema(conn)
            conn.execute(
                """
                INSERT INTO query_log
                (ts, source, query, active_only, folder, hit_count, top1_path, top1_score, elapsed_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts_str, src_clean, q_clean, active_int, folder_clean, hits_int, top1_clean, score_val, elapsed_val),
            )
            cnt_row = conn.execute("SELECT COUNT(*) FROM query_log").fetchone()
            if cnt_row and int(cnt_row[0]) > cap:
                conn.execute(
                    "DELETE FROM query_log WHERE id NOT IN (SELECT id FROM query_log ORDER BY id DESC LIMIT ?)",
                    (cap,),
                )
            conn.commit()
        finally:
            conn.close()
        config.secure_db_permissions(db_path, newly_created=not existed_before)
        return True
    except Exception:
        return False


def clear_query_log(db_path: Path) -> int:
    """Delete all rows from query_log and return deleted count."""
    db_path = Path(db_path)
    if not db_path.exists():
        return 0
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        conn.execute("PRAGMA busy_timeout=2000")
        _ensure_query_log_schema(conn)
        deleted = conn.execute("SELECT COUNT(*) FROM query_log").fetchone()[0]
        conn.execute("DELETE FROM query_log")
        conn.commit()
        return int(deleted)
    finally:
        conn.close()


def get_usage_stats(db_path: Path, *, days: int = 30) -> Dict[str, Any]:
    """Aggregate sliding-window query telemetry from query_log."""
    db_path = Path(db_path)
    window_days = max(1, int(days or 30))
    empty: Dict[str, Any] = {
        "exists": db_path.exists(),
        "db_path": str(db_path),
        "total_all_time": 0,
        "window_days": window_days,
        "queries_in_window": 0,
        "queries_7d": 0,
        "by_source": {},
        "zero_hit_count": 0,
        "zero_hit_rate_pct": 0.0,
        "active_only_count": 0,
        "avg_elapsed_ms": 0.0,
        "p95_elapsed_ms": 0.0,
        "zero_hit_queries": [],
        "top_queries": [],
        "top_notes": [],
        "recent": [],
    }
    if not db_path.exists():
        return empty
    config.secure_db_permissions(db_path, newly_created=False)

    now_dt = _dt.datetime.now().astimezone()
    cutoff_window = (now_dt - _dt.timedelta(days=window_days)).strftime("%Y-%m-%d %H:%M:%S")
    cutoff_7d = (now_dt - _dt.timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")

    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        conn.execute("PRAGMA busy_timeout=1500")
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='query_log'"
        ).fetchone()
        if not has_table:
            return empty

        total_all_time = int(conn.execute("SELECT COUNT(*) FROM query_log").fetchone()[0])
        queries_in_window = int(
            conn.execute("SELECT COUNT(*) FROM query_log WHERE ts >= ?", (cutoff_window,)).fetchone()[0]
        )
        queries_7d = int(
            conn.execute("SELECT COUNT(*) FROM query_log WHERE ts >= ?", (cutoff_7d,)).fetchone()[0]
        )
        by_source = {
            str(r[0]): int(r[1])
            for r in conn.execute(
                "SELECT source, COUNT(*) FROM query_log WHERE ts >= ? GROUP BY source ORDER BY COUNT(*) DESC, source ASC",
                (cutoff_window,),
            )
        }
        zero_hit_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM query_log WHERE ts >= ? AND hit_count = 0",
                (cutoff_window,),
            ).fetchone()[0]
        )
        zero_hit_rate_pct = (
            round((zero_hit_count / queries_in_window) * 100.0, 1) if queries_in_window > 0 else 0.0
        )
        active_only_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM query_log WHERE ts >= ? AND active_only != 0",
                (cutoff_window,),
            ).fetchone()[0]
        )
        latencies = [
            float(r[0])
            for r in conn.execute(
                "SELECT elapsed_ms FROM query_log WHERE ts >= ? ORDER BY elapsed_ms ASC",
                (cutoff_window,),
            )
        ]
        if latencies:
            avg_elapsed_ms = round(sum(latencies) / len(latencies), 2)
            p95_idx = min(len(latencies) - 1, max(0, int(math.ceil(0.95 * len(latencies))) - 1))
            p95_elapsed_ms = round(latencies[p95_idx], 2)
        else:
            avg_elapsed_ms = 0.0
            p95_elapsed_ms = 0.0

        zero_hit_queries = [
            {"query": str(r[0]), "count": int(r[1]), "last_ts": str(r[2])}
            for r in conn.execute(
                """
                SELECT query, COUNT(*) AS cnt, MAX(ts) AS last_ts
                FROM query_log
                WHERE ts >= ? AND hit_count = 0
                GROUP BY query
                ORDER BY cnt DESC, last_ts DESC, query ASC
                LIMIT 10
                """,
                (cutoff_window,),
            )
        ]
        top_queries = [
            {"query": str(r[0]), "count": int(r[1]), "avg_hits": round(float(r[2] or 0.0), 2)}
            for r in conn.execute(
                """
                SELECT query, COUNT(*) AS cnt, AVG(hit_count) AS avg_hits
                FROM query_log
                WHERE ts >= ?
                GROUP BY query
                ORDER BY cnt DESC, MAX(ts) DESC, query ASC
                LIMIT 10
                """,
                (cutoff_window,),
            )
        ]
        top_notes = [
            {"rel_path": str(r[0]), "count": int(r[1])}
            for r in conn.execute(
                """
                SELECT top1_path, COUNT(*) AS cnt
                FROM query_log
                WHERE ts >= ? AND top1_path != ''
                GROUP BY top1_path
                ORDER BY cnt DESC, top1_path ASC
                LIMIT 10
                """,
                (cutoff_window,),
            )
        ]
        recent = [
            {
                "ts": str(r[0]),
                "source": str(r[1]),
                "query": str(r[2]),
                "active_only": bool(r[3]),
                "folder": str(r[4]),
                "hit_count": int(r[5]),
                "top1_path": str(r[6]),
                "top1_score": round(float(r[7] or 0.0), 4),
                "elapsed_ms": round(float(r[8] or 0.0), 2),
            }
            for r in conn.execute(
                """
                SELECT ts, source, query, active_only, folder, hit_count, top1_path, top1_score, elapsed_ms
                FROM query_log
                WHERE ts >= ?
                ORDER BY id DESC
                LIMIT 5
                """,
                (cutoff_window,),
            )
        ]
        return {
            "exists": True,
            "db_path": str(db_path),
            "total_all_time": total_all_time,
            "window_days": window_days,
            "queries_in_window": queries_in_window,
            "queries_7d": queries_7d,
            "by_source": by_source,
            "zero_hit_count": zero_hit_count,
            "zero_hit_rate_pct": zero_hit_rate_pct,
            "active_only_count": active_only_count,
            "avg_elapsed_ms": avg_elapsed_ms,
            "p95_elapsed_ms": p95_elapsed_ms,
            "zero_hit_queries": zero_hit_queries,
            "top_queries": top_queries,
            "top_notes": top_notes,
            "recent": recent,
        }
    except sqlite3.OperationalError:
        return empty
    finally:
        conn.close()


def _format_usage_report(usage: Dict[str, Any]) -> str:
    sources_str = ", ".join(f"{k}={v}" for k, v in usage["by_source"].items()) or "none"
    lines = [
        f"Search Usage (last {usage['window_days']}d)",
        f"DB: {usage['db_path']}",
        f"- Retained: {usage['total_all_time']} / {MAX_QUERY_LOG_ROWS:,} | Window: {usage['queries_in_window']} | Last 7d: {usage['queries_7d']}",
        f"- Sources: {sources_str}",
        f"- Zero-hit: {usage['zero_hit_count']} ({usage['zero_hit_rate_pct']:.1f}%) | Active-only: {usage['active_only_count']}",
        f"- Latency: avg {usage['avg_elapsed_ms']:.2f}ms | p95 {usage['p95_elapsed_ms']:.2f}ms",
        "Top Queries:",
    ]
    for item in usage["top_queries"]:
        lines.append(f"  - \"{item['query']}\" x{item['count']} (avg {item['avg_hits']:.1f} hits)")
    if not usage["top_queries"]:
        lines.append("  - (none)")
    return "\n".join(lines)


PREFERRED_URL_TTL_S = 600.0


def _get_preferred_embed_url(conn: sqlite3.Connection, default_primary_url: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM meta_info WHERE key = 'last_embed_url'").fetchone()
        stored = str(row[0]).strip() if row and row[0] else ""
        if not stored:
            return ""
        norm_primary = config.normalize_embed_endpoint(default_primary_url) if default_primary_url else ""
        norm_stored = config.normalize_embed_endpoint(stored)
        if norm_primary and norm_stored != norm_primary:
            row_ts = conn.execute("SELECT value FROM meta_info WHERE key = 'last_embed_url_ts'").fetchone()
            if not row_ts or not row_ts[0]:
                return ""
            try:
                ts = float(row_ts[0])
            except ValueError:
                return ""
            if (time.time() - ts) >= PREFERRED_URL_TTL_S:
                return ""
        return stored
    except sqlite3.OperationalError:
        return ""


def _persist_preferred_embed_url(conn: sqlite3.Connection, url: str) -> None:
    if not url:
        return
    try:
        conn.execute(
            "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_embed_url', ?)",
            (url,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_embed_url_ts', ?)",
            (str(time.time()),),
        )
        conn.commit()
    except sqlite3.OperationalError:
        pass


def _get_category_allowed_paths(conn: sqlite3.Connection, resolved_cat: str) -> Set[str]:
    """Return distinct rel_paths that have at least one chunk in resolved_cat."""
    try:
        rows = conn.execute(
            "SELECT DISTINCT rel_path FROM chunk_embeddings WHERE top_category = ?",
            (resolved_cat,),
        ).fetchall()
        return {config.norm_nfc(str(r[0])).replace("\\", "/").lstrip("/") for r in rows if r and r[0]}
    except sqlite3.OperationalError:
        return set()


def _get_category_chunk_keys(
    conn: sqlite3.Connection, resolved_cat: str
) -> Tuple[Set[Tuple[str, str]], Set[Tuple[str, int]]]:
    """Return (rel_path, heading) and (rel_path, line_start) sets matching resolved_cat."""
    headings: Set[Tuple[str, str]] = set()
    lines: Set[Tuple[str, int]] = set()
    try:
        rows = conn.execute(
            "SELECT rel_path, heading, line_start FROM chunk_embeddings WHERE top_category = ?",
            (resolved_cat,),
        ).fetchall()
        for r in rows:
            rp = config.norm_nfc(str(r[0])).replace("\\", "/").lstrip("/")
            headings.add((rp, config.norm_nfc(str(r[1] or ""))))
            lines.add((rp, int(r[2])))
    except sqlite3.OperationalError:
        pass
    return headings, lines


def _compact_chunk_snippet(text: str, max_len: int = 180) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def search_vault(
    query: str,
    *,
    vault_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    limit: int = 8,
    active_only: bool = False,
    folder: str = "",
    allowed_paths: Optional[Collection[str]] = None,
    auto_sync_ttl: float = DEFAULT_AUTO_SYNC_TTL,
    source: str = "api",
    log_query: bool = True,
    semantic: Optional[bool] = None,
    chunks: bool = False,
    category: str = "",
    category_only: bool = False,
    embed_timeout_ms: Optional[int] = None,
    embed_urls: Optional[Sequence[str]] = None,
    private_dirs: Optional[frozenset[str]] = None,
    read_only: bool = False,
) -> Dict[str, Any]:
    """Search vault markdown using bilingual FTS5 + optional hybrid vector rescue/chunks."""
    t0 = time.perf_counter()
    resolved_vault = config.resolve_vault_dir(vault_dir)
    resolved_db = config.resolve_db_path(resolved_vault, db_path)
    resolved_private = _resolve_private_dirs(resolved_vault, private_dirs)
    safe_limit = max(1, min(100, int(limit or 8)))
    folder_clean = config.norm_nfc((folder or "").strip().strip("/\\").replace("\\", "/"))
    resolved_cat = sem.resolve_category(category) if category else None
    configured_urls = config.get_embed_urls(embed_urls=embed_urls, vault_dir=resolved_vault)
    semantic_allowed = not config.is_semantic_disabled(semantic)
    allowed_set: Optional[Set[str]] = (
        {config.norm_nfc(p).replace("\\", "/").lstrip("/") for p in allowed_paths}
        if allowed_paths is not None
        else None
    )

    if read_only:
        sync_info: Dict[str, Any] = {
            "skipped": True,
            "readonly": True,
            "total": 0,
            "added": 0,
            "updated": 0,
            "deleted": 0,
            "elapsed_ms": 0.0,
        }
    else:
        sync_info = sync_index(
            resolved_vault,
            resolved_db,
            force=False,
            auto_sync_ttl=auto_sync_ttl,
            private_dirs=resolved_private,
        )

    plan = _build_query_plan(query)
    if not plan["groups"]:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if not read_only and str(query or "").strip() and not config.is_query_log_disabled(log_query):
            record_query_log(
                resolved_db,
                source=source,
                query=query,
                active_only=active_only,
                folder=folder_clean,
                hit_count=0,
                top1_path="",
                top1_score=0.0,
                elapsed_ms=elapsed_ms,
            )
        return {
            "ok": True,
            "query": query,
            "count": 0,
            "elapsed_ms": elapsed_ms,
            "sync": sync_info,
            "mode": "chunks" if chunks else "docs",
            "semantic_status": "disabled" if not semantic_allowed else "skipped_empty_query",
            "results": [],
        }

    if read_only and not resolved_db.exists():
        return {
            "ok": True,
            "query": query,
            "count": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "sync": sync_info,
            "mode": "chunks" if chunks else "docs",
            "semantic_status": "disabled" if not semantic_allowed else "no_index",
            "results": [],
        }

    try:
        conn = _connect_readonly(resolved_db) if read_only else sqlite3.connect(str(resolved_db), timeout=15.0)
    except sqlite3.DatabaseError:
        return {
            "ok": True,
            "query": query,
            "count": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "sync": sync_info,
            "mode": "chunks" if chunks else "docs",
            "semantic_status": "disabled" if not semantic_allowed else "no_index",
            "results": [],
        }
    conn.row_factory = sqlite3.Row
    mode = "chunks" if chunks else "docs"
    semantic_status = "disabled" if not semantic_allowed else "skipped_fts_strong"
    semantic_fallback = ""
    results: List[Dict[str, Any]] = []

    try:
        if read_only:
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "notes_meta" not in tables or "notes_fts" not in tables:
                return {
                    "ok": True,
                    "query": query,
                    "count": 0,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "sync": sync_info,
                    "mode": mode,
                    "semantic_status": "disabled" if not semantic_allowed else "no_index",
                    "results": [],
                }
            row_cnt = conn.execute("SELECT COUNT(*) FROM notes_meta").fetchone()
            sync_info["total"] = int(row_cnt[0]) if row_cnt else 0

        effective_allowed: Optional[Set[str]] = allowed_set
        cat_empty = False
        if category_only and resolved_cat:
            cat_paths = _get_category_allowed_paths(conn, resolved_cat)
            effective_allowed = cat_paths if allowed_set is None else (allowed_set & cat_paths)
            if not effective_allowed:
                cat_empty = True

        fts_fetch_limit = max(safe_limit * 3, 24) if (chunks or (category_only and resolved_cat)) else safe_limit
        if cat_empty:
            fts_results = []
            results = []
            mode = "chunks_fts_fallback" if chunks else "docs"
            semantic_status = "disabled" if not semantic_allowed else "category_empty"
        else:
            fts_results = _score_and_rank_rows(
                conn,
                plan,
                resolved_vault,
                limit=fts_fetch_limit,
                active_only=active_only,
                folder_prefix=folder_clean,
                allowed_paths=effective_allowed,
                private_dirs=resolved_private,
            )

        has_sem = (not cat_empty) and (sem.has_chunk_embeddings(conn) if semantic_allowed else False)
        can_query_embed = semantic_allowed and has_sem and bool(configured_urls)

        if cat_empty:
            pass
        elif chunks:
            fts_rank_map = {str(it["rel_path"]): idx for idx, it in enumerate(fts_results)}
            used_hybrid_chunks = False
            if can_query_embed:
                default_primary = configured_urls[0] if configured_urls else ""
                pref_url = _get_preferred_embed_url(conn, default_primary)
                q_vec, url_or_err = sem.embed_query_fast(
                    query,
                    embed_urls=configured_urls,
                    preferred_url=pref_url,
                    timeout_ms=embed_timeout_ms,
                    vault_dir=resolved_vault,
                )
                if q_vec is not None:
                    if not read_only and log_query and not config.is_query_log_disabled(log_query):
                        _persist_preferred_embed_url(conn, url_or_err)
                    sem_chunks = sem.search_semantic_chunks(
                        conn,
                        q_vec,
                        limit=max(safe_limit * 3, 24),
                        active_only=active_only,
                        folder_prefix=folder_clean,
                        allowed_paths=effective_allowed,
                        archive_intent=plan["is_archival_query"],
                        category=resolved_cat,
                        category_only=category_only,
                        vault_dir=resolved_vault,
                        private_dirs=resolved_private,
                    )
                    for ch in sem_chunks:
                        rp = str(ch["rel_path"])
                        if rp in fts_rank_map:
                            f_rank = fts_rank_map[rp]
                            ch["score"] = round(float(ch["score"]) + (0.30 / (1.0 + 0.15 * f_rank)), 4)
                            ch["match_mode"] = "fts+semantic"
                        else:
                            ch["match_mode"] = "semantic"
                        ch["line_range"] = f"L{ch['line_start']}-L{ch['line_end']}"
                    sem_chunks.sort(key=lambda x: (-x["score"], -x["cos_sim"], x["rel_path"], x["chunk_idx"]))

                    selected: List[Dict[str, Any]] = []
                    overflow: List[Dict[str, Any]] = []
                    per_note: Dict[str, int] = {}
                    for ch in sem_chunks:
                        rp = str(ch["rel_path"])
                        cnt = per_note.get(rp, 0)
                        if cnt < 2:
                            per_note[rp] = cnt + 1
                            selected.append(ch)
                            if len(selected) >= safe_limit:
                                break
                        else:
                            overflow.append(ch)
                    if len(selected) < safe_limit:
                        for ch in overflow:
                            selected.append(ch)
                            if len(selected) >= safe_limit:
                                break
                    results = selected
                    mode = "chunks_hybrid"
                    semantic_status = f"ok:{url_or_err}"
                    used_hybrid_chunks = True
                else:
                    semantic_fallback = url_or_err
                    semantic_status = f"fallback:{url_or_err}"
            else:
                if not semantic_allowed:
                    reason = "disabled"
                elif not configured_urls:
                    reason = "no_embed_url"
                else:
                    reason = "no_embeddings"
                semantic_fallback = reason
                semantic_status = f"fallback:{reason}"

            if not used_hybrid_chunks:
                if category_only and resolved_cat:
                    allowed_headings, allowed_lines = _get_category_chunk_keys(conn, resolved_cat)
                    raw_fb = sem.extract_fts_chunks(
                        resolved_vault,
                        fts_results,
                        plan["highlight_terms"],
                        limit=max(safe_limit * 6, 48),
                        private_dirs=resolved_private,
                    )
                    fb_chunks: List[Dict[str, Any]] = []
                    for ch in raw_fb:
                        rp = config.norm_nfc(str(ch.get("rel_path") or "")).replace("\\", "/").lstrip("/")
                        hd = config.norm_nfc(str(ch.get("heading") or ""))
                        ls = int(ch.get("line_start") or 0)
                        if (
                            effective_allowed is not None
                            and rp in effective_allowed
                            and ((rp, hd) in allowed_headings or (rp, ls) in allowed_lines)
                        ):
                            ch["top_category"] = resolved_cat
                            ch["line_range"] = f"L{ch['line_start']}-L{ch['line_end']}"
                            fb_chunks.append(ch)
                            if len(fb_chunks) >= safe_limit:
                                break
                else:
                    fb_chunks = sem.extract_fts_chunks(
                        resolved_vault,
                        fts_results,
                        plan["highlight_terms"],
                        limit=safe_limit,
                        private_dirs=resolved_private,
                    )
                    for ch in fb_chunks:
                        ch["line_range"] = f"L{ch['line_start']}-L{ch['line_end']}"
                results = fb_chunks
                mode = "chunks_fts_fallback"
        else:
            total_groups = len(plan["groups"])
            top1_score = float(fts_results[0]["score"]) if fts_results else 0.0
            top1_cov = float(fts_results[0].get("_cov_ratio", 1.0)) if fts_results else 0.0
            top1_primary_cov = float(fts_results[0].get("_primary_ratio", 1.0)) if fts_results else 0.0
            is_low_coverage = (total_groups >= 3) and (top1_primary_cov < 0.65 or top1_cov < 0.65)
            is_weak_or_zero = (len(fts_results) == 0) or (top1_score < 28.0) or is_low_coverage
            should_trigger = (
                can_query_embed
                and ((semantic is True) or bool(resolved_cat) or (semantic is None and is_weak_or_zero))
            )

            if not should_trigger:
                if not semantic_allowed:
                    semantic_status = "disabled"
                elif not configured_urls:
                    semantic_status = "no_embed_url"
                elif not has_sem:
                    semantic_status = "no_embeddings"
                else:
                    semantic_status = "skipped_fts_strong"
                results = fts_results[:safe_limit]
            else:
                default_primary = configured_urls[0] if configured_urls else ""
                pref_url = _get_preferred_embed_url(conn, default_primary)
                q_vec, url_or_err = sem.embed_query_fast(
                    query,
                    embed_urls=configured_urls,
                    preferred_url=pref_url,
                    timeout_ms=embed_timeout_ms,
                    vault_dir=resolved_vault,
                )
                if q_vec is None:
                    semantic_status = f"fallback:{url_or_err}"
                    semantic_fallback = url_or_err
                    results = fts_results[:safe_limit]
                else:
                    if not read_only and log_query and not config.is_query_log_disabled(log_query):
                        _persist_preferred_embed_url(conn, url_or_err)
                    sem_chunks = sem.search_semantic_chunks(
                        conn,
                        q_vec,
                        limit=max(safe_limit * 4, 32),
                        active_only=active_only,
                        folder_prefix=folder_clean,
                        allowed_paths=effective_allowed,
                        archive_intent=plan["is_archival_query"],
                        category=resolved_cat,
                        category_only=category_only,
                        vault_dir=resolved_vault,
                        private_dirs=resolved_private,
                    )
                    best_by_path: Dict[str, Dict[str, Any]] = {}
                    for ch in sem_chunks:
                        rp = str(ch["rel_path"])
                        prev = best_by_path.get(rp)
                        if prev is None or float(ch["score"]) > float(prev["score"]):
                            best_by_path[rp] = ch

                    sem_rank_by_path: Dict[str, int] = {
                        rp: idx
                        for idx, (rp, _) in enumerate(
                            sorted(best_by_path.items(), key=lambda kv: -float(kv[1]["score"]))
                        )
                    }
                    fts_by_path: Dict[str, Dict[str, Any]] = {
                        str(it["rel_path"]): it for it in fts_results
                    }

                    sem_only_paths = [rp for rp in best_by_path if rp not in fts_by_path]
                    meta_titles: Dict[str, str] = {}
                    if sem_only_paths:
                        for start in range(0, len(sem_only_paths), 200):
                            sub = sem_only_paths[start : start + 200]
                            ph = ",".join("?" for _ in sub)
                            for mrow in conn.execute(
                                f"SELECT rel_path, title FROM notes_meta WHERE rel_path IN ({ph})",
                                sub,
                            ):
                                meta_titles[str(mrow[0])] = str(mrow[1] or "")

                    def _sem_points(s_item: Dict[str, Any], rank_idx: int) -> float:
                        cos_v = float(s_item.get("cos_sim", 0.0))
                        sem_sig = max(0.0, min(1.0, (cos_v - 0.55) / 0.30))
                        rrf_w = 1.0 / (1.0 + 0.35 * rank_idx)
                        return (38.0 * float(s_item["score"]) + 20.0 * sem_sig) * rrf_w

                    merged: List[Dict[str, Any]] = []
                    all_paths = list(dict.fromkeys(list(fts_by_path.keys()) + list(best_by_path.keys())))
                    for rp in all_paths:
                        f_item = fts_by_path.get(rp)
                        s_item = best_by_path.get(rp)
                        if f_item is not None and s_item is not None:
                            cat_bonus = 0.0
                            if resolved_cat:
                                cat_bonus = float(s_item.get("cat_scores", {}).get(resolved_cat, 0.0)) * 12.0
                            sem_pts = _sem_points(s_item, sem_rank_by_path.get(rp, 10))
                            fts_score = float(f_item["score"])
                            if total_groups >= 3:
                                f_pcov = float(f_item.get("_primary_ratio", 1.0))
                                if f_pcov < 0.65:
                                    fts_score *= (0.50 + 0.50 * f_pcov)
                            blended = fts_score + sem_pts + cat_bonus
                            merged.append(
                                {
                                    "rel_path": rp,
                                    "score": round(blended, 4),
                                    "tier": f_item["tier"],
                                    "title": f_item["title"],
                                    "updated": f_item["updated"],
                                    "snippet": f_item["snippet"] or _compact_chunk_snippet(s_item["content"]),
                                    "best_heading": s_item["heading"],
                                    "line_range": f"L{s_item['line_start']}-L{s_item['line_end']}",
                                    "top_category": s_item["top_category"],
                                    "cos_sim": s_item["cos_sim"],
                                    "match_mode": "fts+semantic",
                                }
                            )
                        elif s_item is not None:
                            cat_bonus = 0.0
                            if resolved_cat:
                                cat_bonus = float(s_item.get("cat_scores", {}).get(resolved_cat, 0.0)) * 12.0
                            rescue_score = _sem_points(s_item, sem_rank_by_path.get(rp, 10)) + cat_bonus
                            merged.append(
                                {
                                    "rel_path": rp,
                                    "score": round(rescue_score, 4),
                                    "tier": s_item["tier"],
                                    "title": meta_titles.get(rp, Path(rp).stem),
                                    "updated": s_item["updated"],
                                    "snippet": _compact_chunk_snippet(s_item["content"]),
                                    "best_heading": s_item["heading"],
                                    "line_range": f"L{s_item['line_start']}-L{s_item['line_end']}",
                                    "top_category": s_item["top_category"],
                                    "cos_sim": s_item["cos_sim"],
                                    "match_mode": "semantic_rescue",
                                }
                            )
                        elif f_item is not None:
                            if category_only and resolved_cat:
                                continue
                            entry = dict(f_item)
                            if total_groups >= 3:
                                f_pcov = float(f_item.get("_primary_ratio", 1.0))
                                f_cov = float(f_item.get("_cov_ratio", 1.0))
                                if f_pcov < 0.65 or f_cov < 0.65:
                                    damp = 0.25 + 0.75 * (min(f_pcov, f_cov) ** 1.5)
                                    entry["score"] = round(float(f_item["score"]) * damp, 4)
                            entry["match_mode"] = "fts"
                            merged.append(entry)

                    merged.sort(key=lambda x: (-float(x["score"]), x["rel_path"]))
                    results = merged[:safe_limit]
                    if semantic is None and is_weak_or_zero:
                        if is_low_coverage and len(fts_results) > 0 and top1_score >= 28.0:
                            semantic_status = f"rescue_low_cov:{url_or_err}"
                        else:
                            semantic_status = f"rescue:{url_or_err}"
                    else:
                        semantic_status = f"ok:{url_or_err}"
    finally:
        conn.close()

    results = _strip_internal_fields(results)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if not read_only and not config.is_query_log_disabled(log_query):
        top1_path = str(results[0]["rel_path"]) if results else ""
        top1_score = float(results[0]["score"]) if results else 0.0
        record_query_log(
            resolved_db,
            source=source,
            query=query,
            active_only=active_only,
            folder=folder_clean,
            hit_count=len(results),
            top1_path=top1_path,
            top1_score=top1_score,
            elapsed_ms=elapsed_ms,
        )

    payload: Dict[str, Any] = {
        "ok": True,
        "query": query,
        "count": len(results),
        "elapsed_ms": elapsed_ms,
        "sync": sync_info,
        "mode": mode,
        "semantic_status": semantic_status,
        "results": results,
    }
    if resolved_cat:
        payload["category"] = resolved_cat
    if semantic_fallback:
        payload["semantic_fallback"] = semantic_fallback
    return payload


def get_index_stats(
    db_path: Optional[Path] = None,
    *,
    vault_dir: Optional[Path] = None,
    private_dirs: Optional[frozenset[str]] = None,
    read_only: bool = False,
) -> Dict[str, Any]:
    """Return index statistics including note counts, chunk counts, and private exclusion check."""
    resolved_vault = config.resolve_vault_dir(vault_dir)
    resolved_db = config.resolve_db_path(resolved_vault, db_path)
    resolved_private = _resolve_private_dirs(resolved_vault, private_dirs)

    if not resolved_db.exists():
        return {
            "exists": False,
            "db_path": str(resolved_db),
            "total_notes": 0,
            "tiers": {},
            "secret_vault_count": 0,
            "total_chunks": 0,
            "embedded_notes": 0,
            "embed_categories": {},
            "semantic_model": "",
            "last_embed_sync_ts": 0.0,
        }

    total = 0
    tiers: Dict[str, int] = {}
    secret_cnt = 0
    last_sync = 0.0
    total_chunks = 0
    embedded_notes = 0
    embed_categories: Dict[str, int] = {}
    semantic_model = ""
    last_embed_sync_ts = 0.0

    if not read_only:
        config.secure_db_permissions(resolved_db, newly_created=False)

    try:
        conn = _connect_readonly(resolved_db) if read_only else sqlite3.connect(str(resolved_db), timeout=15.0)
    except sqlite3.DatabaseError:
        return {
            "exists": True,
            "db_path": str(resolved_db),
            "db_bytes": resolved_db.stat().st_size,
            "total_notes": 0,
            "tiers": {},
            "secret_vault_count": 0,
            "last_sync_ts": 0.0,
            "total_chunks": 0,
            "embedded_notes": 0,
            "embed_categories": {},
            "semantic_model": "",
            "last_embed_sync_ts": 0.0,
        }

    try:
        if not read_only:
            try:
                _ensure_schema(conn, db_path=resolved_db)
            except sqlite3.OperationalError:
                pass
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "notes_meta" in tables:
            all_paths = [str(r[0]) for r in conn.execute("SELECT rel_path FROM notes_meta")]
            total = len(all_paths)
            secret_cnt = sum(
                1 for rp in all_paths if config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private)
            )
            tiers = {
                str(row[0]): int(row[1])
                for row in conn.execute(
                    "SELECT tier, COUNT(*) FROM notes_meta GROUP BY tier ORDER BY COUNT(*) DESC"
                )
            }
        if "meta_info" in tables:
            row_ts = conn.execute("SELECT value FROM meta_info WHERE key = 'last_sync_ts'").fetchone()
            last_sync = float(row_ts[0]) if row_ts and row_ts[0] else 0.0
            row_model = conn.execute("SELECT value FROM meta_info WHERE key = 'semantic_model'").fetchone()
            semantic_model = str(row_model[0]) if row_model and row_model[0] else ""
            row_emb_ts = conn.execute("SELECT value FROM meta_info WHERE key = 'last_embed_sync_ts'").fetchone()
            last_embed_sync_ts = float(row_emb_ts[0]) if row_emb_ts and row_emb_ts[0] else 0.0

        if "chunk_embeddings" in tables:
            total_chunks = int(conn.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0])
            embedded_notes = int(
                conn.execute("SELECT COUNT(DISTINCT rel_path) FROM chunk_embeddings").fetchone()[0]
            )
            embed_categories = {
                str(r[0]): int(r[1])
                for r in conn.execute(
                    """
                    SELECT top_category, COUNT(*)
                    FROM chunk_embeddings
                    WHERE top_category != ''
                    GROUP BY top_category
                    ORDER BY COUNT(*) DESC, top_category ASC
                    """
                )
            }
    except sqlite3.DatabaseError:
        pass
    finally:
        conn.close()

    return {
        "exists": True,
        "db_path": str(resolved_db),
        "db_bytes": resolved_db.stat().st_size,
        "total_notes": int(total),
        "tiers": tiers,
        "secret_vault_count": int(secret_cnt),
        "last_sync_ts": last_sync,
        "total_chunks": total_chunks,
        "embedded_notes": embedded_notes,
        "embed_categories": embed_categories,
        "semantic_model": semantic_model,
        "last_embed_sync_ts": last_embed_sync_ts,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    default_timeout_ms = config.get_embed_timeout_ms()

    parser = argparse.ArgumentParser(
        description="Zero-dependency bilingual (EN+KO) Markdown FTS5 + optional hybrid vector search"
    )
    parser.add_argument("query", nargs="?", default="", help="Search query")
    parser.add_argument("--limit", type=int, default=8, help="Max results (default: 8)")
    parser.add_argument("--active-only", action="store_true", help="Exclude archive and raw_archive tiers")
    parser.add_argument("--folder", default="", help="Restrict to folder prefix")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    parser.add_argument("--reindex", action="store_true", help="Force full FTS5 index rebuild")
    parser.add_argument("--quiet", action="store_true", help="Suppress non-error output during reindex/embed-sync")
    parser.add_argument("--stats", action="store_true", help="Show index statistics")
    parser.add_argument("--usage", action="store_true", help="Show query telemetry analytics")
    parser.add_argument("--days", type=int, default=30, help="Window days for --usage (default: 30)")
    parser.add_argument("--no-log", action="store_true", help="Do not record this query in query_log")
    parser.add_argument("--source", default="cli", help="Caller source tag for query_log (default: cli)")
    parser.add_argument("--clear-log", action="store_true", help="Clear all entries from query_log")
    parser.add_argument("--chunks", action="store_true", help="Return precision markdown section chunks")
    parser.add_argument("--semantic", action="store_true", help="Force hybrid FTS5 + vector fusion")
    parser.add_argument("--no-semantic", action="store_true", help="Disable all semantic HTTP calls (pure FTS5)")
    parser.add_argument("--category", default="", help="Domain category soft-boost (name or alias)")
    parser.add_argument("--category-only", action="store_true", help="Restrict results to specified --category")
    parser.add_argument("--embed-sync", action="store_true", help="Build/incrementally update semantic chunk index")
    parser.add_argument("--embed-force", action="store_true", help="With --embed-sync, recompute all chunks & centroids")
    parser.add_argument(
        "--embed-tiers",
        default="all",
        help="Tiers for --embed-sync: core, active, all, or comma-separated tier names (default: all)",
    )
    parser.add_argument("--batch-size", type=int, default=1, help="Batch size for --embed-sync (default: 1)")
    parser.add_argument(
        "--embed-timeout-ms",
        type=int,
        default=default_timeout_ms,
        help=f"Query embedding timeout in ms (default: {default_timeout_ms})",
    )
    parser.add_argument("--db", default="", help="Override SQLite DB path")
    parser.add_argument("--vault", default="", help="Override vault directory path")
    args = parser.parse_args(argv)

    vault_dir = config.resolve_vault_dir(args.vault or None)
    db_path = config.resolve_db_path(vault_dir, args.db or None)

    sync_res: Optional[Dict[str, Any]] = None
    if args.reindex:
        sync_res = sync_index(vault_dir, db_path, force=True, auto_sync_ttl=0.0)
        if not args.quiet and not args.as_json and not args.query and not args.stats and not args.usage and not args.embed_sync:
            print(f"Reindexed {sync_res['total']} notes in {sync_res['elapsed_ms']:.1f}ms -> {db_path}")

    if args.embed_sync:
        cb = None if (args.quiet or args.as_json) else (lambda msg: print(msg, file=sys.stderr))
        embed_res = sem.sync_embeddings(
            vault_dir,
            db_path,
            force=args.embed_force,
            batch_size=args.batch_size,
            tiers=args.embed_tiers,
            progress_cb=cb,
        )
        if not args.quiet and not args.as_json and not args.query and not args.stats and not args.usage:
            if embed_res.get("error") == "no_embed_url_configured":
                print("Embed sync skipped: set MD_RAG_EMBED_URL (or MD_RAG_EMBED_URLS) first.", file=sys.stderr)
            else:
                print(
                    f"Embed sync: ok={embed_res['ok']} | notes={embed_res['notes_embedded']} embedded, "
                    f"{embed_res['notes_skipped']} skipped | chunks={embed_res['chunks_embedded']} new, "
                    f"{embed_res['chunks_reused']} reused | errors={embed_res['errors']} in {embed_res['elapsed_ms']:.1f}ms"
                )
        if not args.query and not args.stats and not args.usage:
            if args.as_json:
                print(json.dumps(embed_res, ensure_ascii=False, indent=2))
            return 0 if embed_res.get("ok") else 1

    if args.clear_log:
        cleared = clear_query_log(db_path)
        if args.as_json:
            print(json.dumps({"ok": True, "cleared": cleared, "db_path": str(db_path)}, ensure_ascii=False, indent=2))
        else:
            print(f"Cleared {cleared} query_log entries from {db_path}")
        if not args.query and not args.stats and not args.usage:
            return 0

    if args.stats:
        if not db_path.exists() and not args.reindex:
            sync_index(vault_dir, db_path, force=False, auto_sync_ttl=0.0)
        stats = get_index_stats(db_path, vault_dir=vault_dir)
        if args.as_json:
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        else:
            print(f"DB: {stats['db_path']} ({stats.get('db_bytes', 0):,} bytes)")
            print(f"Total notes: {stats['total_notes']} | Secret vault count: {stats['secret_vault_count']}")
            for tier_name, cnt in stats["tiers"].items():
                print(f"  - {tier_name}: {cnt}")
            model_str = stats.get("semantic_model") or "none"
            print(f"Semantic chunks: {stats['total_chunks']} ({stats['embedded_notes']} notes) | Model: {model_str}")
            for cat_name, cnt in stats.get("embed_categories", {}).items():
                print(f"  - [{cat_name}]: {cnt}")
        if not args.query and not args.usage:
            return 0

    if args.usage:
        usage = get_usage_stats(db_path, days=args.days)
        if args.as_json:
            print(json.dumps(usage, ensure_ascii=False, indent=2))
        else:
            print(_format_usage_report(usage))
        if not args.query:
            return 0

    if not args.query.strip():
        if args.reindex and args.as_json and not args.stats and not args.usage:
            print(json.dumps(sync_res, ensure_ascii=False, indent=2))
        elif not args.reindex and not args.stats and not args.usage and not args.clear_log and not args.embed_sync:
            parser.print_help()
            return 1
        return 0

    sem_mode: Optional[bool] = None
    if args.no_semantic:
        sem_mode = False
    elif args.semantic:
        sem_mode = True

    res = search_vault(
        args.query,
        vault_dir=vault_dir,
        db_path=db_path,
        limit=args.limit,
        active_only=args.active_only,
        folder=args.folder,
        source=args.source,
        log_query=not args.no_log,
        semantic=sem_mode,
        chunks=args.chunks,
        category=args.category,
        category_only=args.category_only,
        embed_timeout_ms=args.embed_timeout_ms,
    )
    if args.as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    mode_label = f" | mode={res['mode']}" if res.get("mode") and res.get("mode") != "docs" else ""
    cat_label = f" | category={res['category']}" if res.get("category") else ""
    print(f"Query: {res['query']} | {res['count']} hits in {res['elapsed_ms']:.1f}ms{mode_label}{cat_label}")
    if args.chunks:
        for idx, item in enumerate(res["results"], start=1):
            cat_str = f" [{item['top_category']}]" if item.get("top_category") else ""
            lr = item.get("line_range") or f"L{item.get('line_start', 0)}-L{item.get('line_end', 0)}"
            cos_str = f" cos={item['cos_sim']:.3f}" if item.get("cos_sim") else ""
            print(f"{idx}. [{item['tier']}]{cat_str} {item['rel_path']} ({lr}) | score={item['score']:.2f}{cos_str}")
            if item.get("heading"):
                print(f"   Heading: {item['heading']}")
            body_preview = re.sub(r"\n{3,}", "\n\n", str(item.get("content") or "")).strip()
            if len(body_preview) > 500:
                body_preview = body_preview[:499].rstrip() + "…"
            if body_preview:
                for line in body_preview.splitlines():
                    print(f"   {line}")
        return 0

    for idx, item in enumerate(res["results"], start=1):
        upd = f" ({item['updated']})" if item["updated"] else ""
        cat_str = f" [{item['top_category']}]" if item.get("top_category") else ""
        lr_str = f" ({item['line_range']})" if item.get("line_range") else ""
        mm_str = f" {item['match_mode']}" if item.get("match_mode") and item.get("match_mode") != "fts" else ""
        print(f"{idx}. [{item['tier']}]{cat_str} {item['rel_path']}{lr_str} | score={item['score']:.2f}{mm_str}{upd}")
        if item["title"]:
            print(f"   Title: {item['title']}")
        if item.get("best_heading"):
            print(f"   Heading: {item['best_heading']}")
        if item["snippet"]:
            print(f"   {item['snippet']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
