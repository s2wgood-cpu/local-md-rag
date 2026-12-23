"""Zero-dependency stdio MCP server (JSON-RPC 2.0, newline-delimited)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__, auditor, config, log_append, search

PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18"})

TOOLS_SPEC: List[Dict[str, Any]] = [
    {
        "name": "search_memory",
        "description": "Search local Markdown vault using bilingual (EN+KO) FTS5 with optional hybrid vector rescue.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query string"},
                "limit": {"type": "integer", "description": "Maximum results to return (default 8)", "default": 8},
                "active_only": {"type": "boolean", "description": "Exclude archive tiers", "default": False},
                "folder": {"type": "string", "description": "Restrict search to a folder prefix", "default": ""},
                "semantic": {"type": "boolean", "description": "Force semantic hybrid search on (true) or off (false)"},
                "category": {"type": "string", "description": "Universal domain category (infra, dev, incident, docs, product, research)", "default": ""},
                "category_only": {"type": "boolean", "description": "Strictly filter results to the specified category", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "search_chunks",
        "description": "Search and return precision ##/### Markdown sections with 1-based line ranges to save tokens.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query string"},
                "limit": {"type": "integer", "description": "Maximum section chunks to return (default 8)", "default": 8},
                "active_only": {"type": "boolean", "description": "Exclude archive tiers", "default": False},
                "folder": {"type": "string", "description": "Restrict search to a folder prefix", "default": ""},
                "semantic": {"type": "boolean", "description": "Force semantic hybrid search on (true) or off (false)"},
                "category": {"type": "string", "description": "Universal domain category filter/boost", "default": ""},
                "category_only": {"type": "boolean", "description": "Strictly filter chunks to the specified category", "default": False},
            },
            "required": ["query"],
        },
    },
    {
        "name": "append_worklog",
        "description": "Safely prepend a Newest-First worklog entry with cross-platform file locking and 2-Tier Auto-Rotate.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project log slug (created automatically if missing)"},
                "title": {"type": "string", "description": "Concise entry title"},
                "body": {"type": "string", "description": "Concise Markdown bullets (Change / Gotcha / Verify)"},
                "state_add": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional '- **Key**: value' bullets to upsert into ## Active State",
                },
                "demote": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional heading substrings of superseded entries to move to _prev.md",
                },
                "agent": {"type": "string", "description": "Optional agent name", "default": ""},
                "host": {"type": "string", "description": "Optional host/machine label", "default": ""},
            },
            "required": ["project", "title", "body"],
        },
    },
    {
        "name": "audit_vault",
        "description": "Run a read-only hygiene check (orphans, broken wikilinks, oversized logs, order) ignoring private dirs.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "vault_stats",
        "description": "Return index statistics: note counts, chunk counts, category distribution, and private vault exclusion count (=0).",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _log_err(msg: str) -> None:
    sys.stderr.write(f"[local-md-rag-mcp] {msg}\n")
    sys.stderr.flush()


def _send_message(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _tool_result(payload: Any, *, is_error: bool = False) -> Dict[str, Any]:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False, indent=2),
            }
        ],
        "isError": is_error,
    }


def _parse_limit(arguments: Dict[str, Any], default: int = 8) -> int:
    raw = arguments.get("limit")
    value = default if raw is None else int(raw)
    return max(1, min(100, value))


def _dispatch_tool(
    name: str,
    arguments: Dict[str, Any],
    *,
    vault_dir: Path,
    db_path: Path,
    read_only: bool = False,
) -> Dict[str, Any]:
    if name == "search_memory":
        query = str(arguments.get("query") or "")
        sem_arg = arguments.get("semantic")
        sem_flag = bool(sem_arg) if isinstance(sem_arg, bool) else None
        res = search.search_vault(
            query,
            vault_dir=vault_dir,
            db_path=db_path,
            limit=_parse_limit(arguments, 8),
            active_only=bool(arguments.get("active_only", False)),
            folder=str(arguments.get("folder") or ""),
            semantic=sem_flag,
            category=str(arguments.get("category") or ""),
            category_only=bool(arguments.get("category_only", False)),
            source="mcp",
            read_only=read_only,
        )
        return _tool_result(res)

    if name == "search_chunks":
        query = str(arguments.get("query") or "")
        sem_arg = arguments.get("semantic")
        sem_flag = bool(sem_arg) if isinstance(sem_arg, bool) else None
        res = search.search_vault(
            query,
            vault_dir=vault_dir,
            db_path=db_path,
            limit=_parse_limit(arguments, 8),
            active_only=bool(arguments.get("active_only", False)),
            folder=str(arguments.get("folder") or ""),
            semantic=sem_flag,
            chunks=True,
            category=str(arguments.get("category") or ""),
            category_only=bool(arguments.get("category_only", False)),
            source="mcp",
            read_only=read_only,
        )
        return _tool_result(res)

    if name == "append_worklog":
        if read_only:
            return _tool_result(
                {"error": "append_worklog is disabled in --read-only mode"},
                is_error=True,
            )
        project = str(arguments.get("project") or "")
        title = str(arguments.get("title") or "")
        body = str(arguments.get("body") or "")
        state_add = arguments.get("state_add")
        demote = arguments.get("demote")
        if isinstance(state_add, str):
            state_add = [state_add]
        if isinstance(demote, str):
            demote = [demote]
        res = log_append.append_entry(
            project,
            title,
            body,
            vault_dir=vault_dir,
            state_add=state_add,
            demote=demote,
            agent=str(arguments.get("agent") or ""),
            host=str(arguments.get("host") or ""),
            init_if_missing=True,
        )
        # Immediately refresh FTS5 index so subsequent searches see the new entry
        try:
            search.sync_index(vault_dir, db_path, force=False, auto_sync_ttl=0.0)
        except Exception as exc:
            _log_err(f"Post-append index sync warning: {exc}")
        return _tool_result(res)

    if name == "audit_vault":
        res = auditor.audit_vault(vault_dir)
        return _tool_result(res)

    if name == "vault_stats":
        if not read_only and not db_path.exists():
            search.sync_index(vault_dir, db_path, force=False, auto_sync_ttl=0.0)
        res = search.get_index_stats(db_path, vault_dir=vault_dir, read_only=read_only)
        return _tool_result(res)

    return _tool_result({"error": f"Unknown tool: {name}"}, is_error=True)


def handle_request(
    msg: Dict[str, Any],
    *,
    vault_dir: Path,
    db_path: Path,
    read_only: bool = False,
) -> Optional[Dict[str, Any]]:
    """Handle one JSON-RPC 2.0 request/notification; return None for notifications."""
    is_notification = "id" not in msg
    msg_id = msg.get("id")
    if is_notification:
        return None

    try:
        method = msg.get("method")
        if not isinstance(method, str) or not method.strip():
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32600, "message": "Invalid Request: method must be a non-empty string"},
            }

        raw_params = msg.get("params")
        if raw_params is None:
            params: Dict[str, Any] = {}
        elif not isinstance(raw_params, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Invalid params: params must be an object"},
            }
        else:
            params = raw_params

        if method == "initialize":
            client_proto = params.get("protocolVersion")
            stripped_proto = client_proto.strip() if isinstance(client_proto, str) else ""
            proto_version = (
                stripped_proto if stripped_proto in SUPPORTED_PROTOCOL_VERSIONS else PROTOCOL_VERSION
            )
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": proto_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "local-md-rag",
                        "version": __version__,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            tools = (
                [t for t in TOOLS_SPEC if t["name"] != "append_worklog"]
                if read_only
                else TOOLS_SPEC
            )
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools}}

        if method == "tools/call":
            raw_name = params.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": "Invalid params: name must be a non-empty string"},
                }
            tool_name = raw_name.strip()

            raw_args = params.get("arguments")
            if raw_args is None:
                arguments: Dict[str, Any] = {}
            elif not isinstance(raw_args, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": "Invalid params: arguments must be an object"},
                }
            else:
                arguments = raw_args

            try:
                result = _dispatch_tool(
                    tool_name,
                    arguments,
                    vault_dir=vault_dir,
                    db_path=db_path,
                    read_only=read_only,
                )
            except Exception as exc:
                _log_err(f"Tool '{tool_name}' error: {exc}")
                result = _tool_result({"error": str(exc)}, is_error=True)
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        _log_err(f"Unhandled request error: {exc}")
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32603, "message": "Internal error"},
        }


def serve_stdio(vault_dir: Path, db_path: Path, *, read_only: bool = False) -> int:
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError, AttributeError):
                pass
    _log_err(
        f"Starting stdio server v{__version__} "
        f"(vault={vault_dir}, db={db_path}, read_only={read_only})"
    )
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            _log_err(f"JSON parse error: {exc}")
            _send_message(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }
            )
            continue
        if not isinstance(msg, dict):
            _send_message(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            )
            continue
        try:
            resp = handle_request(msg, vault_dir=vault_dir, db_path=db_path, read_only=read_only)
        except Exception as exc:
            _log_err(f"Fatal handler error: {exc}")
            resp = (
                None
                if "id" not in msg
                else {
                    "jsonrpc": "2.0",
                    "id": msg.get("id"),
                    "error": {"code": -32603, "message": "Internal error"},
                }
            )
        if resp is not None:
            _send_message(resp)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="local-md-rag stdio MCP server (JSON-RPC 2.0)")
    parser.add_argument("--vault", default="", help="Override vault directory path")
    parser.add_argument("--db", default="", help="Override SQLite DB path")
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Disable append_worklog and run search/stats in read-only SQLite mode",
    )
    args = parser.parse_args(argv)

    vault_dir = config.resolve_vault_dir(args.vault or None)
    db_path = config.resolve_db_path(vault_dir, args.db or None)
    return serve_stdio(vault_dir, db_path, read_only=args.read_only)


if __name__ == "__main__":
    sys.exit(main())
