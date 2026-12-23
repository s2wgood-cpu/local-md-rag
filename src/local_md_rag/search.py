"""Zero-dependency bilingual (EN + KO) SQLite FTS5 search engine with optional hybrid vector rescue.

The implementation lives in focused submodules; every historical public/private symbol is
re-exported here so ``from local_md_rag import search`` keeps working unchanged:

- ``search_tokenizer``: tokenization, frontmatter parsing, tier classification
- ``search_index``: SQLite schema, vault walker, incremental sync, index stats
- ``search_ranking``: query planning, scoring, snippets, query log and usage stats
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Set, Tuple

from . import config
from . import semantic as sem
from .search_index import (  # noqa: F401  (re-exported)
    DEFAULT_AUTO_SYNC_TTL,
    _connect_readonly,
    _ensure_query_log_schema,
    _ensure_schema,
    _index_single_file,
    _now_local_str,
    _resolve_private_dirs,
    _walk_vault_markdown,
    get_index_stats,
    sync_index,
)
from .search_ranking import (  # noqa: F401  (re-exported)
    MAX_QUERY_LOG_ROWS,
    _build_query_plan,
    _expand_synonym_exprs,
    _format_usage_report,
    _fts_quote,
    _parse_recent_bonus,
    _score_and_rank_rows,
    _strip_internal_fields,
    clear_query_log,
    extract_snippet,
    get_usage_stats,
    record_query_log,
)
from .search_tokenizer import (  # noqa: F401  (re-exported)
    _CAMEL_BOUNDARY_1_RE,
    _CAMEL_BOUNDARY_2_RE,
    _DATE_RE,
    _FM_END_RE,
    _FM_START_RE,
    _MD_LINK_RE,
    _SCRIPT_CHUNK_RE,
    _TRAILING_PARTICLES,
    _URL_RE,
    _WORD_SPAN_RE,
    ARCHIVE_QUERY_KEYWORDS,
    KO_STOPWORDS,
    PHRASE_SYNONYMS,
    SYNONYMS,
    _hangul_tok_str,
    _parse_yaml_val,
    _split_camel_case,
    _strip_unquoted_comment,
    _unquote,
    classify_tier,
    parse_frontmatter_and_fields,
    strip_ko_particle,
    tokenize_ko_hybrid,
)

DEFAULT_SYNONYMS = SYNONYMS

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
    min_cosine: Optional[float] = None,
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
                        min_cosine=min_cosine,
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
                        min_cosine=min_cosine,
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
                        if is_low_coverage or len(fts_results) == 0:
                            rrf_w = 1.0 / (1.0 + 0.35 * rank_idx)
                            return (38.0 * float(s_item["score"]) + 20.0 * sem_sig) * rrf_w
                        rrf_w = 1.0 / (1.0 + 0.45 * rank_idx)
                        return (14.0 * float(s_item["score"]) + 10.0 * sem_sig) * rrf_w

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
