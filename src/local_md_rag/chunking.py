"""Markdown section chunking and offline FTS chunk fallback for ``--chunks``."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Set, Tuple

from . import config
from .search_tokenizer import strip_ko_particle, tokenize_ko_hybrid

DEFAULT_MAX_CHUNK_CHARS = 1600
DEFAULT_CONTENT_CAP_CHARS = 1400
DEFAULT_MIN_CHUNK_CHARS = 30
DEFAULT_EMBED_TEXT_CAP = 500

_URL_RE = re.compile(r"(?:https?|file)://[^\s)>\]\"']+", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?|file)://[^)]+\)")
_DATA_URI_RE = re.compile(r"data:[a-zA-Z0-9/+.-]+;base64,[A-Za-z0-9+/=]{16,}")
_LONG_BASE64_RE = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{80,}(?![A-Za-z0-9+/=_-])")
_FM_DELIM_OPEN_RE = re.compile(r"^---[ \t]*$")
_FM_DELIM_CLOSE_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")
_H2_RE = re.compile(r"^[ ]{0,3}##[ \t]+(.+?)[ \t]*#*[ \t]*$")
_H3_RE = re.compile(r"^[ ]{0,3}###[ \t]+(.+?)[ \t]*#*[ \t]*$")
_WS_RE = re.compile(r"\s+")


def _strip_noise_for_embed(text: str) -> str:
    s = _MD_LINK_RE.sub(r"\1", text or "")
    s = _DATA_URI_RE.sub(" ", s)
    s = _URL_RE.sub(" ", s)
    s = _LONG_BASE64_RE.sub(" ", s)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()]
    out_lines: List[str] = []
    prev_blank = False
    for ln in lines:
        if not ln:
            if not prev_blank and out_lines:
                out_lines.append("")
            prev_blank = True
        else:
            out_lines.append(ln)
            prev_blank = False
    return "\n".join(out_lines).strip()


def _trim_blank_pairs(pairs: List[Tuple[int, str]]) -> List[Tuple[int, str]]:
    start = 0
    end = len(pairs)
    while start < end and not pairs[start][1].strip():
        start += 1
    while end > start and not pairs[end - 1][1].strip():
        end -= 1
    return pairs[start:end]


def _split_oversized_section(
    pairs: List[Tuple[int, str]],
    max_chars: int,
) -> List[List[Tuple[int, str]]]:
    trimmed = _trim_blank_pairs(pairs)
    if not trimmed:
        return []
    full_text = "\n".join(txt for _, txt in trimmed)
    if len(full_text) <= max_chars:
        return [trimmed]

    paragraphs: List[List[Tuple[int, str]]] = []
    cur_para: List[Tuple[int, str]] = []
    for item in trimmed:
        if not item[1].strip():
            if cur_para:
                paragraphs.append(cur_para)
                cur_para = []
        else:
            cur_para.append(item)
    if cur_para:
        paragraphs.append(cur_para)

    units: List[List[Tuple[int, str]]] = []
    for para in paragraphs:
        p_text = "\n".join(txt for _, txt in para)
        if len(p_text) <= max_chars:
            units.append(para)
        else:
            for lineno, line_txt in para:
                if len(line_txt) <= max_chars:
                    units.append([(lineno, line_txt)])
                else:
                    for offset in range(0, len(line_txt), max_chars):
                        units.append([(lineno, line_txt[offset : offset + max_chars])])

    parts: List[List[Tuple[int, str]]] = []
    cur_part: List[Tuple[int, str]] = []
    cur_len = 0
    for unit in units:
        u_text = "\n".join(txt for _, txt in unit)
        u_len = len(u_text)
        sep_len = 1 if cur_part else 0
        if cur_part and (cur_len + sep_len + u_len > max_chars):
            parts.append(cur_part)
            cur_part = list(unit)
            cur_len = u_len
        else:
            if cur_part and unit[0][0] > cur_part[-1][0] + 1:
                cur_part.append((cur_part[-1][0] + 1, ""))
                cur_len += 1
            elif cur_part:
                cur_len += 1
            cur_part.extend(unit)
            cur_len += u_len
    if cur_part:
        parts.append(cur_part)

    return [_trim_blank_pairs(p) for p in parts if _trim_blank_pairs(p)]


def chunk_markdown_sections(
    raw_text: str,
    title: str = "",
    max_chars: int = DEFAULT_MAX_CHUNK_CHARS,
    min_chars: int = DEFAULT_MIN_CHUNK_CHARS,
) -> List[Dict[str, Any]]:
    """Split markdown into ``##``/``###`` sections with accurate 1-based line numbers."""
    clean = (raw_text or "").lstrip("\ufeff")
    lines = clean.splitlines()
    if not lines:
        return []

    body_start_idx = 0
    if _FM_DELIM_OPEN_RE.match(lines[0]):
        for i in range(1, len(lines)):
            if _FM_DELIM_CLOSE_RE.match(lines[i]):
                body_start_idx = i + 1
                break

    sections: List[Tuple[str, List[Tuple[int, str]]]] = []
    h2 = ""
    h3 = ""
    default_heading = config.norm_nfc(title).strip() or "Overview"
    cur_heading = default_heading
    cur_lines: List[Tuple[int, str]] = []

    in_fence = False
    fence_char = ""
    fence_len = 0

    for i in range(body_start_idx, len(lines)):
        lineno = i + 1
        line = lines[i]

        if in_fence:
            cur_lines.append((lineno, line))
            close_pat = rf"^[ ]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            if re.match(close_pat, line):
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

        m_fence = _FENCE_OPEN_RE.match(line)
        if m_fence:
            marker = m_fence.group(1)
            in_fence = True
            fence_char = marker[0]
            fence_len = len(marker)
            cur_lines.append((lineno, line))
            continue

        m_h2 = _H2_RE.match(line)
        if m_h2:
            trimmed = _trim_blank_pairs(cur_lines)
            if trimmed:
                sections.append((cur_heading, trimmed))
            h2 = config.norm_nfc(m_h2.group(1)).strip()
            h3 = ""
            cur_heading = h2 or default_heading
            cur_lines = [(lineno, line)]
            continue

        m_h3 = _H3_RE.match(line)
        if m_h3:
            trimmed = _trim_blank_pairs(cur_lines)
            if trimmed:
                sections.append((cur_heading, trimmed))
            h3 = config.norm_nfc(m_h3.group(1)).strip()
            cur_heading = f"{h2} > {h3}" if (h2 and h3) else (h3 or h2 or default_heading)
            cur_lines = [(lineno, line)]
            continue

        cur_lines.append((lineno, line))

    trimmed_tail = _trim_blank_pairs(cur_lines)
    if trimmed_tail:
        sections.append((cur_heading, trimmed_tail))

    candidates: List[Dict[str, Any]] = []
    norm_title = config.norm_nfc(title).strip()
    safe_max = max(100, int(max_chars or DEFAULT_MAX_CHUNK_CHARS))

    for sec_heading, sec_lines in sections:
        parts = _split_oversized_section(sec_lines, safe_max)
        total_parts = len(parts)
        for p_idx, part_lines in enumerate(parts, start=1):
            heading = sec_heading if total_parts == 1 else f"{sec_heading} (part {p_idx})"
            line_start = part_lines[0][0]
            line_end = part_lines[-1][0]
            raw_content = "\n".join(txt for _, txt in part_lines).strip()
            content = (
                raw_content[:DEFAULT_CONTENT_CAP_CHARS].rstrip()
                if len(raw_content) > DEFAULT_CONTENT_CAP_CHARS
                else raw_content
            )
            non_ws_len = len(_WS_RE.sub("", content))
            embed_text = _strip_noise_for_embed(raw_content)
            if len(embed_text) > safe_max:
                embed_text = embed_text[:safe_max].rstrip()
            content_hash = hashlib.sha256(
                f"{norm_title}\n{heading}\n{content}".encode()
            ).hexdigest()[:24]
            candidates.append(
                {
                    "heading": heading,
                    "line_start": int(line_start),
                    "line_end": int(line_end),
                    "content": content,
                    "embed_text": embed_text,
                    "content_hash": content_hash,
                    "_non_ws_len": non_ws_len,
                }
            )

    kept = [c for c in candidates if c["_non_ws_len"] >= min_chars]
    if not kept and candidates:
        best = max(candidates, key=lambda c: c["_non_ws_len"])
        if best["_non_ws_len"] >= 10:
            kept = [best]

    result: List[Dict[str, Any]] = []
    for idx, c in enumerate(kept):
        result.append(
            {
                "chunk_idx": idx,
                "heading": c["heading"],
                "line_start": c["line_start"],
                "line_end": c["line_end"],
                "content": c["content"],
                "embed_text": c["embed_text"],
                "content_hash": c["content_hash"],
            }
        )
    return result


