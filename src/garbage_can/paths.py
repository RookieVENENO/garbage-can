"""根目录定位、全相对路径转换、安全路径拼接与配置读写。

核心约束：数据库与配置中绝不写入硬编码盘符，换电脑/换盘符零报错。
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "default_semester": "2026-Fall",
    "exclude_dirs": [
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".cache",
    ],
    "exclude_files": [
        "Thumbs.db",
        ".DS_Store",
        "desktop.ini",
    ],
    "skip_large_installer_mb": 30,
    "installer_extensions": [
        ".exe",
        ".msi",
        ".msix",
        ".iso",
        ".img",
        ".dmg",
        ".cab",
        ".deb",
        ".rpm",
        ".pkg",
        ".apk",
    ],
    "stored_extensions": [
        ".pdf",
        ".pptx",
        ".docx",
        ".xlsx",
        ".zip",
        ".7z",
        ".rar",
        ".gz",
        ".bz2",
        ".xz",
        ".zst",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".mp4",
        ".mkv",
        ".avi",
        ".mov",
        ".mp3",
        ".wav",
        ".flac",
        ".ogg",
        ".whl",
        ".jar",
        ".war",
        ".pyc",
        ".pyo",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
    ],
    "max_text_bytes": 524288,  # 512 KB
    "max_pdf_pages": 200,
    "obsidian_export_dir": "obsidian-backup",
}

LAYOUT_DIRS = (
    "workspace",
    "archives",
    "trash",
    "restored",
    "obsidian-backup",
    "shared/rules",
    "shared/skills/garbage-can",
)


def resolve_root() -> Path:
    """定位 Garbage Can 数据根目录。

    优先级：
    1. 环境变量 GARBAGE_CAN_HOME
    2. PyInstaller 打包运行：检查 exe.parent 与 exe.parent.parent（含 vault_config.json 或 workspace）
    3. 源码运行：从 src/garbage_can/paths.py 向上两级定位
    """
    env_home = os.environ.get("GARBAGE_CAN_HOME", "").strip()
    if env_home:
        return Path(env_home).resolve()

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for candidate in (exe_dir, exe_dir.parent):
            if (candidate / "vault_config.json").is_file() or (candidate / "workspace").is_dir():
                return candidate
        return exe_dir.parent

    # src/garbage_can/paths.py -> parents[2] is repo root
    return Path(__file__).resolve().parents[2]


def get_web_dir() -> Path:
    """定位前端静态资源目录（兼容源码与 PyInstaller 打包）。"""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidate = Path(meipass) / "garbage_can" / "web"
            if candidate.is_dir():
                return candidate
        candidate = Path(sys.executable).resolve().parent / "_internal" / "garbage_can" / "web"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "web"


def ensure_layout(root: Path) -> None:
    """确保核心目录结构、默认配置和初始共享文件存在。"""
    root.mkdir(parents=True, exist_ok=True)
    for rel in LAYOUT_DIRS:
        (root / rel).mkdir(parents=True, exist_ok=True)

    cfg_path = root / "vault_config.json"
    if not cfg_path.is_file():
        save_config(root, dict(DEFAULT_CONFIG))

    style_path = root / "shared" / "rules" / "coding-style.md"
    if not style_path.is_file():
        style_path.write_text(
            "# 个人代码风格偏好（Garbage Can 共享规则）\n\n"
            "> 尚未扫描作业代码。你可以在 Garbage Can App 的「代码偏好 & 备份」页一键生成草稿并保存。\n\n"
            "- 保持代码简洁清晰，避免过度抽象与无关重构。\n"
            "- 优先使用项目现有依赖与约定。\n",
            encoding="utf-8",
        )

    skill_path = root / "shared" / "skills" / "garbage-can" / "SKILL.md"
    if not skill_path.is_file():
        skill_path.write_text(DEFAULT_SKILL_MD, encoding="utf-8")


DEFAULT_SKILL_MD = """---
name: garbage-can
description: 检索 Garbage Can 历史课程归档与单文件解压找回。查旧课件、历史作业或代码时使用。
---

