"""Optional stdlib-only OpenAI-compatible hybrid vector chunking & search."""

from __future__ import annotations

import json
import math
import operator
import os
import socket
import sqlite3
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Collection, Dict, List, Optional, Sequence, Set, Tuple, Union
from urllib.parse import urlsplit

from . import config
from .chunking import (  # noqa: F401  (re-exported for backward compatibility)
    CATEGORY_ALIASES,
    DEFAULT_CONTENT_CAP_CHARS,
    DEFAULT_EMBED_TEXT_CAP,
    DEFAULT_MAX_CHUNK_CHARS,
    DEFAULT_MIN_CHUNK_CHARS,
    SEMANTIC_CATEGORIES,
    _safe_resolve_vault_file,
    _split_oversized_section,
    _strip_noise_for_embed,
    _trim_blank_pairs,
    chunk_markdown_sections,
    extract_fts_chunks,
    format_category_prompt,
    format_document_prompt,
    format_query_prompt,
    resolve_category,
)

try:
    import numpy as np
except ImportError:
    np = None

DEFAULT_SYNC_TIMEOUT_S = 25.0
DEFAULT_SEMANTIC_MODEL = "openai-compatible"
MAX_EMBED_RESP_BYTES = 16 * 1024 * 1024  # 16 MiB
MAX_EMBED_ERR_BYTES = 64 * 1024          # 64 KiB

_TIER_PRIORITY: Dict[str, int] = {
    "active_core": 0,
    "active_knowledge": 1,
    "moc": 2,
    "active_project": 3,
    "other": 4,
    "catalog": 5,
    "archive": 6,
    "raw_archive": 7,
}



def l2_normalize(vec: Sequence[float]) -> List[float]:
    if not vec:
        return []
    norm_sq = 0.0
    for x in vec:
        fx = float(x)
        norm_sq += fx * fx
    if norm_sq <= 0.0:
        return [0.0] * len(vec)
    inv_norm = 1.0 / math.sqrt(norm_sq)
    return [float(x) * inv_norm for x in vec]


def pack_f16(vec: Sequence[float]) -> bytes:
    """L2-normalize and pack a vector as compact little-endian IEEE 754 float16 bytes."""
    normed = l2_normalize(vec)
    return struct.pack(f"<{len(normed)}e", *normed)


def unpack_f16(blob: bytes, dim: int) -> Tuple[float, ...]:
    """Unpack little-endian IEEE 754 float16 bytes into a tuple of floats."""
    return struct.unpack(f"<{dim}e", blob)


