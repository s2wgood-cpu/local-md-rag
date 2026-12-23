# local-md-rag Quantitative Benchmark Report

## Environment & Reproduction

- **Timestamp (UTC)**: `2026-12-23T04:59:33Z`
- **Package Version**: `0.2.0`
- **OS**: `macOS-26.7-arm64-arm-64bit`
- **Architecture**: `arm64`
- **Python**: `3.9.6`
- **SQLite**: `3.51.0`
- **NumPy**: `1.26.4`
- **Reproduction Command**: `PYTHONPATH=src python3 benchmarks/run_benchmark.py --scales 100,1000,5000`

## Part A — Retrieval Quality

Corpus: **40** synthetic bilingual target notes + **80** distractor notes = **120** searchable notes (+1 excluded `private-vault/secrets-canary.md`). Queries: **50** positive + **10** negative (including 1 secret canary).

| System | Group | Recall@1 | Recall@3 | Recall@5 | MRR | Neg. Suppression | Mean ms | p95 ms | Secret Leaks |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_unicode61_and` | **overall** | 34.0% | 34.0% | 34.0% | 0.3400 | 100.0% | 0.03 | 0.05 | 0 |
| `baseline_unicode61_and` | `ko_inflected` | 0.0% | 0.0% | 0.0% | 0.0000 | - | 0.03 | 0.05 | - |
| `baseline_unicode61_and` | `en_tech` | 60.0% | 60.0% | 60.0% | 0.6000 | - | 0.04 | 0.05 | - |
| `baseline_unicode61_and` | `identifier` | 53.3% | 53.3% | 53.3% | 0.5333 | - | 0.03 | 0.04 | - |
| `baseline_unicode61_or` | **overall** | 94.0% | 96.0% | 96.0% | 0.9500 | 100.0% | 0.06 | 0.10 | 0 |
| `baseline_unicode61_or` | `ko_inflected` | 90.0% | 90.0% | 90.0% | 0.9000 | - | 0.07 | 0.08 | - |
| `baseline_unicode61_or` | `en_tech` | 100.0% | 100.0% | 100.0% | 1.0000 | - | 0.06 | 0.11 | - |
| `baseline_unicode61_or` | `identifier` | 93.3% | 100.0% | 100.0% | 0.9667 | - | 0.06 | 0.10 | - |
| `local_md_rag_fts5` | **overall** | 100.0% | 100.0% | 100.0% | 1.0000 | 100.0% | 6.39 | 16.64 | 0 |
| `local_md_rag_fts5` | `ko_inflected` | 100.0% | 100.0% | 100.0% | 1.0000 | - | 5.00 | 9.49 | - |
| `local_md_rag_fts5` | `en_tech` | 100.0% | 100.0% | 100.0% | 1.0000 | - | 9.17 | 23.56 | - |
| `local_md_rag_fts5` | `identifier` | 100.0% | 100.0% | 100.0% | 1.0000 | - | 9.12 | 22.98 | - |

## Part B — Chunk Retrieval Token Savings

Evaluated across **50** positive queries comparing full-file reads (top-3 docs) against `search_vault(..., chunks=True, limit=5)` (estimated tokens = `chars / 4`).

| Mode | Total Chars | Est. Tokens | Avg Chars / Query | Reduction (Overall) | Min / Median / Max Reduction |
| --- | ---: | ---: | ---: | ---: | --- |
| Full top-3 files | 290,129 | 72,532 | 5803 | baseline | - |
| `--chunks` raw (k=5) | 59,852 | 14,963 | 1197 | **79.4%** | 67.0% / 79.3% / 92.9% |
| `--chunks` capped (900 chars, k=5) | 59,852 | 14,963 | 1197 | **79.4%** | 67.0% / 79.3% / 92.9% |

- Expected section hint hit rate inside returned chunks: **36/50 (72.0%)**

## Part C — Scale & Latency

Synthetic ~2KB bilingual Markdown notes per scale `N`, plus 384-dim float16 exact cosine scan across `N × 3` chunks (reported honestly for both pure-Python stdlib and optional `numpy`).

| Notes (N) | Cold Build (s) | 1-File Inc. Sync (ms) | DB Size (MB) | Search p50 (ms) | Search p95 (ms) | Vec384 Stdlib p50/p95 (ms) | Vec384 NumPy p50/p95 (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| 100 | 0.038 | 5.00 | 0.61 | 8.40 | 12.28 | 2.57 / 2.64 | 0.00 / 0.02 |
| 1,000 | 0.393 | 34.67 | 5.55 | 12.93 | 32.05 | 26.45 / 38.16 | 0.04 / 0.05 |
| 5,000 | 1.688 | 152.90 | 27.54 | 22.98 | 35.59 | 126.47 / 132.24 | 0.88 / 5.75 |

## Methodology & Honest Scaling Envelope

- **Why both `unicode61_and` and `unicode61_or` baselines**: Standard SQLite FTS5 `AND` fails completely on Korean inflected particles (`0.0%` Recall@1) because attached particles (`에서`, `으로`, `을/를`) break exact token matching. Relaxed `OR` recovers `90.0%` on `ko_inflected` (and `94.0%` overall) but still misses particle variants and split identifiers (`93.3%` Recall@1 on `identifier`), whereas `local-md-rag` reaches **`100.0%` Recall@1 (`MRR 1.0000`)** across every query group with **`100.0%` negative-trap suppression** and **`0` secret leaks**.
- **Why chunk retrieval matters**: Extracting matched `##`/`###` sections (`--chunks`) cuts agent context payload by **79.4%** (`290,129` → `59,852` chars across 50 positive queries; min `67.0%`, median `79.3%`, max `92.9%`), avoiding full-file context bloat while hitting the expected section hint in **36/50 (72.0%)** queries.
- **Honest scaling envelope**: `local-md-rag` is designed for **`50–5,000` personal & team Markdown notes**. At `5,000` notes (`15,000` chunks), it builds a cold index in **`1.69s`**, serves FTS5 search in **`23.0ms` p50 / `35.6ms` p95**, and performs an exact 384-dim float16 cosine scan in **`0.88ms` p50 with NumPy** (or **`126.5ms` p50 in pure-Python stdlib**). Note that the synthetic Part C vector scan tiles 64 cached float16 vectors in pure-Python mode, reflecting best-case L1/L2 cache behavior; real SQLite BLOB reads add I/O overhead. For **`50,000+` multi-tenant enterprise corpora**, use a dedicated ANN vector database (e.g., Qdrant, pgvector, LanceDB).
