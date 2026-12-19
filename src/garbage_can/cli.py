"""Garbage Can 统一命令行接口（供终端与无 MCP 工具如 dsh 调用）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .archiver import (
    archive_directory,
    empty_trash,
    export_archive_skeleton,
    export_portable_bundle,
    purge_trash_archive,
    restore_archive,
    restore_file,
    restore_from_trash,
    trash_archive,
)
from .db import VaultDB
from .obsidian_export import export_to_obsidian
from .paths import ensure_layout, get_db_path, human_bytes, resolve_root
from .style_analyzer import analyze_style, analyze_style_from_archives
from .workspace import create_hot_project, list_hot_projects


def _emit(data: Any, as_json: bool, fallback_text: str) -> None:
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(fallback_text)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="garbage-can", description="Garbage Can 本地课程工作站与极简归档 CLI")
    p.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="查看统计状态")

    p_cat = sub.add_parser("catalog", help="列出归档目录")
    p_cat.add_argument("--semester", default="", help="按学期过滤")

    p_sea = sub.add_parser("search", help="搜索归档内容与文件名")
    p_sea.add_argument("query", help="搜索关键词")
    p_sea.add_argument("--top", type=int, default=3, help="返回条数（默认 3）")
    p_sea.add_argument("--archive", default="", help="限定 archive_id")

    p_read = sub.add_parser("read", help="读取归档摘要或单文件提取文本")
    p_read.add_argument("archive_id")
    p_read.add_argument("file_path", nargs="?", default="")
    p_read.add_argument("--offset", type=int, default=0)
    p_read.add_argument("--limit", type=int, default=2000)

    p_res = sub.add_parser("restore", help="单文件精准解压找回")
    p_res.add_argument("archive_id")
    p_res.add_argument("file_path")
    p_res.add_argument("--out", default="", help="自定义解压目标目录")

    p_arc = sub.add_parser("archive", help="压缩归档一个目录（绝不删除源目录）")
    p_arc.add_argument("source_dir")
    p_arc.add_argument("--name", default="")
    p_arc.add_argument("--semester", default="2026-Fall")
    p_arc.add_argument("--course", default="")
    p_arc.add_argument("--tags", default="")

    sub.add_parser("hot-list", help="列出热工作区活跃项目")

    p_hn = sub.add_parser("hot-new", help="在热工作区新建课程/项目")
    p_hn.add_argument("semester")
    p_hn.add_argument("name")
    p_hn.add_argument("--template", default="blank", choices=["blank", "python", "cpp", "notes"])

    p_obs = sub.add_parser("export-obsidian", help="一键单向导出索引与摘要 Markdown")
    p_obs.add_argument("--out", default="", help="目标目录（默认 obsidian-backup/）")

    p_sty = sub.add_parser("style-scan", help="扫描目录生成代码风格画像草稿")
    p_sty.add_argument("dirs", nargs="+")

    p_ra = sub.add_parser("restore-all", help="解压还原整个归档包")
    p_ra.add_argument("archive_id")
    p_ra.add_argument("--to-workspace", action="store_true", help="直接还原回热工作区 workspace/")
    p_ra.add_argument("--semester", default="")

    p_sk = sub.add_parser("export-skeleton", help="导出待提炼精简文本骨架")
    p_sk.add_argument("archive_id")
    p_sk.add_argument("--max-chars", type=int, default=12000)

    p_sd = sub.add_parser("save-digest", help="保存 L1 知识提炼摘要到归档记录")
    p_sd.add_argument("archive_id")
    g_sd = p_sd.add_mutually_exclusive_group(required=True)
    g_sd.add_argument("--file", default="")
    g_sd.add_argument("--text", default="")

    p_ssa = sub.add_parser("style-scan-archives", help="直接从冷桶归档流式扫描代码偏好")
    p_ssa.add_argument("--ids", nargs="*", default=None)

    p_pb = sub.add_parser("export-portable", help="导出纯净跨机迁移包（不含 .venv）")
    p_pb.add_argument("target_dir")

    sub.add_parser("trash-list", help="列出回收站中的归档")

    p_tr = sub.add_parser("trash", help="将归档移入回收站（可随时恢复）")
    p_tr.add_argument("archive_id")

    p_trr = sub.add_parser("trash-restore", help="从回收站恢复归档")
    p_trr.add_argument("archive_id")

    p_trp = sub.add_parser("trash-purge", help="彻底删除回收站中的单个归档")
    p_trp.add_argument("archive_id")

    sub.add_parser("trash-empty", help="清空回收站")

    return p


def run_cli(argv: list[str] | None = None) -> int:
    # Windows 终端 UTF-8 输出保障
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    root = resolve_root()
    ensure_layout(root)
    db = VaultDB(get_db_path(root))

    if args.cmd == "status":
        st = db.stats()
        st["root"] = str(root)
        st["hot_projects"] = len(list_hot_projects(root))
        txt = (
            f"Garbage Can 根目录: {root}\n"
            f"归档数量: {st['archive_count']} | 收录文件: {st['file_count']} | 跳过垃圾: {st['skipped_count']}\n"
            f"压缩前总计: {human_bytes(st['original_bytes'] + st['skipped_bytes'])} | "
            f"归档包体积: {human_bytes(st['compressed_bytes'])} | 索引库: {human_bytes(st['db_bytes'])}\n"
            f"热工作区活跃项目: {st['hot_projects']}"
        )
        _emit(st, args.json, txt)
        return 0

    if args.cmd == "catalog":
        rows = db.list_archives(semester=args.semester)
        lines = [
            f"- {r['id']} | {r['semester']} | {r['course'] or r['name']} | {r['name']} "
            f"| {r['file_count']} files | {human_bytes(r['compressed_bytes'])}"
            for r in rows
        ]
        _emit(rows, args.json, "\n".join(lines) if lines else "暂无归档。")
        return 0

    if args.cmd == "search":
        hits = db.search(args.query, top_k=args.top, archive_id=args.archive)
        lines = [
            f"{i}. [{h['archive_id']}] {h['semester']}/{h['course'] or h['archive_name']} :: {h['rel_path']}\n   {h['snippet']}"
            for i, h in enumerate(hits, start=1)
        ]
        _emit(hits, args.json, "\n".join(lines) if lines else f"未找到匹配: {args.query}")
        return 0

    if args.cmd == "read":
        arch = db.get_archive(args.archive_id)
        if not arch:
            print(f"未找到归档: {args.archive_id}", file=sys.stderr)
            return 1
        text = arch.get("digest_md", "") if not args.file_path else (db.get_file_text(args.archive_id, args.file_path) or "")
        sliced = text[args.offset : args.offset + args.limit]
        _emit(
            {"archive_id": args.archive_id, "file_path": args.file_path, "text": sliced, "total_len": len(text)},
            args.json,
            sliced or "(无文本内容，可用 restore 找回原文件)",
        )
        return 0

    if args.cmd == "restore":
        out = Path(args.out) if args.out else None
        dest = restore_file(root, args.archive_id, args.file_path, target_dir=out)
        _emit({"restored_path": str(dest)}, args.json, f"已找回: {dest}")
        return 0

    if args.cmd == "archive":
        res = archive_directory(
            root=root,
            source_dir=Path(args.source_dir),
            name=args.name or Path(args.source_dir).name,
            semester=args.semester,
            course=args.course,
            tags=args.tags,
        )
        _emit(res, args.json, f"归档完成: {res['id']} -> {res['zip_rel_path']} ({human_bytes(res['compressed_bytes'])})")
        return 0

    if args.cmd == "hot-list":
        items = list_hot_projects(root)
        lines = [
            f"- {x['semester']}/{x['name']} | {x['file_count']} files | {human_bytes(x['clean_bytes'])} | {x['abs_path']}"
            for x in items
        ]
        _emit(items, args.json, "\n".join(lines) if lines else "热工作区为空。")
        return 0

    if args.cmd == "hot-new":
        item = create_hot_project(root, args.semester, args.name, template=args.template)
        _emit(item, args.json, f"已创建热工作区项目: {item['abs_path']}")
        return 0

    if args.cmd == "export-obsidian":
        out = Path(args.out) if args.out else None
        res = export_to_obsidian(root, target_dir=out)
        _emit(res, args.json, f"已导出 {res['exported_notes']} 篇笔记 -> {res['export_dir']}")
        return 0

    if args.cmd == "style-scan":
        res = analyze_style(root, [Path(d) for d in args.dirs])
        _emit(res, args.json, res["draft_md"])
        return 0

    if args.cmd == "restore-all":
        dest = restore_archive(root, args.archive_id, to_workspace=args.to_workspace, semester=args.semester)
        _emit({"restored_dir": str(dest)}, args.json, f"已还原整包: {dest}")
        return 0

    if args.cmd == "export-skeleton":
        txt = export_archive_skeleton(root, args.archive_id, max_chars=args.max_chars)
        _emit({"archive_id": args.archive_id, "skeleton": txt}, args.json, txt)
        return 0

    if args.cmd == "save-digest":
        if not db.get_archive(args.archive_id):
            print(f"未找到归档: {args.archive_id}", file=sys.stderr)
            return 1
        md = Path(args.file).read_text(encoding="utf-8") if args.file else args.text
        db.update_archive_digest(args.archive_id, md.strip())
        _emit({"archive_id": args.archive_id, "saved": True}, args.json, f"已保存提炼摘要: {args.archive_id}")
        return 0

    if args.cmd == "style-scan-archives":
        res = analyze_style_from_archives(root, archive_ids=args.ids or None)
        _emit(res, args.json, res["draft_md"])
        return 0

    if args.cmd == "export-portable":
        res = export_portable_bundle(root, Path(args.target_dir))
        _emit(res, args.json, f"已导出纯净换机包: {res['target_dir']} ({human_bytes(res['total_bytes'])})")
        return 0

    if args.cmd == "trash-list":
        rows = db.list_archives(only_deleted=True)
        lines = [
            f"- {r['id']} | {r['semester']} | {r['name']} | {r['file_count']} files | {human_bytes(r['compressed_bytes'])} | deleted {r.get('deleted_at', '')}"
            for r in rows
        ]
        _emit(rows, args.json, "\n".join(lines) if lines else "回收站为空。")
        return 0

    if args.cmd == "trash":
        res = trash_archive(root, args.archive_id)
        _emit(res, args.json, f"已移入回收站: {args.archive_id}")
        return 0

    if args.cmd == "trash-restore":
        res = restore_from_trash(root, args.archive_id)
        _emit(res, args.json, f"已从回收站恢复: {args.archive_id}")
        return 0

    if args.cmd == "trash-purge":
        ok = purge_trash_archive(root, args.archive_id)
        _emit({"ok": ok, "archive_id": args.archive_id}, args.json, "已彻底删除。" if ok else "未找到该归档。")
        return 0 if ok else 1

    if args.cmd == "trash-empty":
        res = empty_trash(root)
        _emit(res, args.json, f"已清空回收站：共 {res['purged_count']} 项，释放 {human_bytes(res['freed_bytes'])}")
        return 0

    return 1
