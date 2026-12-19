"""极简 4 工具 stdio MCP Server（总工具声明紧凑，零 stdout 杂讯）。"""

from __future__ import annotations

import logging
import sys

# 必须在导入其他库前静默所有日志并指向 stderr，防止污染 JSON-RPC stdout
logging.basicConfig(level=logging.ERROR, stream=sys.stderr, force=True)

from mcp.server.mcpserver import MCPServer

from .archiver import restore_file
from .db import VaultDB
from .paths import ensure_layout, get_db_path, human_bytes, resolve_root

mcp = MCPServer("garbage-can", log_level="ERROR")


def _get_ctx():
    root = resolve_root()
    ensure_layout(root)
    return root, VaultDB(get_db_path(root))


@mcp.tool()
def gc_catalog(semester: str = "") -> str:
    """List archived courses/projects (compact index)."""
    _root, db = _get_ctx()
    rows = db.list_archives(semester=semester)
    if not rows:
        return "Garbage Can is empty."
    lines = [f"Archives ({len(rows)}):"]
    for r in rows:
        lines.append(
            f"- {r['id']} | {r['semester']} | {r['course'] or r['name']} | {r['name']} "
            f"| {r['file_count']} files | {human_bytes(r['compressed_bytes'])}"
        )
    return "\n".join(lines)


@mcp.tool()
def gc_search(query: str, top_k: int = 3, archive_id: str = "") -> str:
    """Search archived slides, notes, code, and filenames."""
    _root, db = _get_ctx()
    k = max(1, min(int(top_k or 3), 10))
    hits = db.search(query=query, top_k=k, archive_id=archive_id)
    if not hits:
        return f"No matches for: {query}"
    lines = [f"Matches ({len(hits)}):"]
    for i, h in enumerate(hits, start=1):
        lines.append(
            f"{i}. [{h['archive_id']}] {h['semester']}/{h['course'] or h['archive_name']} :: {h['rel_path']}\n"
            f"   {h['snippet']}"
        )
    return "\n".join(lines)


@mcp.tool()
def gc_read(archive_id: str, file_path: str = "", offset: int = 0, limit: int = 2000) -> str:
    """Read archive digest (if file_path empty) or extracted text slice of one file."""
    _root, db = _get_ctx()
    arch = db.get_archive(archive_id)
    if not arch:
        return f"Archive not found: {archive_id}"
    off = max(0, int(offset or 0))
    lim = max(100, min(int(limit or 2000), 6000))
    if not file_path:
        text = arch.get("digest_md") or ""
        files = db.list_archive_files(archive_id)
        if len(files) > 20:
            text += "\n\n(Call gc_read with file_path to inspect text, or gc_restore to unpack.)"
    else:
        text = db.get_file_text(archive_id, file_path)
        if text is None:
            return f"File not found in {archive_id}: {file_path}"
        if not text.strip():
            return f"Binary/no-text file: {file_path}. Use gc_restore to unpack."
    sliced = text[off : off + lim]
    more = f"\n[truncated: {off + len(sliced)}/{len(text)} chars]" if off + len(sliced) < len(text) else ""
    return sliced + more


@mcp.tool()
def gc_restore(archive_id: str, file_path: str) -> str:
    """Extract a single original file from an archive into restored/ and return its path."""
    root, _db = _get_ctx()
    try:
        dest = restore_file(root, archive_id, file_path)
        return f"Restored: {dest}"
    except Exception as exc:
        return f"Restore failed: {exc}"


@mcp.tool()
def gc_save_digest(archive_id: str, digest_md: str) -> str:
    """Save a distilled markdown summary card for an archive."""
    _root, db = _get_ctx()
    if not db.get_archive(archive_id):
        return f"Archive not found: {archive_id}"
    db.update_archive_digest(archive_id, (digest_md or "").strip())
    return f"Digest updated: {archive_id}"


def run_mcp() -> None:
    mcp.run(transport="stdio")
