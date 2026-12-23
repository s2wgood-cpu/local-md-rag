"""Zero-dependency knowledge graph extractor with optional numpy acceleration."""

from __future__ import annotations

import operator
import os
import posixpath
import re
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import auditor, config, search, semantic

ACTIVE_STATE_RE = re.compile(
    r"^[ ]{0,3}##[ \t]+Active State\b",
    re.MULTILINE,
)


def _active_state_pattern(vault_dir: Path) -> re.Pattern[str]:
    headings = config.get_active_state_headings(vault_dir=vault_dir)
    if not headings:
        return ACTIVE_STATE_RE
    escaped = "|".join(re.escape(h) for h in headings)
    return re.compile(rf"^[ ]{{0,3}}##[ \t]+(?:{escaped})\b", re.MULTILINE)


def _strip_code(text: str) -> str:
    no_fence = auditor.FENCED_CODE_RE.sub("", text)
    return auditor.INLINE_CODE_RE.sub("", no_fence)


def _extract_wikilink_targets(raw_text: str) -> List[str]:
    """Extract normalized wikilink targets ignoring code blocks, inline code, and media."""
    scan_txt = _strip_code(raw_text)
    targets: List[str] = []
    for match in auditor.LINK_PATTERN.findall(scan_txt):
        raw_target = (
            match.replace("\\|", "|")
            .split("|", 1)[0]
            .split("#", 1)[0]
            .strip()
            .replace("\\", "/")
        )
        if not raw_target:
            continue
        low = raw_target.lower()
        if low.startswith(("http://", "https://", "mailto:")):
            continue
        if low.endswith(auditor.MEDIA_EXTS):
            continue
        targets.append(raw_target)
    return targets


def _resolve_target(
    source_rel: str,
    raw_target: str,
    *,
    rel_map_exact: Dict[str, str],
    rel_map_low: Dict[str, str],
    rel_keys_low: Sequence[Tuple[str, str]],
    stem_map_low: Dict[str, List[str]],
    archive_set: Set[str],
) -> Optional[str]:
    cleaned = raw_target.strip().replace("\\", "/")
    if not cleaned:
        return None
    tkey_exact = auditor.normalize_note_key(cleaned).lstrip("/")
    if not tkey_exact:
        return None
    tkey_low = tkey_exact.lower()

    # 1. Exact NFC relative path match (case-sensitive then case-insensitive)
    hit = rel_map_exact.get(tkey_exact)
    if hit is not None:
        return hit
    hit = rel_map_low.get(tkey_low)
    if hit is not None:
        return hit

    if "/" in tkey_exact:
        # 2. Relative to source file's directory
        src_dir = posixpath.dirname(source_rel)
        if src_dir:
            joined = posixpath.normpath(f"{src_dir}/{tkey_exact}").lstrip("/")
            hit = rel_map_exact.get(joined) or rel_map_low.get(joined.lower())
            if hit is not None:
                return hit
        # 3. Path suffix match (Obsidian shortest-unique path style)
        suffix = f"/{tkey_low}"
        suffix_hits = [rel for key_low, rel in rel_keys_low if key_low.endswith(suffix)]
        if suffix_hits:
            active_hits = [rel for rel in suffix_hits if rel not in archive_set]
            return sorted(active_hits or suffix_hits)[0]
        return None

    # 4. Stem match
    candidates = stem_map_low.get(tkey_low)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    exact_stem = [
        c for c in candidates if auditor.normalize_note_key(posixpath.basename(c)) == tkey_exact
    ]
    pool = exact_stem or candidates
    active_pool = [c for c in pool if c not in archive_set]
    return sorted(active_pool or pool)[0]


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.resolve()
    uri = resolved.as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5.0)


