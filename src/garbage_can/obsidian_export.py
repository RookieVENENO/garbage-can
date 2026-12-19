"""一键单向导出索引与 L1 摘要 Markdown 到 Obsidian 备份目录。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .db import VaultDB
from .paths import get_db_path, human_bytes, load_config

_SAFE_FILE_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _safe_filename(name: str) -> str:
    return _SAFE_FILE_RE.sub("_", (name or "note").strip()).strip(" .")[:60] or "note"


def export_to_obsidian(root: Path, target_dir: Path | None = None) -> dict[str, Any]:
    cfg = load_config(root)
    if target_dir is None:
        rel_or_abs = cfg.get("obsidian_export_dir", "obsidian-backup")
        tp = Path(rel_or_abs)
        out_dir = tp if tp.is_absolute() else (root / rel_or_abs)
    else:
        out_dir = Path(target_dir).resolve()

    out_dir.mkdir(parents=True, exist_ok=True)
    notes_dir = out_dir / "archives"
    notes_dir.mkdir(parents=True, exist_ok=True)

    db = VaultDB(get_db_path(root))
    archives = db.list_archives()

    index_lines = [
        "---",
        "source: Garbage Can",
        f"exported_at: {datetime.now().isoformat(timespec='seconds')}",
        f"archive_count: {len(archives)}",
        "---",
        "",
        "# Garbage Can 归档总索引",
        "",
        "| 学期 | 课程 | 归档名称 | 文件数 | 压缩后 | 归档 ID | 笔记 |",
        "| :--- | :--- | :--- | ---: | ---: | :--- | :--- |",
    ]

    exported = 0
    for arch in archives:
        aid = arch["id"]
        sem = arch["semester"]
        course = arch["course"] or arch["name"]
        fname = f"{_safe_filename(sem)}__{_safe_filename(arch['name'])}__{aid[-6:]}.md"
        note_path = notes_dir / fname

        frontmatter = [
            "---",
            f"archive_id: {aid}",
            f"semester: \"{sem}\"",
            f"course: \"{course}\"",
            f"zip_rel_path: \"{arch['zip_rel_path']}\"",
            f"tags: \"{arch.get('tags', '')}\"",
            f"created_at: \"{arch.get('created_at', '')}\"",
            "---",
            "",
        ]
        body = arch.get("digest_md") or f"# {arch['name']}\n"
        note_path.write_text("\n".join(frontmatter) + body.strip() + "\n", encoding="utf-8")
        exported += 1

        rel_link = f"archives/{fname}"
        index_lines.append(
            f"| {sem} | {course} | {arch['name']} | {arch['file_count']} | {human_bytes(arch['compressed_bytes'])} | `{aid}` | [{fname}]({rel_link}) |"
        )

    index_path = out_dir / "00-GarbageCan-INDEX.md"
    index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")

    return {
        "export_dir": str(out_dir),
        "index_file": str(index_path),
        "exported_notes": exported,
    }
