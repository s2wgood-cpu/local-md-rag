---
title: "CI Release Checklist"
type: knowledge
status: active
updated: 2026-12-23
aliases: [release checklist, ci, packaging, changelog]
tags: [ci, release, testing, packaging, quality]
summary: "Pre-release checklist for zero-dependency Python packaging, deterministic offline tests, and clean changelogs."
---

# CI Release Checklist

Related: [[moc/00_MOC_Runbooks|Runbooks MOC]] · [[work-logs/projects/edge-deployments|Edge Deployments]] · [[work-logs/projects/eval-pipeline|Eval Pipeline]]

## Zero-Dependency Packaging Checks

- Verify the runtime installs cleanly in a fresh virtual environment without optional extras.
- Confirm CLI entry points resolve without requiring a specific working directory.
- Keep optional libraries (such as `numpy` for accelerated vector math) behind graceful `try/except ImportError` fallbacks.

## Deterministic Test Gates

1. Run the full unit test suite offline with `MD_RAG_EMBED_URL` unset.
2. Verify vault hygiene on the demo vault (zero orphans, zero broken links, zero worklog order violations).
3. Run the golden query evaluation suite and confirm Recall@3 and MRR meet baseline thresholds.
4. Assert zero private canary hits across CLI, MCP, and graph endpoints.

## Release Hygiene

- Tag semantic versions consistently (`vX.Y.Z`) and summarize breaking changes at the top of the changelog.
- Confirm no temporary SQLite files, `.DS_Store`, or local caches are staged in the release artifact.
- Pin container base image minor versions and verify reproducible rebuilds.
