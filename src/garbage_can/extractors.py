"""全文件类型分级解析器与离线摘要生成器。

策略：
- 文档课件（PDF/PPTX/DOCX/XLSX）：离线提取正文/表格/页码标记
- Jupyter（.ipynb）：仅提取 markdown 与 code 源码，剥离巨型 Base64 图片输出
- 代码文件：安全解码，Python 附加 AST 函数/类签名骨架
- 纯文本/配置：安全解码（UTF-8 -> gb18030），超大文件截断
- 其他二进制/多媒体：不强行转码，仅索引文件名/路径词元
任何单文件解析异常绝不中断整体归档。
"""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

PDF_EXTS = {".pdf"}
PPTX_EXTS = {".pptx"}
DOCX_EXTS = {".docx"}
XLSX_EXTS = {".xlsx"}
IPYNB_EXTS = {".ipynb"}

CODE_EXTS = {
    ".py",
    ".pyw",
    ".c",
    ".cpp",
    ".cc",
    ".cxx",
    ".h",
    ".hpp",
    ".hh",
    ".java",
    ".kt",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".jsx",
    ".go",
    ".rs",
    ".cs",
    ".sql",
    ".sh",
    ".bash",
    ".ps1",
    ".bat",
    ".cmd",
    ".m",
    ".r",
    ".php",
    ".rb",
    ".swift",
    ".scala",
    ".lua",
    ".html",
    ".htm",
    ".css",
    ".scss",
    ".less",
    ".vue",
    ".svelte",
}

TEXT_EXTS = {
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".csv",
    ".tsv",
    ".json",
    ".yaml",
    ".yml",
    ".xml",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".env",
    ".tex",
    ".bib",
    ".log",
    ".svg",
}


def classify_ext(ext: str) -> str:
    e = (ext or "").lower()
    if e in PDF_EXTS:
        return "pdf"
    if e in PPTX_EXTS:
        return "pptx"
    if e in DOCX_EXTS:
        return "docx"
    if e in XLSX_EXTS:
        return "xlsx"
    if e in IPYNB_EXTS:
        return "notebook"
    if e in CODE_EXTS:
        return "code"
    if e in TEXT_EXTS:
        return "text"
    return "binary"


def _decode_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_pdf(path: Path, max_pages: int = 200) -> tuple[str, str]:
    import pymupdf

    parts: list[str] = []
    note = ""
    doc = pymupdf.open(str(path))
    try:
        total = len(doc)
        limit = min(total, max_pages)
        for i in range(limit):
            txt = (doc[i].get_text("text") or "").strip()
            if txt:
                parts.append(f"[Page {i + 1}]\n{txt}")
        if total > max_pages:
            note = f"truncated_pages:{limit}/{total}"
    finally:
        doc.close()
    return "\n\n".join(parts), note


def _extract_pptx(path: Path) -> tuple[str, str]:
    from pptx import Presentation

    prs = Presentation(str(path))
    parts: list[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = (shape.text_frame.text or "").strip()
                if t:
                    lines.append(t)
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        lines.append(" | ".join(cells))
        if lines:
            parts.append(f"[Slide {idx}]\n" + "\n".join(lines))
    return "\n\n".join(parts), ""


def _extract_docx(path: Path) -> tuple[str, str]:
    from docx import Document

    doc = Document(str(path))
    lines: list[str] = []
    for p in doc.paragraphs:
        t = (p.text or "").strip()
        if t:
            lines.append(t)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))
    return "\n\n".join(lines), ""


def _extract_xlsx(path: Path, max_sheets: int = 8, max_rows: int = 120) -> tuple[str, str]:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts: list[str] = []
    notes: list[str] = []
    try:
        names = wb.sheetnames
        if len(names) > max_sheets:
            notes.append(f"sheets:{max_sheets}/{len(names)}")
        for name in names[:max_sheets]:
            ws = wb[name]
            lines: list[str] = [f"[Sheet {name}]"]
            count = 0
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v).strip() for v in row]
                if any(vals):
                    lines.append(" | ".join(vals[:20]))
                    count += 1
                    if count >= max_rows:
                        notes.append(f"{name}:rows_truncated")
                        break
            if len(lines) > 1:
                parts.append("\n".join(lines))
    finally:
        wb.close()
    return "\n\n".join(parts), ";".join(notes)


def _extract_ipynb(path: Path, max_chars: int = 200000) -> tuple[str, str]:
    raw = _decode_bytes(path.read_bytes())
    nb = json.loads(raw)
    cells = nb.get("cells", [])
    parts: list[str] = []
    for idx, cell in enumerate(cells, start=1):
        ctype = cell.get("cell_type", "")
        if ctype not in ("markdown", "code"):
            continue
        src = cell.get("source", "")
        if isinstance(src, list):
            src = "".join(str(x) for x in src)
        src = str(src).strip()
        if not src:
            continue
        tag = "MD" if ctype == "markdown" else "CODE"
        parts.append(f"[Cell {idx} {tag}]\n{src}")
    text = "\n\n".join(parts)
    note = "outputs_stripped"
    if len(text) > max_chars:
        text = text[:max_chars]
        note += ";truncated"
    return text, note


def _python_skeleton(code: str) -> str:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ""
    lines: list[str] = []
    doc = ast.get_docstring(tree)
    if doc:
        first_line = doc.strip().splitlines()[0][:120]
        lines.append(f"# module doc: {first_line}")
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            lines.append(f"class {node.name} (methods: {', '.join(methods[:12])})")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            lines.append(f"def {node.name}({', '.join(args[:8])})")
    if not lines:
        return ""
    return "[Python Skeleton]\n" + "\n".join(lines[:40])


