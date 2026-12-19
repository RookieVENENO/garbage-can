"""垃圾过滤扫描、分层 ZIP UTF-8 打包压缩、单文件/整包安全解压找回、骨架导出与便携换机包导出。"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .db import VaultDB
from .extractors import build_digest_md, chunk_text, classify_ext, extract_file
from .paths import (
    from_rel,
    get_archives_dir,
    get_db_path,
    get_restored_dir,
    get_trash_dir,
    get_workspace_dir,
    load_config,
    normalize_rel_posix,
    safe_join,
    safe_rmtree,
    to_rel,
)

_SLUG_RE = re.compile(r"[^\w\u4e00-\u9fff-]+")
_SAFE_FOLDER_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _slugify(name: str) -> str:
    s = _SLUG_RE.sub("_", (name or "archive").strip()).strip("_")
    return s[:40] or "archive"


def _clean_folder_name(text: str, fallback: str) -> str:
    s = _SAFE_FOLDER_RE.sub("_", (text or "").strip()).strip(" .")
    return s or fallback


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(65536)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _dir_stats_fast(dir_path: Path) -> tuple[int, int]:
    """统计将被跳过的缓存目录文件数与体积（容忍 Windows 长路径/权限错误）。"""
    count = 0
    total = 0
    for r, _dirs, files in os.walk(dir_path, onerror=lambda _e: None):
        for fn in files:
            try:
                total += (Path(r) / fn).stat().st_size
                count += 1
            except OSError:
                continue
    return count, total


def _resolve_filter_rules(
    cfg: dict[str, Any],
    exclude_dirs: list[str] | None,
    exclude_files: list[str] | None,
    skip_large_installer_mb: int | float | None,
    skip_nothing: bool,
) -> tuple[set[str], set[str], set[str], int]:
    """返回 (excl_dirs, excl_files, installer_exts, installer_threshold_bytes)。"""
    if skip_nothing:
        return set(), set(), set(), 0
    excl_d = {d.lower() for d in (exclude_dirs if exclude_dirs is not None else cfg.get("exclude_dirs", []))}
    excl_f = {f.lower() for f in (exclude_files if exclude_files is not None else cfg.get("exclude_files", []))}
    inst_exts = {e.lower() for e in cfg.get("installer_extensions", [])}
    mb = cfg.get("skip_large_installer_mb", 30) if skip_large_installer_mb is None else skip_large_installer_mb
    threshold = int(float(mb) * 1024 * 1024) if mb and float(mb) > 0 else 0
    return excl_d, excl_f, inst_exts, threshold


def _is_large_installer(fp: Path, size_bytes: int, inst_exts: set[str], threshold_bytes: int) -> bool:
    if threshold_bytes <= 0:
        return False
    return fp.suffix.lower() in inst_exts and size_bytes >= threshold_bytes


def scan_preview(
    source_dir: Path,
    exclude_dirs: list[str] | None = None,
    exclude_files: list[str] | None = None,
    skip_large_installer_mb: int | float | None = 30,
    skip_nothing: bool = False,
    root: Path | None = None,
) -> dict[str, Any]:
    """扫描源目录，预览将收录的文件与将跳过的纯依赖缓存/大型安装包。"""
    src = Path(source_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"目录不存在: {src}")

    cfg = load_config(root) if root is not None else {
        "exclude_dirs": ["node_modules", ".venv", "venv", "__pycache__", ".cache"],
        "exclude_files": ["Thumbs.db", ".DS_Store", "desktop.ini"],
        "skip_large_installer_mb": 30,
        "installer_extensions": [".exe", ".msi", ".msix", ".iso", ".img", ".dmg", ".cab", ".deb", ".rpm", ".pkg", ".apk"],
    }
    excl_d, excl_f, inst_exts, inst_threshold = _resolve_filter_rules(
        cfg, exclude_dirs, exclude_files, skip_large_installer_mb, skip_nothing
    )

    keep_count = 0
    keep_bytes = 0
    skip_count = 0
    skip_bytes = 0
    skipped_dirs: list[dict[str, Any]] = []
    skipped_installers: list[dict[str, Any]] = []
    categories: Counter[str] = Counter()

    for root_s, dirs, files in os.walk(src, topdown=True, onerror=lambda _e: None):
        cur = Path(root_s)
        kept_dirs: list[str] = []
        for d in dirs:
            if d.lower() in excl_d:
                dp = cur / d
                c, b = _dir_stats_fast(dp)
                skip_count += c
                skip_bytes += b
                skipped_dirs.append(
                    {
                        "rel_path": dp.relative_to(src).as_posix(),
                        "file_count": c,
                        "bytes": b,
                    }
                )
            else:
                kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fn in files:
            fp = cur / fn
            try:
                st = fp.stat()
            except OSError:
                continue
            if fn.lower() in excl_f:
                skip_count += 1
                skip_bytes += st.st_size
                continue
            if _is_large_installer(fp, st.st_size, inst_exts, inst_threshold):
                skip_count += 1
                skip_bytes += st.st_size
                skipped_installers.append(
                    {
                        "rel_path": fp.relative_to(src).as_posix(),
                        "bytes": st.st_size,
                    }
                )
                continue
            keep_count += 1
            keep_bytes += st.st_size
            categories[classify_ext(fp.suffix)] += 1

    return {
        "source_dir": str(src),
        "name": src.name,
        "file_count": keep_count,
        "keep_bytes": keep_bytes,
        "skipped_count": skip_count,
        "skipped_bytes": skip_bytes,
        "total_bytes": keep_bytes + skip_bytes,
        "skipped_dirs": sorted(skipped_dirs, key=lambda x: x["bytes"], reverse=True)[:30],
        "skipped_installers": sorted(skipped_installers, key=lambda x: x["bytes"], reverse=True)[:30],
        "categories": dict(categories.most_common()),
        "skip_nothing": skip_nothing,
        "skip_large_installer_mb": 0 if skip_nothing else (cfg.get("skip_large_installer_mb", 30) if skip_large_installer_mb is None else skip_large_installer_mb),
    }


def archive_directory(
    root: Path,
    source_dir: Path,
    name: str,
    semester: str,
    course: str = "",
    tags: str = "",
    exclude_dirs: list[str] | None = None,
    exclude_files: list[str] | None = None,
    skip_large_installer_mb: int | float | None = None,
    skip_nothing: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """将源目录瘦身打包为标准 UTF-8 ZIP，并建立离线中文 FTS5 索引。

    安全承诺：绝不删除 source_dir 中的任何原文件。
    """
    src = Path(source_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"源目录不存在: {src}")

    cfg = load_config(root)
    excl_d, excl_f, inst_exts, inst_threshold = _resolve_filter_rules(
        cfg, exclude_dirs, exclude_files, skip_large_installer_mb, skip_nothing
    )
    stored_exts = {e.lower() for e in cfg.get("stored_extensions", [])}
    max_text_bytes = int(cfg.get("max_text_bytes", 524288))
    max_pdf_pages = int(cfg.get("max_pdf_pages", 200))

    semester_clean = _slugify(semester or cfg.get("default_semester", "2026-Fall"))
    name_clean = (name or src.name).strip() or src.name
    archive_id = f"gc_{uuid.uuid4().hex[:10]}"
    zip_name = f"{_slugify(name_clean)}_{archive_id[-6:]}.zip"

    archive_folder = get_archives_dir(root) / semester_clean
    archive_folder.mkdir(parents=True, exist_ok=True)
    zip_path = archive_folder / zip_name
    zip_rel_path = to_rel(root, zip_path)

    to_pack: list[tuple[Path, str, int, str]] = []
    skipped_count = 0
    skipped_bytes = 0
    original_bytes = 0

    for root_s, dirs, files in os.walk(src, topdown=True, onerror=lambda _e: None):
        cur = Path(root_s)
        kept_dirs: list[str] = []
        for d in dirs:
            if d.lower() in excl_d:
                c, b = _dir_stats_fast(cur / d)
                skipped_count += c
                skipped_bytes += b
            else:
                kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fn in files:
            fp = cur / fn
            try:
                st = fp.stat()
            except OSError:
                continue
            if fn.lower() in excl_f:
                skipped_count += 1
                skipped_bytes += st.st_size
                continue
            if _is_large_installer(fp, st.st_size, inst_exts, inst_threshold):
                skipped_count += 1
                skipped_bytes += st.st_size
                continue
            rel = fp.relative_to(src).as_posix()
            mtime = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds")
            to_pack.append((fp, rel, st.st_size, mtime))
            original_bytes += st.st_size

    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db = VaultDB(get_db_path(root))

    db.insert_archive(
        {
            "id": archive_id,
            "name": name_clean,
            "semester": semester_clean,
            "course": (course or "").strip(),
            "tags": (tags or "").strip(),
            "zip_rel_path": zip_rel_path,
            "source_name": src.name,
            "original_bytes": original_bytes,
            "skipped_bytes": skipped_bytes,
            "compressed_bytes": 0,
            "file_count": len(to_pack),
            "skipped_count": skipped_count,
            "digest_md": "",
            "created_at": created_at,
        }
    )

    files_meta: list[dict[str, Any]] = []
    total = len(to_pack)
    try:
        with zipfile.ZipFile(zip_path, mode="w", allowZip64=True) as zf, db.connect() as conn:
            for idx, (fp, rel, size_bytes, mtime) in enumerate(to_pack, start=1):
                ext = fp.suffix.lower()
                compress_type = zipfile.ZIP_STORED if ext in stored_exts else zipfile.ZIP_DEFLATED
                kwargs = {"compresslevel": 9} if compress_type == zipfile.ZIP_DEFLATED else {}
                zf.write(fp, arcname=rel, compress_type=compress_type, **kwargs)

                sha = _sha256_file(fp)
                category, text, parse_note = extract_file(
                    fp,
                    max_text_bytes=max_text_bytes,
                    max_pdf_pages=max_pdf_pages,
                )
                chunks = chunk_text(text) if text.strip() else []
                meta = {
                    "rel_path": rel,
                    "ext": ext,
                    "category": category,
                    "size_bytes": size_bytes,
                    "sha256": sha,
                    "mtime": mtime,
                    "has_text": bool(text.strip()),
                    "parse_note": parse_note,
                }
                db.insert_file_and_chunks(archive_id, meta, chunks, conn=conn)
                files_meta.append(meta)
                if progress_cb:
                    progress_cb(idx, total, rel)
    except Exception:
        db.delete_archive(archive_id)
        if zip_path.is_file():
            zip_path.unlink(missing_ok=True)
        raise

    compressed_bytes = zip_path.stat().st_size if zip_path.is_file() else 0
    digest_md = build_digest_md(
        name=name_clean,
        semester=semester_clean,
        course=(course or "").strip(),
        tags=(tags or "").strip(),
        files_meta=files_meta,
        skipped_count=skipped_count,
        original_bytes=original_bytes,
        skipped_bytes=skipped_bytes,
        compressed_bytes=compressed_bytes,
    )
    with db.connect() as conn:
        conn.execute(
            "UPDATE archives SET compressed_bytes = ?, digest_md = ? WHERE id = ?",
            (compressed_bytes, digest_md, archive_id),
        )

    return db.get_archive(archive_id) or {}


def restore_file(
    root: Path,
    archive_id: str,
    rel_path: str,
    target_dir: Path | None = None,
) -> Path:
    """从归档 ZIP 中 O(1) 安全解压单个文件（严格防 Zip Slip）。"""
    norm_rel = normalize_rel_posix(rel_path)
    db = VaultDB(get_db_path(root))
    arch = db.get_archive(archive_id)
    if not arch:
        raise KeyError(f"未找到归档记录: {archive_id}")

    zip_path = from_rel(root, arch["zip_rel_path"])
    if not zip_path.is_file():
        raise FileNotFoundError(f"归档包缺失: {zip_path}")

    out_base = Path(target_dir).resolve() if target_dir else (get_restored_dir(root) / archive_id)
    out_base.mkdir(parents=True, exist_ok=True)
    dest_path = safe_join(out_base, norm_rel)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, mode="r") as zf:
        if norm_rel not in zf.namelist():
            raise FileNotFoundError(f"归档包内不存在文件: {norm_rel}")
        with zf.open(norm_rel, mode="r") as src_fp, dest_path.open("wb") as dst_fp:
            shutil.copyfileobj(src_fp, dst_fp, length=65536)

    return dest_path


def restore_archive(
    root: Path,
    archive_id: str,
    to_workspace: bool = False,
    semester: str = "",
    target_dir: Path | None = None,
    overwrite: bool = False,
) -> Path:
    """安全解压整个归档包到 restored/<id>_full/ 或热工作区 workspace/<semester>/<name>/。

    解冻回热工作区时保留原可读名称，且在目录已存在且非空时自动追加 `(解冻)` 后缀防覆盖。
    """
    db = VaultDB(get_db_path(root))
    arch = db.get_archive(archive_id)
    if not arch:
        raise KeyError(f"未找到归档记录: {archive_id}")

    zip_path = from_rel(root, arch["zip_rel_path"])
    if not zip_path.is_file():
        raise FileNotFoundError(f"归档包缺失: {zip_path}")

    if target_dir is not None:
        out_base = Path(target_dir).resolve()
    elif to_workspace:
        ws_root = get_workspace_dir(root)
        sem = _clean_folder_name(
            semester or arch.get("semester") or load_config(root).get("default_semester", "2026-Fall"),
            "2026-Fall",
        )
        proj = _clean_folder_name(arch.get("name") or archive_id, archive_id)
        candidate = safe_join(ws_root, f"{sem}/{proj}")
        if not overwrite and candidate.exists() and any(candidate.iterdir()):
            idx = 1
            while True:
                suffix = " (解冻)" if idx == 1 else f" (解冻 {idx})"
                alt = safe_join(ws_root, f"{sem}/{proj}{suffix}")
                if not alt.exists() or not any(alt.iterdir()):
                    candidate = alt
                    break
                idx += 1
        out_base = candidate
    else:
        out_base = get_restored_dir(root) / f"{archive_id}_full"

    out_base.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, mode="r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            norm = normalize_rel_posix(member.filename)
            dest = safe_join(out_base, norm)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, mode="r") as src_fp, dest.open("wb") as dst_fp:
                shutil.copyfileobj(src_fp, dst_fp, length=65536)

    return out_base


def export_archive_skeleton(root: Path, archive_id: str, max_chars: int = 12000) -> str:
    """提取归档的极简文本骨架（供 AI 深度提炼知识要点卡片后写回 digest_md）。"""
    db = VaultDB(get_db_path(root))
    arch = db.get_archive(archive_id)
    if not arch:
        raise KeyError(f"未找到归档记录: {archive_id}")
    files = db.list_archive_files(archive_id)

    lines = [
        f"# 待提炼课程骨架：{arch['name']}",
        f"- 归档 ID：`{archive_id}` | 学期：`{arch['semester']}` | 课程：`{arch.get('course') or arch['name']}`",
        f"- 文件数：{len(files)} | 标签：{arch.get('tags') or '无'}",
        "",
        "请将以下内容浓缩为 300~800 字的高密度知识卡片（核心概念、公式/算法要点、典型作业模式），",
        f"完成后调用 `gc_save_digest(archive_id='{archive_id}', digest_md=...)` 写回冷桶。",
        "",
    ]
    used = sum(len(x) + 1 for x in lines)
    per_file_cap = max(300, min(1400, (max_chars - used) // max(1, min(len(files), 16))))

    for f in files:
        if used >= max_chars:
            lines.append("...（已达骨架长度上限）")
            break
        rel = f["rel_path"]
        if not f.get("has_text"):
            entry = f"## `{rel}` ({f['category']}, 二进制/无正文)\n"
            lines.append(entry)
            used += len(entry)
            continue
        txt = (db.get_file_text(archive_id, rel) or "").strip()
        sample = txt[:per_file_cap]
        if len(txt) > per_file_cap:
            sample += "\n...（截断）"
        entry = f"## `{rel}` ({f['category']})\n{sample}\n"
        lines.append(entry)
        used += len(entry)

    return "\n".join(lines)[:max_chars]


def export_portable_bundle(root: Path, target_dir: Path) -> dict[str, Any]:
    """导出纯净跨机/重装迁移包：仅包含 app/ + 数据 + 共享中心，剔除 .venv / src / tests / restored / 缓存。"""
    dst = Path(target_dir).resolve()
    dst.mkdir(parents=True, exist_ok=True)
    # 防止把自己拷贝进自己
    try:
        dst.relative_to(root.resolve())
        if dst != root.resolve():
            raise ValueError("目标目录不能位于 Garbage Can 根目录内部")
    except ValueError as exc:
        if "不能位于" in str(exc):
            raise

    include_dirs = ("app", "workspace", "archives", "shared", "obsidian-backup")
    include_files = ("vault.db", "vault_config.json", "Install-NewPC.bat", "README.md")

    copied_bytes = 0
    copied_items: list[str] = []

    for dname in include_dirs:
        src_d = root / dname
        if not src_d.is_dir():
            continue
        dst_d = dst / dname
        if dst_d.exists():
            safe_rmtree(dst_d)
        shutil.copytree(src_d, dst_d)
        _, b = _dir_stats_fast(dst_d)
        copied_bytes += b
        copied_items.append(f"{dname}/")

    for fname in include_files:
        src_f = root / fname
        if not src_f.is_file():
            continue
        shutil.copy2(src_f, dst / fname)
        copied_bytes += src_f.stat().st_size
        copied_items.append(fname)

    # 创建空的 restored / trash 目录（不搬回收站）
    (dst / "restored").mkdir(exist_ok=True)
    (dst / "trash").mkdir(exist_ok=True)

    return {
        "target_dir": str(dst),
        "copied_items": copied_items,
        "total_bytes": copied_bytes,
    }


def trash_archive(root: Path, archive_id: str) -> dict[str, Any]:
    """软删除冷归档：将 ZIP 移至 trash/ 并标记 deleted_at，对搜索/MCP/导出隐身。"""
    db = VaultDB(get_db_path(root))
    arch = db.get_archive(archive_id, include_deleted=False)
    if not arch:
        raise KeyError(f"未找到活跃归档记录: {archive_id}")

    orig_rel = arch.get("zip_rel_path") or ""
    trash_rel = orig_rel
    if orig_rel:
        zp = from_rel(root, orig_rel)
        if zp.is_file():
            tdir = get_trash_dir(root)
            tdir.mkdir(parents=True, exist_ok=True)
            dest = tdir / f"{archive_id}_{zp.name}"
            if dest.exists():
                dest = tdir / f"{archive_id}_{uuid.uuid4().hex[:6]}_{zp.name}"
            shutil.move(str(zp), str(dest))
            trash_rel = to_rel(root, dest)

    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated = db.mark_archive_trashed(
        archive_id=archive_id,
        deleted_at=now_iso,
        trash_zip_rel_path=trash_rel,
        orig_zip_rel_path=orig_rel,
    )
    return updated or {}


def restore_from_trash(root: Path, archive_id: str) -> dict[str, Any]:
    """从回收站恢复归档至原冷桶位置，并重新对搜索/MCP 可见。"""
    db = VaultDB(get_db_path(root))
    arch = db.get_archive(archive_id, include_deleted=True)
    if not arch or not arch.get("deleted_at"):
        raise KeyError(f"回收站中未找到归档: {archive_id}")

    cur_rel = arch.get("zip_rel_path") or ""
    orig_rel = arch.get("orig_zip_rel_path") or ""
    if not orig_rel:
        sem = _slugify(arch.get("semester") or "2026-Fall")
        fname = Path(cur_rel).name or f"{_slugify(arch.get('name') or archive_id)}_{archive_id[-6:]}.zip"
        orig_rel = f"archives/{sem}/{fname}"

    dest = from_rel(root, orig_rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest = dest.with_name(f"{dest.stem}_{uuid.uuid4().hex[:4]}{dest.suffix}")
    restored_rel = to_rel(root, dest)

    if cur_rel:
        src = from_rel(root, cur_rel)
        if src.is_file():
            shutil.move(str(src), str(dest))
        elif dest.is_file():
            pass
        else:
            restored_rel = orig_rel

    updated = db.mark_archive_restored(archive_id=archive_id, zip_rel_path=restored_rel)
    return updated or {}


def purge_trash_archive(root: Path, archive_id: str) -> bool:
    """从回收站彻底删除单个归档（删除磁盘 ZIP 与全部数据库索引）。"""
    db = VaultDB(get_db_path(root))
    arch = db.get_archive(archive_id, include_deleted=True)
    if not arch:
        return False
    for rel_key in ("zip_rel_path", "orig_zip_rel_path"):
        rel = arch.get(rel_key) or ""
        if not rel:
            continue
        # 若记录仍是活跃归档，仅删 zip_rel_path；回收站记录同时确保无残留
        if rel_key == "orig_zip_rel_path" and not arch.get("deleted_at"):
            continue
        try:
            zp = from_rel(root, rel)
            if zp.is_file():
                zp.unlink(missing_ok=True)
        except Exception:
            pass
    db.delete_archive(archive_id)
    return True


def empty_trash(root: Path) -> dict[str, Any]:
    """清空整个回收站并清理 trash/ 目录中的孤儿残留。"""
    db = VaultDB(get_db_path(root))
    items = db.list_archives(only_deleted=True)
    count = 0
    freed = 0
    for it in items:
        freed += int(it.get("compressed_bytes") or 0)
        if it.get("zip_rel_path"):
            try:
                zp = from_rel(root, it["zip_rel_path"])
                if zp.is_file():
                    freed = max(freed, zp.stat().st_size)
            except Exception:
                pass
        if purge_trash_archive(root, it["id"]):
            count += 1

    tdir = get_trash_dir(root)
    orphan_freed = 0
    if tdir.is_dir():
        for entry in list(tdir.iterdir()):
            try:
                if entry.is_file() or entry.is_symlink():
                    orphan_freed += entry.stat().st_size
                    entry.unlink(missing_ok=True)
                elif entry.is_dir():
                    _, b = _dir_stats_fast(entry)
                    orphan_freed += b
                    safe_rmtree(entry, ignore_errors=True)
            except Exception:
                pass
    return {"purged_count": count, "freed_bytes": freed + orphan_freed}


def delete_archive(root: Path, archive_id: str, delete_zip: bool = True) -> bool:
    db = VaultDB(get_db_path(root))
    arch = db.delete_archive(archive_id)
    if not arch:
        return False
    if delete_zip and arch.get("zip_rel_path"):
        try:
            zp = from_rel(root, arch["zip_rel_path"])
            if zp.is_file():
                zp.unlink(missing_ok=True)
        except Exception:
            pass
    return True


def clear_restored(root: Path) -> int:
    """清空临时找回目录 restored/，返回释放字节数。"""
    rdir = get_restored_dir(root)
    freed = 0
    if not rdir.is_dir():
        return 0
    for item in list(rdir.iterdir()):
        if item.is_file():
            freed += item.stat().st_size
            item.unlink(missing_ok=True)
        elif item.is_dir():
            _, b = _dir_stats_fast(item)
            freed += b
            safe_rmtree(item, ignore_errors=True)
    return freed