def _safe_resolve_vault_file(
    root_resolved: Path,
    rel_path: str,
    *,
    private_dirs: Optional[Collection[str]] = None,
) -> Optional[Path]:
    resolved_private = (
        private_dirs
        if private_dirs is not None
        else config.get_private_dirs(vault_dir=root_resolved)
    )
    parts = [config.norm_nfc(p) for p in rel_path.replace("\\", "/").lstrip("/").split("/") if p]
    if not parts or config.is_excluded_parts(parts, private_dirs=resolved_private):
        return None
    lex_path = root_resolved.joinpath(*parts)
    try:
        resolved = lex_path.resolve()
        resolved_rel = resolved.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    res_parts = [config.norm_nfc(p) for p in resolved_rel.parts]
    if not res_parts or config.is_excluded_parts(res_parts, private_dirs=resolved_private):
        return None
    if not resolved.is_file():
        return None
    return resolved


def _term_forms(term: str) -> Tuple[Set[str], Set[str]]:
    """Return (exact forms, normalized forms) for one query term.

    Exact: the NFC-lowercased term itself. Normalized: its de-particled stem and the
    whole-word/stem tokens emitted by ``tokenize_ko_hybrid`` (bigram noise is dropped).
    """
    exact = {term}
    norm: Set[str] = set()
    stem = strip_ko_particle(term)
    if stem != term and len(stem) >= 2:
        norm.add(stem)
    for tok in tokenize_ko_hybrid(term).split():
        if len(tok) < 2 or tok == term:
            continue
        if len(tok) > 2 or tok == stem or tok.isascii():
            norm.add(tok)
    return exact, norm - exact


