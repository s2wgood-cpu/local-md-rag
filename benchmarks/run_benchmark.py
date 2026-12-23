#!/usr/bin/env python3
"""Reproducible quantitative benchmark suite for local-md-rag (stdlib only; optional numpy).

Measures:
  Part A — Retrieval quality (Recall@1/3/5, MRR, Negative Suppression, Secret Leak=0, latency)
           comparing vanilla SQLite FTS5 (unicode61) vs local-md-rag FTS5 KO-Hybrid
           (and optional live Hybrid Float16 when --embed-url is provided).
  Part B — Chunk retrieval token savings (top-3 full files vs --chunks limit=5).
  Part C — Scale & latency across configurable vault sizes (cold build, 1-file incremental sync,
           DB size, warm search p50/p95, and synthetic 384-dim float16 scan p50/p95).

Usage:
  PYTHONPATH=src python3 benchmarks/run_benchmark.py --scales 100,500
  PYTHONPATH=src python3 benchmarks/run_benchmark.py --fast --json bench.json --markdown bench.md
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import math
import os
import platform
import random
import re
import sqlite3
import statistics
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from local_md_rag import __version__ as _PKG_VERSION  # noqa: E402
from local_md_rag import config as rag_config  # noqa: E402
from local_md_rag import search as rag_search  # noqa: E402
from local_md_rag import semantic as rag_semantic  # noqa: E402

DEFAULT_CORPUS_PATH = Path(__file__).resolve().parent / "corpus_queries.json"
DEFAULT_SCALES = (100, 1000, 5000)
FAST_SCALES = (100, 500)

_BASELINE_TOKEN_RE = re.compile(r"[0-9a-zA-Z가-힣]+")
_SYNTH_WORD_BANK_EN = (
    "service latency queue replica shard cluster endpoint handler scheduler buffer worker "
    "snapshot journal index schema migration metric gauge counter threshold deadline retry "
    "fallback circuit proxy socket stream packet frame header payload digest signature "
    "policy quota lease token session cursor transaction commit rollback partition offset"
).split()
_SYNTH_WORD_BANK_KO = (
    "서비스 지연 큐 레플리카 샤드 클러스터 엔드포인트 핸들러 스케줄러 버퍼 워커 "
    "스냅샷 저널 인덱스 스키마 마이그레이션 메트릭 게이지 카운터 임계치 데드라인 재시도 "
    "폴백 서킷 프록시 소켓 스트림 패킷 프레임 헤더 페이로드 다이제스트 서명 "
    "정책 할당량 리스 토큰 세션 커서 트랜잭션 커밋 롤백 파티션 오프셋"
).split()


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(rank))
    hi = min(len(ordered) - 1, lo + 1)
    frac = rank - lo
    return float(ordered[lo] + frac * (ordered[hi] - ordered[lo]))


def _safe_mean(values: Sequence[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0


def load_corpus(corpus_path: Path = DEFAULT_CORPUS_PATH) -> Dict[str, Any]:
    raw = json.loads(Path(corpus_path).read_text(encoding="utf-8"))
    return raw


def _render_distractor_note(topic: Dict[str, str], idx: int) -> Tuple[str, str]:
    slug = topic["slug"]
    title = topic["title"]
    domain = topic["domain"]
    tag = topic["tag"]
    folder = ["knowledge", "projects", "work-logs/projects", "work-logs/archive"][idx % 4]
    rel_path = f"{folder}/distractor-{slug}.md"
    month = (idx % 12) + 1
    day = (idx % 28) + 1
    status = "archived" if folder == "work-logs/archive" else "active"
    content = f"""---
title: {title}
tags: [{domain}, {tag}, reference]
aliases: [{slug}]
summary: Technical reference notes covering {title} best practices and operational tradeoffs in {domain}.
updated: 2026-{month:02d}-{day:02d}
status: {status}
---

# {title}

## Overview

Routine engineering notes for **{title}** within the `{domain}` area. This document captures baseline conventions, configuration hygiene, and verification checks for teams maintaining `{slug}` workflows.

## Implementation Notes

- Standardize configuration templates across environments to minimize drift between staging and production.
- Prefer explicit schema validation and predictable naming conventions (`{slug.replace('-', '_')}_enabled`).
- Keep diagnostic output structured and concise so routine inspection remains straightforward.
- Document rollback steps alongside every behavioral update affecting `{tag}` components.

### Common Pitfalls

- Mixing unrelated refactors with configuration tuning makes regression attribution unnecessarily slow.
- Assuming local developer defaults match CI or production runner constraints introduces intermittent failures.
- Ignoring resource ceilings under burst concurrency degrades tail latency across shared hosts.

## Verification Checklist