def dot_product(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(map(operator.mul, a, b))


def ensure_semantic_schema(conn: sqlite3.Connection) -> None:
    """Create semantic chunk embedding tables and indexes inside SQLite DB."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chunk_embeddings (
            chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,
            rel_path TEXT NOT NULL,
            chunk_idx INTEGER NOT NULL,
            heading TEXT NOT NULL,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            content TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            tier TEXT NOT NULL,
            tier_weight REAL NOT NULL,
            updated TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vec BLOB NOT NULL,
            top_category TEXT NOT NULL DEFAULT '',
            cat_scores_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE(rel_path, chunk_idx)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunk_rel_path ON chunk_embeddings(rel_path)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunk_hash ON chunk_embeddings(content_hash)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chunk_top_cat ON chunk_embeddings(top_category)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS category_centroids (
            name TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vec BLOB NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta_info (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )


def has_chunk_embeddings(conn: sqlite3.Connection) -> bool:
    try:
        has_tbl = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_embeddings'"
        ).fetchone()
        if not has_tbl:
            return False
        row = conn.execute("SELECT 1 FROM chunk_embeddings LIMIT 1").fetchone()
        return row is not None
    except sqlite3.OperationalError:
        return False


def _build_embed_request(
    endpoint_url: str,
    inputs: Union[str, List[str]],
    *,
    model: str = "",
    api_key: str = "",
) -> urllib.request.Request:
    body_obj: Dict[str, Any] = {"input": inputs}
    if model:
        body_obj["model"] = model
    payload = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return urllib.request.Request(endpoint_url, data=payload, headers=headers, method="POST")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Disable HTTP redirects on embedding endpoints to prevent SSRF pivots."""

    def redirect_request(
        self,
        req: Any,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects disabled for embedding endpoints",
            headers,
            fp,
        )


def _read_bounded_response(resp: Any, max_bytes: int = MAX_EMBED_RESP_BYTES) -> bytes:
    raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Embedding response exceeded {max_bytes} byte limit")
    return raw


def _read_error_body(exc: urllib.error.HTTPError, max_bytes: int = MAX_EMBED_ERR_BYTES) -> bytes:
    if getattr(exc, "fp", None) is None:
        return b""
    try:
        data = exc.read(max_bytes)
        return data if isinstance(data, (bytes, bytearray)) else b""
    except (OSError, ValueError):
        return b""


def _post_embeddings(
    url_or_base: str,
    inputs: Union[str, List[str]],
    timeout_s: float,
    *,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
) -> List[List[float]]:
    t_start = time.perf_counter()
    endpoint = config.normalize_embed_endpoint(url_or_base)
    if not endpoint or urlsplit(endpoint).scheme.lower() not in {"http", "https"}:
        raise ValueError("Only http/https embedding URLs are allowed")
    eff_model = config.get_embed_model() if model is None else model
    if api_key is not None:
        eff_key = str(api_key).strip()
    else:
        eff_key = (
            config.get_embed_api_key()
            if config.should_send_embed_api_key(endpoint)
            else ""
        )
    expected = 1 if isinstance(inputs, str) else len(inputs)

    req = _build_embed_request(endpoint, inputs, model=eff_model, api_key=eff_key)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=max(0.03, float(timeout_s))) as resp:
            body = _read_bounded_response(resp, MAX_EMBED_RESP_BYTES)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 500) and isinstance(inputs, str) and len(inputs) > 220:
            retry_timeout = float(timeout_s) - (time.perf_counter() - t_start)
            _read_error_body(exc, MAX_EMBED_ERR_BYTES)
            if retry_timeout <= 0.03:
                raise
            shrunk = inputs[:220].rstrip()
            retry_req = _build_embed_request(endpoint, shrunk, model=eff_model, api_key=eff_key)
            with opener.open(retry_req, timeout=retry_timeout) as resp:
                body = _read_bounded_response(resp, MAX_EMBED_RESP_BYTES)
        else:
            raise

    parsed = json.loads(body.decode("utf-8", errors="replace"))
    data = parsed.get("data")
    if not isinstance(data, list) or len(data) != expected:
        got = len(data) if isinstance(data, list) else type(data).__name__
        raise ValueError(f"Unexpected embedding response count: got {got}, expected {expected}")

    indexed = sorted(enumerate(data), key=lambda pair: int(pair[1].get("index", pair[0])))
    vectors: List[List[float]] = []
    for _, item in indexed:
        emb = item.get("embedding")
        if not isinstance(emb, list) or not emb:
            raise ValueError("Empty embedding vector in response")
        vectors.append(l2_normalize([float(x) for x in emb]))
    return vectors


def embed_query_fast(
    query: str,
    *,
    embed_urls: Optional[Sequence[str]] = None,
    preferred_url: str = "",
    timeout_ms: Optional[int] = None,
    prompt_style: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    vault_dir: Optional[Path] = None,
) -> Tuple[Optional[List[float]], str]:
    """Embed a search query within a strict wall-clock budget."""
    q_clean = config.norm_nfc(query or "").strip()
    if not q_clean:
        return (None, "empty_query")
    urls = config.get_embed_urls(
        embed_urls=embed_urls,
        preferred_url=preferred_url,
        vault_dir=vault_dir,
    )
    if not urls:
        return (None, "no_urls")

    budget_ms = config.get_embed_timeout_ms(timeout_ms)
    deadline = time.perf_counter() + (max(1.0, float(budget_ms)) / 1000.0)
    eff_style = config.get_embed_prompt_style(prompt_style, vault_dir=vault_dir)
    eff_model = config.get_embed_model(model, vault_dir=vault_dir) if model is None else model
    prompt = format_query_prompt(q_clean, style=eff_style)
    last_err = "timeout"

    for idx, endpoint in enumerate(urls):
        remaining = deadline - time.perf_counter()
        if remaining <= 0.03:
            return (None, "timeout")
        left_urls = len(urls) - idx
        if left_urls <= 1:
            per_url_timeout = remaining
        elif idx == 0:
            per_url_timeout = min(remaining, max(0.55, remaining - 0.38))
        else:
            per_url_timeout = min(remaining, max(0.25, remaining / left_urls))
        try:
            vecs = _post_embeddings(
                endpoint,
                prompt,
                timeout_s=per_url_timeout,
                model=eff_model,
                api_key=api_key,
            )
            return (vecs[0], endpoint)
        except (TimeoutError, socket.timeout):
            last_err = "timeout"
        except urllib.error.HTTPError as exc:
            last_err = f"http_{exc.code}"
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout)):
                last_err = "timeout"
            else:
                last_err = f"url_error:{type(getattr(exc, 'reason', exc)).__name__}"
        except Exception as exc:
            last_err = f"error:{type(exc).__name__}"

    return (None, last_err)