def _extract_plain(path: Path, category: str, max_bytes: int) -> tuple[str, str]:
    size = path.stat().st_size
    note = ""
    with path.open("rb") as f:
        data = f.read(max_bytes)
    if size > max_bytes:
        note = f"truncated_bytes:{max_bytes}/{size}"
    # 跳过疑似二进制伪装文本
    if b"\x00" in data[:4096]:
        return "", "binary_content_detected"
    text = _decode_bytes(data).strip()
    if category == "code" and path.suffix.lower() == ".py" and text:
        skel = _python_skeleton(text)
        if skel:
            text = f"{skel}\n\n{text}"
    return text, note


def extract_file(
    path: Path,
    max_text_bytes: int = 524288,
    max_pdf_pages: int = 200,
) -> tuple[str, str, str]:
    """提取单个文件文本。返回 (category, text, parse_note)。"""
    ext = path.suffix.lower()
    category = classify_ext(ext)
    if category == "binary":
        return category, "", ""
    try:
        if category == "pdf":
            text, note = _extract_pdf(path, max_pages=max_pdf_pages)
        elif category == "pptx":
            text, note = _extract_pptx(path)
        elif category == "docx":
            text, note = _extract_docx(path)
        elif category == "xlsx":
            text, note = _extract_xlsx(path)
        elif category == "notebook":
            text, note = _extract_ipynb(path)
        else:
            text, note = _extract_plain(path, category, max_bytes=max_text_bytes)
        if len(text) > max_text_bytes:
            text = text[:max_text_bytes]
            note = f"{note};text_capped".strip(";")
        return category, text, note
    except Exception as exc:
        return category, "", f"parse_error:{type(exc).__name__}"


_HEADING_RE = re.compile(r"^(#{1,6}\s+.+|\[(?:Page|Slide|Sheet|Cell|Python Skeleton)[^\]]*\])$")


def chunk_text(text: str, max_chars: int = 900, overlap: int = 100) -> list[tuple[str, str]]:
    """按标题/段落切分为紧凑文本块，返回 [(heading, content), ...]。"""
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []
    blocks = re.split(r"\n{2,}", cleaned)
    chunks: list[tuple[str, str]] = []
    cur_heading = ""
    buf: list[str] = []
    buf_len = 0

    def _flush() -> None:
        nonlocal buf, buf_len
        if buf:
            content = "\n\n".join(buf).strip()
            if content:
                chunks.append((cur_heading, content))
            if overlap > 0 and len(content) > overlap:
                tail = content[-overlap:]
                buf = [tail]
                buf_len = len(tail)
            else:
                buf = []
                buf_len = 0

    for blk in blocks:
        blk = blk.strip()
        if not blk:
            continue
        first_line = blk.splitlines()[0].strip()
        if _HEADING_RE.match(first_line):
            if buf_len >= 120:
                _flush()
            cur_heading = first_line[:120]

        if len(blk) > max_chars:
            if buf:
                _flush()
            step = max(200, max_chars - overlap)
            for i in range(0, len(blk), step):
                part = blk[i : i + max_chars].strip()
                if part:
                    chunks.append((cur_heading, part))
            buf = []
            buf_len = 0
            continue

        if buf_len + len(blk) + 2 > max_chars and buf:
            _flush()
        buf.append(blk)
        buf_len += len(blk) + 2

    if buf:
        content = "\n\n".join(buf).strip()
        if content:
            chunks.append((cur_heading, content))

    return chunks


def build_digest_md(
    name: str,
    semester: str,
    course: str,
    tags: str,
    files_meta: list[dict[str, Any]],
    skipped_count: int,
    original_bytes: int,
    skipped_bytes: int,
    compressed_bytes: int,
) -> str:
    """生成离线极简结构摘要（L1 摘要，控制在约 800 字内）。"""
    cat_counter = Counter(f.get("category", "binary") for f in files_meta)
    cat_summary = ", ".join(f"{k}: {v}" for k, v in cat_counter.most_common()) or "无"
    top_files = [
        f["rel_path"]
        for f in sorted(
            files_meta,
            key=lambda x: (
                1 if ("/.git/" in f"/{x['rel_path']}" or x["rel_path"].startswith(".git/")) else 0,
                x["rel_path"],
            ),
        )[:20]
    ]
    file_lines = "\n".join(f"- `{p}`" for p in top_files)
    if len(files_meta) > 20:
        file_lines += f"\n- ...（其余 {len(files_meta) - 20} 个文件）"

    def _mb(b: int) -> str:
        return f"{b / (1024 * 1024):.2f} MB" if b >= 1024 * 1024 else f"{b / 1024:.1f} KB"

    total_orig = original_bytes + skipped_bytes
    saved_pct = (1.0 - compressed_bytes / total_orig) * 100.0 if total_orig > 0 else 0.0

    parts = [
        f"# {name}",
        f"- 学期：`{semester}` | 课程：`{course or name}` | 标签：`{tags or '无'}`",
        f"- 收录文件：`{len(files_meta)}` 个（跳过垃圾：`{skipped_count}` 个 / {_mb(skipped_bytes)}）",
        f"- 体积压缩：{_mb(total_orig)} → {_mb(compressed_bytes)}（节省 {saved_pct:.1f}%）",
        f"- 类型分布：{cat_summary}",
        "",
        "## 文件清单（节选）",
        file_lines or "- （空）",
    ]
    return "\n".join(parts)
