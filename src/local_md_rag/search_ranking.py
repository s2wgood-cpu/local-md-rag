"""Query planning, ranking, snippets and query-log usage statistics."""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import chunking, config
from .search_index import _ensure_query_log_schema, _now_local_str, _resolve_private_dirs
from .search_tokenizer import (
    _DATE_RE,
    _SCRIPT_CHUNK_RE,
    _WORD_SPAN_RE,
    ARCHIVE_QUERY_KEYWORDS,
    KO_STOPWORDS,
    PHRASE_SYNONYMS,
    SYNONYMS,
    _split_camel_case,
    parse_frontmatter_and_fields,
    strip_ko_particle,
)

MAX_QUERY_LOG_ROWS = 2000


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
        fpath = chunking._safe_resolve_vault_file(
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