def _embed_texts_with_failover(
    urls: Sequence[str],
    preferred_url: str,
    texts: Sequence[str],
    timeout_s: float,
    *,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    vault_dir: Optional[Path] = None,
) -> Tuple[Optional[List[List[float]]], str, str]:
    ordered = config.get_embed_urls(
        embed_urls=urls,
        preferred_url=preferred_url,
        vault_dir=vault_dir,
    )
    if not ordered:
        return (None, "", "no_urls")
    last_err = "no_endpoint"
    payload_input: Union[str, List[str]] = list(texts) if len(texts) > 1 else texts[0]
    for endpoint in ordered:
        try:
            vecs = _post_embeddings(
                endpoint,
                payload_input,
                timeout_s=timeout_s,
                model=model,
                api_key=api_key,
            )
            return (vecs, endpoint, "")
        except urllib.error.HTTPError as exc:
            last_err = f"http_{exc.code}"
        except (TimeoutError, socket.timeout):
            last_err = "timeout"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
    return (None, preferred_url, last_err)


def _score_categories(
    vec: Sequence[float],
    centroids: Sequence[Tuple[str, Tuple[float, ...]]],
) -> Tuple[str, Dict[str, float]]:
    if not centroids:
        return ("", {})
    scores: Dict[str, float] = {}
    best_cat = ""
    best_score = -1e9
    for cat_name, c_vec in centroids:
        if len(c_vec) != len(vec):
            continue
        s = dot_product(vec, c_vec)
        scores[cat_name] = round(s, 4)
        if s > best_score:
            best_score = s
            best_cat = cat_name
    return (best_cat, scores)


def resolve_embed_tiers(tiers: Optional[Union[str, Collection[str]]]) -> Optional[Set[str]]:
    """Expand tier alias ('core', 'active', 'all') or comma-separated tier names."""
    if tiers is None:
        return None
    raw_items: List[str] = []
    if isinstance(tiers, str):
        raw_items = [p.strip().lower() for p in tiers.split(",") if p.strip()]
    else:
        for item in tiers:
            raw_items.extend(p.strip().lower() for p in str(item).split(",") if p.strip())
    if not raw_items or "all" in raw_items:
        return None
    expanded: Set[str] = set()
    for item in raw_items:
        if item == "core":
            expanded.update({"active_core", "active_knowledge", "moc"})
        elif item == "active":
            expanded.update({"active_core", "active_knowledge", "moc", "active_project"})
        else:
            expanded.add(item)
    return expanded