def _build_term_groups(clean_terms: Sequence[str]) -> List[Tuple[str, Set[str], Set[str]]]:
    groups: List[Tuple[str, Set[str], Set[str]]] = []
    seen: Set[Tuple[str, ...]] = set()
    for term in clean_terms:
        exact, norm = _term_forms(term)
        key = tuple(sorted(exact | norm))
        if key in seen:
            continue
        seen.add(key)
        groups.append((term, exact, norm))
    return groups


def _count_any(text: str, tokens: Set[str], forms: Set[str]) -> int:
    best = 0
    for form in forms:
        n = text.count(form)
        if n == 0 and form in tokens:
            n = 1
        if n > best:
            best = n
    return best


def _score_chunk_hits(
    heading: str,
    content: str,
    groups: Sequence[Tuple[str, Set[str], Set[str]]],
) -> float:
    """Score heading/body overlap using exact, de-particled and hybrid-token forms."""
    h_low = config.norm_nfc(heading).lower()
    c_low = config.norm_nfc(content).lower()
    h_tokens = set(tokenize_ko_hybrid(h_low).split())
    c_tokens = set(tokenize_ko_hybrid(c_low).split())
    h_stems = {strip_ko_particle(t) for t in h_tokens} | h_tokens
    c_stems = {strip_ko_particle(t) for t in c_tokens} | c_tokens

    total = 0.0
    matched = 0
    for _term, exact, norm in groups:
        group_hit = False
        if _count_any(h_low, h_tokens, exact):
            total += 4.0
            group_hit = True
        elif _count_any(h_low, h_stems, norm):
            total += 2.5
            group_hit = True
        occ = _count_any(c_low, c_tokens, exact)
        if occ:
            total += 1.0 + 0.35 * min(4, occ)
            group_hit = True
        else:
            occ = _count_any(c_low, c_stems, norm)
            if occ:
                total += 0.7 + 0.25 * min(4, occ)
                group_hit = True
        if group_hit:
            matched += 1
    if matched >= 2:
        total += 4.5 * (min(matched, 4) - 1)
    return total


