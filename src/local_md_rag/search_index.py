"""SQLite FTS5 schema, vault walker and incremental index sync."""

from __future__ import annotations

import datetime as _dt
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Tuple

from . import config
from .search_tokenizer import classify_tier, parse_frontmatter_and_fields, tokenize_ko_hybrid

DEFAULT_AUTO_SYNC_TTL = 10.0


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
    """Return {rel_path_nfc: (resolved_path, mtime, size)} honoring hard exclusions.

    Uses an iterative ``os.scandir()`` traversal: directory/file classification and the
    regular-file ``stat`` come from the cached ``DirEntry`` (no redundant syscalls).
    Symlinked directories are never descended; symlinked ``.md`` files are only kept
    when their target stays inside the vault and neither the lexical nor the resolved
    path crosses an excluded/private directory.
    """
    results: Dict[str, Tuple[Path, float, int]] = {}
    if not vault_dir.exists() or not vault_dir.is_dir():
        return results
    resolved_private = _resolve_private_dirs(vault_dir, private_dirs)
    private_folded = {config.norm_nfc(p).casefold() for p in resolved_private}
    root_resolved = vault_dir.resolve()

    stack: List[Tuple[str, Tuple[str, ...]]] = [(str(root_resolved), ())]
    while stack:
        cur_dir, cur_parts = stack.pop()
        try:
            it = os.scandir(cur_dir)
        except OSError:
            continue
        with it:
            for entry in it:
                name = entry.name
                name_nfc = config.norm_nfc(name)
                if name_nfc.casefold() in private_folded:
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((entry.path, cur_parts + (name_nfc,)))
                        continue
                    is_regular = entry.is_file(follow_symlinks=False)
                    is_link = (not is_regular) and entry.is_symlink()
                except OSError:
                    continue
                if not (is_regular or is_link):
                    continue
                if not name.lower().endswith(".md"):
                    continue

                lex_parts = list(cur_parts + (name_nfc,))
                if config.is_excluded_parts(lex_parts, private_dirs=resolved_private):
                    continue

                if is_link:
                    try:
                        resolved = Path(entry.path).resolve()
                        rel_obj = resolved.relative_to(root_resolved)
                        st = resolved.stat()
                    except (OSError, ValueError):
                        continue
                    if not resolved.is_file():
                        continue
                    parts = [config.norm_nfc(p) for p in rel_obj.parts]
                    if not parts or config.is_excluded_parts(parts, private_dirs=resolved_private):
                        continue
                else:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    resolved = Path(entry.path)
                    parts = lex_parts

                results["/".join(parts)] = (resolved, float(st.st_mtime), int(st.st_size))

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
