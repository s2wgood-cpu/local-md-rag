"""Cross-platform lock-safe 2-Tier Auto-Rotating Worklog CLI."""

from __future__ import annotations

import argparse
import functools
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Sequence, Tuple

from . import config
from .locking import file_lock

LOG_TOP_MARKER = "<!-- LOG_TOP -->"
ARCHIVE_TOP_MARKER = "<!-- ARCHIVE_TOP -->"
MONTHLY_LINKS_PREFIX = "> **Monthly Archives**:"

DEFAULT_MAX_BODY_CHARS = 1200
DEFAULT_MAX_BODY_LINES = 18
DEFAULT_MAX_ACTIVE_ENTRIES = 8
DEFAULT_MAX_ACTIVE_ROTATE_BYTES = 18 * 1024
DEFAULT_STATE_WARN_MAX_BULLETS = 10
DEFAULT_STATE_WARN_MAX_BYTES = 3584

DEFAULT_MAX_ARCHIVE_BYTES = 80 * 1024
DEFAULT_MAX_ARCHIVE_ENTRIES = 50
DEFAULT_TARGET_ARCHIVE_BYTES = 65 * 1024
DEFAULT_TARGET_ARCHIVE_ENTRIES = 40
MIN_ARCHIVE_KEEP_ENTRIES = 5

ENTRY_SEC_RE = re.compile(
    r"^### .*?(?=\n### |\n+(?:---\s*\n+)+\s*> (?:🔗|\*\*Parent\*\*|\*\*Monthly)|\n+\s*> (?:🔗|\*\*Parent\*\*|\*\*Monthly)|\Z)",
    re.DOTALL | re.MULTILINE,
)

@functools.lru_cache(maxsize=16)
def _build_active_state_patterns(headings: Tuple[str, ...]) -> Tuple[re.Pattern[str], re.Pattern[str]]:
    """Compile (section_re, update_re) matching the given Active State heading labels."""
    cleaned = [re.escape(h) for h in headings if h]
    if not cleaned:
        cleaned = [re.escape(h) for h in config.LOCALE_PRESETS["default"]["active_state_headings"]]
    alt = "|".join(cleaned)
    section_re = re.compile(
        rf"(^## (?:{alt})[^\n]*\n)(.*?)(?=^---[ \t]*$|^<!-- LOG_TOP -->[ \t]*$|^### |\Z)",
        re.DOTALL | re.MULTILINE,
    )
    update_re = re.compile(
        rf"(^## (?:{alt})[^\n]*\n)(.*?)(?=\n---|\n<!-- LOG_TOP -->[ \t]*$|\n### |\Z)",
        re.DOTALL | re.MULTILINE,
    )
    return section_re, update_re


STATE_SECTION_RE, STATE_UPDATE_RE = _build_active_state_patterns(
    config.LOCALE_PRESETS["default"]["active_state_headings"]
)


def _now_local() -> datetime:
    return datetime.now().astimezone()


def _lock_path_for(target: Path) -> Path:
    return target.parent / f".{target.name}.lock"


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text with LF-only line endings (temp file + fsync + replace)."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_name = f.name
            f.write(normalized)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, str(path))
        tmp_name = None
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _validate_path_in_vault(
    path: Path,
    vault_dir: Path,
    private_dirs: Collection[str],
) -> Path:
    """Ensure path resolves strictly inside vault_dir and outside excluded private_dirs."""
    vault_root = vault_dir.resolve()
    expanded = path.expanduser()
    resolved = expanded.resolve()
    try:
        rel_resolved = resolved.relative_to(vault_root)
    except ValueError as exc:
        raise ValueError(f"Target path escapes vault boundary: {path}") from exc

    rel_parts = [config.norm_nfc(p) for p in rel_resolved.parts]
    if config.is_excluded_parts(rel_parts, private_dirs=private_dirs):
        raise ValueError(f"Target path is inside excluded private directory: {path}")

    lex_path = Path(os.path.abspath(str(expanded)))
    for base in (vault_root, Path(os.path.abspath(str(vault_dir.expanduser())))):
        try:
            lex_rel = lex_path.relative_to(base)
        except ValueError:
            continue
        lex_parts = [config.norm_nfc(p) for p in lex_rel.parts]
        if config.is_excluded_parts(lex_parts, private_dirs=private_dirs):
            raise ValueError(f"Target path is inside excluded private directory: {path}")
        break

    return resolved


def _reject_unsafe_slug(slug: str) -> None:
    if not slug or not slug.strip():
        raise ValueError("Project slug must not be empty.")
    if (
        "/" in slug
        or "\\" in slug
        or ".." in slug
        or (os.altsep and os.altsep in slug)
        or slug.strip().startswith("~")
    ):
        raise ValueError(f"Invalid project slug (path separators or '..' not allowed): {slug}")