def _compute_semantic_bridges_numpy(
    node_ids: List[str],
    mean_vecs: List[Any],
    wikilink_undirected: Set[Tuple[str, str]],
    *,
    bridge_min_sim: float,
    max_bridges_per_node: int,
    max_total_bridges: int,
) -> List[Dict[str, Any]]:
    np = semantic.np
    if np is None or len(node_ids) < 2:
        return []

    mat = np.vstack(mean_vecs).astype(np.float32, copy=False)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0.0] = 1.0
    mat = mat / norms
    sim_mat = mat @ mat.T
    np.fill_diagonal(sim_mat, -2.0)

    n = len(node_ids)
    best_pairs: Dict[Tuple[str, str], float] = {}

    for i in range(n):
        src = node_ids[i]
        row = sim_mat[i]
        cand_indices = np.where(row >= bridge_min_sim)[0]
        if cand_indices.size == 0:
            continue
        order = cand_indices[np.argsort(-row[cand_indices])]
        picked = 0
        for j_idx in order:
            j = int(j_idx)
            tgt = node_ids[j]
            pair = (src, tgt) if src < tgt else (tgt, src)
            if pair in wikilink_undirected:
                continue
            sim_val = float(row[j])
            prev = best_pairs.get(pair)
            if prev is None or sim_val > prev:
                best_pairs[pair] = sim_val
            picked += 1
            if picked >= max_bridges_per_node:
                break

    sorted_pairs = sorted(best_pairs.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
    return [
        {"source": a, "target": b, "type": "semantic", "weight": round(sim_val, 4)}
        for (a, b), sim_val in sorted_pairs[:max_total_bridges]
    ]


_STDLIB_BLOCK_THRESHOLD = 350
_STDLIB_TOP_HUBS = 60
DEFAULT_MAX_BRIDGE_NODES = 1200
MIN_ENV_BRIDGE_NODES = 50
_BRIDGE_TIER_RANK: Dict[str, int] = {
    "active_core": 0,
    "moc": 0,
    "core": 0,
    "index": 0,
    "focus": 0,
    "active_project": 1,
    "project": 1,
    "worklog": 1,
    "active_knowledge": 2,
    "active": 2,
    "knowledge": 2,
    "research": 2,
    "guide": 2,
    "other": 2,
    "catalog": 3,
    "archive": 4,
    "raw_archive": 4,
    "archived": 4,
}


def _resolve_max_bridge_nodes(max_bridge_nodes: Optional[int]) -> int:
    if max_bridge_nodes is not None:
        return max(0, int(max_bridge_nodes))
    raw = os.environ.get("MD_RAG_MAX_BRIDGE_NODES", "").strip()
    if not raw:
        return DEFAULT_MAX_BRIDGE_NODES
    try:
        parsed = int(raw)
    except ValueError:
        return DEFAULT_MAX_BRIDGE_NODES
    return max(MIN_ENV_BRIDGE_NODES, parsed)


def _compute_semantic_bridges_stdlib(
    node_ids: List[str],
    mean_vecs: List[Tuple[float, ...]],
    wikilink_undirected: Set[Tuple[str, str]],
    *,
    bridge_min_sim: float,
    max_bridges_per_node: int,
    max_total_bridges: int,
    top_categories: Optional[Dict[str, str]] = None,
    node_degrees: Optional[Dict[str, int]] = None,
) -> List[Dict[str, Any]]:
    n = len(node_ids)
    if n < 2:
        return []

    mul = operator.mul
    neighbors_by_idx: List[List[Tuple[float, str]]] = [[] for _ in range(n)]

    use_blocking = n > _STDLIB_BLOCK_THRESHOLD
    if use_blocking:
        deg_map = node_degrees or {}
        cat_map = top_categories or {}
        hub_order = sorted(range(n), key=lambda idx: (-deg_map.get(node_ids[idx], 0), node_ids[idx]))
        hub_indices = hub_order[:_STDLIB_TOP_HUBS]
        hub_set = set(hub_indices)

        cat_groups: Dict[str, List[int]] = defaultdict(list)
        for idx, nid in enumerate(node_ids):
            cat = cat_map.get(nid, "")
            if cat:
                cat_groups[cat].append(idx)

        for i in range(n):
            src = node_ids[i]
            vi = mean_vecs[i]
            if i in hub_set:
                cand_iter: Any = range(i + 1, n)
            else:
                cat_i = cat_map.get(src, "")
                cands: Set[int] = {j for j in hub_indices if j > i}
                if cat_i:
                    cands.update(j for j in cat_groups[cat_i] if j > i)
                cand_iter = cands
            for j in cand_iter:
                tgt = node_ids[j]
                pair = (src, tgt) if src < tgt else (tgt, src)
                if pair in wikilink_undirected:
                    continue
                sim_val = sum(map(mul, vi, mean_vecs[j]))
                if sim_val >= bridge_min_sim:
                    neighbors_by_idx[i].append((sim_val, tgt))
                    neighbors_by_idx[j].append((sim_val, src))
    else:
        for i in range(n):
            src = node_ids[i]
            vi = mean_vecs[i]
            for j in range(i + 1, n):
                tgt = node_ids[j]
                pair = (src, tgt) if src < tgt else (tgt, src)
                if pair in wikilink_undirected:
                    continue
                sim_val = sum(map(mul, vi, mean_vecs[j]))
                if sim_val >= bridge_min_sim:
                    neighbors_by_idx[i].append((sim_val, tgt))
                    neighbors_by_idx[j].append((sim_val, src))

    best_pairs: Dict[Tuple[str, str], float] = {}
    for i, neighbors in enumerate(neighbors_by_idx):
        if not neighbors:
            continue
        src = node_ids[i]
        neighbors.sort(key=lambda item: (-item[0], item[1]))
        for sim_val, tgt in neighbors[:max_bridges_per_node]:
            pair = (src, tgt) if src < tgt else (tgt, src)
            prev = best_pairs.get(pair)
            if prev is None or sim_val > prev:
                best_pairs[pair] = sim_val

    sorted_pairs = sorted(best_pairs.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
    return [
        {"source": a, "target": b, "type": "semantic", "weight": round(sim_val, 4)}
        for (a, b), sim_val in sorted_pairs[:max_total_bridges]
    ]


def _enrich_from_db(
    db_path: Path,
    visible_ids: Set[str],
    *,
    include_semantic_bridges: bool,
    wikilink_undirected: Set[Tuple[str, str]],
    bridge_min_sim: float,
    max_bridges_per_node: int,
    max_total_bridges: int,
    max_bridge_nodes: int = DEFAULT_MAX_BRIDGE_NODES,
    node_degrees: Optional[Dict[str, int]] = None,
    node_mtimes: Optional[Dict[str, float]] = None,
    node_fallback_tiers: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], Dict[str, int], Dict[str, str], List[Dict[str, Any]], bool, int]:
    tiers: Dict[str, str] = {}
    chunk_counts: Dict[str, int] = {}
    top_categories: Dict[str, str] = {}
    semantic_edges: List[Dict[str, Any]] = []
    bridges_truncated = False
    bridge_candidate_count = 0

    if not db_path.exists() or not visible_ids:
        return tiers, chunk_counts, top_categories, semantic_edges, bridges_truncated, bridge_candidate_count

    try:
        conn = _open_sqlite_readonly(db_path)
    except sqlite3.DatabaseError:
        return tiers, chunk_counts, top_categories, semantic_edges, bridges_truncated, bridge_candidate_count
    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "notes_meta" in tables:
            for rel_raw, tier_raw in conn.execute("SELECT rel_path, tier FROM notes_meta"):
                rp = config.norm_nfc(str(rel_raw or "")).replace("\\", "/").lstrip("/")
                if rp in visible_ids and tier_raw:
                    tiers[rp] = str(tier_raw)

        if "chunk_embeddings" in tables:
            cat_counters: Dict[str, Counter[str]] = defaultdict(Counter)
            np = semantic.np
            vec_sums_np: Dict[str, Any] = {}
            vec_sums_py: Dict[str, List[float]] = {}
            vec_dims: Dict[str, int] = {}
            dim_counts: Counter[int] = Counter()

            for rel_raw, top_cat_raw, dim_raw, blob in conn.execute(
                "SELECT rel_path, top_category, dim, vec FROM chunk_embeddings"
            ):
                rp = config.norm_nfc(str(rel_raw or "")).replace("\\", "/").lstrip("/")
                if rp not in visible_ids:
                    continue
                chunk_counts[rp] = chunk_counts.get(rp, 0) + 1
                cat = config.norm_nfc(str(top_cat_raw or "")).strip()
                if cat:
                    cat_counters[rp][cat] += 1

                if not include_semantic_bridges or blob is None or not dim_raw:
                    continue
                dim = int(dim_raw)
                if dim <= 0 or len(blob) != dim * 2:
                    continue
                if rp in vec_dims and vec_dims[rp] != dim:
                    continue
                vec_dims[rp] = dim
                dim_counts[dim] += 1

                if np is not None:
                    arr = np.frombuffer(blob, dtype="<f2").astype(np.float32)
                    if rp in vec_sums_np:
                        vec_sums_np[rp] += arr
                    else:
                        vec_sums_np[rp] = arr.copy()
                else:
                    vals = semantic.unpack_f16(blob, dim)
                    acc = vec_sums_py.get(rp)
                    if acc is None:
                        vec_sums_py[rp] = list(vals)
                    else:
                        for idx, v in enumerate(vals):
                            acc[idx] += v

            for rp, ctr in cat_counters.items():
                if ctr:
                    # Highest count, tie-break alphabetically
                    best_cat = min(ctr.items(), key=lambda kv: (-kv[1], kv[0]))[0]
                    top_categories[rp] = best_cat

            if include_semantic_bridges and dim_counts and max_bridges_per_node > 0 and max_total_bridges > 0:
                dominant_dim = dim_counts.most_common(1)[0][0]
                if np is not None:
                    emb_ids = sorted(
                        rp for rp, d in vec_dims.items() if d == dominant_dim and rp in vec_sums_np
                    )
                else:
                    emb_ids = sorted(
                        rp for rp, d in vec_dims.items() if d == dominant_dim and rp in vec_sums_py
                    )

                bridge_candidate_count = len(emb_ids)
                if max_bridge_nodes >= 0 and bridge_candidate_count > max_bridge_nodes:
                    bridges_truncated = True
                    mtimes_map = node_mtimes or {}
                    fallback_map = node_fallback_tiers or {}

                    def _bridge_sort_key(rp: str) -> Tuple[int, float, str]:
                        tier_str = str(tiers.get(rp) or fallback_map.get(rp, "other")).lower()
                        tier_rank = _BRIDGE_TIER_RANK.get(tier_str, 2)
                        return (tier_rank, -float(mtimes_map.get(rp, 0.0)), rp)

                    emb_ids = sorted(sorted(emb_ids, key=_bridge_sort_key)[:max_bridge_nodes])

                if np is not None:
                    emb_vecs = [vec_sums_np[rp] for rp in emb_ids]
                    semantic_edges = _compute_semantic_bridges_numpy(
                        emb_ids,
                        emb_vecs,
                        wikilink_undirected,
                        bridge_min_sim=bridge_min_sim,
                        max_bridges_per_node=max_bridges_per_node,
                        max_total_bridges=max_total_bridges,
                    )
                else:
                    normed_vecs: List[Tuple[float, ...]] = []
                    kept_ids: List[str] = []
                    for rp in emb_ids:
                        normed = semantic.l2_normalize(vec_sums_py[rp])
                        if any(normed):
                            kept_ids.append(rp)
                            normed_vecs.append(tuple(normed))
                    semantic_edges = _compute_semantic_bridges_stdlib(
                        kept_ids,
                        normed_vecs,
                        wikilink_undirected,
                        bridge_min_sim=bridge_min_sim,
                        max_bridges_per_node=max_bridges_per_node,
                        max_total_bridges=max_total_bridges,
                        top_categories=top_categories,
                        node_degrees=node_degrees,
                    )
    except sqlite3.DatabaseError:
        pass
    finally:
        conn.close()

    return tiers, chunk_counts, top_categories, semantic_edges, bridges_truncated, bridge_candidate_count


def build_vault_graph(
    vault_dir: Path,
    db_path: Optional[Path] = None,
    *,
    private_dirs: Optional[frozenset[str]] = None,
    include_archive: bool = True,
    include_semantic_bridges: bool = True,
    bridge_min_sim: float = 0.78,
    max_bridges_per_node: int = 2,
    max_total_bridges: int = 400,
    max_bridge_nodes: Optional[int] = None,
) -> Dict[str, Any]:
    """Build a JSON-serializable knowledge graph of non-private vault markdown notes."""
    t0 = time.perf_counter()
    resolved_vault = Path(vault_dir).expanduser()
    if not resolved_vault.exists() or not resolved_vault.is_dir():
        return {
            "ok": False,
            "error": f"Vault path not found: {resolved_vault}",
            "vault_name": resolved_vault.name,
            "generated_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "private_excluded_verified": True,
            "stats": {
                "nodes": 0,
                "wikilinks": 0,
                "semantic_bridges": 0,
                "bridges_truncated": False,
                "bridge_candidate_count": 0,
                "orphans": 0,
                "categories": {},
            },
            "nodes": [],
            "edges": [],
        }

    root_resolved = resolved_vault.resolve()
    base_private = config.get_private_dirs(vault_dir=root_resolved)
    if private_dirs:
        resolved_private = frozenset(
            set(base_private) | {config.norm_nfc(p) for p in private_dirs if str(p).strip()}
        )
    else:
        resolved_private = base_private

    conventions = config.get_vault_conventions(vault_dir=root_resolved)
    archive_dir_names = auditor._archive_markers_for_conventions(conventions)
    index_stems = frozenset(
        config.norm_nfc(str(s)).lower() for s in conventions.get("index_stems", ())
    )
    active_state_re = _active_state_pattern(root_resolved)
    all_md_files = auditor._walk_non_private_markdown(root_resolved, resolved_private)

    # First pass: read note metadata & build link lookup indexes
    raw_nodes: Dict[str, Dict[str, Any]] = {}
    raw_links: Dict[str, List[str]] = {}
    rel_map_exact: Dict[str, str] = {}
    rel_map_low: Dict[str, str] = {}
    stem_map_low: Dict[str, List[str]] = defaultdict(list)
    archive_set: Set[str] = set()

    for fpath in all_md_files:
        try:
            rel_obj = fpath.relative_to(root_resolved)
            rel_path = config.norm_nfc(str(rel_obj).replace("\\", "/"))
            parts = rel_path.split("/")
            if config.is_excluded_parts(parts, private_dirs=resolved_private):
                continue
            st = fpath.stat()
            raw_txt = fpath.read_text(encoding="utf-8", errors="ignore")
        except (OSError, ValueError):
            continue

        parsed = search.parse_frontmatter_and_fields(raw_txt, stem=fpath.stem)
        is_archive = auditor._is_archive_parts(parts, archive_dir_names=archive_dir_names)
        if is_archive:
            archive_set.add(rel_path)

        updated = str(parsed.get("updated") or "").strip()
        if not updated:
            try:
                updated = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone().strftime("%Y-%m-%d")
            except (OSError, OverflowError, ValueError):
                try:
                    updated = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
                except (OSError, OverflowError, ValueError):
                    updated = ""

        no_fence = auditor.FENCED_CODE_RE.sub("", raw_txt)
        has_active_state = bool(active_state_re.search(no_fence))

        raw_nodes[rel_path] = {
            "id": rel_path,
            "stem_low": auditor.normalize_note_key(fpath.stem).lower(),
            "title": str(parsed.get("title") or config.norm_nfc(fpath.stem)),
            "bytes": int(st.st_size),
            "mtime": float(st.st_mtime),
            "updated": updated,
            "is_archive": is_archive,
            "has_active_state": has_active_state,
        }
        raw_links[rel_path] = _extract_wikilink_targets(raw_txt)

        rel_key = auditor.normalize_note_key(rel_path)
        rel_map_exact[rel_key] = rel_path
        rel_map_low[rel_key.lower()] = rel_path
        stem_map_low[auditor.normalize_note_key(fpath.stem).lower()].append(rel_path)

    rel_keys_low = list(rel_map_low.items())

    # Determine visible nodes
    visible_ids: Set[str] = {
        rp for rp, info in raw_nodes.items() if include_archive or not info["is_archive"]
    }

    # Resolve wikilink edges restricted to visible nodes (deduplicated, no self-loops)
    seen_directed: Set[Tuple[str, str]] = set()
    wikilink_undirected: Set[Tuple[str, str]] = set()
    wikilink_edges: List[Dict[str, Any]] = []
    in_deg: Dict[str, int] = {rp: 0 for rp in visible_ids}
    out_deg: Dict[str, int] = {rp: 0 for rp in visible_ids}

    for src in sorted(visible_ids):
        for raw_target in raw_links.get(src, ()):
            tgt = _resolve_target(
                src,
                raw_target,
                rel_map_exact=rel_map_exact,
                rel_map_low=rel_map_low,
                rel_keys_low=rel_keys_low,
                stem_map_low=stem_map_low,
                archive_set=archive_set,
            )
            if tgt is None or tgt == src or tgt not in visible_ids:
                continue
            edge_key = (src, tgt)
            if edge_key in seen_directed:
                continue
            seen_directed.add(edge_key)
            undir = (src, tgt) if src < tgt else (tgt, src)
            wikilink_undirected.add(undir)
            out_deg[src] += 1
            in_deg[tgt] += 1
            wikilink_edges.append(
                {
                    "source": src,
                    "target": tgt,
                    "type": "wikilink",
                    "weight": 1.0,
                }
            )

    # Optional SQLite enrichment & semantic bridges
    tiers_map: Dict[str, str] = {}
    chunks_map: Dict[str, int] = {}
    cats_map: Dict[str, str] = {}
    semantic_edges: List[Dict[str, Any]] = []
    bridges_truncated = False
    bridge_candidate_count = 0
    eff_max_bridge_nodes = _resolve_max_bridge_nodes(max_bridge_nodes)

    if db_path is not None:
        node_degrees = {rp: in_deg.get(rp, 0) + out_deg.get(rp, 0) for rp in visible_ids}
        node_mtimes = {rp: float(raw_nodes[rp]["mtime"]) for rp in visible_ids}
        node_fallback_tiers = {
            rp: ("archive" if raw_nodes[rp]["is_archive"] else "active_project")
            for rp in visible_ids
        }
        (
            tiers_map,
            chunks_map,
            cats_map,
            semantic_edges,
            bridges_truncated,
            bridge_candidate_count,
        ) = _enrich_from_db(
            Path(db_path).expanduser(),
            visible_ids,
            include_semantic_bridges=bool(include_semantic_bridges),
            wikilink_undirected=wikilink_undirected,
            bridge_min_sim=float(bridge_min_sim),
            max_bridges_per_node=int(max_bridges_per_node),
            max_total_bridges=int(max_total_bridges),
            max_bridge_nodes=eff_max_bridge_nodes,
            node_degrees=node_degrees,
            node_mtimes=node_mtimes,
            node_fallback_tiers=node_fallback_tiers,
        )

    # Assemble nodes & stats
    nodes: List[Dict[str, Any]] = []
    orphan_count = 0
    category_counts: Counter[str] = Counter()

    for rp in sorted(visible_ids):
        info = raw_nodes[rp]
        is_archive = bool(info["is_archive"])
        in_d = in_deg.get(rp, 0)
        out_d = out_deg.get(rp, 0)
        deg = in_d + out_d
        is_orphan = (
            deg == 0
            and info["stem_low"] not in index_stems
            and not is_archive
        )
        if is_orphan:
            orphan_count += 1

        fallback_tier = "archive" if is_archive else "active_project"
        tier = tiers_map.get(rp, fallback_tier)
        category = cats_map.get(rp, "")
        if category:
            category_counts[category] += 1

        nodes.append(
            {
                "id": rp,
                "title": info["title"],
                "tier": tier,
                "category": category,
                "chunks": int(chunks_map.get(rp, 0)),
                "bytes": int(info["bytes"]),
                "updated": info["updated"],
                "degree": deg,
                "in_degree": in_d,
                "out_degree": out_d,
                "is_archive": is_archive,
                "is_orphan": is_orphan,
                "has_active_state": bool(info["has_active_state"]),
            }
        )

    categories_sorted = {
        k: v for k, v in sorted(category_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    }

    return {
        "ok": True,
        "vault_name": root_resolved.name,
        "generated_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "private_excluded_verified": True,
        "stats": {
            "nodes": len(nodes),
            "wikilinks": len(wikilink_edges),
            "semantic_bridges": len(semantic_edges),
            "bridges_truncated": bool(bridges_truncated),
            "bridge_candidate_count": int(bridge_candidate_count),
            "orphans": orphan_count,
            "categories": categories_sorted,
        },
        "nodes": nodes,
        "edges": wikilink_edges + semantic_edges,
    }
