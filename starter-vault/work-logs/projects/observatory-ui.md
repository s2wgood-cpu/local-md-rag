---
title: "Observatory UI Work Log"
type: work-log
status: active
updated: 2026-12-23
tags: [ui, canvas, 3d-graph, visualization]
---

# Observatory UI

> Index: [[work-logs/00_INDEX|Work Log Index]] · Architecture: [[moc/00_MOC_Architecture|Architecture MOC]]

## Active State

- **Renderer**: Zero-dependency HTML5 2D Canvas projecting a 3D stratified knowledge graph
- **Interaction**: Orbit rotation, zoom, Z-layer depth slider, node focus spotlight, and tier filtering
- **Data Source**: Reads nodes, wikilinks, and optional semantic bridges from [[work-logs/projects/search-engine|Search Engine]]
- **Bundle**: Pure static HTML/CSS/JS served directly from Python `http.server` with zero CDN calls

---

<!-- LOG_TOP -->

### 2026-12-23 08:55 - Tune 4-layer vertical stratification spacing
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Adjusted vertical Z-depth multipliers across Core/MOC, Project, Knowledge, and Archive strata so cross-layer wikilinks stay legible at default tilt.
- **Gotcha**: High-degree hub nodes can obscure sibling labels when flattened; adding a gentle vertical jitter keeps rings readable.
- **Verify**: Checked layout with 20-node demo vault at 1280×720 and 1440×900 viewports.

### 2026-12-21 10:20 - Highlight semantic bridges with subtle dashed curves
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Separated explicit wikilink edges from SQLite-computed cosine bridges (see [[knowledge/sqlite-fts5-tuning]]) and rendered bridges with lower opacity.
- **Gotcha**: Cap semantic bridges per node so dense vaults stay clean without introducing a heavy graph DB (see [[work-logs/archive/legacy-vector-db-notes]]).
- **Verify**: Graph stays responsive at 60fps during continuous drag-orbit.

### 2026-12-19 17:40 - Add keyboard focus and private-leak indicator badge
- **[Agent]**: demo-agent / **[Host]**: dev-box
- **Change**: Added `Escape` reset, search-to-focus jump, and a read-only status badge showing `0 Private Leaks` verified from backend metadata.
- **Gotcha**: Never expose raw filesystem paths outside the configured vault root in API responses.
- **Verify**: Keyboard navigation and private exclusion check passed end-to-end.

---
> **Parent**: [[work-logs/00_INDEX]] | [[moc/00_MOC_Architecture]]