def extract_fts_chunks(
    vault_dir: Path,
    fts_results: Sequence[Dict[str, Any]],
    query_terms: Sequence[str],
    *,
    limit: int = 8,
    private_dirs: Optional[Collection[str]] = None,
) -> List[Dict[str, Any]]:
    """Offline fallback: extract best-matching markdown sections from FTS5 top notes."""
    root_resolved = Path(vault_dir).resolve()
    safe_limit = max(1, int(limit or 8))
    clean_terms = [config.norm_nfc(t).lower() for t in query_terms if t and len(str(t).strip()) >= 2]
    term_groups = _build_term_groups(clean_terms)
    base_private = config.get_private_dirs(vault_dir=root_resolved)
    resolved_private = (
        frozenset(set(base_private) | {config.norm_nfc(p) for p in private_dirs if str(p).strip()})
        if private_dirs
        else base_private
    )

    candidates: List[Dict[str, Any]] = []
    for f_rank, note in enumerate(fts_results):
        rp = str(note.get("rel_path") or "")
        if not rp or config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private):
            continue
        resolved = _safe_resolve_vault_file(root_resolved, rp, private_dirs=resolved_private)
        if resolved is None:
            continue
        try:
            raw_text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        title = str(note.get("title") or resolved.stem)
        tier = str(note.get("tier") or "other")
        updated = str(note.get("updated") or "")
        note_score = float(note.get("score") or 0.0)
        chunks = chunk_markdown_sections(raw_text, title=title)
        if not chunks:
            continue

        note_bonus = max(0.0, note_score) * 0.15 + (1.0 / (1.0 + f_rank))
        scored_note_chunks: List[Tuple[float, Dict[str, Any]]] = []
        norm_note_title = config.norm_nfc(title).strip().lower()
        for ch in chunks:
            hit_score = _score_chunk_hits(ch["heading"], ch["content"], term_groups)
            # Keep matched sections highest; unmatched non-preamble sections keep most of note_bonus
            # so relevant top-ranked bilingual note sections are not crowded out by unrelated notes.
            if hit_score > 0:
                total_s = hit_score + note_bonus
            else:
                ch_h_low = config.norm_nfc(ch["heading"]).strip().lower()
                is_preamble = ch["chunk_idx"] == 0 and ch_h_low in {norm_note_title, "overview"}
                total_s = (0.35 if is_preamble else 0.85) * note_bonus
            scored_note_chunks.append((total_s, ch))

        scored_note_chunks.sort(key=lambda pair: (-pair[0], pair[1]["chunk_idx"]))
        for total_s, ch in scored_note_chunks[:3]:
            candidates.append(
                {
                    "rel_path": rp,
                    "chunk_idx": ch["chunk_idx"],
                    "heading": ch["heading"],
                    "line_start": ch["line_start"],
                    "line_end": ch["line_end"],
                    "content": ch["content"],
                    "tier": tier,
                    "updated": updated,
                    "cos_sim": 0.0,
                    "score": round(float(total_s), 4),
                    "top_category": "",
                    "cat_scores": {},
                    "match_mode": "fts_chunk_fallback",
                }
            )

    candidates.sort(key=lambda x: (-x["score"], x["rel_path"], x["chunk_idx"]))

    selected: List[Dict[str, Any]] = []
    overflow: List[Dict[str, Any]] = []
    per_note: Dict[str, int] = {}
    for item in candidates:
        cnt = per_note.get(item["rel_path"], 0)
        if cnt < 2:
            per_note[item["rel_path"]] = cnt + 1
            selected.append(item)
            if len(selected) >= safe_limit:
                return selected
        else:
            overflow.append(item)
    for item in overflow:
        selected.append(item)
        if len(selected) >= safe_limit:
            break
    return selected


# --- Category taxonomy and embedding text preparation --------------------------

# 6 universal domain categories (zero personal or project-specific terms)
SEMANTIC_CATEGORIES: Dict[str, str] = {
    "infra": (
        "servers, linux, macos, windows, docker, kubernetes, containers, ssh, networking, "
        "storage, cpu, ram, hardware, deployment, infrastructure, cloud, 인프라, 서버, 하드웨어, 네트워크"
    ),
    "dev": (
        "software engineering, programming, code, api, backend, frontend, database, python, "
        "automation, scripts, cli, testing, mcp, agents, 개발, 코드, 자동화, 소프트웨어, 에이전트"
    ),
    "incident": (
        "incident, outage, troubleshooting, error, exception, bug, crash, memory leak, "
        "out of memory, oom, timeout, latency, postmortem, root cause, recovery, gotcha, "
        "장애, 트러블슈팅, 오류, 에러, 버그, 복구"
    ),
    "docs": (
        "documentation, guide, specification, architecture, rules, policy, convention, "
        "onboarding, runbook, index, checklist, readme, 문서, 가이드, 규칙, 정책, 설계"
    ),
    "product": (
        "product, growth, marketing, content, seo, analytics, pricing, launch, roadmap, "
        "users, blog, distribution, 프로덕트, 마케팅, 블로그, 콘텐츠, 기획"
    ),
    "research": (
        "research, notes, analysis, benchmark, evaluation, experiment, study, reading, "
        "paper, comparison, prototype, 리서치, 분석, 학습, 연구, 실험, 벤치마크"
    ),
}

