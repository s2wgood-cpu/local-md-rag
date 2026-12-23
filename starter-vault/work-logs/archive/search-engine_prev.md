---
title: "Search Engine — Legacy v0.0 Archive"
type: work-log-archive
status: archived
updated: 2026-12-23
tags: [archive, search, legacy]
---

# Search Engine — Legacy v0.0 Notes

> **Active log**: [[work-logs/projects/search-engine|Search Engine]] · **Tuning guide**: [[knowledge/sqlite-fts5-tuning|SQLite FTS5 Tuning]]

---

<!-- ARCHIVE_TOP -->

### 2026-12-02 10:30 - Retired linear regex vault scanner
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Replaced the original pure-Python regex scan across all Markdown files with an embedded SQLite FTS5 index (see [[knowledge/sqlite-fts5-tuning]]).
- **Gotcha**: Linear scanning slowed noticeably beyond 500 notes and lacked BM25 ranking or title weighting.
- **Verify**: Archived historical prototype notes here after migration completed.

### 2026-11-26 14:15 - Initial v0.0 prototype keyword matcher
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Built a simple case-insensitive substring matcher over frontmatter and headings.
- **Gotcha**: Substring matching treated archived logs and active specs equally, burying current decisions under stale entries.
- **Verify**: Superseded by tiered ranking in [[work-logs/projects/search-engine|Search Engine]].

---
> **Parent**: [[work-logs/projects/search-engine]] | [[work-logs/00_INDEX]]
