---
title: "SQLite FTS5 Tuning"
type: knowledge
status: active
updated: 2026-12-23
aliases: [fts5, bm25, wal mode, 2-gram, 전문검색]
tags: [sqlite, fts5, search, performance, bilingual]
summary: "Tuning BM25 column weights, bilingual 2-gram CJK tokenization, and WAL concurrency for embedded Markdown search."
---

# SQLite FTS5 Tuning

Related: [[moc/00_MOC_Architecture|Architecture MOC]] · [[work-logs/projects/search-engine|Search Engine]] · [[knowledge/local-embedding-setup|Local Embedding Setup]] · [[work-logs/archive/search-engine_prev|Search Engine Archive]]

## BM25 Column Weights

Default FTS5 treats every indexed column equally. Weighting high-signal metadata above raw body text keeps canonical docs at the top:

```sql
SELECT rel_path, bm25(notes_fts, 8.0, 5.0, 4.0, 3.0, 1.0) AS rank
FROM notes_fts
WHERE notes_fts MATCH ?
ORDER BY rank
LIMIT 10;
```

Order columns intentionally (for example: `title`, `aliases`, `tags`, `headings`, `body`) so exact title and alias matches outrank incidental mentions in a long log entry.

## Bilingual EN+KO 2-Gram Tokenization

### Why Standard Tokenizers Struggle

SQLite's `unicode61` tokenizer splits cleanly on ASCII whitespace and punctuation, which works well for English but can miss compound Hangul words (for example, `메모리부족` vs `메모리 부족`).

### Practical Mitigation

- Normalize all indexed text and incoming queries to Unicode NFC.
- Emit overlapping 2-gram tokens for CJK/Hangul runs in a dedicated auxiliary column or fallback query.
- Keep exact token matching prioritized so short English acronyms like `OOM` or `TLS` stay sharp.

## WAL Mode & Read Concurrency

Enable Write-Ahead Logging so readers (CLI queries, MCP tool calls, Observatory UI) never block a background sync writer:

```sql
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
```

Pair WAL with short read-only connections (`mode=ro` URI) for UI and graph extraction queries.