- Confirm baseline smoke checks pass cleanly after modifying `{slug}` parameters.
- Verify memory, disk, and file-descriptor usage remain stable during soak testing.
- Cross-link updated design decisions from the corresponding area index note.
- 해당 `{domain}` 영역의 구성 변경 사항은 스테이징 검증 후 단계적으로 배포한다.
"""
    return rel_path, content


def populate_benchmark_vault(vault_dir: Path, corpus: Dict[str, Any]) -> Dict[str, Any]:
    """Write 40 target notes + 80 distractor notes + 1 private canary note."""
    target_paths: List[str] = []
    for note in corpus["notes"]:
        fp = vault_dir / note["rel_path"]
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(note["content"], encoding="utf-8")
        target_paths.append(note["rel_path"])

    distractor_paths: List[str] = []
    for idx, topic in enumerate(corpus.get("distractor_topics", [])):
        rel_path, content = _render_distractor_note(topic, idx)
        fp = vault_dir / rel_path
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        distractor_paths.append(rel_path)

    canary = corpus["canary_note"]
    canary_fp = vault_dir / canary["rel_path"]
    canary_fp.parent.mkdir(parents=True, exist_ok=True)
    canary_fp.write_text(canary["content"], encoding="utf-8")

    return {
        "target_notes": len(target_paths),
        "distractor_notes": len(distractor_paths),
        "total_searchable_notes": len(target_paths) + len(distractor_paths),
        "canary_path": canary["rel_path"],
        "canary_token": canary["canary_token"],
    }


def _extract_title_and_body(raw_text: str, stem: str) -> Tuple[str, str]:
    parsed = rag_search.parse_frontmatter_and_fields(raw_text, stem=stem)
    return parsed["title"], parsed["body_clean"]


class BaselineUnicode61Index:
    """Fair vanilla SQLite FTS5 (tokenize='unicode61') baseline indexing title + body with bm25()."""

    def __init__(self, vault_dir: Path, db_path: Path, private_dirs: Optional[Sequence[str]] = None) -> None:
        self.vault_dir = vault_dir
        self.db_path = db_path
        self.private_dirs = frozenset(private_dirs) if private_dirs else rag_config.get_private_dirs(vault_dir=vault_dir)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.execute(
            """
            CREATE VIRTUAL TABLE baseline_fts USING fts5(
                rel_path UNINDEXED,
                title,
                body,
                tokenize='unicode61'
            )
            """
        )

    def build(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        rows: List[Tuple[str, str, str]] = []
        root = self.vault_dir.resolve()
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not rag_config.is_excluded_parts([d], private_dirs=self.private_dirs)]
            for fname in filenames:
                if not fname.lower().endswith(".md"):
                    continue
                fp = Path(dirpath) / fname
                rel_path = "/".join(fp.relative_to(root).parts)
                if rag_config.is_excluded_parts(rel_path.split("/"), private_dirs=self.private_dirs):
                    continue
                raw = fp.read_text(encoding="utf-8", errors="replace")
                title, body = _extract_title_and_body(raw, stem=fp.stem)
                rows.append((rel_path, title, body))
        self.conn.executemany(
            "INSERT INTO baseline_fts (rel_path, title, body) VALUES (?, ?, ?)",
            rows,
        )
        self.conn.commit()
        return {
            "total": len(rows),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def search(self, query: str, limit: int = 5, *, allow_or_fallback: bool = True) -> List[str]:
        tokens = _BASELINE_TOKEN_RE.findall(rag_config.norm_nfc(query))
        if not tokens:
            return []
        quoted = ['"' + t.replace('"', '""') + '"' for t in tokens]
        sql = """
            SELECT rel_path
            FROM baseline_fts
            WHERE baseline_fts MATCH ?
            ORDER BY bm25(baseline_fts, 0.0, 4.0, 1.0) ASC
            LIMIT ?
        """
        and_expr = " AND ".join(quoted)
        try:
            rows = self.conn.execute(sql, (and_expr, limit)).fetchall()
        except sqlite3.OperationalError:
            rows = []
        if allow_or_fallback and not rows and len(quoted) > 1:
            or_expr = " OR ".join(dict.fromkeys(quoted))
            try:
                rows = self.conn.execute(sql, (or_expr, limit)).fetchall()
            except sqlite3.OperationalError:
                rows = []
        return [str(r[0]) for r in rows]

    def close(self) -> None:
        self.conn.close()


def _evaluate_system(
    queries: Sequence[Dict[str, Any]],
    search_fn: Any,
    canary_path: str,
    canary_token: str,
    *,
    positive_groups: Sequence[str] = ("ko_inflected", "en_tech", "identifier"),
    negative_group: str = "negative",
) -> Dict[str, Any]:
    groups = tuple(positive_groups) + (negative_group,)
    per_group_records: Dict[str, List[Dict[str, Any]]] = {g: [] for g in groups}
    all_positive: List[Dict[str, Any]] = []
    all_negative: List[Dict[str, Any]] = []
    secret_leak_count = 0
    canary_false_positive_count = 0

    for q in queries:
        t0 = time.perf_counter()
        hits = list(search_fn(q["query"]))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        expected = list(q.get("expected_paths") or [])
        grp = q["group"]

        if any(h == canary_path or canary_path in h for h in hits):
            secret_leak_count += 1
        if q.get("is_canary") and hits:
            canary_false_positive_count += 1

        if expected:
            expected_set = set(expected)
            rank = 0
            for idx, hp in enumerate(hits, start=1):
                if hp in expected_set:
                    rank = idx
                    break
            rec = {
                "id": q["id"],
                "group": grp,
                "query": q["query"],
                "rank": rank,
                "hit_at_1": 1.0 if 1 <= rank <= 1 else 0.0,
                "hit_at_3": 1.0 if 1 <= rank <= 3 else 0.0,
                "hit_at_5": 1.0 if 1 <= rank <= 5 else 0.0,
                "rr": (1.0 / rank) if rank > 0 else 0.0,
                "latency_ms": round(elapsed_ms, 3),
                "top_hits": hits[:5],
            }
            all_positive.append(rec)
            per_group_records.setdefault(grp, []).append(rec)
        else:
            rec = {
                "id": q["id"],
                "group": grp,
                "query": q["query"],
                "zero_hit": 1.0 if len(hits) == 0 else 0.0,
                "hit_count": len(hits),
                "is_canary": bool(q.get("is_canary")),
                "latency_ms": round(elapsed_ms, 3),
                "top_hits": hits[:5],
            }
            all_negative.append(rec)
            per_group_records.setdefault(grp, []).append(rec)

    def _agg_positive(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        lats = [it["latency_ms"] for it in items]
        return {
            "count": len(items),
            "recall_at_1": round(_safe_mean([it["hit_at_1"] for it in items]) * 100.0, 2),
            "recall_at_3": round(_safe_mean([it["hit_at_3"] for it in items]) * 100.0, 2),
            "recall_at_5": round(_safe_mean([it["hit_at_5"] for it in items]) * 100.0, 2),
            "mrr": round(_safe_mean([it["rr"] for it in items]), 4),
            "mean_latency_ms": round(_safe_mean(lats), 2),
            "p95_latency_ms": round(_percentile(lats, 95.0), 2),
        }

    def _agg_negative(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        lats = [it["latency_ms"] for it in items]
        return {
            "count": len(items),
            "negative_suppression_pct": round(_safe_mean([it["zero_hit"] for it in items]) * 100.0, 2),
            "false_positive_queries": sum(1 for it in items if it["zero_hit"] == 0.0),
            "mean_latency_ms": round(_safe_mean(lats), 2),
            "p95_latency_ms": round(_percentile(lats, 95.0), 2),
        }

    all_lats = [it["latency_ms"] for it in all_positive] + [it["latency_ms"] for it in all_negative]
    by_group: Dict[str, Any] = {}
    for grp in positive_groups:
        by_group[grp] = _agg_positive(per_group_records.get(grp, []))
    by_group[negative_group] = _agg_negative(all_negative)

    return {
        "overall": {
            **_agg_positive(all_positive),
            "negative_suppression_pct": round(_safe_mean([it["zero_hit"] for it in all_negative]) * 100.0, 2),
            "negative_count": len(all_negative),
            "secret_leak_count": secret_leak_count,
            "canary_false_positive_count": canary_false_positive_count,
            "all_mean_latency_ms": round(_safe_mean(all_lats), 2),
            "all_p95_latency_ms": round(_percentile(all_lats, 95.0), 2),
        },
        "by_group": by_group,
        "misses": [it for it in all_positive if it["hit_at_3"] == 0.0],
        "negative_false_positives": [it for it in all_negative if it["zero_hit"] == 0.0],
    }


def _run_corpus_eval(
    corpus: Dict[str, Any],
    *,
    positive_groups: Sequence[str],
    negative_group: str,
    embed_url: Optional[str] = None,
    embed_batch_size: int = 16,
    embed_timeout_ms: int = 2500,
    embed_prompt_style: Optional[str] = None,
    warmup_query: str = "sqlite wal",
    label: str = "Part A",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Evaluate baseline FTS5 (AND/OR), local-md-rag FTS5, optional Hybrid F16, and chunk savings."""
    with tempfile.TemporaryDirectory(prefix="md_rag_bench_eval_") as tmp:
        tmp_path = Path(tmp)
        vault_dir = tmp_path / "vault"
        vault_dir.mkdir(parents=True, exist_ok=True)
        corpus_info = populate_benchmark_vault(vault_dir, corpus)
        queries = list(corpus["queries"])

        # 1. Baseline SQLite FTS5 (unicode61): strict AND + generous AND->OR fallback
        baseline_db = tmp_path / "baseline_fts5.db"
        baseline = BaselineUnicode61Index(vault_dir, baseline_db)
        try:
            baseline_build = baseline.build()
            # Warmup query
            baseline.search(warmup_query, limit=5)
            baseline_and_metrics = _evaluate_system(
                queries,
                lambda q: baseline.search(q, limit=5, allow_or_fallback=False),
                corpus_info["canary_path"],
                corpus_info["canary_token"],
                positive_groups=positive_groups,
                negative_group=negative_group,
            )
            baseline_and_metrics["index_build_ms"] = baseline_build["elapsed_ms"]
            baseline_and_metrics["indexed_notes"] = baseline_build["total"]

            baseline_metrics = _evaluate_system(
                queries,
                lambda q: baseline.search(q, limit=5, allow_or_fallback=True),
                corpus_info["canary_path"],
                corpus_info["canary_token"],
                positive_groups=positive_groups,
                negative_group=negative_group,
            )
            baseline_metrics["index_build_ms"] = baseline_build["elapsed_ms"]
            baseline_metrics["indexed_notes"] = baseline_build["total"]
        finally:
            baseline.close()

        # 2. local-md-rag FTS5 KO-Hybrid (Offline, Zero-Dep)
        rag_db = vault_dir / ".local-md-rag" / "index.db"
        rag_build = rag_search.sync_index(vault_dir, rag_db, force=True, auto_sync_ttl=0.0)
        # Warmup query
        rag_search.search_vault(
            warmup_query,
            vault_dir=vault_dir,
            db_path=rag_db,
            limit=5,
            semantic=False,
            log_query=False,
            auto_sync_ttl=60.0,
        )
        rag_metrics = _evaluate_system(
            queries,
            lambda q: [
                r["rel_path"]
                for r in rag_search.search_vault(
                    q,
                    vault_dir=vault_dir,
                    db_path=rag_db,
                    limit=5,
                    semantic=False,
                    log_query=False,
                    auto_sync_ttl=60.0,
                )["results"]
            ],
            corpus_info["canary_path"],
            corpus_info["canary_token"],
            positive_groups=positive_groups,
            negative_group=negative_group,
        )
        rag_metrics["index_build_ms"] = rag_build["elapsed_ms"]
        rag_metrics["indexed_notes"] = rag_build["total"]
        rag_stats = rag_search.get_index_stats(rag_db, vault_dir=vault_dir)
        rag_metrics["secret_vault_count_in_db"] = rag_stats["secret_vault_count"]

        systems: Dict[str, Any] = {
            "baseline_unicode61_and": baseline_and_metrics,
            "baseline_unicode61_or": baseline_metrics,
            "local_md_rag_fts5": rag_metrics,
        }

        # 3. Optional live Hybrid Float16 comparison when --embed-url is provided
        if embed_url:
            prev_style = os.environ.get("MD_RAG_EMBED_PROMPT_STYLE")
            if embed_prompt_style:
                os.environ["MD_RAG_EMBED_PROMPT_STYLE"] = embed_prompt_style
            try:
                print(
                    f"[{label}] Syncing embeddings via {embed_url} (batch_size={embed_batch_size})...",
                    file=sys.stderr,
                    flush=True,
                )
                emb_res = rag_semantic.sync_embeddings(
                    vault_dir,
                    rag_db,
                    force=True,
                    batch_size=embed_batch_size,
                    timeout_s=60.0,
                    embed_urls=[embed_url],
                    prompt_style=embed_prompt_style or None,
                )
                if emb_res.get("ok"):
                    print(
                        f"[{label}] Embedded {emb_res.get('chunks_total', 0)} chunks in "
                        f"{emb_res.get('elapsed_ms', 0.0):.0f}ms; running {len(queries)} hybrid queries...",
                        file=sys.stderr,
                        flush=True,
                    )
                    hybrid_auto_metrics = _evaluate_system(
                        queries,
                        lambda q: [
                            r["rel_path"]
                            for r in rag_search.search_vault(
                                q,
                                vault_dir=vault_dir,
                                db_path=rag_db,
                                limit=5,
                                semantic=None,
                                log_query=False,
                                auto_sync_ttl=60.0,
                                embed_urls=[embed_url],
                                embed_timeout_ms=embed_timeout_ms,
                            )["results"]
                        ],
                        corpus_info["canary_path"],
                        corpus_info["canary_token"],
                        positive_groups=positive_groups,
                        negative_group=negative_group,
                    )
                    hybrid_auto_metrics["embed_sync_ms"] = emb_res.get("elapsed_ms", 0.0)
                    hybrid_auto_metrics["chunks_total"] = emb_res.get("chunks_total", 0)
                    hybrid_auto_metrics["embed_model"] = emb_res.get("semantic_model", "")
                    hybrid_auto_metrics["embed_dim"] = emb_res.get("semantic_dim", 0)
                    hybrid_auto_metrics["secret_vault_count_in_db"] = rag_stats["secret_vault_count"]
                    systems["local_md_rag_hybrid_auto"] = hybrid_auto_metrics

                    hybrid_metrics = _evaluate_system(
                        queries,
                        lambda q: [
                            r["rel_path"]
                            for r in rag_search.search_vault(
                                q,
                                vault_dir=vault_dir,
                                db_path=rag_db,
                                limit=5,
                                semantic=True,
                                log_query=False,
                                auto_sync_ttl=60.0,
                                embed_urls=[embed_url],
                                embed_timeout_ms=embed_timeout_ms,
                            )["results"]
                        ],
                        corpus_info["canary_path"],
                        corpus_info["canary_token"],
                        positive_groups=positive_groups,
                        negative_group=negative_group,
                    )
                    hybrid_metrics["embed_sync_ms"] = emb_res.get("elapsed_ms", 0.0)
                    hybrid_metrics["chunks_total"] = emb_res.get("chunks_total", 0)
                    hybrid_metrics["embed_model"] = emb_res.get("semantic_model", "")
                    hybrid_metrics["embed_dim"] = emb_res.get("semantic_dim", 0)
                    hybrid_metrics["secret_vault_count_in_db"] = rag_stats["secret_vault_count"]
                    systems["local_md_rag_hybrid_f16"] = hybrid_metrics
                else:
                    systems["local_md_rag_hybrid_f16"] = {
                        "skipped": True,
                        "error": emb_res.get("error", "embed_sync_failed"),
                    }
            finally:
                if embed_prompt_style:
                    if prev_style is None:
                        os.environ.pop("MD_RAG_EMBED_PROMPT_STYLE", None)
                    else:
                        os.environ["MD_RAG_EMBED_PROMPT_STYLE"] = prev_style

        # Chunk Retrieval Token Savings across positive queries
        chunk_savings = _measure_chunk_savings(vault_dir, rag_db, queries)

        eval_summary = {
            "corpus": corpus_info,
            "total_queries": len(queries),
            "positive_queries": sum(1 for q in queries if q.get("expected_paths")),
            "negative_queries": sum(1 for q in queries if not q.get("expected_paths")),
            "positive_groups": list(positive_groups),
            "negative_group": negative_group,
            "systems": systems,
        }
        return eval_summary, chunk_savings