CATEGORY_ALIASES: Dict[str, str] = {
    # infra
    "infrastructure": "infra",
    "server": "infra",
    "hardware": "infra",
    "network": "infra",
    "docker": "infra",
    "k8s": "infra",
    "인프라": "infra",
    "하드웨어": "infra",
    "서버": "infra",
    "네트워크": "infra",
    # dev
    "engineering": "dev",
    "code": "dev",
    "automation": "dev",
    "software": "dev",
    "api": "dev",
    "agent": "dev",
    "개발": "dev",
    "코드": "dev",
    "자동화": "dev",
    "소프트웨어": "dev",
    "에이전트": "dev",
    # incident
    "troubleshoot": "incident",
    "troubleshooting": "incident",
    "error": "incident",
    "bug": "incident",
    "oom": "incident",
    "outage": "incident",
    "gotcha": "incident",
    "장애": "incident",
    "트러블슈팅": "incident",
    "오류": "incident",
    "에러": "incident",
    "버그": "incident",
    # docs
    "guide": "docs",
    "spec": "docs",
    "rule": "docs",
    "rules": "docs",
    "policy": "docs",
    "runbook": "docs",
    "architecture": "docs",
    "문서": "docs",
    "가이드": "docs",
    "규칙": "docs",
    # product
    "growth": "product",
    "marketing": "product",
    "content": "product",
    "seo": "product",
    "blog": "product",
    "프로덕트": "product",
    "마케팅": "product",
    "블로그": "product",
    "콘텐츠": "product",
    # research
    "notes": "research",
    "analysis": "research",
    "study": "research",
    "benchmark": "research",
    "experiment": "research",
    "리서치": "research",
    "분석": "research",
    "학습": "research",
    "연구": "research",
}


def resolve_category(name: str) -> Optional[str]:
    """Resolve a canonical domain category name or EN/KO alias (case-insensitive)."""
    cleaned = config.norm_nfc(str(name or "")).strip()
    if not cleaned:
        return None
    low = cleaned.lower()
    if low in SEMANTIC_CATEGORIES:
        return low
    if low in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[low]
    if cleaned in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[cleaned]
    return None



def format_query_prompt(query: str, *, style: Optional[str] = None) -> str:
    """Format a query string according to prompt style: plain, embeddinggemma, or e5."""
    q = config.norm_nfc(query or "").strip()
    eff_style = config.get_embed_prompt_style(style)
    if eff_style == "embeddinggemma":
        return f"task: search result | query: {q}"
    if eff_style == "e5":
        return f"query: {q}"
    return q


def format_document_prompt(
    title: str,
    text: str,
    *,
    max_chars: int = DEFAULT_EMBED_TEXT_CAP,
    style: Optional[str] = None,
) -> str:
    """Format a document chunk according to prompt style: plain, embeddinggemma, or e5."""
    clean_title = config.norm_nfc(title or "").strip() or "none"
    if len(clean_title) > 60:
        clean_title = clean_title[:60].rstrip()
    clean_text = _strip_noise_for_embed(config.norm_nfc(text))
    if len(clean_text) > max_chars:
        clean_text = clean_text[:max_chars].rstrip()
    eff_style = config.get_embed_prompt_style(style)
    if eff_style == "embeddinggemma":
        return f"title: {clean_title} | text: {clean_text}"
    if eff_style == "e5":
        return f"passage: {clean_title} - {clean_text}" if clean_title != "none" else f"passage: {clean_text}"
    if clean_title and clean_title != "none":
        return f"{clean_title}\n{clean_text}".strip()
    return clean_text


def format_category_prompt(description: str, *, style: Optional[str] = None) -> str:
    return format_query_prompt(description, style=style)
