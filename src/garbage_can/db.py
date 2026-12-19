"""SQLite WAL 并发数据库 + 中文 jieba 分词 FTS5 + zlib 压缩切片存储。"""

from __future__ import annotations

import logging
import re
import sqlite3
import zlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

# 强制静默 jieba 启动日志，防止污染 MCP stdio stdout
import jieba

jieba.setLogLevel(logging.ERROR)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_+#]+|[\u4e00-\u9fff]+")
_CLEAN_FTS_RE = re.compile(r'["\'*^():{}~<>\\|&!\[\]]+')


def tokenize_text(text: str) -> str:
    """将中英文混合文本切分为空格分隔的 FTS5 词元。"""
    if not text:
        return ""
    tokens: list[str] = []
    # 使用 jieba 搜索引擎模式，同时保留原英文/数字标识符
    for part in jieba.cut_for_search(text):
        p = part.strip()
        if not p:
            continue
        p = _CLEAN_FTS_RE.sub(" ", p).strip()
        if not p:
            continue
        for sub in p.split():
            if len(sub) == 1 and not ("\u4e00" <= sub <= "\u9fff" or sub.isalnum()):
                continue
            tokens.append(sub.lower())
    return " ".join(tokens)


def build_fts_query(query: str) -> str:
    """安全构建 FTS5 MATCH 表达式，避免 C++ / node-js / a/b 等符号报错。"""
    raw = (query or "").strip()
    if not raw:
        return ""
    words: list[str] = []
    seen: set[str] = set()

    # 保留用户输入的原始连续标识符（如 C++、banker_algo）
    for m in _TOKEN_RE.finditer(raw):
        w = m.group(0).strip().lower()
        if w and w not in seen:
            # 对中文片段进一步 jieba 切词
            if any("\u4e00" <= ch <= "\u9fff" for ch in w):
                for tok in tokenize_text(w).split():
                    if tok and tok not in seen:
                        seen.add(tok)
                        words.append(tok)
            else:
                seen.add(w)
                words.append(w)

    if not words:
        for tok in tokenize_text(raw).split():
            if tok and tok not in seen:
                seen.add(tok)
                words.append(tok)

    if not words:
        return ""
    # 每个词元用双引号包裹，并使用 OR 连接提高召回，再交给 BM25 排序
    escaped = [f'"{w.replace(chr(34), "")}"' for w in words[:16]]
    return " OR ".join(escaped)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS archives (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    semester TEXT NOT NULL,
    course TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    zip_rel_path TEXT NOT NULL,
    source_name TEXT NOT NULL DEFAULT '',
    original_bytes INTEGER NOT NULL DEFAULT 0,
    skipped_bytes INTEGER NOT NULL DEFAULT 0,
    compressed_bytes INTEGER NOT NULL DEFAULT 0,
    file_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    digest_md TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT '',
    orig_zip_rel_path TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS archive_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_id TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    ext TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'binary',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    mtime TEXT NOT NULL DEFAULT '',
    has_text INTEGER NOT NULL DEFAULT 0,
    parse_note TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (archive_id) REFERENCES archives(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_archive_files_aid ON archive_files(archive_id);
CREATE INDEX IF NOT EXISTS idx_archive_files_path ON archive_files(rel_path);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    archive_id TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    content_z BLOB NOT NULL,
    content_len INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (archive_id) REFERENCES archives(id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES archive_files(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunks_aid ON chunks(archive_id);
CREATE INDEX IF NOT EXISTS idx_chunks_fid ON chunks(file_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    archive_id UNINDEXED,
    title_tokens,
    body_tokens,
    tokenize='unicode61'
);
"""


class VaultDB:
    """Garbage Can 核心数据库封装（WAL 并发安全）。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(archives)").fetchall()}
            if "deleted_at" not in cols:
                conn.execute("ALTER TABLE archives ADD COLUMN deleted_at TEXT NOT NULL DEFAULT ''")
            if "orig_zip_rel_path" not in cols:
                conn.execute("ALTER TABLE archives ADD COLUMN orig_zip_rel_path TEXT NOT NULL DEFAULT ''")

    def insert_archive(self, row: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO archives (
                    id, name, semester, course, tags, zip_rel_path, source_name,
                    original_bytes, skipped_bytes, compressed_bytes,
                    file_count, skipped_count, digest_md, created_at
                ) VALUES (
                    :id, :name, :semester, :course, :tags, :zip_rel_path, :source_name,
                    :original_bytes, :skipped_bytes, :compressed_bytes,
                    :file_count, :skipped_count, :digest_md, :created_at
                )
                """,
                row,
            )

    def update_archive_digest(self, archive_id: str, digest_md: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE archives SET digest_md = ? WHERE id = ?", (digest_md, archive_id))

    def insert_file_and_chunks(
        self,
        archive_id: str,
        file_meta: dict[str, Any],
        chunks: list[tuple[str, str]],
        conn: sqlite3.Connection | None = None,
    ) -> int:
        def _do(c: sqlite3.Connection) -> int:
            cur = c.execute(
                """
                INSERT INTO archive_files (
                    archive_id, rel_path, ext, category, size_bytes, sha256, mtime, has_text, parse_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    archive_id,
                    file_meta["rel_path"],
                    file_meta.get("ext", ""),
                    file_meta.get("category", "binary"),
                    int(file_meta.get("size_bytes", 0)),
                    file_meta.get("sha256", ""),
                    file_meta.get("mtime", ""),
                    1 if file_meta.get("has_text") else 0,
                    file_meta.get("parse_note", ""),
                ),
            )
            file_id = int(cur.lastrowid)
            title_source = f"{file_meta['rel_path']} {file_meta.get('category', '')}"
            title_tok = tokenize_text(title_source)

            if chunks:
                for idx, (heading, content) in enumerate(chunks):
                    if not content.strip():
                        continue
                    raw_bytes = content.encode("utf-8", errors="replace")
                    comp = zlib.compress(raw_bytes, level=6)
                    ccur = c.execute(
                        """
                        INSERT INTO chunks (archive_id, file_id, chunk_index, heading, content_z, content_len)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (archive_id, file_id, idx, heading or "", comp, len(raw_bytes)),
                    )
                    chunk_id = int(ccur.lastrowid)
                    h_tok = f"{title_tok} {tokenize_text(heading)}".strip()
                    b_tok = tokenize_text(content)
                    c.execute(
                        "INSERT INTO chunks_fts (chunk_id, archive_id, title_tokens, body_tokens) VALUES (?, ?, ?, ?)",
                        (chunk_id, archive_id, h_tok, b_tok),
                    )
            else:
                # 即使二进制文件无正文，也建一条空正文索引记录，保证文件名/路径秒搜
                empty_z = zlib.compress(b"", level=1)
                ccur = c.execute(
                    """
                    INSERT INTO chunks (archive_id, file_id, chunk_index, heading, content_z, content_len)
                    VALUES (?, ?, 0, ?, ?, 0)
                    """,
                    (archive_id, file_id, file_meta["rel_path"], empty_z),
                )
                chunk_id = int(ccur.lastrowid)
                c.execute(
                    "INSERT INTO chunks_fts (chunk_id, archive_id, title_tokens, body_tokens) VALUES (?, ?, ?, '')",
                    (chunk_id, archive_id, title_tok),
                )
            return file_id

        if conn is not None:
            return _do(conn)
        with self.connect() as c:
            return _do(c)

    def list_archives(
        self,
        semester: str = "",
        include_deleted: bool = False,
        only_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if only_deleted:
                if semester:
                    rows = conn.execute(
                        "SELECT * FROM archives WHERE deleted_at != '' AND semester = ? ORDER BY deleted_at DESC",
                        (semester,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM archives WHERE deleted_at != '' ORDER BY deleted_at DESC"
                    ).fetchall()
            elif include_deleted:
                if semester:
                    rows = conn.execute(
                        "SELECT * FROM archives WHERE semester = ? ORDER BY created_at DESC",
                        (semester,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM archives ORDER BY semester DESC, created_at DESC"
                    ).fetchall()
            else:
                if semester:
                    rows = conn.execute(
                        "SELECT * FROM archives WHERE deleted_at = '' AND semester = ? ORDER BY created_at DESC",
                        (semester,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM archives WHERE deleted_at = '' ORDER BY semester DESC, created_at DESC"
                    ).fetchall()
            return [dict(r) for r in rows]

    def get_archive(self, archive_id: str, include_deleted: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            if include_deleted:
                row = conn.execute("SELECT * FROM archives WHERE id = ?", (archive_id,)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM archives WHERE id = ? AND deleted_at = ''",
                    (archive_id,),
                ).fetchone()
            return dict(row) if row else None

    def mark_archive_trashed(
        self,
        archive_id: str,
        deleted_at: str,
        trash_zip_rel_path: str,
        orig_zip_rel_path: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE archives
                SET deleted_at = ?, zip_rel_path = ?, orig_zip_rel_path = ?
                WHERE id = ?
                """,
                (deleted_at, trash_zip_rel_path, orig_zip_rel_path, archive_id),
            )
            row = conn.execute("SELECT * FROM archives WHERE id = ?", (archive_id,)).fetchone()
            return dict(row) if row else None

    def mark_archive_restored(self, archive_id: str, zip_rel_path: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE archives
                SET deleted_at = '', zip_rel_path = ?, orig_zip_rel_path = ''
                WHERE id = ?
                """,
                (zip_rel_path, archive_id),
            )
            row = conn.execute("SELECT * FROM archives WHERE id = ?", (archive_id,)).fetchone()
            return dict(row) if row else None

    def list_archive_files(self, archive_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, archive_id, rel_path, ext, category, size_bytes, sha256, mtime, has_text, parse_note
                FROM archive_files
                WHERE archive_id = ?
                ORDER BY rel_path ASC
                """,
                (archive_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_archive(self, archive_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM archives WHERE id = ?", (archive_id,)).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM chunks_fts WHERE archive_id = ?", (archive_id,))
            conn.execute("DELETE FROM archives WHERE id = ?", (archive_id,))
            return dict(row)

    def get_file_text(self, archive_id: str, rel_path: str) -> str | None:
        with self.connect() as conn:
            frow = conn.execute(
                "SELECT id FROM archive_files WHERE archive_id = ? AND rel_path = ?",
                (archive_id, rel_path),
            ).fetchone()
            if not frow:
                return None
            crows = conn.execute(
                "SELECT heading, content_z FROM chunks WHERE archive_id = ? AND file_id = ? ORDER BY chunk_index ASC",
                (archive_id, frow["id"]),
            ).fetchall()
            parts: list[str] = []
            for r in crows:
                text = zlib.decompress(r["content_z"]).decode("utf-8", errors="replace")
                if text.strip():
                    parts.append(text)
            return "\n\n".join(parts)

    def search(self, query: str, top_k: int = 5, archive_id: str = "") -> list[dict[str, Any]]:
        """混合检索：FTS5 中文分词 BM25 排序 + 路径/标签 LIKE 兜底。"""
        q = (query or "").strip()
        if not q:
            return []
        top_k = max(1, min(int(top_k or 5), 30))
        fts_expr = build_fts_query(q)
        results: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str, int]] = set()
        seen_files: set[tuple[str, str]] = set()

        with self.connect() as conn:
            if fts_expr:
                params: list[Any] = [fts_expr]
                where_aid = ""
                if archive_id:
                    where_aid = " AND chunks_fts.archive_id = ? "
                    params.append(archive_id)
                params.append(top_k * 3)
                try:
                    rows = conn.execute(
                        f"""
                        SELECT
                            chunks.id AS chunk_id,
                            chunks.archive_id,
                            chunks.chunk_index,
                            chunks.heading,
                            chunks.content_z,
                            archive_files.rel_path,
                            archive_files.category,
                            archive_files.size_bytes,
                            archive_files.has_text,
                            archives.name AS archive_name,
                            archives.semester,
                            archives.course,
                            bm25(chunks_fts, 0.0, 0.0, 3.0, 1.0) AS score
                        FROM chunks_fts
                        JOIN chunks ON chunks.id = CAST(chunks_fts.chunk_id AS INTEGER)
                        JOIN archive_files ON archive_files.id = chunks.file_id
                        JOIN archives ON archives.id = chunks.archive_id
                        WHERE chunks_fts MATCH ? AND archives.deleted_at = '' {where_aid}
                        ORDER BY score ASC
                        LIMIT ?
                        """,
                        params,
                    ).fetchall()
                    for r in rows:
                        key = (r["archive_id"], r["rel_path"], int(r["chunk_index"]))
                        if key in seen_keys:
                            continue
                        seen_keys.add(key)
                        seen_files.add((r["archive_id"], r["rel_path"]))
                        text = zlib.decompress(r["content_z"]).decode("utf-8", errors="replace")
                        results.append(
                            {
                                "archive_id": r["archive_id"],
                                "archive_name": r["archive_name"],
                                "semester": r["semester"],
                                "course": r["course"],
                                "rel_path": r["rel_path"],
                                "category": r["category"],
                                "size_bytes": r["size_bytes"],
                                "has_text": bool(r["has_text"]),
                                "heading": r["heading"],
                                "snippet": _make_snippet(text, q, 320),
                                "match_type": "fts",
                                "score": round(float(r["score"]), 4),
                            }
                        )
                        if len(results) >= top_k:
                            break
                except sqlite3.OperationalError:
                    pass

            # LIKE 兜底：匹配原路径、文件名、课程名、标签（保障 C++ / 专有符号 / 二进制文件名必命中）
            if len(results) < top_k:
                like_pat = f"%{q}%"
                params2: list[Any] = [like_pat, like_pat, like_pat, like_pat]
                where_aid2 = ""
                if archive_id:
                    where_aid2 = " AND archive_files.archive_id = ? "
                    params2.append(archive_id)
                params2.append(top_k * 2)
                rows2 = conn.execute(
                    f"""
                    SELECT
                        archive_files.archive_id,
                        archive_files.rel_path,
                        archive_files.category,
                        archive_files.size_bytes,
                        archive_files.has_text,
                        archives.name AS archive_name,
                        archives.semester,
                        archives.course
                    FROM archive_files
                    JOIN archives ON archives.id = archive_files.archive_id
                    WHERE archives.deleted_at = '' AND (
                        archive_files.rel_path LIKE ?
                        OR archives.name LIKE ?
                        OR archives.course LIKE ?
                        OR archives.tags LIKE ?
                    ) {where_aid2}
                    LIMIT ?
                    """,
                    params2,
                ).fetchall()
                for r in rows2:
                    fk = (r["archive_id"], r["rel_path"])
                    if fk in seen_files:
                        continue
                    seen_files.add(fk)
                    results.append(
                        {
                            "archive_id": r["archive_id"],
                            "archive_name": r["archive_name"],
                            "semester": r["semester"],
                            "course": r["course"],
                            "rel_path": r["rel_path"],
                            "category": r["category"],
                            "size_bytes": r["size_bytes"],
                            "has_text": bool(r["has_text"]),
                            "heading": r["rel_path"],
                            "snippet": f"[路径/元数据匹配] {r['rel_path']}" if not r["has_text"] else f"[文件匹配] {r['rel_path']}",
                            "match_type": "like",
                            "score": 0.0,
                        }
                    )
                    if len(results) >= top_k:
                        break

        return results

    def stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            a = conn.execute(
                """
                SELECT
                    COUNT(*) AS archive_count,
                    COALESCE(SUM(original_bytes), 0) AS original_bytes,
                    COALESCE(SUM(skipped_bytes), 0) AS skipped_bytes,
                    COALESCE(SUM(compressed_bytes), 0) AS compressed_bytes,
                    COALESCE(SUM(file_count), 0) AS file_count,
                    COALESCE(SUM(skipped_count), 0) AS skipped_count
                FROM archives
                WHERE deleted_at = ''
                """
            ).fetchone()
            c = conn.execute(
                """
                SELECT COUNT(*) AS chunk_count
                FROM chunks
                JOIN archives ON archives.id = chunks.archive_id
                WHERE archives.deleted_at = ''
                """
            ).fetchone()
            t = conn.execute(
                """
                SELECT
                    COUNT(*) AS trash_count,
                    COALESCE(SUM(compressed_bytes), 0) AS trash_bytes
                FROM archives
                WHERE deleted_at != ''
                """
            ).fetchone()
            db_bytes = self.db_path.stat().st_size if self.db_path.is_file() else 0
            return {
                "archive_count": int(a["archive_count"]),
                "file_count": int(a["file_count"]),
                "skipped_count": int(a["skipped_count"]),
                "chunk_count": int(c["chunk_count"]),
                "original_bytes": int(a["original_bytes"]),
                "skipped_bytes": int(a["skipped_bytes"]),
                "compressed_bytes": int(a["compressed_bytes"]),
                "trash_count": int(t["trash_count"]),
                "trash_bytes": int(t["trash_bytes"]),
                "db_bytes": int(db_bytes),
            }


def _make_snippet(text: str, query: str, max_len: int = 320) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return ""
    if len(clean) <= max_len:
        return clean
    low_clean = clean.lower()
    low_q = (query or "").strip().lower()
    pos = low_clean.find(low_q) if low_q else -1
    if pos < 0:
        for tok in tokenize_text(query).split():
            p = low_clean.find(tok)
            if p >= 0:
                pos = p
                break
    if pos < 0:
        return clean[:max_len] + "..."
    start = max(0, pos - max_len // 3)
    end = min(len(clean), start + max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return f"{prefix}{clean[start:end]}{suffix}"