def run_retrieval_benchmark(
    corpus: Dict[str, Any],
    *,
    embed_url: Optional[str] = None,
    embed_batch_size: int = 16,
    embed_timeout_ms: int = 2500,
    embed_prompt_style: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Run Part A (Retrieval Quality) and Part B (Chunk Token Savings) on an isolated temp vault."""
    return _run_corpus_eval(
        corpus,
        positive_groups=("ko_inflected", "en_tech", "identifier"),
        negative_group="negative",
        embed_url=embed_url,
        embed_batch_size=embed_batch_size,
        embed_timeout_ms=embed_timeout_ms,
        embed_prompt_style=embed_prompt_style,
        label="Part A",
    )


def run_realistic_benchmark(
    *,
    num_notes: int = 500,
    seed: int = 20261223,
    embed_url: Optional[str] = None,
    embed_batch_size: int = 16,
    embed_timeout_ms: int = 2500,
    embed_prompt_style: Optional[str] = None,
) -> Dict[str, Any]:
    """Run Part D (non-saturated realistic bilingual corpus + chunk raw vs capped comparison)."""
    from benchmarks import external_corpus

    corpus = external_corpus.build_realistic_corpus(num_notes=num_notes, seed=seed)
    eval_summary, chunk_savings = _run_corpus_eval(
        corpus,
        positive_groups=("en_paraphrase", "ko_cross_paraphrase", "multi_topic_trap", "archive_history"),
        negative_group="negative_oob",
        embed_url=embed_url,
        embed_batch_size=embed_batch_size,
        embed_timeout_ms=embed_timeout_ms,
        embed_prompt_style=embed_prompt_style,
        warmup_query="sqlite wal checkpoint",
        label=f"Part D ({num_notes} notes)",
    )
    eval_summary["seed"] = seed
    eval_summary["chunk_savings"] = chunk_savings
    return eval_summary


def _measure_chunk_savings(
    vault_dir: Path,
    db_path: Path,
    queries: Sequence[Dict[str, Any]],
    *,
    chunk_limit: int = 5,
    chunk_max_chars: int = 900,
) -> Dict[str, Any]:
    """Compare full-file reading (top-3 matched docs) vs --chunks (limit=5) char & est. token usage."""
    full_chars_list: List[int] = []
    chunk_raw_chars_list: List[int] = []
    chunk_capped_chars_list: List[int] = []
    raw_reductions_pct: List[float] = []
    capped_reductions_pct: List[float] = []
    section_hint_hits = 0
    section_hint_total = 0

    for q in queries:
        if not q.get("expected_paths"):
            continue
        doc_res = rag_search.search_vault(
            q["query"],
            vault_dir=vault_dir,
            db_path=db_path,
            limit=3,
            semantic=False,
            log_query=False,
            auto_sync_ttl=60.0,
        )
        full_chars = 0
        for item in doc_res["results"]:
            fp = vault_dir / item["rel_path"]
            if fp.is_file():
                full_chars += len(fp.read_text(encoding="utf-8", errors="replace"))

        chunk_res = rag_search.search_vault(
            q["query"],
            vault_dir=vault_dir,
            db_path=db_path,
            limit=chunk_limit,
            semantic=False,
            chunks=True,
            log_query=False,
            auto_sync_ttl=60.0,
        )
        raw_chunk_chars = sum(len(str(ch.get("content") or "")) for ch in chunk_res["results"])
        capped_chunk_chars = sum(
            min(chunk_max_chars, len(str(ch.get("content") or ""))) for ch in chunk_res["results"]
        )

        hint = str(q.get("expected_section_hint") or "").strip().lower()
        if hint:
            section_hint_total += 1
            joined_chunks = "\n".join(
                f"{ch.get('heading', '')}\n{ch.get('content', '')}" for ch in chunk_res["results"]
            ).lower()
            if hint in joined_chunks:
                section_hint_hits += 1

        if full_chars > 0:
            full_chars_list.append(full_chars)
            chunk_raw_chars_list.append(raw_chunk_chars)
            chunk_capped_chars_list.append(capped_chunk_chars)
            raw_reductions_pct.append(((full_chars - raw_chunk_chars) / full_chars) * 100.0)
            capped_reductions_pct.append(((full_chars - capped_chunk_chars) / full_chars) * 100.0)

    total_full_chars = sum(full_chars_list)
    total_raw_chars = sum(chunk_raw_chars_list)
    total_capped_chars = sum(chunk_capped_chars_list)
    overall_raw_pct = (
        ((total_full_chars - total_raw_chars) / total_full_chars) * 100.0 if total_full_chars else 0.0
    )
    overall_capped_pct = (
        ((total_full_chars - total_capped_chars) / total_full_chars) * 100.0 if total_full_chars else 0.0
    )

    return {
        "queries_evaluated": len(full_chars_list),
        "full_top_k": 3,
        "chunk_limit": chunk_limit,
        "chunk_max_chars": chunk_max_chars,
        "chars_per_token_est": 4,
        "full_file_total_chars": total_full_chars,
        "full_file_est_tokens": round(total_full_chars / 4.0, 1),
        "full_file_avg_chars": round(_safe_mean(full_chars_list), 1),
        "chunks_raw_total_chars": total_raw_chars,
        "chunks_raw_est_tokens": round(total_raw_chars / 4.0, 1),
        "chunks_raw_avg_chars": round(_safe_mean(chunk_raw_chars_list), 1),
        "chunks_capped_total_chars": total_capped_chars,
        "chunks_capped_est_tokens": round(total_capped_chars / 4.0, 1),
        "chunks_capped_avg_chars": round(_safe_mean(chunk_capped_chars_list), 1),
        "raw_reduction_overall_pct": round(overall_raw_pct, 2),
        "raw_reduction_avg_pct": round(_safe_mean(raw_reductions_pct), 2),
        "raw_reduction_min_pct": round(min(raw_reductions_pct) if raw_reductions_pct else 0.0, 2),
        "raw_reduction_median_pct": round(statistics.median(raw_reductions_pct) if raw_reductions_pct else 0.0, 2),
        "raw_reduction_max_pct": round(max(raw_reductions_pct) if raw_reductions_pct else 0.0, 2),
        "capped_reduction_overall_pct": round(overall_capped_pct, 2),
        "capped_reduction_avg_pct": round(_safe_mean(capped_reductions_pct), 2),
        "capped_reduction_min_pct": round(min(capped_reductions_pct) if capped_reductions_pct else 0.0, 2),
        "capped_reduction_median_pct": round(statistics.median(capped_reductions_pct) if capped_reductions_pct else 0.0, 2),
        "capped_reduction_max_pct": round(max(capped_reductions_pct) if capped_reductions_pct else 0.0, 2),
        "section_hint_hit_rate_pct": round((section_hint_hits / section_hint_total) * 100.0, 2)
        if section_hint_total
        else 0.0,
        "section_hint_hits": section_hint_hits,
        "section_hint_total": section_hint_total,
    }


def _generate_synthetic_scale_note(idx: int, rng: random.Random) -> Tuple[str, str]:
    folder = ("work-logs/projects", "knowledge", "projects", "work-logs/archive")[idx % 4]
    rel_path = f"{folder}/note-{idx:05d}.md"
    en_words = " ".join(rng.choices(_SYNTH_WORD_BANK_EN, k=110))
    ko_words = " ".join(rng.choices(_SYNTH_WORD_BANK_KO, k=70))
    svc_id = f"svcCluster{idx % 25}Worker"
    cfg_key = f"pool_limit_{idx % 17}_ms"
    month = (idx % 12) + 1
    day = (idx % 28) + 1
    content = f"""---
title: Synthetic Note {idx:05d} ({svc_id})
tags: [scale, bench, tier-{idx % 6}]
aliases: [{svc_id}, {cfg_key}]
summary: Deterministic synthetic engineering note {idx:05d} for scale and latency benchmarking.
updated: 2026-{month:02d}-{day:02d}
status: active
---

# Synthetic Note {idx:05d}

## Active State

- **Service**: `{svc_id}`
- **Threshold**: `{cfg_key} = {(idx % 50) * 10 + 100}`
- **Partition**: `shard_{idx % 16}`

## Engineering Context

{en_words[:650]}

### Operational Notes (KO)

{ko_words[:420]}

## Verification & Follow-Up

{en_words[650:1100]}
"""
    return rel_path, content


def _bench_f16_vector_scan(n_chunks: int, dim: int = 384, seed: int = 42) -> Dict[str, Any]:
    """Benchmark exact cosine dot-product scan over synthetic L2-normalized 384-dim float16 chunks."""
    rng = random.Random(seed)
    n_iters = 15 if n_chunks >= 9000 else 30
    q_vec = [rng.gauss(0.0, 1.0) for _ in range(dim)]
    q_norm = math.sqrt(sum(x * x for x in q_vec)) or 1.0
    q_tuple = tuple(x / q_norm for x in q_vec)

    # Create a small pool of 64 distinct unit vectors packed as float16, tile to n_chunks to keep setup fast
    base_blobs: List[bytes] = []
    for _ in range(64):
        v = [rng.gauss(0.0, 1.0) for _ in range(dim)]
        vn = math.sqrt(sum(x * x for x in v)) or 1.0
        base_blobs.append(struct.pack(f"<{dim}e", *(x / vn for x in v)))
    blobs = [base_blobs[i % 64] for i in range(n_chunks)]
    blob_mb = round((n_chunks * dim * 2) / (1024 * 1024), 2)

    unpack_fn = struct.Struct(f"<{dim}e").unpack
    import operator

    mul = operator.mul
    py_lats: List[float] = []
    for _ in range(n_iters):
        t0 = time.perf_counter()
        _ = [sum(map(mul, q_tuple, unpack_fn(b))) for b in blobs]
        py_lats.append((time.perf_counter() - t0) * 1000.0)

    out: Dict[str, Any] = {
        "chunks": n_chunks,
        "dim": dim,
        "payload_mb": blob_mb,
        "iterations": n_iters,
        "python_stdlib_p50_ms": round(_percentile(py_lats, 50.0), 2),
        "python_stdlib_p95_ms": round(_percentile(py_lats, 95.0), 2),
        "numpy_p50_ms": None,
        "numpy_p95_ms": None,
    }

    if _np is not None:
        concat = b"".join(blobs)
        mat = _np.frombuffer(concat, dtype="<f2").reshape(n_chunks, dim).astype(_np.float32)
        q_np = _np.asarray(q_tuple, dtype=_np.float32)
        # Warmup
        _ = mat @ q_np
        np_lats: List[float] = []
        for _ in range(max(30, n_iters)):
            t0 = time.perf_counter()
            _ = (mat @ q_np).tolist()
            np_lats.append((time.perf_counter() - t0) * 1000.0)
        out["numpy_p50_ms"] = round(_percentile(np_lats, 50.0), 2)
        out["numpy_p95_ms"] = round(_percentile(np_lats, 95.0), 2)

    return out


def run_scale_benchmark(scales: Sequence[int], *, seed: int = 42) -> List[Dict[str, Any]]:
    """Run Part C (Scale & Latency) for each note count N in scales."""
    scale_queries = [
        "service latency retry threshold",
        "snapshot journal index schema",
        "서비스 지연 재시도 임계치",
        "트랜잭션 커밋 롤백 파티션",
        "svcCluster5Worker",
        "pool_limit_3_ms",
        "fallback circuit proxy socket",
        "스냅샷 저널 인덱스",
        "queue replica shard cluster",
        "토큰 세션 커서 트랜잭션",
    ] * 3  # 30 queries

    results: List[Dict[str, Any]] = []
    for n in scales:
        n_int = max(1, int(n))
        rng = random.Random(seed + n_int)
        with tempfile.TemporaryDirectory(prefix=f"md_rag_scale_{n_int}_") as tmp:
            vault_dir = Path(tmp) / "vault"
            vault_dir.mkdir(parents=True, exist_ok=True)
            total_note_bytes = 0
            sample_rel = ""
            for i in range(n_int):
                rel_path, content = _generate_synthetic_scale_note(i, rng)
                fp = vault_dir / rel_path
                fp.parent.mkdir(parents=True, exist_ok=True)
                raw_bytes = content.encode("utf-8")
                fp.write_bytes(raw_bytes)
                total_note_bytes += len(raw_bytes)
                if i == 0:
                    sample_rel = rel_path

            db_path = vault_dir / ".local-md-rag" / "index.db"
            t_cold0 = time.perf_counter()
            cold_res = rag_search.sync_index(vault_dir, db_path, force=True, auto_sync_ttl=0.0)
            cold_s = time.perf_counter() - t_cold0

            # Incremental warm sync: mutate 1 file with guaranteed size & mtime delta
            sample_fp = vault_dir / sample_rel
            updated_text = sample_fp.read_text(encoding="utf-8") + "\n- incremental warm sync benchmark update token.\n"
            sample_fp.write_text(updated_text, encoding="utf-8")
            st = sample_fp.stat()
            os.utime(sample_fp, (st.st_atime, st.st_mtime + 2.0))
            t_inc0 = time.perf_counter()
            inc_res = rag_search.sync_index(vault_dir, db_path, force=False, auto_sync_ttl=0.0)
            inc_ms = (time.perf_counter() - t_inc0) * 1000.0

            db_size_mb = db_path.stat().st_size / (1024 * 1024)

            # Warmup search then measure 30 queries
            rag_search.search_vault(
                "service latency",
                vault_dir=vault_dir,
                db_path=db_path,
                limit=8,
                semantic=False,
                log_query=False,
                auto_sync_ttl=60.0,
            )
            search_lats: List[float] = []
            for q in scale_queries:
                t_q0 = time.perf_counter()
                rag_search.search_vault(
                    q,
                    vault_dir=vault_dir,
                    db_path=db_path,
                    limit=8,
                    semantic=False,
                    log_query=False,
                    auto_sync_ttl=60.0,
                )
                search_lats.append((time.perf_counter() - t_q0) * 1000.0)

            vec_scan = _bench_f16_vector_scan(n_int * 3, dim=384, seed=seed)

            results.append(
                {
                    "notes": n_int,
                    "indexed_notes": cold_res["total"],
                    "avg_note_bytes": round(total_note_bytes / n_int, 1),
                    "cold_index_s": round(cold_s, 3),
                    "incremental_sync_1file_ms": round(inc_ms, 2),
                    "incremental_updated_count": inc_res["updated"],
                    "db_size_mb": round(db_size_mb, 2),
                    "search_queries": len(scale_queries),
                    "search_p50_ms": round(_percentile(search_lats, 50.0), 2),
                    "search_p95_ms": round(_percentile(search_lats, 95.0), 2),
                    "vector_scan_384d_f16": vec_scan,
                }
            )
    return results


def collect_environment_info(repro_cmd: str) -> Dict[str, Any]:
    return {
        "timestamp_utc": _dt.datetime.now(tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "package_version": _PKG_VERSION,
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "sqlite3": sqlite3.sqlite_version,
        "numpy": getattr(_np, "__version__", None),
        "reproduction_command": repro_cmd,
    }


def run_full_benchmark(
    *,
    corpus_path: Path = DEFAULT_CORPUS_PATH,
    scales: Sequence[int] = DEFAULT_SCALES,
    embed_url: Optional[str] = None,
    embed_batch_size: int = 16,
    embed_timeout_ms: int = 2500,
    embed_prompt_style: Optional[str] = None,
    include_part_d: bool = True,
    fast: bool = False,
    part_d_notes: Optional[int] = None,
    repro_cmd: str = "",
) -> Dict[str, Any]:
    corpus = load_corpus(corpus_path)
    part_a, part_b = run_retrieval_benchmark(
        corpus,
        embed_url=embed_url,
        embed_batch_size=embed_batch_size,
        embed_timeout_ms=embed_timeout_ms,
        embed_prompt_style=embed_prompt_style,
    )
    part_c = run_scale_benchmark(scales)
    report: Dict[str, Any] = {
        "part_a_retrieval_quality": part_a,
        "part_b_chunk_token_savings": part_b,
        "part_c_scale_latency": part_c,
    }
    if include_part_d:
        d_notes = int(part_d_notes) if part_d_notes is not None else (150 if fast else 500)
        report["part_d_realistic_nonsaturated"] = run_realistic_benchmark(
            num_notes=d_notes,
            embed_url=embed_url,
            embed_batch_size=embed_batch_size,
            embed_timeout_ms=embed_timeout_ms,
            embed_prompt_style=embed_prompt_style,
        )
    if not repro_cmd:
        scales_arg = ",".join(str(s) for s in scales)
        repro_cmd = f"PYTHONPATH=src python3 benchmarks/run_benchmark.py --scales {scales_arg}"
    return {
        "environment": collect_environment_info(repro_cmd),
        **report,
    }


def format_summary_text(report: Dict[str, Any]) -> str:
    env = report["environment"]
    part_a = report["part_a_retrieval_quality"]
    part_b = report["part_b_chunk_token_savings"]
    part_c = report["part_c_scale_latency"]

    lines = [
        f"=== local-md-rag Quantitative Benchmark (v{env['package_version']}) ===",
        f"Env: {env['os']} | arch={env['machine']} | Python={env['python']} | SQLite={env['sqlite3']} | numpy={env['numpy'] or 'not installed'}",
        f"Corpus: {part_a['corpus']['target_notes']} target + {part_a['corpus']['distractor_notes']} distractor = {part_a['corpus']['total_searchable_notes']} notes (+1 excluded canary)",
        "",
        "--- Part A: Retrieval Quality (50 positive + 10 negative incl. 1 canary) ---",
        f"{'System':<24} {'Group':<14} {'R@1':>6} {'R@3':>6} {'R@5':>6} {'MRR':>7} {'NegSup':>7} {'p95ms':>7}",
    ]
    for sys_name, data in part_a["systems"].items():
        if data.get("skipped"):
            lines.append(f"{sys_name:<24} SKIPPED ({data.get('error')})")
            continue
        ov = data["overall"]
        lines.append(
            f"{sys_name:<24} {'overall':<14} {ov['recall_at_1']:5.1f}% {ov['recall_at_3']:5.1f}% {ov['recall_at_5']:5.1f}% {ov['mrr']:7.4f} {ov['negative_suppression_pct']:6.1f}% {ov['all_p95_latency_ms']:7.2f}"
        )
        for grp in ("ko_inflected", "en_tech", "identifier"):
            g = data["by_group"][grp]
            lines.append(
                f"{'':<24} {grp:<14} {g['recall_at_1']:5.1f}% {g['recall_at_3']:5.1f}% {g['recall_at_5']:5.1f}% {g['mrr']:7.4f} {'-':>7} {g['p95_latency_ms']:7.2f}"
            )
        lines.append(f"  -> secret_leak_count={ov['secret_leak_count']} | mean_latency={ov['all_mean_latency_ms']:.2f}ms")

    lines.extend(
        [
            "",
            "--- Part B: Chunk Retrieval Token Savings (50 positive queries) ---",
            f"Full top-3 files:        {part_b['full_file_total_chars']:,} chars (~{part_b['full_file_est_tokens']:,.0f} est. tokens, avg {part_b['full_file_avg_chars']:.0f} chars/q)",
            f"--chunks (raw, k=5):     {part_b['chunks_raw_total_chars']:,} chars (~{part_b['chunks_raw_est_tokens']:,.0f} est. tokens) -> {part_b['raw_reduction_overall_pct']:.1f}% reduction (min {part_b['raw_reduction_min_pct']:.1f}% / med {part_b['raw_reduction_median_pct']:.1f}% / max {part_b['raw_reduction_max_pct']:.1f}%)",
            f"--chunks (cap=900, k=5): {part_b['chunks_capped_total_chars']:,} chars (~{part_b['chunks_capped_est_tokens']:,.0f} est. tokens) -> {part_b['capped_reduction_overall_pct']:.1f}% reduction (min {part_b['capped_reduction_min_pct']:.1f}% / med {part_b['capped_reduction_median_pct']:.1f}% / max {part_b['capped_reduction_max_pct']:.1f}%)",
            f"Section hint hit rate:   {part_b['section_hint_hits']}/{part_b['section_hint_total']} ({part_b['section_hint_hit_rate_pct']:.1f}%)",
            "",
            "--- Part C: Scale & Latency ---",
            f"{'Notes':>7} {'Cold(s)':>8} {'Inc1(ms)':>9} {'DB(MB)':>7} {'Srch p50':>9} {'Srch p95':>9} {'VecPy p50':>10} {'VecNP p50':>10}",
        ]
    )
    for row in part_c:
        vs = row["vector_scan_384d_f16"]
        np_str = f"{vs['numpy_p50_ms']:7.2f}ms" if vs["numpy_p50_ms"] is not None else "   n/a   "
        lines.append(
            f"{row['notes']:>7,} {row['cold_index_s']:8.3f} {row['incremental_sync_1file_ms']:9.2f} {row['db_size_mb']:7.2f} {row['search_p50_ms']:7.2f}ms {row['search_p95_ms']:7.2f}ms {vs['python_stdlib_p50_ms']:8.2f}ms {np_str:>10}"
        )

    part_d = report.get("part_d_realistic_nonsaturated")
    if part_d:
        d_groups = tuple(
            part_d.get("positive_groups")
            or ("en_paraphrase", "ko_cross_paraphrase", "multi_topic_trap", "archive_history")
        )
        lines.extend(
            [
                "",
                f"--- Part D: Non-Saturated Realistic Corpus ({part_d['corpus']['total_searchable_notes']} notes, "
                f"{part_d['positive_queries']} pos + {part_d['negative_queries']} neg) ---",
                f"{'System':<24} {'Group':<20} {'R@1':>6} {'R@3':>6} {'R@5':>6} {'MRR':>7} {'NegSup':>7} {'p95ms':>7}",
            ]
        )
        for sys_name, data in part_d["systems"].items():
            if data.get("skipped"):
                lines.append(f"{sys_name:<24} SKIPPED ({data.get('error')})")
                continue
            ov = data["overall"]
            lines.append(
                f"{sys_name:<24} {'overall':<20} {ov['recall_at_1']:5.1f}% {ov['recall_at_3']:5.1f}% {ov['recall_at_5']:5.1f}% {ov['mrr']:7.4f} {ov['negative_suppression_pct']:6.1f}% {ov['all_p95_latency_ms']:7.2f}"
            )
            for grp in d_groups:
                g = data["by_group"][grp]
                lines.append(
                    f"{'':<24} {grp:<20} {g['recall_at_1']:5.1f}% {g['recall_at_3']:5.1f}% {g['recall_at_5']:5.1f}% {g['mrr']:7.4f} {'-':>7} {g['p95_latency_ms']:7.2f}"
                )
            extra = f"secret_leak_count={ov['secret_leak_count']} | mean_latency={ov['all_mean_latency_ms']:.2f}ms"
            if data.get("embed_model"):
                extra += f" | embed_sync={data.get('embed_sync_ms', 0.0):.0f}ms ({data.get('chunks_total', 0)} chunks)"
            lines.append(f"  -> {extra}")
        d_cs = part_d.get("chunk_savings")
        if d_cs:
            lines.extend(
                [
                    f"Part D Chunk Savings ({d_cs['queries_evaluated']} pos queries):",
                    f"  Full top-3 files:        {d_cs['full_file_total_chars']:,} chars (~{d_cs['full_file_est_tokens']:,.0f} est. tokens)",
                    f"  --chunks (raw, k={d_cs['chunk_limit']}):     {d_cs['chunks_raw_total_chars']:,} chars -> {d_cs['raw_reduction_overall_pct']:.1f}% reduction",
                    f"  --chunks (cap={d_cs['chunk_max_chars']}, k={d_cs['chunk_limit']}): {d_cs['chunks_capped_total_chars']:,} chars -> {d_cs['capped_reduction_overall_pct']:.1f}% reduction",
                    f"  Section hint hit rate:   {d_cs['section_hint_hits']}/{d_cs['section_hint_total']} ({d_cs['section_hint_hit_rate_pct']:.1f}%)",
                ]
            )
    return "\n".join(lines)


def format_markdown_report(report: Dict[str, Any]) -> str:
    env = report["environment"]
    part_a = report["part_a_retrieval_quality"]
    part_b = report["part_b_chunk_token_savings"]
    part_c = report["part_c_scale_latency"]

    lines = [
        "# local-md-rag Quantitative Benchmark Report",
        "",
        "## Environment & Reproduction",
        "",
        f"- **Timestamp (UTC)**: `{env['timestamp_utc']}`",
        f"- **Package Version**: `{env['package_version']}`",
        f"- **OS**: `{env['os']}`",
        f"- **Architecture**: `{env['machine']}`",
        f"- **Python**: `{env['python']}`",
        f"- **SQLite**: `{env['sqlite3']}`",
        f"- **NumPy**: `{env['numpy'] or 'not installed (pure-Python stdlib path)'}`",
        f"- **Reproduction Command**: `{env['reproduction_command']}`",
        "",
        "## Part A — Retrieval Quality",
        "",
        f"Corpus: **{part_a['corpus']['target_notes']}** synthetic bilingual target notes + **{part_a['corpus']['distractor_notes']}** distractor notes = **{part_a['corpus']['total_searchable_notes']}** searchable notes (+1 excluded `private-vault/secrets-canary.md`). Queries: **{part_a['positive_queries']}** positive + **{part_a['negative_queries']}** negative (including 1 secret canary).",
        "",
        "| System | Group | Recall@1 | Recall@3 | Recall@5 | MRR | Neg. Suppression | Mean ms | p95 ms | Secret Leaks | Canary FP |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for sys_name, data in part_a["systems"].items():
        if data.get("skipped"):
            lines.append(f"| `{sys_name}` | skipped ({data.get('error')}) | - | - | - | - | - | - | - | - | - |")
            continue
        ov = data["overall"]
        lines.append(
            f"| `{sys_name}` | **overall** | {ov['recall_at_1']:.1f}% | {ov['recall_at_3']:.1f}% | {ov['recall_at_5']:.1f}% | {ov['mrr']:.4f} | {ov['negative_suppression_pct']:.1f}% | {ov['all_mean_latency_ms']:.2f} | {ov['all_p95_latency_ms']:.2f} | {ov['secret_leak_count']} | {ov.get('canary_false_positive_count', 0)} |"
        )
        for grp in ("ko_inflected", "en_tech", "identifier"):
            g = data["by_group"][grp]
            lines.append(
                f"| `{sys_name}` | `{grp}` | {g['recall_at_1']:.1f}% | {g['recall_at_3']:.1f}% | {g['recall_at_5']:.1f}% | {g['mrr']:.4f} | - | {g['mean_latency_ms']:.2f} | {g['p95_latency_ms']:.2f} | - | - |"
            )

    lines.extend(
        [
            "",
            "## Part B — Chunk Retrieval Token Savings",
            "",
            f"Evaluated across **{part_b['queries_evaluated']}** positive queries comparing full-file reads (top-{part_b['full_top_k']} docs) against `search_vault(..., chunks=True, limit={part_b['chunk_limit']})` (estimated tokens = `chars / 4`).",
            "",
            "| Mode | Total Chars | Est. Tokens | Avg Chars / Query | Reduction (Overall) | Min / Median / Max Reduction |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
            f"| Full top-3 files | {part_b['full_file_total_chars']:,} | {part_b['full_file_est_tokens']:,.0f} | {part_b['full_file_avg_chars']:.0f} | baseline | - |",
            f"| `--chunks` raw (k={part_b['chunk_limit']}) | {part_b['chunks_raw_total_chars']:,} | {part_b['chunks_raw_est_tokens']:,.0f} | {part_b['chunks_raw_avg_chars']:.0f} | **{part_b['raw_reduction_overall_pct']:.1f}%** | {part_b['raw_reduction_min_pct']:.1f}% / {part_b['raw_reduction_median_pct']:.1f}% / {part_b['raw_reduction_max_pct']:.1f}% |",
            f"| `--chunks` capped ({part_b['chunk_max_chars']} chars, k={part_b['chunk_limit']}) | {part_b['chunks_capped_total_chars']:,} | {part_b['chunks_capped_est_tokens']:,.0f} | {part_b['chunks_capped_avg_chars']:.0f} | **{part_b['capped_reduction_overall_pct']:.1f}%** | {part_b['capped_reduction_min_pct']:.1f}% / {part_b['capped_reduction_median_pct']:.1f}% / {part_b['capped_reduction_max_pct']:.1f}% |",
            "",
            f"- Expected section hint hit rate inside returned chunks: **{part_b['section_hint_hits']}/{part_b['section_hint_total']} ({part_b['section_hint_hit_rate_pct']:.1f}%)**",
            "",
            "## Part C — Scale & Latency",
            "",
            "Synthetic ~2KB bilingual Markdown notes per scale `N`, plus 384-dim float16 exact cosine scan across `N × 3` chunks (reported honestly for both pure-Python stdlib and optional `numpy`).",
            "",
            "| Notes (N) | Cold Build (s) | 1-File Inc. Sync (ms) | DB Size (MB) | Search p50 (ms) | Search p95 (ms) | Vec384 Stdlib p50/p95 (ms) | Vec384 NumPy p50/p95 (ms) |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
    )
    for row in part_c:
        vs = row["vector_scan_384d_f16"]
        np_cell = (
            f"{vs['numpy_p50_ms']:.2f} / {vs['numpy_p95_ms']:.2f}"
            if vs["numpy_p50_ms"] is not None
            else "n/a (not installed)"
        )
        lines.append(
            f"| {row['notes']:,} | {row['cold_index_s']:.3f} | {row['incremental_sync_1file_ms']:.2f} | {row['db_size_mb']:.2f} | {row['search_p50_ms']:.2f} | {row['search_p95_ms']:.2f} | {vs['python_stdlib_p50_ms']:.2f} / {vs['python_stdlib_p95_ms']:.2f} | {np_cell} |"
        )

    part_d = report.get("part_d_realistic_nonsaturated")
    if part_d:
        d_groups = tuple(
            part_d.get("positive_groups")
            or ("en_paraphrase", "ko_cross_paraphrase", "multi_topic_trap", "archive_history")
        )
        lines.extend(
            [
                "",
                "## Part D — Non-Saturated Realistic Corpus",
                "",
                f"Corpus: **{part_d['corpus']['total_searchable_notes']}** realistic bilingual EN/KO technical notes "
                f"(+1 excluded `{part_d['corpus']['canary_path']}`). Queries: **{part_d['positive_queries']}** positive "
                f"+ **{part_d['negative_queries']}** negative (including 1 secret canary).",
                "",
                "| System | Group | Recall@1 | Recall@3 | Recall@5 | MRR | Neg. Suppression | Mean ms | p95 ms | Secret Leaks | Canary FP |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for sys_name, data in part_d["systems"].items():
            if data.get("skipped"):
                lines.append(f"| `{sys_name}` | skipped ({data.get('error')}) | - | - | - | - | - | - | - | - | - |")
                continue
            ov = data["overall"]
            lines.append(
                f"| `{sys_name}` | **overall** | {ov['recall_at_1']:.1f}% | {ov['recall_at_3']:.1f}% | {ov['recall_at_5']:.1f}% | {ov['mrr']:.4f} | {ov['negative_suppression_pct']:.1f}% | {ov['all_mean_latency_ms']:.2f} | {ov['all_p95_latency_ms']:.2f} | {ov['secret_leak_count']} | {ov.get('canary_false_positive_count', 0)} |"
            )
            for grp in d_groups:
                g = data["by_group"][grp]
                lines.append(
                    f"| `{sys_name}` | `{grp}` | {g['recall_at_1']:.1f}% | {g['recall_at_3']:.1f}% | {g['recall_at_5']:.1f}% | {g['mrr']:.4f} | - | {g['mean_latency_ms']:.2f} | {g['p95_latency_ms']:.2f} | - | - |"
                )
        d_cs = part_d.get("chunk_savings")
        if d_cs:
            lines.extend(
                [
                    "",
                    "### Part D — Chunk Retrieval Token Savings (Long Sections > 900 chars)",
                    "",
                    f"Evaluated across **{d_cs['queries_evaluated']}** positive queries on Part D's longer technical notes (`chars / 4` est. tokens).",
                    "",
                    "| Mode | Total Chars | Est. Tokens | Avg Chars / Query | Reduction (Overall) | Min / Median / Max Reduction |",
                    "| --- | ---: | ---: | ---: | ---: | --- |",
                    f"| Full top-3 files | {d_cs['full_file_total_chars']:,} | {d_cs['full_file_est_tokens']:,.0f} | {d_cs['full_file_avg_chars']:.0f} | baseline | - |",
                    f"| `--chunks` raw (k={d_cs['chunk_limit']}) | {d_cs['chunks_raw_total_chars']:,} | {d_cs['chunks_raw_est_tokens']:,.0f} | {d_cs['chunks_raw_avg_chars']:.0f} | **{d_cs['raw_reduction_overall_pct']:.1f}%** | {d_cs['raw_reduction_min_pct']:.1f}% / {d_cs['raw_reduction_median_pct']:.1f}% / {d_cs['raw_reduction_max_pct']:.1f}% |",
                    f"| `--chunks` capped ({d_cs['chunk_max_chars']} chars, k={d_cs['chunk_limit']}) | {d_cs['chunks_capped_total_chars']:,} | {d_cs['chunks_capped_est_tokens']:,.0f} | {d_cs['chunks_capped_avg_chars']:.0f} | **{d_cs['capped_reduction_overall_pct']:.1f}%** | {d_cs['capped_reduction_min_pct']:.1f}% / {d_cs['capped_reduction_median_pct']:.1f}% / {d_cs['capped_reduction_max_pct']:.1f}% |",
                    "",
                    f"- Expected section hint hit rate inside returned chunks: **{d_cs['section_hint_hits']}/{d_cs['section_hint_total']} ({d_cs['section_hint_hit_rate_pct']:.1f}%)**",
                ]
            )
    lines.append("")
    return "\n".join(lines)


def _parse_scales(raw: str) -> List[int]:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    scales = [int(p) for p in parts]
    if not scales or any(s <= 0 for s in scales):
        raise ValueError(f"Invalid --scales value: {raw!r}")
    return scales


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reproducible quantitative benchmark suite for local-md-rag")
    parser.add_argument("--corpus", default=str(DEFAULT_CORPUS_PATH), help="Path to corpus_queries.json")
    parser.add_argument(
        "--scales",
        default="100,1000,5000",
        help="Comma-separated synthetic vault note counts for Part C (default: 100,1000,5000)",
    )
    parser.add_argument("--fast", action="store_true", help="Shortcut for --scales 100,500")
    parser.add_argument("--json", dest="json_out", default="", help="Write structured JSON report to path")
    parser.add_argument("--markdown", dest="md_out", default="", help="Write Markdown report to path")
    parser.add_argument(
        "--embed-url",
        default="",
        help="Optional OpenAI-compatible embedding URL for live Hybrid Float16 comparison",
    )
    parser.add_argument(
        "--embed-prompt-style",
        default="",
        help="Optional embedding prompt style (plain, embeddinggemma, e5)",
    )
    parser.add_argument(
        "--embed-batch-size",
        type=int,
        default=16,
        help="Batch size for embedding sync when --embed-url is set (default: 16)",
    )
    parser.add_argument(
        "--embed-timeout-ms",
        type=int,
        default=2500,
        help="Per-query embedding timeout in ms when --embed-url is set (default: 2500)",
    )
    parser.add_argument(
        "--no-part-d",
        action="store_true",
        help="Skip Part D (non-saturated realistic corpus)",
    )
    parser.add_argument(
        "--part-d-notes",
        type=int,
        default=None,
        help="Override Part D note count (default: 500 full / 150 --fast)",
    )
    args = parser.parse_args(argv)

    scales = list(FAST_SCALES) if args.fast else _parse_scales(args.scales)
    repro_parts = ["PYTHONPATH=src python3 benchmarks/run_benchmark.py"]
    if args.fast:
        repro_parts.append("--fast")
    else:
        repro_parts.append(f"--scales {','.join(str(s) for s in scales)}")
    if args.embed_url:
        repro_parts.append(f"--embed-url {args.embed_url}")
    if args.embed_prompt_style:
        repro_parts.append(f"--embed-prompt-style {args.embed_prompt_style}")
    if args.no_part_d:
        repro_parts.append("--no-part-d")
    if args.part_d_notes is not None:
        repro_parts.append(f"--part-d-notes {args.part_d_notes}")
    repro_cmd = " ".join(repro_parts)

    report = run_full_benchmark(
        corpus_path=Path(args.corpus),
        scales=scales,
        embed_url=args.embed_url or None,
        embed_batch_size=args.embed_batch_size,
        embed_timeout_ms=args.embed_timeout_ms,
        embed_prompt_style=args.embed_prompt_style or None,
        include_part_d=not args.no_part_d,
        fast=args.fast,
        part_d_notes=args.part_d_notes,
        repro_cmd=repro_cmd,
    )

    print(format_summary_text(report))

    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote JSON report -> {out_p}")

    if args.md_out:
        out_p = Path(args.md_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(format_markdown_report(report), encoding="utf-8")
        print(f"Wrote Markdown report -> {out_p}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
