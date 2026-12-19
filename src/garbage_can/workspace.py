"""热工作区管理：活跃课程与项目在 workspace/<semester>/<project> 中随取随用。"""

from __future__ import annotations

import os
import re
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .archiver import archive_directory
from .paths import from_rel, get_workspace_dir, load_config, safe_join, safe_rmtree, to_rel

_SAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_HOT_ARCHIVE_GUARD = threading.Lock()
_HOT_ARCHIVE_LOCKS: dict[str, threading.Lock] = {}


def _get_path_lock(path: Path) -> threading.Lock:
    key = str(path.resolve()).lower()
    with _HOT_ARCHIVE_GUARD:
        lock = _HOT_ARCHIVE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _HOT_ARCHIVE_LOCKS[key] = lock
        return lock


def _clean_segment(text: str, fallback: str) -> str:
    s = _SAFE_NAME_RE.sub("_", (text or "").strip()).strip(" .")
    return s or fallback


def list_hot_projects(root: Path) -> list[dict[str, Any]]:
    ws = get_workspace_dir(root)
    ws.mkdir(parents=True, exist_ok=True)
    cfg = load_config(root)
    excl_d = {d.lower() for d in cfg.get("exclude_dirs", [])}

    items: list[dict[str, Any]] = []
    for sem_dir in sorted(ws.iterdir()):
        if not sem_dir.is_dir() or sem_dir.name.startswith("."):
            continue
        for proj_dir in sorted(sem_dir.iterdir()):
            if not proj_dir.is_dir() or proj_dir.name.startswith("."):
                continue
            file_count = 0
            clean_bytes = 0
            total_bytes = 0
            latest_mtime = proj_dir.stat().st_mtime
            for r, dirs, files in os.walk(proj_dir, topdown=True, onerror=lambda _e: None):
                cur = Path(r)
                in_junk = any(part.lower() in excl_d for part in cur.relative_to(proj_dir).parts)
                for fn in files:
                    fp = cur / fn
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    total_bytes += st.st_size
                    if not in_junk:
                        file_count += 1
                        clean_bytes += st.st_size
                        if st.st_mtime > latest_mtime:
                            latest_mtime = st.st_mtime
            items.append(
                {
                    "semester": sem_dir.name,
                    "name": proj_dir.name,
                    "rel_path": to_rel(root, proj_dir),
                    "abs_path": str(proj_dir.resolve()),
                    "file_count": file_count,
                    "clean_bytes": clean_bytes,
                    "total_bytes": total_bytes,
                    "updated_at": datetime.fromtimestamp(latest_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                }
            )
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items


def create_hot_project(
    root: Path,
    semester: str,
    name: str,
    template: str = "blank",
) -> dict[str, Any]:
    cfg = load_config(root)
    sem = _clean_segment(semester, cfg.get("default_semester", "2026-Fall"))
    proj = _clean_segment(name, "NewProject")
    ws = get_workspace_dir(root)
    target = safe_join(ws, f"{sem}/{proj}")
    target.mkdir(parents=True, exist_ok=True)

    readme = target / "README.md"
    if not readme.is_file():
        readme.write_text(
            f"# {proj}\n\n- 学期：`{sem}`\n- 模板：`{template}`\n- 创建时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}\n",
            encoding="utf-8",
        )

    if template == "python":
        (target / "src").mkdir(exist_ok=True)
        main_py = target / "src" / "main.py"
        if not main_py.is_file():
            main_py.write_text(
                '"""项目入口。"""\n\n\ndef main() -> None:\n    print("Hello from ' + proj + '")\n\n\nif __name__ == "__main__":\n    main()\n',
                encoding="utf-8",
            )
    elif template == "cpp":
        (target / "src").mkdir(exist_ok=True)
        main_cpp = target / "src" / "main.cpp"
        if not main_cpp.is_file():
            main_cpp.write_text(
                '#include <iostream>\n\nint main() {\n    std::cout << "Hello from ' + proj + '\\n";\n    return 0;\n}\n',
                encoding="utf-8",
            )
    elif template == "notes":
        (target / "slides").mkdir(exist_ok=True)
        (target / "notes").mkdir(exist_ok=True)
        (target / "homework").mkdir(exist_ok=True)

    return {
        "semester": sem,
        "name": proj,
        "rel_path": to_rel(root, target),
        "abs_path": str(target.resolve()),
        "template": template,
    }


def archive_hot_project(
    root: Path,
    rel_path: str,
    course: str = "",
    tags: str = "",
    remove_source: bool = True,
) -> dict[str, Any]:
    """将热区项目压入冷桶；默认在校验冷桶 ZIP 完整后直接移出热区（随时可一键解冻）。"""
    proj_path = safe_join(root, rel_path)
    ws_resolved = get_workspace_dir(root).resolve()
    try:
        rel_in_ws = proj_path.relative_to(ws_resolved)
    except ValueError as exc:
        raise ValueError("只能从热工作区 workspace/ 中转入冷桶") from exc
    if not proj_path.is_dir():
        raise FileNotFoundError(f"热区项目不存在: {proj_path}")

    lock = _get_path_lock(proj_path)
    if not lock.acquire(blocking=False):
        raise RuntimeError("该项目正在归档中，请等待当前任务完成")

    try:
        parts = rel_in_ws.parts
        semester = parts[0] if len(parts) >= 2 else load_config(root).get("default_semester", "2026-Fall")
        name = proj_path.name

        arch = archive_directory(
            root=root,
            source_dir=proj_path,
            name=name,
            semester=semester,
            course=course or name,
            tags=tags,
        )

        removed_source = False
        remove_warning = ""
        if remove_source and arch and arch.get("id"):
            zip_rel = arch.get("zip_rel_path") or ""
            zp = from_rel(root, zip_rel) if zip_rel else None
            zip_ok = False
            expected_files = int(arch.get("file_count") or 0)
            if zp and zp.is_file() and zp.stat().st_size > 0:
                try:
                    with zipfile.ZipFile(zp, mode="r") as zf:
                        zip_ok = len(zf.namelist()) >= expected_files
                except Exception:
                    zip_ok = False
            if zip_ok:
                try:
                    safe_rmtree(proj_path, ignore_errors=False)
                    removed_source = True
                except Exception as exc:
                    remove_warning = f"冷桶归档已完整成功，但移除热区原目录时部分文件被占用未能删净：{exc}"
            else:
                remove_warning = "冷桶归档记录已生成，但 ZIP 校验未通过，已安全保留热区原目录"

        return {**arch, "removed_source": removed_source, "remove_warning": remove_warning}
    finally:
        lock.release()
