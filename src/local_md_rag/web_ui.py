"""Local Observatory HTTP server (`md-rag-ui`) — zero external dependencies."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import sys
import threading
import time
import webbrowser
from collections import OrderedDict
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlsplit

from . import auditor, config, graph, log_append, search, semantic
from .locking import file_lock

UI_ASSETS_DIR = Path(__file__).resolve().parent / "ui_assets"
MAX_POST_BODY_BYTES = 128 * 1024
MAX_NOTE_CONTENT_CHARS = 40_000
MAX_WORKLOG_BYTES = 18 * 1024  # 18432
MAX_WORKLOG_ENTRIES = 8
MAX_WORKLOG_PREVIEW_ENTRIES = 12

ALLOWED_LOCAL_ORIGINS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'"
)
ALLOWED_ASSET_NAMES: frozenset[str] = frozenset(
    {
        "app.css", "app.js", "graph.js", "index.html", "theme-init.js",
        "graph-math.js", "graph-layout.js", "graph-render.js", "app-api.js",
        "favicon.svg", "favicon.ico",
    }
)
ALLOWED_ASSET_EXTS: frozenset[str] = frozenset({".css", ".js", ".svg", ".ico"})

_CONTENT_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

_ENTRY_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2})?)")


def _compact_preview(text: str, max_len: int = 200) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _extract_active_state_bullets(raw_text: str, vault_dir: Optional[Path] = None) -> List[str]:
    no_fence = auditor.FENCED_CODE_RE.sub("", raw_text)
    if vault_dir is None:
        section_re = log_append.STATE_SECTION_RE
    else:
        headings = config.get_active_state_headings(vault_dir=vault_dir)
        section_re, _ = log_append._build_active_state_patterns(headings)
    m = section_re.search(no_fence)
    if not m:
        return []
    bullets: List[str] = []
    for line in m.group(2).splitlines():
        stripped = line.strip()
        if stripped.startswith("- "):
            bullets.append(stripped[2:].strip())
    return bullets


def _parse_bool(val: Optional[str], default: bool) -> bool:
    if val is None or str(val).strip() == "":
        return default
    low = str(val).strip().lower()
    if low in {"1", "true", "yes", "on"}:
        return True
    if low in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_optional_bool(val: Optional[str]) -> Optional[bool]:
    if val is None or str(val).strip() == "":
        return None
    low = str(val).strip().lower()
    if low in {"1", "true", "yes", "on"}:
        return True
    if low in {"0", "false", "no", "off"}:
        return False
    return None


def _parse_int(val: Optional[str], default: int, *, minimum: int = 1, maximum: int = 100) -> int:
    if val is None or str(val).strip() == "":
        return default
    try:
        parsed = int(str(val).strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


def _parse_float(val: Optional[str], default: float, *, minimum: float = 0.0, maximum: float = 1.0) -> float:
    if val is None or str(val).strip() == "":
        return default
    try:
        parsed = float(str(val).strip())
    except ValueError:
        return default
    return max(minimum, min(maximum, parsed))


def _parse_host_header(raw_host: str) -> str:
    """Extract lowercase hostname from HTTP Host header (supporting IPv6 brackets)."""
    cleaned = str(raw_host or "").strip()
    if not cleaned or any(ch in cleaned for ch in ("/", "\\", "@", " ", "\t", "\r", "\n")):
        return ""
    try:
        parsed = urlsplit(f"http://{cleaned}")
    except ValueError:
        return ""
    return (parsed.hostname or "").lower()


def _mtime_date_str(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime).astimezone().strftime("%Y-%m-%d")


class VaultUIBackend:
    """Pluggable backend powering the local-md-rag Observatory web UI."""

    def __init__(
        self,
        vault_dir: Path,
        db_path: Path,
        *,
        private_dirs: Optional[Sequence[str]] = None,
        read_only: bool = False,
        embed_urls: Optional[Sequence[str]] = None,
        app_label: str = "local-md-rag",
        auth_token: Optional[str] = None,
    ) -> None:
        self.vault_dir = Path(vault_dir).expanduser().resolve()
        self.db_path = Path(db_path).expanduser().resolve()
        self.private_dirs: frozenset[str] = config.get_private_dirs(
            extra=private_dirs,
            vault_dir=self.vault_dir,
        )
        self.read_only = bool(read_only)
        self.auth_token: Optional[str] = (
            (str(auth_token).strip() or None) if auth_token is not None else None
        )
        self._explicit_embed_urls: Optional[List[str]] = (
            list(embed_urls) if embed_urls is not None else None
        )
        self.embed_urls: List[str] = config.get_embed_urls(
            embed_urls=self._explicit_embed_urls,
            vault_dir=self.vault_dir,
        )
        self.app_label = str(app_label or "local-md-rag")
        self._link_cache_lock = threading.Lock()
        self._link_cache: Optional[Tuple[float, float, Dict[str, List[str]], Dict[str, List[str]]]] = None

    def _invalidate_link_cache(self) -> None:
        with self._link_cache_lock:
            self._link_cache = None

    def _get_link_index(self) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
        """Return cached (outlinks_map, backlinks_map) with 60s TTL + db_mtime key."""
        try:
            db_mtime = self.db_path.stat().st_mtime if self.db_path.exists() else 0.0
        except OSError:
            db_mtime = 0.0
        now = time.monotonic()
        with self._link_cache_lock:
            if self._link_cache is not None:
                cached_ts, cached_mtime, out_map, back_map = self._link_cache
                if (now - cached_ts) < 60.0 and cached_mtime == db_mtime:
                    return out_map, back_map

        g = graph.build_vault_graph(
            self.vault_dir,
            None,
            private_dirs=self.private_dirs,
            include_archive=True,
            include_semantic_bridges=False,
        )
        out_sets: Dict[str, set[str]] = {}
        back_sets: Dict[str, set[str]] = {}
        for e in g.get("edges") or []:
            if e.get("type") != "wikilink":
                continue
            src = str(e.get("source") or "")
            tgt = str(e.get("target") or "")
            if src and tgt:
                out_sets.setdefault(src, set()).add(tgt)
                back_sets.setdefault(tgt, set()).add(src)
        out_map = {k: sorted(v) for k, v in out_sets.items()}
        back_map = {k: sorted(v) for k, v in back_sets.items()}
        with self._link_cache_lock:
            self._link_cache = (time.monotonic(), db_mtime, out_map, back_map)
        return out_map, back_map

    def _resolve_safe_note_path(self, rel_path: str) -> Tuple[Path, str]:
        """Validate rel_path resolves inside vault_dir and outside private_dirs."""
        raw = str(rel_path or "")
        if not raw.strip() or "\x00" in raw:
            raise PermissionError("Access denied")

        cleaned = raw.replace("\\", "/")
        # Reject absolute paths or home expansion
        if cleaned.startswith("/") or cleaned.startswith("~") or re.match(r"^[A-Za-z]:/", cleaned):
            raise PermissionError("Access denied")

        parts = [p for p in cleaned.split("/") if p not in ("", ".")]
        if not parts:
            raise PermissionError("Access denied")
        if any(p == ".." for p in parts):
            raise PermissionError("Access denied")

        lex_parts = [config.norm_nfc(p) for p in parts]
        if config.is_excluded_parts(lex_parts, private_dirs=self.private_dirs):
            raise PermissionError("Access denied")

        candidate = self.vault_dir.joinpath(*parts)
        try:
            resolved = candidate.resolve()
            resolved_rel = resolved.relative_to(self.vault_dir)
        except (OSError, ValueError) as exc:
            raise PermissionError("Access denied") from exc

        res_parts = [config.norm_nfc(p) for p in resolved_rel.parts]
        if not res_parts or config.is_excluded_parts(res_parts, private_dirs=self.private_dirs):
            raise PermissionError("Access denied")

        if resolved.suffix.lower() != ".md":
            raise PermissionError("Only Markdown (.md) notes can be read")

        if not resolved.exists() or not resolved.is_file():
            raise FileNotFoundError(f"Note not found: {raw}")

        norm_rel = "/".join(res_parts)
        return resolved, norm_rel

    def _is_excluded_rel_path(self, rel_path: str) -> bool:
        parts = [config.norm_nfc(p) for p in rel_path.replace("\\", "/").split("/") if p]
        return config.is_excluded_parts(parts, private_dirs=self.private_dirs)

    def _filter_audit_for_extra_private_dirs(self, report: Dict[str, Any]) -> Dict[str, Any]:
        base_private = config.get_private_dirs(vault_dir=self.vault_dir)
        if self.private_dirs == base_private:
            return report

        def _entry_rel(entry: str) -> str:
            # Formats: "a/b.md", "a/b.md -> [[x]]", "a/b.md (12.3KB)"
            return entry.split(" -> ", 1)[0].split(" (", 1)[0].strip()

        out = dict(report)
        for key in (
            "orphan_nodes",
            "broken_links",
            "oversized_masters",
            "fragmented_files",
            "worklog_order_warnings",
        ):
            items = list(out.get(key) or [])
            out[key] = [it for it in items if not self._is_excluded_rel_path(_entry_rel(str(it)))]

        out["is_healthy"] = (
            len(out.get("orphan_nodes") or []) == 0
            and len(out.get("broken_links") or []) == 0
            and len(out.get("oversized_masters") or []) == 0
            and len(out.get("fragmented_files") or []) == 0
            and len(out.get("worklog_order_warnings") or []) == 0
        )
        return out

    def get_overview(self) -> Dict[str, Any]:
        if not self.db_path.exists() and not self.read_only:
            try:
                search.sync_index(
                    self.vault_dir,
                    self.db_path,
                    force=False,
                    auto_sync_ttl=0.0,
                    private_dirs=self.private_dirs,
                )
            except Exception:
                pass

        stats = search.get_index_stats(
            self.db_path,
            vault_dir=self.vault_dir,
            private_dirs=self.private_dirs,
            read_only=self.read_only,
        )
        audit = self.get_audit()

        health = {
            "status": "100% HEALTHY" if audit.get("is_healthy") else "ACTION REQUIRED",
            "total_files": int(audit.get("total_files", 0)),
            "active_files": int(audit.get("active_files", 0)),
            "archived_files": int(audit.get("archived_files", 0)),
            "orphans": len(audit.get("orphan_nodes") or []),
            "broken_links": len(audit.get("broken_links") or []),
            "oversized": len(audit.get("oversized_masters") or []),
            "fragmented": len(audit.get("fragmented_files") or []),
            "order_issues": len(audit.get("worklog_order_warnings") or []),
        }

        embed = {
            "configured": bool(self.embed_urls),
            "urls": list(self.embed_urls),
            "model": config.get_embed_model(vault_dir=self.vault_dir),
            "prompt_style": config.get_embed_prompt_style(vault_dir=self.vault_dir),
        }

        return {
            "ok": True,
            "app_label": self.app_label,
            "vault_name": self.vault_dir.name,
            "vault_path": str(self.vault_dir),
            "db_path": str(self.db_path),
            "read_only": self.read_only,
            "stats": stats,
            "health": health,
            "embed": embed,
        }

    def get_graph(
        self,
        include_archive: bool = True,
        semantic_bridges: bool = True,
        bridge_min_sim: float = 0.78,
    ) -> Dict[str, Any]:
        return graph.build_vault_graph(
            self.vault_dir,
            self.db_path if self.db_path.exists() else None,
            private_dirs=self.private_dirs,
            include_archive=bool(include_archive),
            include_semantic_bridges=bool(semantic_bridges),
            bridge_min_sim=max(0.0, min(1.0, float(bridge_min_sim))),
        )

    def run_search(
        self,
        query: str,
        *,
        limit: int = 12,
        chunks: bool = True,
        semantic: Optional[bool] = None,
        active_only: bool = False,
        category: str = "",
        category_only: bool = False,
        folder: str = "",
    ) -> Dict[str, Any]:
        if self.read_only and not self.db_path.exists():
            return {
                "ok": True,
                "query": query,
                "count": 0,
                "elapsed_ms": 0.0,
                "sync": {"skipped": True, "readonly": True, "total": 0},
                "mode": "chunks" if chunks else "docs",
                "semantic_status": "disabled" if semantic is False else "no_index",
                "results": [],
                "token_savings": {
                    "full_chars": 0,
                    "returned_chars": 0,
                    "est_full_tokens": 0,
                    "est_returned_tokens": 0,
                    "saved_pct": 0.0,
                },
            }

        res = search.search_vault(
            query,
            vault_dir=self.vault_dir,
            db_path=self.db_path,
            limit=max(1, min(100, int(limit or 12))),
            active_only=bool(active_only),
            folder=str(folder or ""),
            auto_sync_ttl=search.DEFAULT_AUTO_SYNC_TTL if not self.read_only else 1e9,
            source="ui",
            log_query=False,
            semantic=semantic,
            chunks=bool(chunks),
            category=str(category or ""),
            category_only=bool(category_only),
            embed_urls=self._explicit_embed_urls,
            private_dirs=self.private_dirs,
            read_only=self.read_only,
        )

        # Defense in depth against any extra private_dirs
        filtered_results: List[Dict[str, Any]] = []
        for item in res.get("results") or []:
            rp = str(item.get("rel_path") or "")
            if rp and self._is_excluded_rel_path(rp):
                continue
            filtered_results.append(item)
        res["results"] = filtered_results
        res["count"] = len(filtered_results)

        seen_paths: Dict[str, int] = {}
        returned_chars = 0
        for item in filtered_results:
            rp = str(item.get("rel_path") or "")
            returned_chars += len(str(item.get("content") or item.get("snippet") or ""))
            if rp and rp not in seen_paths:
                try:
                    resolved, _ = self._resolve_safe_note_path(rp)
                    seen_paths[rp] = len(resolved.read_text(encoding="utf-8", errors="ignore"))
                except (OSError, PermissionError, FileNotFoundError):
                    seen_paths[rp] = 0

        full_chars = sum(seen_paths.values())
        est_full_tokens = int(round(full_chars / 3.2)) if full_chars > 0 else 0
        est_returned_tokens = int(round(returned_chars / 3.2)) if returned_chars > 0 else 0
        saved_pct = (
            round(max(0.0, (1.0 - returned_chars / full_chars) * 100.0), 1)
            if full_chars > 0
            else 0.0
        )

        res["token_savings"] = {
            "full_chars": full_chars,
            "returned_chars": returned_chars,
            "est_full_tokens": est_full_tokens,
            "est_returned_tokens": est_returned_tokens,
            "saved_pct": saved_pct,
        }
        return res

    def get_note(self, rel_path: str) -> Dict[str, Any]:
        resolved, norm_rel = self._resolve_safe_note_path(rel_path)
        st = resolved.stat()
        raw_text = resolved.read_text(encoding="utf-8", errors="replace")
        parsed = search.parse_frontmatter_and_fields(raw_text, stem=resolved.stem)
        updated = str(parsed.get("updated") or "").strip() or _mtime_date_str(resolved)
        active_state = _extract_active_state_bullets(raw_text, vault_dir=self.vault_dir)

        raw_sections = semantic.chunk_markdown_sections(
            raw_text,
            title=str(parsed.get("title") or ""),
            min_chars=1,
        )
        sections = [
            {
                "heading": s["heading"],
                "line_start": s["line_start"],
                "line_end": s["line_end"],
                "chars": len(s["content"]),
                "preview": _compact_preview(s["content"], 200),
            }
            for s in raw_sections
        ]

        out_map, back_map = self._get_link_index()
        outlinks = list(out_map.get(norm_rel, ()))
        backlinks = list(back_map.get(norm_rel, ()))

        truncated = len(raw_text) > MAX_NOTE_CONTENT_CHARS
        content = raw_text[:MAX_NOTE_CONTENT_CHARS] if truncated else raw_text

        return {
            "ok": True,
            "rel_path": norm_rel,
            "title": str(parsed.get("title") or config.norm_nfc(resolved.stem)),
            "updated": updated,
            "status": str(parsed.get("status") or ""),
            "tags": list(parsed.get("tags") or []),
            "bytes": int(st.st_size),
            "chars": len(raw_text),
            "tier": search.classify_tier(norm_rel, vault_dir=self.vault_dir)[0],
            "active_state": active_state,
            "sections": sections,
            "outlinks": outlinks,
            "backlinks": backlinks,
            "content": content,
            "truncated": truncated,
        }

    def list_worklogs(self) -> Dict[str, Any]:
        wl_root, proj_dir, _ = config.resolve_worklog_subdirs(self.vault_dir)
        items: List[Dict[str, Any]] = []
        if not proj_dir.exists() or not proj_dir.is_dir():
            return {"ok": True, "worklog_dir": str(proj_dir), "worklogs": items}

        for candidate in sorted(proj_dir.glob("*.md")):
            try:
                rel_lex = candidate.relative_to(self.vault_dir).as_posix()
                resolved, norm_rel = self._resolve_safe_note_path(rel_lex)
                st = resolved.stat()
                raw_text = resolved.read_text(encoding="utf-8", errors="replace")
            except (OSError, ValueError, PermissionError, FileNotFoundError):
                continue

            parsed = search.parse_frontmatter_and_fields(raw_text, stem=resolved.stem)
            updated = str(parsed.get("updated") or "").strip() or _mtime_date_str(resolved)
            active_state = _extract_active_state_bullets(raw_text, vault_dir=self.vault_dir)

            _, tail_txt = log_append._split_at_log_top(raw_text)
            matches = list(log_append.ENTRY_SEC_RE.finditer(tail_txt))
            entry_count = len(matches)
            entries: List[Dict[str, str]] = []
            for m in matches[:MAX_WORKLOG_PREVIEW_ENTRIES]:
                block = m.group(0).strip()
                lines = block.splitlines()
                heading_raw = lines[0][4:].strip() if lines and lines[0].startswith("### ") else (lines[0].strip() if lines else "")
                ts_m = _ENTRY_TS_RE.match(heading_raw)
                ts = ts_m.group(1) if ts_m else ""
                body_text = "\n".join(lines[1:]).strip()
                entries.append(
                    {
                        "heading": heading_raw,
                        "timestamp": ts,
                        "preview": _compact_preview(body_text, 240),
                    }
                )

            size_bytes = int(st.st_size)
            items.append(
                {
                    "rel_path": norm_rel,
                    "slug": resolved.stem,
                    "title": str(parsed.get("title") or config.norm_nfc(resolved.stem)),
                    "bytes": size_bytes,
                    "max_bytes": MAX_WORKLOG_BYTES,
                    "entry_count": entry_count,
                    "max_entries": MAX_WORKLOG_ENTRIES,
                    "updated": updated,
                    "active_state": active_state,
                    "entries": entries,
                    "needs_rotation": size_bytes > MAX_WORKLOG_BYTES or entry_count > MAX_WORKLOG_ENTRIES,
                }
            )

        wl_rel = ""
        try:
            wl_rel = wl_root.resolve().relative_to(self.vault_dir).as_posix()
        except ValueError:
            wl_rel = wl_root.name

        return {
            "ok": True,
            "worklog_dir": wl_rel,
            "worklogs": items,
        }

    def demote_worklog(self, project: str, heading_pattern: str) -> Dict[str, Any]:
        if self.read_only:
            raise PermissionError("Server is running in read-only mode")
        proj_clean = str(project or "").strip()
        pat_clean = str(heading_pattern or "").strip()
        if not proj_clean:
            raise ValueError("project is required")
        if not pat_clean:
            raise ValueError("pattern is required")

        wl_root, proj_dir, arch_dir = config.resolve_worklog_subdirs(self.vault_dir)
        try:
            master = log_append.resolve_master(proj_clean, vault_dir=self.vault_dir, worklog_dir=wl_root)
            master = log_append._validate_path_in_vault(master, self.vault_dir, self.private_dirs)
        except ValueError as exc:
            msg = str(exc)
            if "escapes" in msg or "excluded private" in msg:
                raise PermissionError("Access denied") from exc
            raise

        proj_resolved = proj_dir.resolve()
        if master.suffix.lower() != ".md" or master.parent.resolve() != proj_resolved:
            raise PermissionError("Demote target must be a Markdown file inside worklog projects directory")

        today_iso = log_append._now_local().strftime("%Y-%m-%d")
        demoted_count = 0
        with file_lock(log_append._lock_path_for(master)):
            content = master.read_text(encoding="utf-8")
            new_content, demoted_count = log_append.demote_matching_entries(
                content,
                master,
                arch_dir,
                wl_root.name,
                [pat_clean],
                today_iso,
            )
            if demoted_count > 0:
                new_content = log_append.touch_yaml_updated(new_content, today_iso)
                log_append._atomic_write_text(master, new_content)

        search.sync_index(
            self.vault_dir,
            self.db_path,
            force=False,
            auto_sync_ttl=0.0,
            private_dirs=self.private_dirs,
        )
        self._invalidate_link_cache()
        return {
            "ok": True,
            "demoted": demoted_count,
            "project": master.stem,
        }

    def trigger_sync(self, embed: bool = False) -> Dict[str, Any]:
        if self.read_only:
            raise PermissionError("Server is running in read-only mode")
        fts_res = search.sync_index(
            self.vault_dir,
            self.db_path,
            force=False,
            auto_sync_ttl=0.0,
            private_dirs=self.private_dirs,
        )
        embed_res: Optional[Dict[str, Any]] = None
        if embed and self.embed_urls:
            embed_res = semantic.sync_embeddings(
                self.vault_dir,
                self.db_path,
                embed_urls=self.embed_urls,
                private_dirs=self.private_dirs,
            )
        self._invalidate_link_cache()
        return {
            "ok": True,
            "fts": fts_res,
            "embed": embed_res,
        }

    def get_audit(self) -> Dict[str, Any]:
        report = auditor.audit_vault(self.vault_dir, private_dirs=self.private_dirs)
        return self._filter_audit_for_extra_private_dirs(report)

    def get_mcp_configs(self) -> Dict[str, Any]:
        args: List[str] = ["--vault", str(self.vault_dir)]
        default_db = (self.vault_dir / ".local-md-rag" / "index.db").resolve()
        if self.db_path != default_db:
            args.extend(["--db", str(self.db_path)])

        server_entry = {
            "command": "md-rag-mcp",
            "args": args,
        }
        std_config = {"mcpServers": {"local-md-rag": server_entry}}
        cli_cmd = f"claude mcp add local-md-rag -- md-rag-mcp {' '.join(args)}"

        return {
            "ok": True,
            "vault_path": str(self.vault_dir),
            "db_path": str(self.db_path),
            "claude_desktop": std_config,
            "cursor": std_config,
            "windsurf": std_config,
            "claude_code": std_config,
            "antigravity": std_config,
            "cli_claude_code": cli_cmd,
            "clients": {
                "claude_desktop": {
                    "label": "Claude Desktop",
                    "config_path_hint": "~/Library/Application Support/Claude/claude_desktop_config.json (macOS) · %APPDATA%/Claude/claude_desktop_config.json (Windows)",
                    "json": std_config,
                },
                "cursor": {
                    "label": "Cursor",
                    "config_path_hint": "~/.cursor/mcp.json or .cursor/mcp.json",
                    "json": std_config,
                },
                "windsurf": {
                    "label": "Windsurf",
                    "config_path_hint": "~/.codeium/windsurf/mcp_config.json",
                    "json": std_config,
                },
                "claude_code": {
                    "label": "Claude Code",
                    "config_path_hint": f"CLI: {cli_cmd}  (or .mcp.json)",
                    "json": std_config,
                },
                "antigravity": {
                    "label": "Antigravity",
                    "config_path_hint": "~/.gemini/antigravity/mcp_config.json",
                    "json": std_config,
                },
            },
        }

    def test_embed_endpoint(self, url: str = "", model: str = "") -> Dict[str, Any]:
        if self.read_only:
            raise PermissionError("Server is running in read-only mode")
        target_raw = str(url or "").strip() or (self.embed_urls[0] if self.embed_urls else "")
        if not target_raw:
            return {"ok": False, "url": "", "error": "No embedding URL configured"}

        normalized_url = config.normalize_embed_endpoint(target_raw)
        if not normalized_url:
            return {
                "ok": False,
                "url": target_raw,
                "error": "Invalid embedding URL (only http/https allowed)",
            }

        if config.is_disallowed_embed_url(normalized_url):
            return {
                "ok": False,
                "url": target_raw,
                "error": "Embedding URL targets a disallowed metadata/link-local address",
            }

        eff_model = str(model or "").strip() or config.get_embed_model(vault_dir=self.vault_dir)
        trusted = config.get_trusted_embed_origins(
            self._explicit_embed_urls if self._explicit_embed_urls is not None else None
        )
        eff_key = (
            config.get_embed_api_key()
            if config.should_send_embed_api_key(normalized_url, trusted_origins=trusted)
            else ""
        )
        t0 = time.perf_counter()
        try:
            vecs = semantic._post_embeddings(
                normalized_url,
                "health check",
                timeout_s=3.0,
                model=eff_model,
                api_key=eff_key,
            )
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": True,
                "url": normalized_url,
                "dim": len(vecs[0]) if vecs else 0,
                "latency_ms": latency_ms,
                "model": eff_model,
            }
        except Exception as exc:
            return {
                "ok": False,
                "url": normalized_url,
                "error": str(exc),
            }


def _resolve_static_asset(ui_dir: Path, name: str) -> Optional[Path]:
    if not name or "/" in name or "\\" in name or ".." in name or "\x00" in name or name.startswith("."):
        return None
    suffix = Path(name).suffix.lower()
    if name not in ALLOWED_ASSET_NAMES and suffix not in ALLOWED_ASSET_EXTS:
        return None
    try:
        ui_root = ui_dir.resolve()
        candidate = (ui_root / name).resolve()
        candidate.relative_to(ui_root)
    except (OSError, ValueError):
        return None
    if not candidate.is_file():
        return None
    return candidate


class _IpRateLimiter:
    """Thread-safe per-IP token bucket with bounded memory."""

    MAX_ENTRIES = 1024

    def __init__(self, per_min: Optional[int] = 300, burst: Optional[int] = 80) -> None:
        self.per_min = int(per_min or 0)
        self.burst = int(burst or 0) or max(1, self.per_min)
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, Tuple[float, float]] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.per_min > 0

    def check(self, ip: str) -> Tuple[bool, float]:
        """Return (allowed, retry_after_seconds)."""
        if not self.enabled:
            return True, 0.0
        rate = self.per_min / 60.0
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.pop(ip, (float(self.burst), now))
            tokens = min(float(self.burst), tokens + (now - last) * rate)
            allowed = tokens >= 1.0
            retry = 0.0
            if allowed:
                tokens -= 1.0
            else:
                retry = (1.0 - tokens) / rate
            self._buckets[ip] = (tokens, now)
            while len(self._buckets) > self.MAX_ENTRIES:
                self._buckets.popitem(last=False)
        return allowed, retry


class _ObservatoryHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        backend: VaultUIBackend,
        ui_dir: Path,
        max_concurrent_requests: Optional[int] = 32,
        rate_limit_per_min: Optional[int] = 300,
        rate_limit_burst: Optional[int] = 80,
    ) -> None:
        self.backend = backend
        self.ui_dir = Path(ui_dir)
        self.max_concurrent_requests = (
            32 if max_concurrent_requests is None else int(max_concurrent_requests)
        )
        self._conc_sem: Optional[threading.BoundedSemaphore] = (
            threading.BoundedSemaphore(self.max_concurrent_requests)
            if self.max_concurrent_requests > 0
            else None
        )
        self.rate_limiter = _IpRateLimiter(rate_limit_per_min, rate_limit_burst)
        super().__init__(server_address, handler_cls)


class _ObservatoryRequestHandler(BaseHTTPRequestHandler):
    server: _ObservatoryHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep stdout/stderr clean during normal operation and test runs.
        return

    def _add_security_headers(self, *, is_api: bool = False) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        if is_api:
            self.send_header("Cache-Control", "no-store")

    def _send_json(
        self,
        payload: Dict[str, Any],
        status: int = HTTPStatus.OK,
        *,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._add_security_headers(is_api=True)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _check_api_auth(self) -> bool:
        expected = self.server.backend.auth_token
        if not expected:
            return True
        expected_bytes = expected.encode("utf-8")

        auth_hdr = self.headers.get("Authorization", "").strip()
        if auth_hdr[:7].lower() == "bearer ":
            bearer_cand = auth_hdr[7:].strip()
            if bearer_cand and hmac.compare_digest(bearer_cand.encode("utf-8"), expected_bytes):
                return True

        token_hdr = self.headers.get("X-MD-RAG-Token", "").strip()
        if token_hdr and hmac.compare_digest(token_hdr.encode("utf-8"), expected_bytes):
            return True

        self._send_json(
            {"ok": False, "error": "Unauthorized: valid Bearer or X-MD-RAG-Token required"},
            status=HTTPStatus.UNAUTHORIZED,
            extra_headers={"WWW-Authenticate": "Bearer"},
        )
        return False

    def _send_file(self, fpath: Path, content_type: str) -> None:
        data = fpath.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._add_security_headers(is_api=False)
        self.end_headers()
        self.wfile.write(data)

    def _check_host_header(self) -> bool:
        bind_host = str(self.server.server_address[0] or "").strip().lower()
        if bind_host not in ALLOWED_LOCAL_ORIGINS:
            return True
        hostname = _parse_host_header(self.headers.get("Host", ""))
        if not hostname or hostname not in ALLOWED_LOCAL_ORIGINS:
            self._send_json(
                {"ok": False, "error": "Forbidden Host header"},
                status=HTTPStatus.FORBIDDEN,
            )
            return False
        return True

    def _check_post_security(self) -> bool:
        if self.headers.get("X-MD-RAG-UI") != "1":
            self._send_json(
                {"ok": False, "error": "Missing or invalid X-MD-RAG-UI header"},
                status=HTTPStatus.FORBIDDEN,
            )
            return False
        origin = self.headers.get("Origin")
        if origin:
            parsed = urlsplit(origin.strip())
            hostname = (parsed.hostname or "").lower()
            if hostname not in ALLOWED_LOCAL_ORIGINS:
                self._send_json(
                    {"ok": False, "error": "Forbidden Origin"},
                    status=HTTPStatus.FORBIDDEN,
                )
                return False
        return True

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        raw_len = self.headers.get("Content-Length", "0").strip()
        try:
            content_length = int(raw_len) if raw_len else 0
        except ValueError:
            self._send_json({"ok": False, "error": "Invalid Content-Length"}, status=HTTPStatus.BAD_REQUEST)
            return None
        if content_length < 0:
            self._send_json({"ok": False, "error": "Invalid Content-Length"}, status=HTTPStatus.BAD_REQUEST)
            return None
        if content_length > MAX_POST_BODY_BYTES:
            self._send_json(
                {"ok": False, "error": "Request body exceeds 128 KB limit"},
                status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            )
            return None
        if content_length == 0:
            return {}
        raw = self.rfile.read(content_length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json({"ok": False, "error": "Invalid JSON body"}, status=HTTPStatus.BAD_REQUEST)
            return None
        if not isinstance(parsed, dict):
            self._send_json({"ok": False, "error": "JSON body must be an object"}, status=HTTPStatus.BAD_REQUEST)
            return None
        return parsed

    def _guarded(self, impl: Any) -> None:
        ok, retry = self.server.rate_limiter.check(str(self.client_address[0]))
        if not ok:
            self.close_connection = True
            self._send_json(
                {"ok": False, "error": "Too many requests"},
                status=HTTPStatus.TOO_MANY_REQUESTS,
                extra_headers={"Retry-After": str(max(1, int(retry + 0.999))), "Connection": "close"},
            )
            return
        sem = self.server._conc_sem
        if sem is not None and not sem.acquire(blocking=False):
            self.close_connection = True
            self._send_json(
                {"ok": False, "error": "Server busy"},
                status=HTTPStatus.SERVICE_UNAVAILABLE,
                extra_headers={"Retry-After": "1", "Connection": "close"},
            )
            return
        try:
            impl()
        finally:
            if sem is not None:
                sem.release()

    def do_GET(self) -> None:  # noqa: N802
        self._guarded(self._handle_get)

    def do_POST(self) -> None:  # noqa: N802
        self._guarded(self._handle_post)

    def _handle_get(self) -> None:
        if not self._check_host_header():
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query, keep_blank_values=True)

        def _q(name: str, default: str = "") -> str:
            vals = qs.get(name)
            return vals[0] if vals else default

        backend = self.server.backend

        if path == "/" or path == "/index.html":
            index_file = _resolve_static_asset(self.server.ui_dir, "index.html")
            if index_file is None:
                self._send_json({"ok": False, "error": "index.html not found"}, status=HTTPStatus.NOT_FOUND)
                return
            self._send_file(index_file, "text/html; charset=utf-8")
            return

        if path.startswith("/assets/"):
            asset_name = path[len("/assets/") :]
            asset_file = _resolve_static_asset(self.server.ui_dir, asset_name)
            if asset_file is None:
                self._send_json({"ok": False, "error": "Asset not found"}, status=HTTPStatus.NOT_FOUND)
                return
            ctype = _CONTENT_TYPES.get(asset_file.suffix.lower(), "application/octet-stream")
            self._send_file(asset_file, ctype)
            return

        if path.startswith("/api/") and not self._check_api_auth():
            return

        try:
            if path == "/api/overview":
                self._send_json(backend.get_overview())
                return
            if path == "/api/graph":
                res = backend.get_graph(
                    include_archive=_parse_bool(_q("include_archive"), True),
                    semantic_bridges=_parse_bool(_q("semantic_bridges"), True),
                    bridge_min_sim=_parse_float(_q("bridge_min_sim"), 0.78, minimum=0.0, maximum=1.0),
                )
                self._send_json(res)
                return
            if path == "/api/search":
                res = backend.run_search(
                    _q("q"),
                    limit=_parse_int(_q("limit"), 12, minimum=1, maximum=100),
                    chunks=_parse_bool(_q("chunks"), True),
                    semantic=_parse_optional_bool(_q("semantic")),
                    active_only=_parse_bool(_q("active_only"), False),
                    category=_q("category"),
                    category_only=_parse_bool(_q("category_only"), False),
                    folder=_q("folder"),
                )
                self._send_json(res)
                return
            if path == "/api/note":
                res = backend.get_note(_q("path"))
                self._send_json(res)
                return
            if path == "/api/worklogs":
                self._send_json(backend.list_worklogs())
                return
            if path == "/api/audit":
                self._send_json(backend.get_audit())
                return
            if path == "/api/mcp-config":
                self._send_json(backend.get_mcp_configs())
                return
        except PermissionError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.FORBIDDEN)
            return
        except FileNotFoundError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            return
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:
            print(f"[md-rag-ui] Internal server error: {exc}", file=sys.stderr)
            self._send_json(
                {"ok": False, "error": "Internal server error"},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self._send_json({"ok": False, "error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def _handle_post(self) -> None:
        if not self._check_host_header():
            return

        parsed = urlsplit(self.path)
        path = parsed.path
        if path.startswith("/api/") and not self._check_api_auth():
            return
        if not self._check_post_security():
            return

        body = self._read_json_body()
        if body is None:
            return

        backend = self.server.backend
        try:
            if path == "/api/sync":
                embed_flag = bool(body.get("embed", False))
                self._send_json(backend.trigger_sync(embed=embed_flag))
                return
            if path == "/api/worklogs/demote":
                project = str(body.get("project") or "")
                pattern = str(body.get("pattern") or "")
                self._send_json(backend.demote_worklog(project, pattern))
                return
            if path == "/api/test-embed":
                url = str(body.get("url") or "")
                model = str(body.get("model") or "")
                self._send_json(backend.test_embed_endpoint(url=url, model=model))
                return
        except PermissionError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.FORBIDDEN)
            return
        except FileNotFoundError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            return
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        except Exception as exc:
            print(f"[md-rag-ui] Internal server error: {exc}", file=sys.stderr)
            self._send_json(
                {"ok": False, "error": "Internal server error"},
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self._send_json({"ok": False, "error": "Not found"}, status=HTTPStatus.NOT_FOUND)


def create_server(
    backend: VaultUIBackend,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    ui_dir: Optional[Path] = None,
    max_concurrent_requests: Optional[int] = 32,
    rate_limit_per_min: Optional[int] = 300,
    rate_limit_burst: Optional[int] = 80,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer for the local-md-rag Observatory UI."""
    resolved_ui = Path(ui_dir) if ui_dir is not None else UI_ASSETS_DIR
    return _ObservatoryHTTPServer(
        (host, int(port)),
        _ObservatoryRequestHandler,
        backend=backend,
        ui_dir=resolved_ui,
        max_concurrent_requests=max_concurrent_requests,
        rate_limit_per_min=rate_limit_per_min,
        rate_limit_burst=rate_limit_burst,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="local-md-rag Local Observatory Web UI")
    parser.add_argument("--vault", default="", help="Override vault directory path")
    parser.add_argument("--db", default="", help="Override SQLite DB path")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765, 0=ephemeral)")
    open_grp = parser.add_mutually_exclusive_group()
    open_grp.add_argument("--open", action="store_true", help="Open UI URL in default browser")
    open_grp.add_argument("--no-open", action="store_true", help="Do not open browser automatically")
    parser.add_argument(
        "--private-dir",
        action="append",
        default=[],
        help="Additional private directory name to exclude (repeatable)",
    )
    parser.add_argument("--read-only", action="store_true", help="Disable mutating POST endpoints")
    parser.add_argument(
        "--token",
        default=os.environ.get("MD_RAG_UI_TOKEN", "").strip() or None,
        help="Optional auth token required for all /api/* requests via Bearer or X-MD-RAG-Token (env: MD_RAG_UI_TOKEN)",
    )
    parser.add_argument("--app-label", default="local-md-rag", help="UI header label")
    args = parser.parse_args(argv)

    auth_token = (args.token or "").strip() or None
    bind_host_norm = str(args.host or "").strip().lower().strip("[]")
    if bind_host_norm not in ALLOWED_LOCAL_ORIGINS and not auth_token:
        print(
            f"WARNING: Binding to non-loopback host '{args.host}' without --token / MD_RAG_UI_TOKEN. "
            "Recommend enabling --token and/or --read-only to protect your vault API.",
            file=sys.stderr,
        )
        sys.stderr.flush()

    vault_dir = config.resolve_vault_dir(args.vault or None)
    db_path = config.resolve_db_path(vault_dir, args.db or None)
    backend = VaultUIBackend(
        vault_dir,
        db_path,
        private_dirs=args.private_dir or None,
        read_only=args.read_only,
        app_label=args.app_label,
        auth_token=auth_token,
    )

    server = create_server(backend, host=args.host, port=args.port)
    actual_host, actual_port = server.server_address[:2]
    display_host = f"[{actual_host!s}]" if ":" in str(actual_host) else str(actual_host)
    if display_host == "0.0.0.0":
        display_host = "127.0.0.1"
    url = f"http://{display_host}:{actual_port}"

    mode_str = "READ-ONLY" if args.read_only else "READ-WRITE"
    print("=" * 60)
    print(f" {args.app_label} Observatory UI ({mode_str})")
    print(f" URL   : {url}")
    print(f" Vault : {backend.vault_dir}")
    print(f" DB    : {backend.db_path}")
    print("=" * 60)
    sys.stdout.flush()

    if args.open and not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