def sync_embeddings(
    vault_dir: Path,
    db_path: Path,
    *,
    force: bool = False,
    batch_size: int = 1,
    include_catalog: bool = False,
    tiers: Optional[Union[str, Collection[str]]] = None,
    embed_urls: Optional[Sequence[str]] = None,
    timeout_s: float = DEFAULT_SYNC_TIMEOUT_S,
    rel_paths: Optional[Sequence[str]] = None,
    prompt_style: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    private_dirs: Optional[frozenset[str]] = None,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Build or incrementally update semantic chunk embeddings in SQLite."""
    t0 = time.perf_counter()
    vault_dir = Path(vault_dir)
    db_path = Path(db_path)
    root_resolved = vault_dir.resolve()
    safe_batch = max(1, int(batch_size or 1))
    tier_filter = resolve_embed_tiers(tiers)
    urls = config.get_embed_urls(embed_urls=embed_urls, vault_dir=root_resolved)
    base_private = config.get_private_dirs(vault_dir=root_resolved)
    if private_dirs:
        resolved_private = frozenset(
            set(base_private) | {config.norm_nfc(p) for p in private_dirs if str(p).strip()}
        )
    else:
        resolved_private = base_private
    resolved_prompt_style = config.get_embed_prompt_style(prompt_style, vault_dir=root_resolved)
    resolved_model = (
        config.get_embed_model(vault_dir=root_resolved) if model is None else str(model).strip()
    )
    eff_style = resolved_prompt_style
    eff_model = resolved_model
    active_model = f"{resolved_model or DEFAULT_SEMANTIC_MODEL}:{resolved_prompt_style}"

    if not urls:
        return {
            "ok": False,
            "error": "no_embed_url_configured",
            "notes_total": 0,
            "notes_embedded": 0,
            "notes_skipped": 0,
            "chunks_embedded": 0,
            "chunks_reused": 0,
            "chunks_total": 0,
            "errors": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "embed_url": "",
        }

    # Ensure FTS5 notes_meta is fresh first
    from . import search as search_mod

    search_mod.sync_index(
        vault_dir,
        db_path,
        force=False,
        auto_sync_ttl=0.0,
        private_dirs=resolved_private,
    )

    existed_before = db_path.exists()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if existed_before:
        config.secure_db_permissions(db_path, newly_created=False)

    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        ensure_semantic_schema(conn)
        config.secure_db_permissions(db_path, newly_created=not existed_before)

        effective_force = bool(force)
        row_model = conn.execute(
            "SELECT value FROM meta_info WHERE key = 'semantic_model'"
        ).fetchone()
        prev_model = str(row_model[0]).strip() if row_model and row_model[0] else ""
        if prev_model and prev_model != active_model:
            effective_force = True
            if progress_cb:
                progress_cb(
                    f"Embedding model/style changed ({prev_model} -> {active_model}); forcing full re-embed..."
                )

        meta_map: Dict[str, Tuple[str, float, str, str]] = {
            str(r[0]): (str(r[1]), float(r[2]), str(r[3] or ""), str(r[4] or ""))
            for r in conn.execute("SELECT rel_path, tier, tier_weight, title, updated FROM notes_meta")
        }

        # Prune orphaned or excluded chunk_embeddings rows
        existing_chunk_paths = [
            str(r[0]) for r in conn.execute("SELECT DISTINCT rel_path FROM chunk_embeddings")
        ]
        prune_paths = [
            rp
            for rp in existing_chunk_paths
            if rp not in meta_map or config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private)
        ]
        if prune_paths:
            for start in range(0, len(prune_paths), 200):
                batch_del = prune_paths[start : start + 200]
                placeholders = ",".join("?" for _ in batch_del)
                conn.execute(f"DELETE FROM chunk_embeddings WHERE rel_path IN ({placeholders})", batch_del)
            conn.commit()

        row_pref = conn.execute("SELECT value FROM meta_info WHERE key = 'last_sync_embed_url'").fetchone()
        preferred_url = str(row_pref[0]).strip() if row_pref and row_pref[0] else ""

        existing_centroids: Dict[str, Tuple[int, bytes]] = {
            str(r[0]): (int(r[1]), bytes(r[2]))
            for r in conn.execute("SELECT name, dim, vec FROM category_centroids")
        }
        need_centroids = effective_force or any(name not in existing_centroids for name in SEMANTIC_CATEGORIES)
        centroids: List[Tuple[str, Tuple[float, ...]]] = []
        errors = 0

        if need_centroids:
            cat_items = list(SEMANTIC_CATEGORIES.items())
            if progress_cb:
                progress_cb(f"Embedding {len(cat_items)} category centroids...")
            cat_prompts = [format_category_prompt(desc, style=eff_style) for _, desc in cat_items]
            cat_vecs: List[Optional[List[float]]] = []
            for start in range(0, len(cat_prompts), safe_batch):
                sub_prompts = cat_prompts[start : start + safe_batch]
                vecs, used_url, _ = _embed_texts_with_failover(
                    urls,
                    preferred_url,
                    sub_prompts,
                    timeout_s,
                    model=eff_model,
                    api_key=api_key,
                    vault_dir=root_resolved,
                )
                if vecs is not None:
                    preferred_url = used_url
                    cat_vecs.extend(vecs)
                else:
                    for sp in sub_prompts:
                        s_vecs, s_url, s_err = _embed_texts_with_failover(
                            urls,
                            preferred_url,
                            [sp],
                            timeout_s,
                            model=eff_model,
                            api_key=api_key,
                            vault_dir=root_resolved,
                        )
                        if s_vecs is not None:
                            preferred_url = s_url
                            cat_vecs.append(s_vecs[0])
                        else:
                            errors += 1
                            cat_vecs.append(None)
                            if progress_cb:
                                progress_cb(f"Centroid embed error: {s_err}")

            centroid_rows: List[Tuple[str, str, int, bytes]] = []
            for (c_name, c_desc), c_vec in zip(cat_items, cat_vecs):
                if c_vec is None:
                    continue
                blob = pack_f16(c_vec)
                dim = len(c_vec)
                centroid_rows.append((c_name, c_desc, dim, blob))
                centroids.append((c_name, unpack_f16(blob, dim)))
            if centroid_rows:
                conn.executemany(
                    "INSERT OR REPLACE INTO category_centroids (name, description, dim, vec) VALUES (?, ?, ?, ?)",
                    centroid_rows,
                )
                conn.commit()
            if not centroids:
                return {
                    "ok": False,
                    "notes_total": 0,
                    "notes_embedded": 0,
                    "notes_skipped": 0,
                    "chunks_embedded": 0,
                    "chunks_reused": 0,
                    "chunks_total": 0,
                    "errors": errors,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "embed_url": preferred_url,
                }
        else:
            for c_name in SEMANTIC_CATEGORIES:
                dim, blob = existing_centroids[c_name]
                centroids.append((c_name, unpack_f16(blob, dim)))

        allowed_filter: Optional[Set[str]] = (
            {config.norm_nfc(p).replace("\\", "/").lstrip("/") for p in rel_paths}
            if rel_paths is not None
            else None
        )

        eligible: List[Tuple[str, str, float, str, str]] = []
        for rp, (tier, tier_weight, title, updated) in meta_map.items():
            if config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private):
                continue
            if tier == "catalog" and not include_catalog:
                continue
            if tier_filter is not None and tier not in tier_filter:
                continue
            if allowed_filter is not None and rp not in allowed_filter:
                continue
            eligible.append((rp, tier, tier_weight, title, updated))

        eligible.sort(key=lambda item: (_TIER_PRIORITY.get(item[1], 4), item[0]))

        notes_embedded = 0
        notes_skipped = 0
        chunks_embedded = 0
        chunks_reused = 0
        chunks_total = 0

        for rp, tier, tier_weight, title, updated in eligible:
            resolved = _safe_resolve_vault_file(root_resolved, rp, private_dirs=resolved_private)
            if resolved is None:
                continue
            try:
                raw_text = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError:
                errors += 1
                continue

            chunks = chunk_markdown_sections(raw_text, title=title)
            existing_rows = conn.execute(
                """
                SELECT chunk_idx, content_hash, tier, tier_weight, updated, dim, vec, top_category, cat_scores_json
                FROM chunk_embeddings
                WHERE rel_path = ?
                ORDER BY chunk_idx ASC
                """,
                (rp,),
            ).fetchall()

            if not chunks:
                if existing_rows:
                    conn.execute("DELETE FROM chunk_embeddings WHERE rel_path = ?", (rp,))
                    conn.commit()
                notes_skipped += 1
                continue

            chunks_total += len(chunks)

            if not effective_force and len(existing_rows) == len(chunks):
                all_match = True
                for ex, ch in zip(existing_rows, chunks):
                    if (
                        int(ex[0]) != int(ch["chunk_idx"])
                        or str(ex[1]) != str(ch["content_hash"])
                        or str(ex[2]) != tier
                        or abs(float(ex[3]) - tier_weight) > 1e-9
                        or str(ex[4]) != updated
                    ):
                        all_match = False
                        break
                if all_match:
                    notes_skipped += 1
                    chunks_reused += len(chunks)
                    continue

            reuse_by_hash: Dict[str, Tuple[int, bytes, str, str]] = {}
            if not effective_force:
                for ex in existing_rows:
                    reuse_by_hash[str(ex[1])] = (int(ex[5]), bytes(ex[6]), str(ex[7]), str(ex[8]))

            prepared_rows: List[Optional[Tuple[Any, ...]]] = [None] * len(chunks)
            pending_indices: List[int] = []
            pending_prompts: List[str] = []

            for i, ch in enumerate(chunks):
                ch_hash = ch["content_hash"]
                if not effective_force and ch_hash in reuse_by_hash:
                    dim, vec_blob, top_cat, cat_json = reuse_by_hash[ch_hash]
                    prepared_rows[i] = (
                        rp,
                        ch["chunk_idx"],
                        ch["heading"],
                        ch["line_start"],
                        ch["line_end"],
                        ch["content"],
                        ch_hash,
                        tier,
                        tier_weight,
                        updated,
                        dim,
                        vec_blob,
                        top_cat,
                        cat_json,
                    )
                    chunks_reused += 1
                else:
                    pending_indices.append(i)
                    pending_prompts.append(
                        format_document_prompt(title, ch["embed_text"], style=eff_style)
                    )

            note_had_new = False
            note_embed_failed = False

            for start in range(0, len(pending_indices), safe_batch):
                sub_idx = pending_indices[start : start + safe_batch]
                sub_prompts = pending_prompts[start : start + safe_batch]
                vecs, used_url, _ = _embed_texts_with_failover(
                    urls,
                    preferred_url,
                    sub_prompts,
                    timeout_s,
                    model=eff_model,
                    api_key=api_key,
                    vault_dir=root_resolved,
                )
                if vecs is not None:
                    preferred_url = used_url
                    paired_results: List[Tuple[int, Optional[List[float]]]] = list(zip(sub_idx, vecs))
                else:
                    paired_results = []
                    for ci, cp in zip(sub_idx, sub_prompts):
                        s_vecs, s_url, s_err = _embed_texts_with_failover(
                            urls,
                            preferred_url,
                            [cp],
                            timeout_s,
                            model=eff_model,
                            api_key=api_key,
                            vault_dir=root_resolved,
                        )
                        if s_vecs is not None:
                            preferred_url = s_url
                            paired_results.append((ci, s_vecs[0]))
                        else:
                            errors += 1
                            note_embed_failed = True
                            paired_results.append((ci, None))
                            if progress_cb:
                                progress_cb(f"Chunk embed error ({rp}#{ci}): {s_err}")

                for ci, vec in paired_results:
                    if vec is None:
                        continue
                    ch = chunks[ci]
                    blob = pack_f16(vec)
                    dim = len(vec)
                    vec_f16 = unpack_f16(blob, dim)
                    top_cat, cat_scores = _score_categories(vec_f16, centroids)
                    prepared_rows[ci] = (
                        rp,
                        ch["chunk_idx"],
                        ch["heading"],
                        ch["line_start"],
                        ch["line_end"],
                        ch["content"],
                        ch["content_hash"],
                        tier,
                        tier_weight,
                        updated,
                        dim,
                        blob,
                        top_cat,
                        json.dumps(cat_scores, ensure_ascii=False),
                    )
                    chunks_embedded += 1
                    note_had_new = True

            final_rows = [r for r in prepared_rows if r is not None]
            if final_rows:
                if not (note_embed_failed and not note_had_new and existing_rows):
                    conn.execute("DELETE FROM chunk_embeddings WHERE rel_path = ?", (rp,))
                    conn.executemany(
                        """
                        INSERT INTO chunk_embeddings
                        (rel_path, chunk_idx, heading, line_start, line_end, content, content_hash,
                         tier, tier_weight, updated, dim, vec, top_category, cat_scores_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        final_rows,
                    )
                    conn.commit()
                    notes_embedded += 1
                    if progress_cb:
                        progress_cb(
                            f"Embedded {rp}: {len(pending_indices)} new, {len(chunks) - len(pending_indices)} reused"
                        )
            elif not note_embed_failed:
                conn.execute("DELETE FROM chunk_embeddings WHERE rel_path = ?", (rp,))
                conn.commit()

        conn.execute(
            "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('semantic_model', ?)",
            (active_model,),
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_embed_sync_ts', ?)",
            (str(time.time()),),
        )
        if preferred_url:
            conn.execute(
                "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_sync_embed_url', ?)",
                (preferred_url,),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta_info (key, value) VALUES ('last_embed_url', ?)",
                (preferred_url,),
            )
        conn.commit()
    finally:
        conn.close()
        config.secure_db_permissions(db_path, newly_created=not existed_before)

    return {
        "ok": True,
        "notes_total": len(eligible),
        "notes_embedded": notes_embedded,
        "notes_skipped": notes_skipped,
        "chunks_embedded": chunks_embedded,
        "chunks_reused": chunks_reused,
        "chunks_total": chunks_total,
        "errors": errors,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "embed_url": preferred_url,
        "prompt_style": eff_style,
        "semantic_model": active_model,
    }


def _tier_multiplier(tier: str, archive_intent: bool) -> float:
    if tier == "active_core":
        return 0.85 if archive_intent else 1.18
    if tier == "active_knowledge":
        return 0.95 if archive_intent else 1.12
    if tier == "moc":
        return 0.80 if archive_intent else 1.08
    if tier == "active_project":
        return 1.05
    if tier == "archive":
        return 1.45 if archive_intent else 0.82
    if tier == "raw_archive":
        return 1.05 if archive_intent else 0.72
    if tier == "catalog":
        return 0.90
    return 1.0


DEFAULT_MIN_COSINE = 0.42


def get_min_cosine(override: Optional[float] = None) -> float:
    """Resolve minimum cosine similarity cutoff: override > MD_RAG_MIN_COSINE > DEFAULT_MIN_COSINE."""
    val: Optional[float] = None
    if override is not None:
        try:
            val = float(override)
        except (TypeError, ValueError):
            val = DEFAULT_MIN_COSINE
    else:
        env_raw = os.environ.get("MD_RAG_MIN_COSINE", "").strip()
        if env_raw:
            try:
                val = float(env_raw)
            except ValueError:
                val = DEFAULT_MIN_COSINE
        else:
            val = DEFAULT_MIN_COSINE
    if not math.isfinite(val):
        return DEFAULT_MIN_COSINE
    if val < 0.0:
        return 0.0
    if val > 1.0:
        return 1.0
    return val


def search_semantic_chunks(
    conn: sqlite3.Connection,
    query_vec: Sequence[float],
    *,
    limit: int = 8,
    active_only: bool = False,
    folder_prefix: str = "",
    allowed_paths: Optional[Collection[str]] = None,
    archive_intent: bool = False,
    category: Optional[str] = None,
    category_only: bool = False,
    min_cosine: Optional[float] = None,
    vault_dir: Optional[Path] = None,
    private_dirs: Optional[Collection[str]] = None,
) -> List[Dict[str, Any]]:
    """Fast cosine similarity search over float16 chunk_embeddings rows."""
    q_norm = l2_normalize(query_vec)
    if not q_norm:
        return []

    base_private = config.get_private_dirs(vault_dir=vault_dir)
    resolved_private = (
        frozenset(set(base_private) | {config.norm_nfc(p) for p in private_dirs if str(p).strip()})
        if private_dirs
        else base_private
    )
    resolved_cat = resolve_category(category) if category else None
    allowed_set: Optional[Set[str]] = (
        {config.norm_nfc(p).replace("\\", "/").lstrip("/") for p in allowed_paths}
        if allowed_paths is not None
        else None
    )

    where_clauses: List[str] = []
    params: List[Any] = []
    if active_only:
        where_clauses.append("tier NOT IN ('archive', 'raw_archive')")
    if category_only and resolved_cat:
        where_clauses.append("top_category = ?")
        params.append(resolved_cat)
    if folder_prefix:
        clean_prefix = config.norm_nfc(folder_prefix).strip().strip("/\\").replace("\\", "/")
        where_clauses.append("(rel_path = ? OR rel_path LIKE ?)")
        params.extend([clean_prefix, f"{clean_prefix}/%"])
    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    if resolved_cat:
        stage1_sql = f"""
            SELECT chunk_id, rel_path, tier, dim, vec, top_category, cat_scores_json
            FROM chunk_embeddings
            {where_sql}
        """
    else:
        stage1_sql = f"""
            SELECT chunk_id, rel_path, tier, dim, vec, top_category
            FROM chunk_embeddings
            {where_sql}
        """
    try:
        rows = conn.execute(stage1_sql, params).fetchall()
    except sqlite3.OperationalError:
        return []
    if not rows:
        return []

    q_len = len(q_norm)
    q_tuple = tuple(q_norm)

    filtered_rows: List[Tuple[Any, ...]] = []
    for r in rows:
        rp = str(r[1])
        if config.is_excluded_parts(rp.split("/"), private_dirs=resolved_private):
            continue
        if allowed_set is not None and rp not in allowed_set:
            continue
        if int(r[3]) != q_len:
            continue
        filtered_rows.append(r)

    if not filtered_rows:
        return []

    if np is not None:
        concat = b"".join(bytes(r[4]) for r in filtered_rows)
        mat = np.frombuffer(concat, dtype="<f2").reshape(len(filtered_rows), q_len).astype(np.float32)
        q_np = np.asarray(q_norm, dtype=np.float32)
        sims = (mat @ q_np).tolist()
    else:
        unpack_fn = struct.Struct(f"<{q_len}e").unpack
        mul = operator.mul
        sims = [sum(map(mul, q_tuple, unpack_fn(r[4]))) for r in filtered_rows]

    eff_min_cos = get_min_cosine(min_cosine)
    candidates: List[Tuple[int, str, str, str, float, float, Optional[Dict[str, float]]]] = []
    for r, cos_sim in zip(filtered_rows, sims):
        cos_f = float(cos_sim)
        if category_only:
            if cos_f < 0.20:
                continue
        elif cos_f < eff_min_cos:
            continue
        top_cat = str(r[5] or "")
        cat_scores: Optional[Dict[str, float]] = None
        tier = str(r[2])
        score = max(0.0, cos_f) * _tier_multiplier(tier, archive_intent)
        if resolved_cat:
            if category_only and top_cat != resolved_cat:
                continue
            raw_cat_json = str(r[6] or "{}")
            parsed_scores: Dict[str, float] = {}
            if raw_cat_json and raw_cat_json != "{}":
                try:
                    parsed_scores = json.loads(raw_cat_json)
                except ValueError:
                    parsed_scores = {}
            cat_scores = parsed_scores
            cat_score = float(parsed_scores.get(resolved_cat, 0.0))
            score *= 1.0 + 0.35 * max(0.0, cat_score)

        candidates.append(
            (
                int(r[0]),
                str(r[1]),
                tier,
                top_cat,
                round(cos_f, 4),
                round(score, 4),
                cat_scores,
            )
        )

    if not candidates:
        return []

    candidates.sort(key=lambda x: (-x[5], x[1], x[0]))
    winners = candidates[: max(1, int(limit or 8))]
    winner_ids = [w[0] for w in winners]
    placeholders = ",".join("?" for _ in winner_ids)
    try:
        detail_rows = conn.execute(
            f"""
            SELECT chunk_id, chunk_idx, heading, line_start, line_end, content, updated, cat_scores_json
            FROM chunk_embeddings
            WHERE chunk_id IN ({placeholders})
            """,
            winner_ids,
        ).fetchall()
    except sqlite3.OperationalError:
        return []

    details_by_id = {int(dr[0]): dr for dr in detail_rows}
    results: List[Dict[str, Any]] = []
    for chunk_id, rp, tier, top_cat, cos_r, score_r, pre_cat_scores in winners:
        dr = details_by_id.get(chunk_id)
        if dr is None:
            continue
        if pre_cat_scores is not None:
            cat_scores_out = pre_cat_scores
        else:
            raw_cat_json = str(dr[7] or "{}")
            cat_scores_out = {}
            if raw_cat_json and raw_cat_json != "{}":
                try:
                    cat_scores_out = json.loads(raw_cat_json)
                except ValueError:
                    cat_scores_out = {}

        results.append(
            {
                "rel_path": rp,
                "chunk_idx": int(dr[1]),
                "heading": str(dr[2]),
                "line_start": int(dr[3]),
                "line_end": int(dr[4]),
                "content": str(dr[5]),
                "tier": tier,
                "updated": str(dr[6] or ""),
                "cos_sim": cos_r,
                "score": score_r,
                "top_category": top_cat,
                "cat_scores": cat_scores_out,
            }
        )
    return results
