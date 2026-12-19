"""作业代码偏好离线分析器：生成 <60 行的 coding-style.md 草稿。"""

from __future__ import annotations

import ast
import os
import re
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from .db import VaultDB
from .paths import from_rel, get_db_path, get_style_file, load_config

CODE_SUFFIXES = {
    ".py": "Python",
    ".c": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".h": "C/C++ Header",
    ".hpp": "C++ Header",
    ".java": "Java",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".jsx": "JavaScript (React)",
    ".go": "Go",
    ".rs": "Rust",
    ".sql": "SQL",
    ".m": "MATLAB",
    ".r": "R",
}

_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_CAMEL_RE = re.compile(r"\b[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*\b")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _read_code(path: Path) -> str | None:
    try:
        if path.stat().st_size > 200_000:
            return None
        raw = path.read_bytes()
        if b"\x00" in raw[:2048]:
            return None
        for enc in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
    except OSError:
        return None
    return None


def _build_style_report(
    scanned_files: int,
    lang_files: Counter[str],
    indent_counter: Counter[str],
    snake_count: int,
    camel_count: int,
    comment_lines: int,
    cjk_comment_lines: int,
    code_lines: int,
    py_funcs: int,
    py_typed_funcs: int,
    py_imports: Counter[str],
    source_desc: str = "手写源码文件",
) -> dict[str, Any]:
    top_indent = indent_counter.most_common(1)[0][0] if indent_counter else "4 spaces"
    naming_pref = (
        "snake_case 为主"
        if snake_count >= camel_count * 1.2
        else ("camelCase 为主" if camel_count >= snake_count * 1.2 else "混合（snake_case 与 camelCase）")
    )
    comment_ratio = (comment_lines / max(1, code_lines + comment_lines)) * 100.0
    cjk_ratio = (cjk_comment_lines / max(1, comment_lines)) * 100.0 if comment_lines else 0.0
    py_type_ratio = (py_typed_funcs / max(1, py_funcs)) * 100.0 if py_funcs else 0.0

    lang_line = ", ".join(f"{k}({v})" for k, v in lang_files.most_common(6)) or "未检测到代码文件"
    top_pkgs = ", ".join(f"`{k}`" for k, _ in py_imports.most_common(8)) or "无"
    comment_lang = (
        "中文注释为主"
        if cjk_ratio >= 55
        else ("英文注释为主" if comment_lines and cjk_ratio <= 25 else "中英混合注释")
    )

    draft_lines = [
        "# 个人代码风格偏好（Garbage Can 共享规则）",
        "",
        f"> 基于 {scanned_files} 个{source_desc}离线统计生成，可自由增删修改。",
        "",
        "## 语言与排版",
        f"- 常用语言：{lang_line}",
        f"- 缩进偏好：{top_indent}",
        f"- 命名习惯：{naming_pref}",
        f"- 注释风格：{comment_lang}（注释占比约 {comment_ratio:.1f}%）",
    ]
    if py_funcs > 0:
        type_note = "偏好写类型注解" if py_type_ratio >= 45 else "函数签名简洁，仅在关键处加类型注解"
        draft_lines.extend(
            [
                "",
                "## Python 习惯",
                f"- 类型注解：{type_note}（当前约 {py_type_ratio:.0f}% 函数含注解）",
                f"- 常用库：{top_pkgs}",
            ]
        )

    draft_lines.extend(
        [
            "",
            "## 通用作业约定",
            "- 保持实现简洁直白，避免过度抽象、花哨语法糖和无关重构。",
            "- 优先只使用课程允许的标准库与已有依赖，关键逻辑加简短说明。",
            "- 不修改老师脚手架已定义的接口签名与目录约定。",
        ]
    )

    return {
        "scanned_files": scanned_files,
        "languages": dict(lang_files.most_common()),
        "indent": top_indent,
        "naming": naming_pref,
        "comment_ratio_pct": round(comment_ratio, 1),
        "cjk_comment_pct": round(cjk_ratio, 1),
        "py_type_pct": round(py_type_ratio, 1),
        "top_py_imports": [k for k, _ in py_imports.most_common(10)],
        "draft_md": "\n".join(draft_lines) + "\n",
    }


def _decode_raw(raw: bytes) -> str | None:
    if len(raw) > 200_000 or b"\x00" in raw[:2048]:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return None


def _accumulate_code(
    text: str,
    suffix: str,
    lang: str,
    lang_files: Counter[str],
    indent_counter: Counter[str],
    py_imports: Counter[str],
    counters: list[int],
) -> None:
    # counters = [scanned_files, snake_count, camel_count, comment_lines, cjk_comment_lines, code_lines, py_funcs, py_typed_funcs]
    counters[0] += 1
    lang_files[lang] += 1
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if line.startswith("\t"):
            indent_counter["Tab"] += 1
        elif line.startswith("    "):
            indent_counter["4 spaces"] += 1
        elif line.startswith("  ") and not line.startswith("   "):
            indent_counter["2 spaces"] += 1

        if stripped.startswith(("#", "//", "/*", "*", "<!--")):
            counters[3] += 1
            if _CJK_RE.search(stripped):
                counters[4] += 1
        else:
            counters[5] += 1
            counters[1] += len(_SNAKE_RE.findall(stripped))
            counters[2] += len(_CAMEL_RE.findall(stripped))

    if suffix.lower() == ".py":
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    counters[6] += 1
                    if node.returns is not None or any(a.annotation is not None for a in node.args.args):
                        counters[7] += 1
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        py_imports[alias.name.split(".")[0]] += 1
                elif isinstance(node, ast.ImportFrom) and node.module:
                    py_imports[node.module.split(".")[0]] += 1
        except SyntaxError:
            pass


