# Contributing to `local-md-rag`

Thanks for your interest in contributing! This guide covers repository principles, local development setup, and pull request expectations.

## Core Design Rule: Zero Runtime Dependencies

`local-md-rag` keeps `dependencies = []` in `pyproject.toml`.
- All core features (CLI, SQLite FTS5 search, worklog rotation, auditor, MCP server, HTTP client for optional embeddings, and the 3D Observatory Web UI) must run on Python **3.9+ standard library only**.
- Optional accelerators or tooling belong under `[project.optional-dependencies]` (e.g., `numpy` for faster vector scoring, `dev` for lint/build tools).
- Always preserve privacy boundaries (`DEFAULT_PRIVATE_DIRS`, symlink resolution, NFC case-folding) and zero-PII defaults.

## Development Setup

```bash
git clone https://github.com/s2wgood-cpu/local-md-rag.git
cd local-md-rag
python -m pip install -e ".[dev]"
```

To also test the optional `numpy` vector path:

```bash
python -m pip install -e ".[dev,numpy]"
```

## Running Checks

### Unit Tests (zero-dependency stdlib)
```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

### CLI Smoke Tests
```bash
md-rag-search --stats --vault ./starter-vault
md-rag-audit --vault ./starter-vault
```

### Lint & Package Build
```bash
ruff check src tests benchmarks
python -m build
twine check dist/*
```

### Benchmarks
```bash
python benchmarks/run_benchmark.py
```

## Code Style & Conventions

- Target Python 3.9+ syntax (`from __future__ import annotations`).
- Formatting and linting are configured via `[tool.ruff]` in `pyproject.toml` (line length 120, rules `E`, `F`, `W`, `I`, ignoring `E501`).
- Keep changes focused, minimal, and accompanied by unit tests when fixing bugs or adding behavior.
- Use LF line endings and UTF-8 encoding.

## Pull Request Expectations

1. Keep `dependencies = []` intact.
2. Ensure unit tests and `ruff check` pass locally.
3. Never commit personal data, local IP addresses, API keys, or private vault paths.
4. Update `CHANGELOG.md` / docs when changing user-facing CLI flags, MCP schemas, or security behavior.
5. Check the PR template checklist before requesting review.
