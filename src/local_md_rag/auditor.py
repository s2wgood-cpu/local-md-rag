"""Read-only vault health auditor (zero external deps, zero network calls)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from . import config

RAW_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}.*\.md$")
DEFAULT_OVERSIZED_MASTER_BYTES = 50 * 1024
DEFAULT_WORKLOG_ROTATE_ENTRIES = 8
DEFAULT_WORKLOG_ROTATE_BYTES = 18 * 1024

DEFAULT_ARCHIVE_MARKERS: frozenset[str] = frozenset(
    config.LOCALE_PRESETS["default"]["archive_dir_markers"]
) | frozenset({".archive"})
ARCHIVE_DIR_NAMES: frozenset[str] = DEFAULT_ARCHIVE_MARKERS
INDEX_STEMS: frozenset[str] = frozenset(
    config.LOCALE_PRESETS["default"]["index_stems"]
)
LINK_PATTERN = re.compile(r"\[\[(.*?)\]\]")
FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
TS_RE = re.compile(r"^### (\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2})?)", re.MULTILINE)
MEDIA_EXTS: Tuple[str, ...] = (
    ".png",
    ".jpg",
    ".jpeg",
    ".pdf",
    ".mp4",
    ".mp3",
    ".canvas",
    ".xlsx",
    ".webp",
    ".gif",
    ".svg",
)


def normalize_note_key(name: str) -> str:
    """Unicode NFC normalize and strip only a trailing ``.md`` extension."""
    s = config.norm_nfc(name.strip())
    if s.lower().endswith(".md"):
        s = s[:-3]
    return s


def _archive_markers_for_conventions(conventions: Dict[str, Any]) -> frozenset[str]:
    markers: Set[str] = {".archive"}
    for key in ("archive_dir_markers", "standard_archive_markers"):
        for item in conventions.get(key, ()):
            nfc = config.norm_nfc(str(item))
            markers.add(nfc)
            markers.add(nfc.lower())
    arch_sub = config.norm_nfc(str(conventions.get("archive_subpath", "")))
    if arch_sub:
        markers.add(arch_sub)
        markers.add(arch_sub.lower())
    return frozenset(markers)


def _is_archive_parts(
    parts: Sequence[str],
    archive_dir_names: Optional[frozenset[str]] = None,
) -> bool:
    markers = archive_dir_names if archive_dir_names is not None else DEFAULT_ARCHIVE_MARKERS
    for part in parts[:-1]:
        nfc = config.norm_nfc(part)
        low = nfc.lower()
        if nfc in markers or low in markers or low.startswith(".archive"):
            return True
    return False


def _walk_non_private_markdown(root_resolved: Path, private_dirs: frozenset[str]) -> List[Path]:
    """Walk vault markdown strictly excluding private directories (case-insensitive, lexical & symlink)."""
    files: List[Path] = []
    seen_resolved: Set[Path] = set()
    private_folded = {config.norm_nfc(p).casefold() for p in private_dirs}
    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dirnames[:] = [d for d in dirnames if config.norm_nfc(d).casefold() not in private_folded]
        for fname in filenames:
            if not fname.lower().endswith(".md"):
                continue
            if config.norm_nfc(fname).casefold() in private_folded:
                continue
            fpath = Path(dirpath) / fname
            try:
                if fpath.is_symlink():
                    resolved = fpath.resolve()
                    rel_parts = [config.norm_nfc(p) for p in resolved.relative_to(root_resolved).parts]
                else:
                    resolved = fpath
                    rel_parts = [config.norm_nfc(p) for p in fpath.relative_to(root_resolved).parts]
                lex_parts = [config.norm_nfc(p) for p in fpath.relative_to(root_resolved).parts]
            except (OSError, ValueError):
                continue
            if not rel_parts:
                continue
            if config.is_excluded_parts(rel_parts, private_dirs=private_dirs):
                continue
            if config.is_excluded_parts(lex_parts, private_dirs=private_dirs):
                continue
            if resolved.is_file() and resolved not in seen_resolved:
                seen_resolved.add(resolved)
                files.append(resolved)
    return sorted(files)


def _parse_worklog_stamp(stamp: str) -> Optional[Tuple[int, int, int, int, int, int]]:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:\s+(\d{2}):(\d{2}))?$", stamp.strip())
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if m.group(4) is not None and m.group(5) is not None:
        return (y, mo, d, 1, int(m.group(4)), int(m.group(5)))
    return (y, mo, d, 0, 0, 0)


def _is_out_of_order(prev_stamp: str, next_stamp: str) -> bool:
    p = _parse_worklog_stamp(prev_stamp)
    n = _parse_worklog_stamp(next_stamp)
    if p is None or n is None:
        return prev_stamp < next_stamp
    if p[:3] != n[:3]:
        return p[:3] < n[:3]
    if p[3] == 1 and n[3] == 1:
        return (p[4], p[5]) < (n[4], n[5])
    return False


def audit_vault(
    vault_dir: Optional[Path] = None,
    *,
    worklog_dir: Optional[Path] = None,
    private_dirs: Optional[frozenset[str]] = None,
    oversized_bytes: int = DEFAULT_OVERSIZED_MASTER_BYTES,
    max_active_entries: int = DEFAULT_WORKLOG_ROTATE_ENTRIES,
    max_active_bytes: int = DEFAULT_WORKLOG_ROTATE_BYTES,
) -> Dict[str, object]:
    """Perform a strictly read-only hygiene audit of the Markdown vault."""
    resolved_vault = config.resolve_vault_dir(vault_dir)
    if not resolved_vault.exists() or not resolved_vault.is_dir():
        return {
            "ok": False,
            "is_healthy": False,
            "error": f"Vault path not found: {resolved_vault}",
        }

    root_resolved = resolved_vault.resolve()
    base_private = config.get_private_dirs(vault_dir=root_resolved)
    if private_dirs:
        resolved_private = frozenset(
            set(base_private) | {config.norm_nfc(p) for p in private_dirs if str(p).strip()}
        )
    else:
        resolved_private = base_private
    conventions = config.get_vault_conventions(root_resolved)
    archive_dir_names = _archive_markers_for_conventions(conventions)
    index_stems = frozenset(
        config.norm_nfc(str(s)).lower() for s in conventions.get("index_stems", ())
    )
    wl_root, proj_dir, _ = config.resolve_worklog_subdirs(root_resolved, worklog_dir)

    all_md_files = _walk_non_private_markdown(root_resolved, resolved_private)
    active_files = [
        p
        for p in all_md_files
        if not _is_archive_parts(p.relative_to(root_resolved).parts, archive_dir_names)
    ]

    rel_map: Dict[str, Path] = {}
    stem_map: Dict[str, List[Path]] = defaultdict(list)
    all_existing_rel: Set[str] = set()
    all_existing_stems: Set[str] = set()

    for p in all_md_files:
        rel_str = str(p.relative_to(root_resolved)).replace("\\", "/")
        rel_key = normalize_note_key(rel_str).casefold()
        all_existing_rel.add(rel_key)
        all_existing_stems.add(normalize_note_key(p.stem).casefold())

    for ap in active_files:
        rel_str = str(ap.relative_to(root_resolved)).replace("\\", "/")
        rel_map[normalize_note_key(rel_str).casefold()] = ap
        stem_map[normalize_note_key(ap.stem).casefold()].append(ap)

    incoming_links: Dict[Path, Set[Path]] = {p: set() for p in active_files}
    outgoing_links: Dict[Path, Set[Path]] = {p: set() for p in active_files}
    broken_links: List[str] = []
    oversized_masters: List[str] = []

    for p in all_md_files:
        try:
            raw_txt = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        is_active = p in incoming_links
        scan_txt = FENCED_CODE_RE.sub("", raw_txt)
        scan_txt = INLINE_CODE_RE.sub("", scan_txt)
        rel_p = str(p.relative_to(root_resolved)).replace("\\", "/")

        for match in LINK_PATTERN.findall(scan_txt):
            raw_target = match.replace("\\|", "|").split("|", 1)[0].split("#", 1)[0].strip().replace("\\", "/")
            if not raw_target or raw_target.startswith(("http://", "https://")):
                continue
            if raw_target.lower().endswith(MEDIA_EXTS):
                continue
            tkey = normalize_note_key(raw_target).casefold()
            if not tkey:
                continue

            # Track incoming/outgoing for orphan checks
            target_resolved_list: List[Path] = []
            if tkey in rel_map:
                target_resolved_list = [rel_map[tkey]]
            else:
                base_key = normalize_note_key(raw_target.rsplit("/", 1)[-1]).casefold()
                target_resolved_list = stem_map.get(base_key, [])

            for tp in target_resolved_list:
                if tp != p:
                    incoming_links[tp].add(p)
                    if is_active:
                        outgoing_links[p].add(tp)

            # Broken wikilink detection on active files
            if is_active:
                if "/" in raw_target:
                    if tkey not in all_existing_rel:
                        broken_links.append(f"{rel_p} -> [[{raw_target}]]")
                else:
                    if tkey not in all_existing_stems:
                        broken_links.append(f"{rel_p} -> [[{raw_target}]]")

        if is_active:
            st_size = p.stat().st_size
            if st_size > oversized_bytes:
                oversized_masters.append(f"{rel_p} ({st_size / 1024:.1f}KB)")

    # 1. Orphan notes (no incoming and no outgoing links; ignore MOC and index docs)
    orphan_nodes: List[str] = []
    for ap in active_files:
        rel_ap = ap.relative_to(root_resolved)
        parts_low = {part.lower() for part in rel_ap.parts}
        stem_low = normalize_note_key(ap.stem).lower()
        if "moc" in parts_low or stem_low in index_stems:
            continue
        if len(incoming_links[ap]) == 0 and len(outgoing_links[ap]) == 0:
            orphan_nodes.append(str(rel_ap).replace("\\", "/"))

    # 2. Worklog root fragmentation (YYYY-MM-DD*.md directly in work-logs/ root)
    fragmented_files: List[str] = []
    if wl_root.exists() and wl_root.is_dir():
        for item in sorted(wl_root.iterdir()):
            if not item.is_file() or item.suffix.lower() != ".md":
                continue
            name_nfc = config.norm_nfc(item.name)
            if RAW_DATE_PATTERN.match(name_nfc):
                fragmented_files.append(str(item.relative_to(root_resolved)).replace("\\", "/"))

    # 3. Worklog Newest-First chronological order & structure under <!-- LOG_TOP -->
    worklog_order_warnings: List[str] = []
    if proj_dir.exists() and proj_dir.is_dir():
        for item in sorted(proj_dir.glob("*.md")):
            if not item.is_file():
                continue
            rel_item = str(item.relative_to(root_resolved)).replace("\\", "/")
            st_size = item.stat().st_size
            ptxt = item.read_text(encoding="utf-8", errors="ignore")
            issues: List[str] = []
            log_top_m = re.search(r"^<!-- LOG_TOP -->[ \t]*$", ptxt, re.MULTILINE)
            tail_txt = ptxt[log_top_m.end() :] if log_top_m else ptxt
            tail_no_fence = FENCED_CODE_RE.sub("", tail_txt)
            entry_cnt = len(re.findall(r"^### ", tail_no_fence, re.MULTILINE))
            if entry_cnt > max_active_entries:
                issues.append(f"exceeds {max_active_entries} active entries ({entry_cnt})")
            if st_size > max_active_bytes and entry_cnt > 1:
                issues.append(f"exceeds {max_active_bytes // 1024}KB ({st_size / 1024:.1f}KB)")
            stamps = TS_RE.findall(tail_no_fence)
            for a, b in zip(stamps, stamps[1:]):
                if _is_out_of_order(a, b):
                    issues.append(f"out of newest-first order ({a} < {b})")
                    break
            if issues:
                worklog_order_warnings.append(f"{rel_item} ({', '.join(issues)})")

    is_healthy = (
        len(orphan_nodes) == 0
        and len(broken_links) == 0
        and len(oversized_masters) == 0
        and len(fragmented_files) == 0
        and len(worklog_order_warnings) == 0
    )

    return {
        "ok": True,
        "timestamp": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        "vault_dir": str(root_resolved),
        "total_files": len(all_md_files),
        "active_files": len(active_files),
        "archived_files": len(all_md_files) - len(active_files),
        "orphan_nodes": sorted(orphan_nodes),
        "broken_links": sorted(broken_links),
        "oversized_masters": sorted(oversized_masters),
        "fragmented_files": sorted(fragmented_files),
        "worklog_order_warnings": sorted(worklog_order_warnings),
        "is_healthy": is_healthy,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Markdown vault health auditor")
    parser.add_argument("--vault", default="", help="Override vault directory path")
    parser.add_argument("--worklog-dir", default="", help="Override worklog directory inside vault")
    parser.add_argument("--oversized-bytes", type=int, default=DEFAULT_OVERSIZED_MASTER_BYTES)
    parser.add_argument("--max-active-entries", type=int, default=DEFAULT_WORKLOG_ROTATE_ENTRIES)
    parser.add_argument("--max-active-bytes", type=int, default=DEFAULT_WORKLOG_ROTATE_BYTES)
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output JSON")
    args = parser.parse_args(argv)

    vault_dir = config.resolve_vault_dir(args.vault or None)
    wl_dir = config.resolve_worklog_dir(vault_dir, args.worklog_dir or None) if args.worklog_dir else None
    result = audit_vault(
        vault_dir,
        worklog_dir=wl_dir,
        oversized_bytes=args.oversized_bytes,
        max_active_entries=args.max_active_entries,
        max_active_bytes=args.max_active_bytes,
    )

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("is_healthy") else 1

    if not result.get("ok"):
        print(f"[ERROR] {result.get('error')}", file=sys.stderr)
        return 1

    print("=" * 60)
    print(f" local-md-rag Vault Audit Report - {result.get('timestamp')}")
    print("=" * 60)
    print(f"Total Markdown Files : {result.get('total_files')}")
    print(f"Active Files         : {result.get('active_files')}")
    print(f"Archived Files       : {result.get('archived_files')}")
    print(f"Orphan Nodes         : {len(result.get('orphan_nodes', []))}")  # type: ignore[arg-type]
    print(f"Broken Wikilinks     : {len(result.get('broken_links', []))}")  # type: ignore[arg-type]
    print(f"Oversized Masters    : {len(result.get('oversized_masters', []))}")  # type: ignore[arg-type]
    print(f"Fragmented Worklogs  : {len(result.get('fragmented_files', []))}")  # type: ignore[arg-type]
    print(f"Worklog Order Issues : {len(result.get('worklog_order_warnings', []))}")  # type: ignore[arg-type]
    print(f"Health Status        : {'100% HEALTHY' if result.get('is_healthy') else 'ACTION REQUIRED'}")
    print("=" * 60)

    for key, label in (
        ("orphan_nodes", "Orphan Nodes"),
        ("broken_links", "Broken Wikilinks"),
        ("oversized_masters", "Oversized Masters"),
        ("fragmented_files", "Fragmented Worklogs"),
        ("worklog_order_warnings", "Worklog Order / Rotation Issues"),
    ):
        items = result.get(key) or []
        if items:
            print(f"\n[{label}]")
            for entry in items:  # type: ignore[attr-defined]
                print(f" - {entry}")

    return 0 if result.get("is_healthy") else 1


if __name__ == "__main__":
    sys.exit(main())