def analyze_style(root: Path, target_dirs: list[Path]) -> dict[str, Any]:
    cfg = load_config(root)
    excl_d = {d.lower() for d in cfg.get("exclude_dirs", [])}
    lang_files: Counter[str] = Counter()
    indent_counter: Counter[str] = Counter()
    py_imports: Counter[str] = Counter()
    counters = [0, 0, 0, 0, 0, 0, 0, 0]

    for base in target_dirs:
        p = Path(base).resolve()
        if not p.is_dir():
            continue
        for r, dirs, files in os.walk(p, topdown=True, onerror=lambda _e: None):
            dirs[:] = [d for d in dirs if d.lower() not in excl_d]
            for fn in files:
                fp = Path(r) / fn
                lang = CODE_SUFFIXES.get(fp.suffix.lower())
                if not lang:
                    continue
                text = _read_code(fp)
                if not text:
                    continue
                _accumulate_code(text, fp.suffix, lang, lang_files, indent_counter, py_imports, counters)

    return _build_style_report(
        counters[0], lang_files, indent_counter, counters[1], counters[2],
        counters[3], counters[4], counters[5], counters[6], counters[7], py_imports,
        source_desc="手写源码文件",
    )


def analyze_style_from_archives(root: Path, archive_ids: list[str] | None = None) -> dict[str, Any]:
    """直接流式从冷桶归档 ZIP 中扫描历史作业代码偏好（无需先解压到磁盘）。"""
    db = VaultDB(get_db_path(root))
    archives = db.list_archives()
    if archive_ids:
        want = set(archive_ids)
        archives = [a for a in archives if a["id"] in want]

    lang_files: Counter[str] = Counter()
    indent_counter: Counter[str] = Counter()
    py_imports: Counter[str] = Counter()
    counters = [0, 0, 0, 0, 0, 0, 0, 0]

    for arch in archives:
        try:
            zp = from_rel(root, arch["zip_rel_path"])
        except Exception:
            continue
        if not zp.is_file():
            continue
        try:
            with zipfile.ZipFile(zp, mode="r") as zf:
                for info in zf.infolist():
                    if info.is_dir() or info.file_size > 200_000:
                        continue
                    suf = Path(info.filename).suffix.lower()
                    lang = CODE_SUFFIXES.get(suf)
                    if not lang:
                        continue
                    with zf.open(info, mode="r") as fp:
                        text = _decode_raw(fp.read())
                    if not text:
                        continue
                    _accumulate_code(text, suf, lang, lang_files, indent_counter, py_imports, counters)
        except Exception:
            continue

    return _build_style_report(
        counters[0], lang_files, indent_counter, counters[1], counters[2],
        counters[3], counters[4], counters[5], counters[6], counters[7], py_imports,
        source_desc="冷桶历史归档源码文件",
    )


def export_style_sample_pack(
    root: Path,
    dirs: list[Path] | None = None,
    archive_ids: list[str] | None = None,
    max_chars: int = 12000,
) -> str:
    """提取代表性手写源码样本，输出精简 Markdown 样本包供 AI 深度提炼风格偏好。"""
    cfg = load_config(root)
    excl_d = {d.lower() for d in cfg.get("exclude_dirs", [])}
    lines = [
        "# 手写代码风格样本包（Garbage Can）",
        "",
        "请阅读以下源码样本，提炼出 `< 60` 行的个人编码风格规则（命名/排版/注释语言与密度/常用写法/错误处理偏好/雷区）。",
        "",
    ]
    used = sum(len(x) + 1 for x in lines)
    per_file_cap = 1600

    # 先扫目录
    for base in (dirs or []):
        p = Path(base).resolve()
        if not p.is_dir():
            continue
        for r, dlist, files in os.walk(p, topdown=True, onerror=lambda _e: None):
            dlist[:] = [d for d in dlist if d.lower() not in excl_d]
            for fn in sorted(files):
                if used >= max_chars:
                    break
                fp = Path(r) / fn
                if fp.suffix.lower() not in CODE_SUFFIXES:
                    continue
                txt = _read_code(fp)
                if not txt:
                    continue
                rel = fp.relative_to(p).as_posix()
                snippet = txt[:per_file_cap]
                block = f"## `{rel}`\n```\n{snippet}\n```\n"
                lines.append(block)
                used += len(block)

    # 再流式扫冷桶归档
    if archive_ids is not None or not dirs:
        db = VaultDB(get_db_path(root))
        archives = db.list_archives()
        if archive_ids:
            want = set(archive_ids)
            archives = [a for a in archives if a["id"] in want]
        for arch in archives:
            if used >= max_chars:
                break
            try:
                zp = from_rel(root, arch["zip_rel_path"])
            except Exception:
                continue
            if not zp.is_file():
                continue
            try:
                with zipfile.ZipFile(zp, mode="r") as zf:
                    for info in zf.infolist():
                        if used >= max_chars:
                            break
                        if info.is_dir() or info.file_size > 200_000:
                            continue
                        if Path(info.filename).suffix.lower() not in CODE_SUFFIXES:
                            continue
                        with zf.open(info, mode="r") as fp:
                            txt = _decode_raw(fp.read())
                        if not txt:
                            continue
                        snippet = txt[:per_file_cap]
                        block = f"## [{arch['name']}] `{info.filename}`\n```\n{snippet}\n```\n"
                        lines.append(block)
                        used += len(block)
            except Exception:
                continue

    return "\n".join(lines)[:max_chars]


def read_style(root: Path) -> str:
    p = get_style_file(root)
    if not p.is_file():
        return ""
    return p.read_text(encoding="utf-8")


def save_style(root: Path, content: str) -> Path:
    p = get_style_file(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text((content or "").strip() + "\n", encoding="utf-8")
    return p
