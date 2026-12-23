"""Korean/English tokenization, frontmatter parsing and tier classification."""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import config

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
    split_camel = _split_camel_case(nfc)
    expanded = nfc if split_camel == nfc else f"{nfc} {split_camel}"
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