def strip_links_for_char_count(text: str) -> str:
    """Exclude Markdown URLs, wiki-link paths, and bare URLs when counting pure chars."""
    s = re.sub(
        r"\[([^\]]*)\]\((?:https?://|file://|mailto:|/(?:Users|home|var|tmp|opt|etc)/)[^)]+\)",
        r"\1",
        text,
    )
    s = re.sub(r"\[\[[^\]|]+\|([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"\[\[(?:[^\]/]+/)*([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"(?:https?://|file://)\S+", "", s)
    return s.strip()


def count_pure_body_chars(text: str) -> int:
    return len(strip_links_for_char_count(text))


def _sanitize_project_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.lower().endswith(".md"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^0-9A-Za-z가-힣._-]+", "-", cleaned).strip("._-")
    return cleaned or "project"


def init_project_log(
    project: str,
    *,
    vault_dir: Optional[Path] = None,
    worklog_dir: Optional[Path] = None,
    title: Optional[str] = None,
) -> Path:
    """Bootstrap a new project master worklog with frontmatter, Active State, and LOG_TOP."""
    _reject_unsafe_slug(project)
    resolved_vault = config.resolve_vault_dir(vault_dir)
    private_dirs = config.get_private_dirs(vault_dir=resolved_vault)
    wl_root, proj_dir, arch_dir = config.resolve_worklog_subdirs(resolved_vault, worklog_dir)
    slug = _sanitize_project_name(project)
    _reject_unsafe_slug(slug)
    master = _validate_path_in_vault(proj_dir / f"{slug}.md", resolved_vault, private_dirs)
    master.parent.mkdir(parents=True, exist_ok=True)
    lock_path = _lock_path_for(master)
    with file_lock(lock_path):
        if master.exists():
            return master

        today = _now_local().strftime("%Y-%m-%d")
        display_title = title.strip() if title and title.strip() else slug
        rel_wl = wl_root.name
        rel_arch = f"{rel_wl}/{arch_dir.name}/{slug}_prev"
        rel_index = f"{rel_wl}/00_INDEX"

        txt = (
            "---\n"
            f'title: "{display_title} Work Log"\n'
            "type: work-log\n"
            "tags: [worklog]\n"
            f"updated: {today}\n"
            "---\n\n"
            f"# {display_title}\n\n"
            f"> Index: [[{rel_index}|Work Log Index]] · Archive: [[{rel_arch}|Previous Entries]]\n\n"
            "## Active State\n\n"
            f"- **Status**: Initialized on {today}\n\n"
            "---\n\n"
            f"{LOG_TOP_MARKER}\n\n"
            "---\n"
            f"> **Parent**: [[{rel_index}]] | [[{rel_arch}]]\n"
        )
        _atomic_write_text(master, txt)
    return master


def resolve_master(
    target: str,
    *,
    vault_dir: Optional[Path] = None,
    worklog_dir: Optional[Path] = None,
) -> Path:
    """Resolve a project worklog path by exact in-vault file path, slug, or unique substring."""
    raw_target = str(target or "").strip()
    if not raw_target:
        raise ValueError("Worklog target must not be empty.")
    resolved_vault = config.resolve_vault_dir(vault_dir)
    private_dirs = config.get_private_dirs(vault_dir=resolved_vault)

    p = Path(raw_target).expanduser()
    is_path_like = (
        p.is_absolute()
        or "/" in raw_target
        or "\\" in raw_target
        or ".." in p.parts
        or raw_target.startswith("~")
    )
    if is_path_like:
        candidate = p if p.is_absolute() else (resolved_vault / p)
        validated = _validate_path_in_vault(candidate, resolved_vault, private_dirs)
        if validated.exists() and validated.is_file():
            return validated
        raise ValueError(f"Target path does not resolve to an existing file in vault: {target}")

    _, proj_dir, _ = config.resolve_worklog_subdirs(resolved_vault, worklog_dir)
    cand = proj_dir / (raw_target if raw_target.endswith(".md") else f"{raw_target}.md")
    if cand.exists() and cand.is_file():
        return _validate_path_in_vault(cand, resolved_vault, private_dirs)
    matches = sorted(proj_dir.glob(f"*{raw_target}*.md")) if proj_dir.exists() else []
    if len(matches) == 1:
        return _validate_path_in_vault(matches[0], resolved_vault, private_dirs)
    if not matches:
        vault_candidate = resolved_vault / raw_target
        if vault_candidate.exists() and vault_candidate.is_file():
            return _validate_path_in_vault(vault_candidate, resolved_vault, private_dirs)
    available = [m.name for m in sorted(proj_dir.glob("*.md"))] if proj_dir.exists() else []
    raise FileNotFoundError(
        f"Cannot resolve project worklog '{target}' in {proj_dir} "
        f"(matches={[m.name for m in matches]}, available={available})"
    )


def _archive_path_for(master: Path, arch_dir: Path) -> Path:
    return arch_dir / f"{master.stem}_prev.md"


def ensure_archive_file(master: Path, arch_dir: Path, wl_name: str, proj_dirname: str) -> Path:
    arch_dir.mkdir(parents=True, exist_ok=True)
    arch = _archive_path_for(master, arch_dir)
    if not arch.exists():
        today = _now_local().strftime("%Y-%m-%d")
        rel_master = f"{wl_name}/{proj_dirname}/{master.stem}"
        rel_index = f"{wl_name}/00_INDEX"
        init_txt = (
            "---\n"
            f'title: "{master.stem} — Previous Entries Archive"\n'
            "type: work-log-archive\n"
            "status: archived\n"
            f"updated: {today}\n"
            "---\n\n"
            f"# {master.stem} — Previous Entries\n\n"
            f"> **Active log**: [[{rel_master}|{master.stem}]]  \n"
            "> **Contents**: Demoted or auto-rotated entries (Newest-First).\n\n"
            "---\n\n"
            f"{ARCHIVE_TOP_MARKER}\n\n"
            "---\n"
            f"> **Parent**: [[{rel_master}]] | [[{rel_index}]]\n"
        )
        _atomic_write_text(arch, init_txt)
    return arch


def insert_below_marker_or_top(content: str, block: str, marker: str) -> str:
    mm = re.search(rf"^{re.escape(marker)}[ \t]*$", content, re.MULTILINE)
    if mm:
        idx = mm.end()
        before = content[:idx]
        after = content[idx:].lstrip("\n")
        return f"{before}\n\n{block}\n\n{after}" if after else f"{before}\n\n{block}\n"

    m = re.search(r"^### ", content, re.MULTILINE)
    if m:
        idx = m.start()
        before = content[:idx].rstrip()
        after = content[idx:]
        return f"{before}\n\n{block}\n\n{after}"

    f_match = re.search(r"\n---\s*\n>\s*(?:🔗|\*\*Parent\*\*)", content)
    if f_match:
        before = content[: f_match.start()].rstrip()
        footer = content[f_match.start() :].lstrip("\n").rstrip()
        return f"{before}\n\n{block}\n\n{footer}\n"

    return f"{content.rstrip()}\n\n{block}\n"


def touch_yaml_updated(content: str, today_iso: str) -> str:
    fm = re.match(r"^(---\s*\n)(.*?)(\n---\s*\n)", content, re.DOTALL)
    if not fm:
        return content
    head, inner, tail = fm.groups()
    if re.search(r"^updated:\s*.*$", inner, re.MULTILINE):
        new_inner = re.sub(r"^updated:\s*.*$", f"updated: {today_iso}", inner, count=1, flags=re.MULTILINE)
    else:
        new_inner = inner.rstrip() + f"\nupdated: {today_iso}"
    return head + new_inner + tail + content[fm.end() :]


def _extract_bullet_key(line: str) -> str:
    m = re.match(r"^\s*-\s+\*\*(.+?)\*\*\s*:", line)
    return m.group(1).strip() if m else ""


def _canonical_state_key(key: str) -> str:
    s = key.replace("`", "").strip()
    while True:
        nxt = re.sub(r"\s*\([^)]*\)\s*$", "", s).strip()
        if nxt == s:
            break
        s = nxt
    s = re.sub(r"\bv\d+(?:\.\d+)*\+?", "", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip().casefold()


def inspect_state_block(
    text: str,
    *,
    headings: Optional[Tuple[str, ...]] = None,
    vault_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Return bullet count, UTF-8 byte size, and bloat warning flag for Active State."""
    eff_headings = headings if headings is not None else config.get_active_state_headings(vault_dir)
    section_re, _ = _build_active_state_patterns(tuple(eff_headings))
    m = section_re.search(text)
    if not m:
        return {"bullets": 0, "bytes": 0, "warn": False}
    bullet_lines = [ln.strip() for ln in m.group(2).splitlines() if ln.strip().startswith("- ")]
    bullets = len(bullet_lines)
    bytes_len = len("\n".join(bullet_lines).encode("utf-8")) if bullet_lines else 0
    warn = bullets > DEFAULT_STATE_WARN_MAX_BULLETS or bytes_len > DEFAULT_STATE_WARN_MAX_BYTES
    return {"bullets": bullets, "bytes": bytes_len, "warn": warn}


def update_state_block(
    content: str,
    new_state: str,
    *,
    headings: Optional[Tuple[str, ...]] = None,
    vault_dir: Optional[Path] = None,
) -> str:
    clean_state = new_state.strip()
    if not clean_state:
        return content
    eff_headings = headings if headings is not None else config.get_active_state_headings(vault_dir)
    _, update_re = _build_active_state_patterns(tuple(eff_headings))
    m = update_re.search(content)
    if m:
        return content[: m.start()] + m.group(1) + clean_state + "\n" + content[m.end() :]
    return content


def upsert_state_lines(
    content: str,
    additions: Sequence[str],
    *,
    headings: Optional[Tuple[str, ...]] = None,
    vault_dir: Optional[Path] = None,
) -> str:
    if not additions:
        return content
    eff_headings = headings if headings is not None else config.get_active_state_headings(vault_dir)
    _, update_re = _build_active_state_patterns(tuple(eff_headings))
    m = update_re.search(content)
    if not m:
        return content

    existing_lines = [ln for ln in m.group(2).strip().splitlines() if ln.strip()]
    for raw_add in additions:
        for add_ln in str(raw_add).strip().splitlines():
            line = add_ln.strip()
            if not line:
                continue
            if not line.startswith("- "):
                line = f"- {line}"
            key = _extract_bullet_key(line)
            replaced = False
            if key:
                exact_idx = [i for i, cur in enumerate(existing_lines) if _extract_bullet_key(cur) == key]
                if exact_idx:
                    existing_lines[exact_idx[0]] = line
                    replaced = True
                else:
                    canon = _canonical_state_key(key)
                    if canon:
                        canon_idx = [
                            i
                            for i, cur in enumerate(existing_lines)
                            if _canonical_state_key(_extract_bullet_key(cur)) == canon
                        ]
                        if len(canon_idx) == 1:
                            existing_lines[canon_idx[0]] = line
                            replaced = True
            if not replaced:
                if line in existing_lines:
                    continue
                existing_lines.append(line)

    merged_body = "\n".join(existing_lines) + "\n"
    return content[: m.start()] + m.group(1) + merged_body + content[m.end() :]


def _split_at_log_top(content: str) -> Tuple[str, str]:
    mm = re.search(rf"^{re.escape(LOG_TOP_MARKER)}[ \t]*$", content, re.MULTILINE)
    if mm:
        return content[: mm.end()], content[mm.end() :]
    return "", content


def _split_at_archive_top_or_first_entry(content: str) -> Tuple[str, str, bool]:
    mm = re.search(rf"^{re.escape(ARCHIVE_TOP_MARKER)}[ \t]*$", content, re.MULTILINE)
    if mm:
        return content[: mm.end()], content[mm.end() :], True
    m = re.search(r"^### ", content, re.MULTILINE)
    if m:
        return content[: m.start()], content[m.start() :], True
    return content, "", False


def _extract_entry_month(block: str) -> str:
    first_line = block.strip().splitlines()[0] if block.strip() else ""
    m = re.match(r"^###\s+(\d{4}-\d{2})(?:-\d{2})?\b", first_line)
    return m.group(1) if m else "legacy"


def _entry_dedup_key(block: str) -> str:
    first_line = block.strip().splitlines()[0].strip() if block.strip() else ""
    return re.sub(r"\s+", " ", first_line)


def ensure_monthly_archive_file(
    arch_dir: Path,
    proj: str,
    month_key: str,
    today_iso: str,
    *,
    wl_name: str = "work-logs",
    proj_dirname: str = "projects",
) -> Path:
    arch_dir.mkdir(parents=True, exist_ok=True)
    monthly_path = arch_dir / f"{proj}_{month_key}.md"
    if not monthly_path.exists():
        rel_master = f"{wl_name}/{proj_dirname}/{proj}"
        rel_prev = f"{wl_name}/{arch_dir.name}/{proj}_prev"
        rel_index = f"{wl_name}/00_INDEX"
        init_txt = (
            "---\n"
            f'title: "{proj} — {month_key} Archive"\n'
            "type: work-log-archive\n"
            "status: archived\n"
            f"updated: {today_iso}\n"
            "---\n\n"
            f"# {proj} — {month_key} Archive\n\n"
            f"> **Active log**: [[{rel_master}|{proj}]]  \n"
            f"> **Previous archive**: [[{rel_prev}|{proj}_prev]]\n\n"
            "---\n\n"
            f"{ARCHIVE_TOP_MARKER}\n\n"
            "---\n"
            f"> **Parent**: [[{rel_master}]] | [[{rel_prev}]] | [[{rel_index}]]\n"
        )
        _atomic_write_text(monthly_path, init_txt)
    return monthly_path


def _append_blocks_to_monthly_archive(
    monthly_path: Path,
    blocks_newest_first: Sequence[str],
    today_iso: str,
) -> int:
    if not blocks_newest_first:
        return 0
    with file_lock(_lock_path_for(monthly_path)):
        mtxt = monthly_path.read_text(encoding="utf-8")
        existing_keys = {
            re.sub(r"\s+", " ", ln.strip())
            for ln in re.findall(r"^### .*$", mtxt, re.MULTILINE)
        }
        to_insert: List[str] = []
        seen = set(existing_keys)
        for blk in blocks_newest_first:
            key = _entry_dedup_key(blk)
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            to_insert.append(blk.strip())
        if not to_insert:
            return 0
        payload = "\n\n".join(to_insert)
        mtxt = insert_below_marker_or_top(mtxt, payload, ARCHIVE_TOP_MARKER)
        mtxt = touch_yaml_updated(mtxt, today_iso)
        _atomic_write_text(monthly_path, mtxt)
        return len(to_insert)


def _upsert_monthly_links_line(
    head: str,
    arch_dir: Path,
    proj: str,
    extra_months: Sequence[str],
    *,
    wl_name: str = "work-logs",
) -> str:
    months: set[str] = set(extra_months)
    month_pat = re.compile(rf"^{re.escape(proj)}_(\d{{4}}-\d{{2}}|legacy)$")
    if arch_dir.exists():
        for p in arch_dir.glob(f"{proj}_*.md"):
            m = month_pat.match(p.stem)
            if m:
                months.add(m.group(1))
    if not months:
        return head

    def _sort_key(mk: str) -> Tuple[int, Tuple[int, ...]]:
        if mk == "legacy":
            return (1, ())
        return (0, tuple(-int(x) for x in mk.split("-")))

    sorted_months = sorted(months, key=_sort_key)
    links = " | ".join(f"[[{wl_name}/{arch_dir.name}/{proj}_{m}]]" for m in sorted_months)
    link_line = f"{MONTHLY_LINKS_PREFIX} {links}"

    if re.search(rf"^{re.escape(MONTHLY_LINKS_PREFIX)}.*$", head, re.MULTILINE):
        return re.sub(
            rf"^{re.escape(MONTHLY_LINKS_PREFIX)}.*$",
            link_line,
            head,
            count=1,
            flags=re.MULTILINE,
        )

    marker_pat = re.compile(rf"(\n---\s*\n+)?({re.escape(ARCHIVE_TOP_MARKER)}[ \t]*)$")
    if marker_pat.search(head):
        def _repl(m: re.Match[str]) -> str:
            sep = m.group(1) or "\n\n"
            return f"\n{link_line}{sep}{m.group(2)}"

        return marker_pat.sub(_repl, head, count=1)

    return f"{head.rstrip()}\n{link_line}\n\n"


def rotate_archive_monthly(
    arch: Path,
    master: Optional[Path] = None,
    *,
    today_iso: str = "",
    dry_run: bool = False,
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
    max_archive_entries: int = DEFAULT_MAX_ARCHIVE_ENTRIES,
    target_archive_bytes: int = DEFAULT_TARGET_ARCHIVE_BYTES,
    target_archive_entries: int = DEFAULT_TARGET_ARCHIVE_ENTRIES,
) -> Dict[str, Any]:
    """Tier-2 rotation: split oversized ``_prev.md`` into monthly ``_YYYY-MM.md`` files."""
    if not arch.exists():
        return {
            "archive": str(arch),
            "rotated": 0,
            "kept": 0,
            "monthly_files": [],
            "buckets": {},
            "before_bytes": 0,
            "after_bytes": 0,
            "dry_run": dry_run,
        }

    proj = master.stem if master is not None else re.sub(r"_(?:prev|이전기록)$", "", arch.stem)
    resolved_today = today_iso or _now_local().strftime("%Y-%m-%d")
    wl_name = arch.parent.parent.name if arch.parent.parent else "work-logs"
    proj_dirname = master.parent.name if master is not None else "projects"

    def _plan_and_apply(content: str, write_back: bool) -> Tuple[Dict[str, object], Optional[str]]:
        before_bytes = len(content.encode("utf-8"))
        head, tail, has_entries_zone = _split_at_archive_top_or_first_entry(content)
        if not has_entries_zone:
            return {
                "archive": str(arch),
                "rotated": 0,
                "kept": 0,
                "monthly_files": [],
                "buckets": {},
                "before_bytes": before_bytes,
                "after_bytes": before_bytes,
                "dry_run": dry_run,
            }, None

        initial_matches = list(ENTRY_SEC_RE.finditer(tail))
        if before_bytes <= max_archive_bytes and len(initial_matches) <= max_archive_entries:
            return {
                "archive": str(arch),
                "rotated": 0,
                "kept": len(initial_matches),
                "monthly_files": [],
                "buckets": {},
                "before_bytes": before_bytes,
                "after_bytes": before_bytes,
                "dry_run": dry_run,
            }, None

        min_keep = min(MIN_ARCHIVE_KEEP_ENTRIES, len(initial_matches))
        link_reserve = 0 if MONTHLY_LINKS_PREFIX in head else 320
        popped_from_tail: List[str] = []
        work_tail = tail

        while True:
            matches = list(ENTRY_SEC_RE.finditer(work_tail))
            cur_bytes = len((head + work_tail).encode("utf-8")) + link_reserve
            if len(matches) <= min_keep:
                break
            if cur_bytes <= target_archive_bytes and len(matches) <= target_archive_entries:
                break
            oldest = matches[-1]
            popped_from_tail.append(oldest.group(0).strip())
            work_tail = re.sub(
                r"\n{3,}",
                "\n\n",
                work_tail[: oldest.start()] + work_tail[oldest.end() :],
            )

        if not popped_from_tail:
            return {
                "archive": str(arch),
                "rotated": 0,
                "kept": len(initial_matches),
                "monthly_files": [],
                "buckets": {},
                "before_bytes": before_bytes,
                "after_bytes": before_bytes,
                "dry_run": dry_run,
            }, None

        ordered_newest_first = list(reversed(popped_from_tail))
        buckets: Dict[str, List[str]] = {}
        for blk in ordered_newest_first:
            mk = _extract_entry_month(blk)
            buckets.setdefault(mk, []).append(blk)

        monthly_paths: List[str] = []
        if write_back:
            for mk, blks in buckets.items():
                mpath = ensure_monthly_archive_file(
                    arch.parent,
                    proj,
                    mk,
                    resolved_today,
                    wl_name=wl_name,
                    proj_dirname=proj_dirname,
                )
                _append_blocks_to_monthly_archive(mpath, blks, resolved_today)
                monthly_paths.append(str(mpath))
        else:
            monthly_paths = [str(arch.parent / f"{proj}_{mk}.md") for mk in buckets]

        new_head = _upsert_monthly_links_line(
            head, arch.parent, proj, list(buckets.keys()), wl_name=wl_name
        )
        new_content = touch_yaml_updated(new_head + work_tail, resolved_today)
        after_bytes = len(new_content.encode("utf-8"))
        kept_cnt = len(list(ENTRY_SEC_RE.finditer(work_tail)))
        info: Dict[str, object] = {
            "archive": str(arch),
            "rotated": len(ordered_newest_first),
            "kept": kept_cnt,
            "monthly_files": monthly_paths,
            "buckets": {mk: len(blks) for mk, blks in buckets.items()},
            "before_bytes": before_bytes,
            "after_bytes": after_bytes,
            "dry_run": dry_run,
        }
        return info, new_content

    if dry_run:
        with file_lock(_lock_path_for(arch), shared=True):
            content = arch.read_text(encoding="utf-8")
        info, _ = _plan_and_apply(content, write_back=False)
        return info

    with file_lock(_lock_path_for(arch)):
        content = arch.read_text(encoding="utf-8")
        info, new_content = _plan_and_apply(content, write_back=True)
        if new_content is not None:
            _atomic_write_text(arch, new_content)
        return info


def _archive_blocks(
    master: Path,
    arch_dir: Path,
    wl_name: str,
    blocks_newest_first: Sequence[str],
    today_iso: str,
    *,
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
    max_archive_entries: int = DEFAULT_MAX_ARCHIVE_ENTRIES,
    target_archive_bytes: int = DEFAULT_TARGET_ARCHIVE_BYTES,
    target_archive_entries: int = DEFAULT_TARGET_ARCHIVE_ENTRIES,
) -> int:
    if not blocks_newest_first:
        return 0
    arch = ensure_archive_file(master, arch_dir, wl_name, master.parent.name)
    with file_lock(_lock_path_for(arch)):
        atxt = arch.read_text(encoding="utf-8")
        payload = "\n\n".join(blocks_newest_first)
        atxt = insert_below_marker_or_top(atxt, payload, ARCHIVE_TOP_MARKER)
        atxt = touch_yaml_updated(atxt, today_iso)
        _atomic_write_text(arch, atxt)

    rotate_archive_monthly(
        arch,
        master,
        today_iso=today_iso,
        max_archive_bytes=max_archive_bytes,
        max_archive_entries=max_archive_entries,
        target_archive_bytes=target_archive_bytes,
        target_archive_entries=target_archive_entries,
    )
    return len(blocks_newest_first)


def demote_matching_entries(
    content: str,
    master: Path,
    arch_dir: Path,
    wl_name: str,
    patterns: Sequence[str],
    today_iso: str,
    *,
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
    max_archive_entries: int = DEFAULT_MAX_ARCHIVE_ENTRIES,
    target_archive_bytes: int = DEFAULT_TARGET_ARCHIVE_BYTES,
    target_archive_entries: int = DEFAULT_TARGET_ARCHIVE_ENTRIES,
) -> Tuple[str, int]:
    if not patterns:
        return content, 0
    head, tail = _split_at_log_top(content)
    kept_parts: List[str] = []
    demoted: List[str] = []
    last = 0
    for m in ENTRY_SEC_RE.finditer(tail):
        block = m.group(0).strip()
        heading = block.splitlines()[0]
        if any(pat in heading for pat in patterns):
            demoted.append(block)
            kept_parts.append(tail[last : m.start()])
            last = m.end()
        else:
            kept_parts.append(tail[last : m.end()])
            last = m.end()
    kept_parts.append(tail[last:])
    new_tail = re.sub(r"\n{3,}", "\n\n", "".join(kept_parts))
    cnt = _archive_blocks(
        master,
        arch_dir,
        wl_name,
        demoted,
        today_iso,
        max_archive_bytes=max_archive_bytes,
        max_archive_entries=max_archive_entries,
        target_archive_bytes=target_archive_bytes,
        target_archive_entries=target_archive_entries,
    )
    return head + new_tail, cnt


def auto_rotate_excess_entries(
    content: str,
    master: Path,
    arch_dir: Path,
    wl_name: str,
    today_iso: str,
    *,
    max_active_entries: int = DEFAULT_MAX_ACTIVE_ENTRIES,
    max_active_bytes: int = DEFAULT_MAX_ACTIVE_ROTATE_BYTES,
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
    max_archive_entries: int = DEFAULT_MAX_ARCHIVE_ENTRIES,
    target_archive_bytes: int = DEFAULT_TARGET_ARCHIVE_BYTES,
    target_archive_entries: int = DEFAULT_TARGET_ARCHIVE_ENTRIES,
) -> Tuple[str, int]:
    """Tier-1 rotation: move oldest entries to ``_prev.md`` until count & bytes fit."""
    head, tail = _split_at_log_top(content)
    popped_from_tail: List[str] = []
    while True:
        matches = list(ENTRY_SEC_RE.finditer(tail))
        total_bytes = len((head + tail).encode("utf-8"))
        if len(matches) <= 1:
            break
        if len(matches) <= max_active_entries and total_bytes <= max_active_bytes:
            break
        oldest = matches[-1]
        popped_from_tail.append(oldest.group(0).strip())
        tail = re.sub(r"\n{3,}", "\n\n", tail[: oldest.start()] + tail[oldest.end() :])

    if not popped_from_tail:
        return content, 0

    ordered_newest_first = list(reversed(popped_from_tail))
    cnt = _archive_blocks(
        master,
        arch_dir,
        wl_name,
        ordered_newest_first,
        today_iso,
        max_archive_bytes=max_archive_bytes,
        max_archive_entries=max_archive_entries,
        target_archive_bytes=target_archive_bytes,
        target_archive_entries=target_archive_entries,
    )
    return head + tail, cnt


def append_entry(
    project: str,
    title: str,
    body: str,
    *,
    vault_dir: Optional[Path] = None,
    worklog_dir: Optional[Path] = None,
    agent: str = "",
    host: str = "",
    timestamp: str = "",
    state: str = "",
    state_add: Optional[Sequence[str]] = None,
    demote: Optional[Sequence[str]] = None,
    force: bool = False,
    init_if_missing: bool = False,
    max_body_chars: int = DEFAULT_MAX_BODY_CHARS,
    max_body_lines: int = DEFAULT_MAX_BODY_LINES,
    max_active_entries: int = DEFAULT_MAX_ACTIVE_ENTRIES,
    max_active_bytes: int = DEFAULT_MAX_ACTIVE_ROTATE_BYTES,
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES,
    max_archive_entries: int = DEFAULT_MAX_ARCHIVE_ENTRIES,
    target_archive_bytes: int = DEFAULT_TARGET_ARCHIVE_BYTES,
    target_archive_entries: int = DEFAULT_TARGET_ARCHIVE_ENTRIES,
) -> Dict[str, Any]:
    """Safely prepend a Newest-First worklog entry with cross-platform lock & 2-Tier Auto-Rotate."""
    body_clean = (body or "").strip()
    if not body_clean:
        raise ValueError("Worklog body must not be empty.")
    if re.search(r"^###(?:\s|$)", body_clean, re.MULTILINE):
        raise ValueError(
            "Worklog body must not contain '### ' headings (breaks entry boundaries). Use bullet points instead."
        )

    pure_chars = count_pure_body_chars(body_clean)
    body_lines = len(body_clean.splitlines())
    if not force and (pure_chars > max_body_chars or body_lines > max_body_lines):
        raise ValueError(
            f"Entry too long ({pure_chars} pure chars / {body_lines} lines > limit {max_body_chars} / {max_body_lines}). "
            "Pass force=True / --force to override."
        )

    resolved_vault = config.resolve_vault_dir(vault_dir)
    private_dirs = config.get_private_dirs(vault_dir=resolved_vault)
    wl_root, proj_dir, arch_dir = config.resolve_worklog_subdirs(resolved_vault, worklog_dir)
    if init_if_missing:
        try:
            master = resolve_master(project, vault_dir=resolved_vault, worklog_dir=wl_root)
        except FileNotFoundError:
            master = init_project_log(project, vault_dir=resolved_vault, worklog_dir=wl_root)
    else:
        master = resolve_master(project, vault_dir=resolved_vault, worklog_dir=wl_root)
    master = _validate_path_in_vault(master, resolved_vault, private_dirs)

    now = _now_local()
    ts = timestamp.strip() if timestamp and timestamp.strip() else now.strftime("%Y-%m-%d %H:%M")
    today_iso = ts[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", ts) else now.strftime("%Y-%m-%d")

    meta_parts: List[str] = []
    if agent and agent.strip():
        meta_parts.append(f"**[Agent]**: {agent.strip()}")
    if host and host.strip():
        meta_parts.append(f"**[Host]**: {host.strip()}")

    entry_lines = [f"### {ts} - {title.strip()}"]
    if meta_parts:
        entry_lines.append("- " + " / ".join(meta_parts))
    entry_lines.append(body_clean)
    entry = "\n".join(entry_lines)

    demote_patterns = [p for p in (demote or ()) if str(p).strip()]
    state_add_list = [s for s in (state_add or ()) if str(s).strip()]

    demoted_count = 0
    rotated_count = 0
    state_warn = False

    with file_lock(_lock_path_for(master)):
        content = master.read_text(encoding="utf-8")
        if demote_patterns:
            content, demoted_count = demote_matching_entries(
                content,
                master,
                arch_dir,
                wl_root.name,
                demote_patterns,
                today_iso,
                max_archive_bytes=max_archive_bytes,
                max_archive_entries=max_archive_entries,
                target_archive_bytes=target_archive_bytes,
                target_archive_entries=target_archive_entries,
            )
        active_headings = config.get_active_state_headings(resolved_vault)
        state_updated = False
        if state and state.strip():
            content = update_state_block(content, state, headings=active_headings)
            state_updated = True
        elif state_add_list:
            content = upsert_state_lines(content, state_add_list, headings=active_headings)
            state_updated = True
        if state_updated:
            state_info = inspect_state_block(content, headings=active_headings)
            state_warn = bool(state_info["warn"])
            if state_warn:
                sys.stderr.write(
                    f"[WARN] Active State exceeds recommended size "
                    f"({state_info['bullets']} bullets / {state_info['bytes']}B > 10 bullets / 3.5KB).\n"
                )
        new_content = insert_below_marker_or_top(content, entry, LOG_TOP_MARKER)
        new_content = touch_yaml_updated(new_content, today_iso)
        new_content, rotated_count = auto_rotate_excess_entries(
            new_content,
            master,
            arch_dir,
            wl_root.name,
            today_iso,
            max_active_entries=max_active_entries,
            max_active_bytes=max_active_bytes,
            max_archive_bytes=max_archive_bytes,
            max_archive_entries=max_archive_entries,
            target_archive_bytes=target_archive_bytes,
            target_archive_entries=target_archive_entries,
        )
        _atomic_write_text(master, new_content)

    return {
        "ok": True,
        "path": str(master),
        "project": master.stem,
        "timestamp": ts,
        "demoted": demoted_count,
        "rotated": rotated_count,
        "state_warning": state_warn,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cross-platform lock-safe 2-Tier Auto-Rotating Worklog CLI"
    )
    parser.add_argument("--vault", default="", help="Override vault directory path")
    parser.add_argument("--worklog-dir", default="", help="Override worklog directory inside vault")
    parser.add_argument("-m", "--master", default="", help="Project log slug or path")
    parser.add_argument("--init", default="", help="Bootstrap a new project master log and exit")
    parser.add_argument("-t", "--title", default="", help="Entry title (### YYYY-MM-DD HH:MM - Title)")
    parser.add_argument("--agent", default="", help="Optional agent identifier")
    parser.add_argument("--host", default="", help="Optional host identifier")
    parser.add_argument("-b", "--body", default="", help="Entry body markdown (reads stdin if omitted)")
    state_grp = parser.add_mutually_exclusive_group()
    state_grp.add_argument("--state", default="", help="Replace entire '## Active State' block")
    state_grp.add_argument(
        "--state-add",
        action="append",
        default=[],
        help="Partially replace/add matching '- **Key**: value' bullet in Active State (repeatable)",
    )
    parser.add_argument(
        "--demote",
        action="append",
        default=[],
        help="Immediately move matching recent '### ' entry headings to _prev.md (repeatable)",
    )
    parser.add_argument("--ts", default="", help="Timestamp (YYYY-MM-DD HH:MM; defaults to local time)")
    parser.add_argument("--force", action="store_true", help="Allow body above char/line limit")
    parser.add_argument("--max-active-entries", type=int, default=DEFAULT_MAX_ACTIVE_ENTRIES)
    parser.add_argument("--max-active-bytes", type=int, default=DEFAULT_MAX_ACTIVE_ROTATE_BYTES)
    parser.add_argument("--max-archive-entries", type=int, default=DEFAULT_MAX_ARCHIVE_ENTRIES)
    parser.add_argument("--max-archive-bytes", type=int, default=DEFAULT_MAX_ARCHIVE_BYTES)
    parser.add_argument("--rotate-archives", action="store_true", help="Run Tier-2 monthly rotation on *_prev.md")
    parser.add_argument("--dry-run", action="store_true", help="Preview --rotate-archives without modifying files")
    args = parser.parse_args(argv)

    vault_dir = config.resolve_vault_dir(args.vault or None)
    wl_root = config.resolve_worklog_dir(vault_dir, args.worklog_dir or None)
    _, proj_dir, arch_dir = config.resolve_worklog_subdirs(vault_dir, wl_root)

    if args.init:
        created = init_project_log(args.init, vault_dir=vault_dir, worklog_dir=wl_root, title=args.title or None)
        print(f"[OK] initialized worklog: {created}")
        if not args.master and not args.body:
            return 0

    if args.rotate_archives:
        targets: List[Tuple[Path, Optional[Path]]] = []
        if args.master:
            private_dirs = config.get_private_dirs(vault_dir=vault_dir)
            cand = Path(args.master).expanduser()
            if cand.exists() and cand.is_file() and cand.stem.endswith(("_prev", "_이전기록")):
                cand = _validate_path_in_vault(cand, vault_dir, private_dirs)
                proj_name = re.sub(r"_(?:prev|이전기록)$", "", cand.stem)
                targets.append((cand, proj_dir / f"{proj_name}.md"))
            else:
                master = resolve_master(args.master, vault_dir=vault_dir, worklog_dir=wl_root)
                targets.append((_archive_path_for(master, arch_dir), master))
        elif arch_dir.exists():
            for arch in sorted(list(arch_dir.glob("*_prev.md")) + list(arch_dir.glob("*_이전기록.md"))):
                proj_name = re.sub(r"_(?:prev|이전기록)$", "", arch.stem)
                targets.append((arch, proj_dir / f"{proj_name}.md"))

        mode_tag = "[DRY-RUN] " if args.dry_run else ""
        rotated_files = 0
        for arch, opt_master in targets:
            res = rotate_archive_monthly(
                arch,
                opt_master,
                dry_run=args.dry_run,
                max_archive_bytes=args.max_archive_bytes,
                max_archive_entries=args.max_archive_entries,
            )
            rotated_cnt = int(res["rotated"])
            if rotated_cnt > 0:
                rotated_files += 1
                buckets_obj = res["buckets"]
                months_str = ", ".join(f"{k}({v})" for k, v in buckets_obj.items()) if isinstance(buckets_obj, dict) else ""
                before_kb = int(res["before_bytes"]) / 1024
                after_kb = int(res["after_bytes"]) / 1024
                print(
                    f"{mode_tag}[ROTATE] {arch.name}: {rotated_cnt} entries -> [{months_str}], "
                    f"kept {res['kept']} ({before_kb:.1f}KB -> {after_kb:.1f}KB)"
                )
        if rotated_files == 0:
            print(f"{mode_tag}[OK] No archives need Tier-2 monthly rotation ({len(targets)} checked).")
        return 0

    if not args.master or not args.title:
        parser.error("the following arguments are required: -m/--master, -t/--title")

    body = args.body
    if not body and not sys.stdin.isatty():
        body = sys.stdin.read()

    try:
        res = append_entry(
            args.master,
            args.title,
            body,
            vault_dir=vault_dir,
            worklog_dir=wl_root,
            agent=args.agent,
            host=args.host,
            timestamp=args.ts,
            state=args.state,
            state_add=args.state_add,
            demote=args.demote,
            force=args.force,
            max_active_entries=args.max_active_entries,
            max_active_bytes=args.max_active_bytes,
            max_archive_bytes=args.max_archive_bytes,
            max_archive_entries=args.max_archive_entries,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    notes: List[str] = []
    if res["demoted"]:
        notes.append(f"demoted {res['demoted']}")
    if res["rotated"]:
        notes.append(f"rotated {res['rotated']}")
    suffix = f" ({', '.join(notes)})" if notes else ""
    print(f"[OK] prepended (Newest-First) to {res['path']}{suffix}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