优先使用 MCP 工具 `gc_catalog`、`gc_search`、`gc_read`、`gc_restore`、`gc_save_digest` 按需检索，每次控制 `top_k<=3`。
若当前工作站无 MCP，改用命令行：
- 目录：`__GC_EXE_CMD__ cli catalog`
- 检索：`__GC_EXE_CMD__ cli search "<关键词>" --top 3`
- 读摘要：`__GC_EXE_CMD__ cli read <archive_id>`
- 找回单文件：`__GC_EXE_CMD__ cli restore <archive_id> "<rel_path>"`
"""


def get_webview_storage_dir() -> Path:
    """将 WebView2 缓存放到系统 LocalAppData 下，绝不污染 D:\\GarbageCan\\。"""
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        p = Path(local_app) / "GarbageCan" / "webview2"
    else:
        import tempfile

        p = Path(tempfile.gettempdir()) / "GarbageCan_webview2"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_db_path(root: Path) -> Path:
    return root / "vault.db"


def get_archives_dir(root: Path) -> Path:
    return root / "archives"


def get_trash_dir(root: Path) -> Path:
    return root / "trash"


def get_workspace_dir(root: Path) -> Path:
    return root / "workspace"


def get_restored_dir(root: Path) -> Path:
    return root / "restored"


def get_shared_dir(root: Path) -> Path:
    return root / "shared"


def get_style_file(root: Path) -> Path:
    return root / "shared" / "rules" / "coding-style.md"


def get_skills_dir(root: Path) -> Path:
    return root / "shared" / "skills"


def to_rel(root: Path, path: Path) -> str:
    """转为相对 root 的 POSIX 路径（'/' 分隔）。"""
    rel = path.resolve().relative_to(root.resolve())
    return rel.as_posix()


def from_rel(root: Path, rel: str) -> Path:
    """将相对 POSIX 路径安全还原为绝对路径，拒绝路径穿越。"""
    return safe_join(root, rel)


def normalize_rel_posix(rel: str) -> str:
    """校验并规范化相对 POSIX 路径，防止 Zip Slip 或路径穿越。"""
    if not rel or "\x00" in rel:
        raise ValueError("Invalid relative path")
    # 拒绝 Windows 盘符绝对路径与 UNC 路径
    cleaned = rel.replace("\\", "/")
    if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise ValueError(f"Absolute path not allowed: {rel}")
    parts = []
    for part in PurePosixPath(cleaned).parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"Parent traversal not allowed: {rel}")
        parts.append(part)
    if not parts:
        raise ValueError(f"Empty relative path: {rel}")
    return "/".join(parts)


def safe_join(base: Path, rel: str) -> Path:
    """在 base 下安全拼接相对路径，确保解析后仍位于 base 内。"""
    norm = normalize_rel_posix(rel)
    base_resolved = base.resolve()
    target = (base_resolved / Path(*norm.split("/"))).resolve()
    try:
        target.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(f"Path escapes base directory: {rel}") from exc
    return target


def load_config(root: Path) -> dict[str, Any]:
    cfg_path = root / "vault_config.json"
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def save_config(root: Path, cfg: dict[str, Any]) -> None:
    cfg_path = root / "vault_config.json"
    tmp = cfg_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(cfg_path)


def human_bytes(n: int) -> str:
    value = float(max(0, n))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{int(n)} B"


def _clear_readonly(path: str | Path) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass


def safe_rmtree(path: Path | str, ignore_errors: bool = False) -> None:
    """安全删除目录树：自动解除 Windows 只读属性（如 .git/objects）并短暂重试。"""
    target = Path(path)
    if not target.exists() and not target.is_symlink():
        return
    if target.is_symlink() or target.is_file():
        _clear_readonly(target)
        try:
            target.unlink(missing_ok=True)
        except OSError:
            if not ignore_errors:
                raise
        return

    def _handle_remove_readonly(func: Any, p: str, _exc: Any) -> None:
        parent = os.path.dirname(p)
        if parent:
            _clear_readonly(parent)
        _clear_readonly(p)
        func(p)

    delays = (0.05, 0.15, 0.35)
    last_exc: Exception | None = None
    for attempt in range(len(delays)):
        if not target.exists() and not target.is_symlink():
            return
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(target, onexc=_handle_remove_readonly)
            else:
                shutil.rmtree(target, onerror=_handle_remove_readonly)
            return
        except Exception as exc:
            last_exc = exc
            if attempt < len(delays) - 1:
                time.sleep(delays[attempt])
    if not ignore_errors and last_exc is not None:
        raise last_exc
