"""Garbage Can 独立图形化桌面 App 后端。

采用轻量零编译依赖架构：
- 本地 ThreadingHTTPServer 绑定 127.0.0.1 随机空闲端口 + 随机会话 Token 防跨站访问
- 优先使用 pywebview 原生窗口（若已安装且可用）
- 否则无缝使用 Edge/Chrome `--app=` 独立无边框应用窗口（前端心跳断连后自动退出，零后台残留）
- 原生文件夹选择器通过 tkinter.filedialog 弹出
"""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __app_name__, __version__
from .archiver import (
    archive_directory,
    clear_restored,
    delete_archive,
    empty_trash,
    export_archive_skeleton,
    export_portable_bundle,
    purge_trash_archive,
    restore_archive,
    restore_file,
    restore_from_trash,
    scan_preview,
    trash_archive,
)
from .db import VaultDB
from .obsidian_export import export_to_obsidian
from .paths import (
    ensure_layout,
    get_db_path,
    get_restored_dir,
    get_web_dir,
    get_webview_storage_dir,
    get_workspace_dir,
    human_bytes,
    load_config,
    resolve_root,
    safe_rmtree,
    save_config,
)
from .style_analyzer import (
    analyze_style,
    analyze_style_from_archives,
    export_style_sample_pack,
    read_style,
    save_style,
)
from .workspace import archive_hot_project, create_hot_project, list_hot_projects
from .workstations import (
    apply_workstation_setup,
    detect_workstations,
    discover_external_skills,
    import_skill_to_shared,
    list_shared_skills,
    preview_workstation_changes,
)


class _AppState:
    def __init__(self, root: Path, token: str) -> None:
        self.root = root
        self.token = token
        self.db = VaultDB(get_db_path(root))
        self.last_seen = time.monotonic()
        self.seen_client = False
        self.sse_clients = 0
        self.last_sse_disconnect = time.monotonic()
        self.shutdown_event = threading.Event()
        self.lock = threading.Lock()
        self.archive_job: dict[str, Any] = {
            "running": False,
            "current": 0,
            "total": 0,
            "file": "",
            "error": "",
            "result": None,
        }


def _open_in_explorer(path: Path, select_file: bool = False) -> None:
    p = str(path.resolve())
    if sys.platform == "win32":
        if select_file and path.is_file():
            subprocess.Popen(["explorer", "/select,", p])
        elif path.is_file():
            os.startfile(p)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["explorer", p])
    else:
        webbrowser.open(path.as_uri())


def _open_terminal_at(path: Path) -> None:
    if sys.platform == "win32":
        wt = shutil.which("wt")
        if wt:
            subprocess.Popen([wt, "-d", str(path.resolve())])
        else:
            subprocess.Popen(["cmd", "/c", "start", "", "powershell", "-NoExit", "-Command", f"Set-Location -LiteralPath '{path.resolve()}'"])


def _pick_folder_dialog(initial: str = "") -> str:
    """线程安全的原生文件夹选择框：Windows 下通过独立 PowerShell STA 子进程弹出置顶对话框。"""
    if sys.platform == "win32":
        init_json = json.dumps(initial or "")
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$top = New-Object System.Windows.Forms.Form; "
            "$top.TopMost = $true; $top.StartPosition = 'Manual'; $top.Width = 1; $top.Height = 1; "
            "$top.ShowInTaskbar = $false; $top.Opacity = 0; $top.Show(); $top.Activate(); "
            "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$dlg.Description = '选择课程/作业文件夹'; "
            "$dlg.ShowNewFolderButton = $true; "
            f"$init = {init_json}; "
            "if ($init -and (Test-Path $init)) { $dlg.SelectedPath = $init }; "
            "if ($dlg.ShowDialog($top) -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }; "
            "$top.Close(); $top.Dispose()"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return (proc.stdout or "").strip()
        except Exception:
            return ""
    try:
        import tkinter as tk
        from tkinter import filedialog

        r = tk.Tk()
        r.withdraw()
        r.attributes("-topmost", True)
        selected = filedialog.askdirectory(initialdir=initial or None, title="选择课程/作业文件夹")
        r.destroy()
        return selected or ""
    except Exception:
        return ""


def _find_app_browser() -> str | None:
    if sys.platform == "win32":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        for c in candidates:
            if c.is_file():
                return str(c)
    for name in ("msedge", "microsoft-edge", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _make_handler(state: _AppState, web_dir: Path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length)
            return json.loads(body.decode("utf-8"))

        def _check_auth(self) -> bool:
            tok = self.headers.get("X-GC-Token", "")
            return bool(tok) and secrets.compare_digest(tok, state.token)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path == "/api/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "app": __app_name__,
                        "version": __version__,
                        "pid": os.getpid(),
                        "root": str(state.root),
                    },
                )
                return

            if path == "/api/events":
                qs = urllib.parse.parse_qs(parsed.query)
                tok = (qs.get("token") or [self.headers.get("X-GC-Token", "")])[0]
                if not tok or not secrets.compare_digest(tok, state.token):
                    self._send_json(403, {"error": "invalid token"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                with state.lock:
                    state.seen_client = True
                    state.sse_clients += 1
                    state.last_seen = time.monotonic()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    while not state.shutdown_event.is_set():
                        time.sleep(15.0)
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        with state.lock:
                            state.last_seen = time.monotonic()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with state.lock:
                        state.sse_clients = max(0, state.sse_clients - 1)
                        state.last_sse_disconnect = time.monotonic()
                return

            if path.startswith("/api/"):
                if not self._check_auth():
                    self._send_json(403, {"error": "invalid token"})
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                try:
                    self._handle_api_get(path, qs)
                except Exception as exc:
                    self._send_json(500, {"error": str(exc)})
                return

            # 静态前端资源
            if path in ("/", "/index.html"):
                html_path = web_dir / "index.html"
                if not html_path.is_file():
                    self._send_json(404, {"error": "UI missing"})
                    return
                html = html_path.read_text(encoding="utf-8").replace("__GC_TOKEN_VALUE__", state.token)
                raw = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            rel = path.lstrip("/")
            if ".." in rel or "\\" in rel:
                self._send_json(403, {"error": "forbidden"})
                return
            asset = (web_dir / rel).resolve()
            try:
                asset.relative_to(web_dir.resolve())
            except ValueError:
                self._send_json(403, {"error": "forbidden"})
                return
            if not asset.is_file():
                self._send_json(404, {"error": "not found"})
                return
            ctype, _ = mimetypes.guess_type(str(asset))
            raw = asset.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if not path.startswith("/api/"):
                self._send_json(404, {"error": "not found"})
                return
            if not self._check_auth():
                self._send_json(403, {"error": "invalid token"})
                return
            try:
                data = self._read_json()
                self._handle_api_post(path, data)
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})

        def _handle_api_get(self, path: str, qs: dict[str, list[str]]) -> None:
            root = state.root
            if path == "/api/status":
                st = state.db.stats()
                st["root"] = str(root)
                st["app"] = __app_name__
                st["version"] = __version__
                st["hot_count"] = len(list_hot_projects(root))
                st["config"] = load_config(root)
                self._send_json(200, st)
                return

            if path == "/api/hot":
                self._send_json(200, {"items": list_hot_projects(root)})
                return

            if path == "/api/archives":
                sem = (qs.get("semester") or [""])[0]
                self._send_json(200, {"items": state.db.list_archives(semester=sem)})
                return

            if path == "/api/trash":
                self._send_json(200, {"items": state.db.list_archives(only_deleted=True)})
                return

            if path == "/api/archive/file-text":
                aid = (qs.get("id") or [""])[0]
                rel = (qs.get("rel_path") or [""])[0]
                arch = state.db.get_archive(aid)
                if not arch:
                    self._send_json(404, {"error": "archive not found"})
                    return
                txt = state.db.get_file_text(aid, rel)
                if txt is None:
                    self._send_json(404, {"error": "file not found"})
                    return
                self._send_json(200, {"id": aid, "rel_path": rel, "text": txt, "has_text": bool(txt.strip())})
                return

            if path == "/api/archive/files":
                aid = (qs.get("id") or [""])[0]
                arch = state.db.get_archive(aid)
                if not arch:
                    self._send_json(404, {"error": "archive not found"})
                    return
                files = state.db.list_archive_files(aid)
                self._send_json(200, {"archive": arch, "files": files})
                return

            if path == "/api/archive/digest":
                aid = (qs.get("id") or [""])[0]
                arch = state.db.get_archive(aid)
                if not arch:
                    self._send_json(404, {"error": "archive not found"})
                    return
                self._send_json(200, {"id": aid, "name": arch["name"], "digest_md": arch.get("digest_md", "")})
                return

            if path == "/api/archive/skeleton":
                aid = (qs.get("id") or [""])[0]
                max_c = int((qs.get("max_chars") or ["12000"])[0])
                skel = export_archive_skeleton(root, aid, max_chars=max_c)
                self._send_json(200, {"id": aid, "skeleton": skel})
                return

            if path == "/api/search":
                q = (qs.get("q") or [""])[0]
                top = int((qs.get("top") or ["15"])[0])
                aid = (qs.get("archive_id") or [""])[0]
                hits = state.db.search(q, top_k=top, archive_id=aid)
                self._send_json(200, {"items": hits})
                return

            if path == "/api/archive/job":
                with state.lock:
                    self._send_json(200, dict(state.archive_job))
                return

            if path == "/api/style":
                self._send_json(200, {"content": read_style(root)})
                return

            if path == "/api/workstations":
                self._send_json(
                    200,
                    {
                        "workstations": detect_workstations(root),
                        "skills": list_shared_skills(root),
                        "external_skills": discover_external_skills(root),
                    },
                )
                return

            self._send_json(404, {"error": f"unknown endpoint: {path}"})

        def _handle_api_post(self, path: str, data: dict[str, Any]) -> None:
            root = state.root
            if path == "/api/heartbeat":
                with state.lock:
                    state.seen_client = True
                    state.last_seen = time.monotonic()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/shutdown":
                self._send_json(200, {"ok": True})
                state.shutdown_event.set()
                return

            if path == "/api/pick-folder":
                selected = _pick_folder_dialog(str(data.get("initial") or ""))
                self._send_json(200, {"path": selected})
                return

            if path == "/api/open-path":
                target = str(data.get("path") or "")
                mode = str(data.get("mode") or "folder")
                if target == "@root":
                    p = root
                elif target == "@workspace":
                    p = get_workspace_dir(root)
                elif target == "@restored":
                    p = get_restored_dir(root)
                elif target == "@obsidian":
                    p = root / load_config(root).get("obsidian_export_dir", "obsidian-backup")
                elif target == "@skills":
                    p = root / "shared" / "skills"
                else:
                    p = Path(target)
                p.mkdir(parents=True, exist_ok=True) if not p.suffix and not p.exists() else None
                if mode == "terminal":
                    _open_terminal_at(p)
                elif mode == "select":
                    _open_in_explorer(p, select_file=True)
                elif mode == "file":
                    _open_in_explorer(p, select_file=False)
                else:
                    _open_in_explorer(p, select_file=False)
                self._send_json(200, {"ok": True})
                return

            if path == "/api/hot/new":
                item = create_hot_project(
                    root,
                    semester=str(data.get("semester") or ""),
                    name=str(data.get("name") or ""),
                    template=str(data.get("template") or "blank"),
                )
                self._send_json(200, item)
                return

            if path == "/api/hot/archive":
                res = archive_hot_project(
                    root,
                    rel_path=str(data.get("rel_path") or ""),
                    course=str(data.get("course") or ""),
                    tags=str(data.get("tags") or ""),
                    remove_source=bool(data.get("remove_source", True)),
                )
                self._send_json(200, res)
                return

            if path == "/api/archive/preview":
                src = str(data.get("source_dir") or "").strip()
                excl = data.get("exclude_dirs")
                if isinstance(excl, str):
                    excl = [x.strip() for x in excl.split(",") if x.strip()]
                cfg = load_config(root)
                prev = scan_preview(
                    Path(src),
                    exclude_dirs=excl if isinstance(excl, list) else cfg.get("exclude_dirs", []),
                    exclude_files=cfg.get("exclude_files", []),
                    skip_large_installer_mb=data.get("skip_large_installer_mb", cfg.get("skip_large_installer_mb", 30)),
                    skip_nothing=bool(data.get("skip_nothing", False)),
                    root=root,
                )
                self._send_json(200, prev)
                return

            if path == "/api/archive/run":
                with state.lock:
                    if state.archive_job["running"]:
                        self._send_json(409, {"error": "已有归档任务正在进行"})
                        return
                    state.archive_job = {
                        "running": True,
                        "current": 0,
                        "total": 0,
                        "file": "准备扫描...",
                        "error": "",
                        "result": None,
                        "results": [],
                    }

                raw_items = data.get("items")
                if isinstance(raw_items, list) and raw_items:
                    queue = [
                        {
                            "source_dir": str(it.get("source_dir") or "").strip(),
                            "name": str(it.get("name") or "").strip(),
                            "semester": str(it.get("semester") or data.get("semester") or "").strip(),
                            "course": str(it.get("course") or data.get("course") or "").strip(),
                            "tags": str(it.get("tags") or data.get("tags") or "").strip(),
                        }
                        for it in raw_items
                        if str(it.get("source_dir") or "").strip()
                    ]
                else:
                    queue = [
                        {
                            "source_dir": str(data.get("source_dir") or "").strip(),
                            "name": str(data.get("name") or "").strip(),
                            "semester": str(data.get("semester") or "").strip(),
                            "course": str(data.get("course") or "").strip(),
                            "tags": str(data.get("tags") or "").strip(),
                        }
                    ]

                excl = data.get("exclude_dirs")
                if isinstance(excl, str):
                    excl = [x.strip() for x in excl.split(",") if x.strip()]
                skip_mb = data.get("skip_large_installer_mb")
                skip_nothing = bool(data.get("skip_nothing", False))

                def _worker() -> None:
                    done_results: list[dict[str, Any]] = []
                    qlen = len(queue)
                    try:
                        for qi, item in enumerate(queue, start=1):
                            def _prog(cur: int, tot: int, fn: str, _qi: int = qi) -> None:
                                with state.lock:
                                    state.archive_job["current"] = cur
                                    state.archive_job["total"] = tot
                                    prefix = f"({ _qi }/{ qlen }) " if qlen > 1 else ""
                                    state.archive_job["file"] = f"{prefix}{fn}"

                            res = archive_directory(
                                root=root,
                                source_dir=Path(item["source_dir"]),
                                name=item["name"],
                                semester=item["semester"],
                                course=item["course"],
                                tags=item["tags"],
                                exclude_dirs=excl if isinstance(excl, list) else None,
                                skip_large_installer_mb=skip_mb,
                                skip_nothing=skip_nothing,
                                progress_cb=_prog,
                            )
                            done_results.append(res)
                        with state.lock:
                            state.archive_job["running"] = False
                            state.archive_job["result"] = done_results[-1] if done_results else None
                            state.archive_job["results"] = done_results
                            state.archive_job["file"] = f"完成（共 {len(done_results)} 项）"
                    except Exception as exc:
                        with state.lock:
                            state.archive_job["running"] = False
                            state.archive_job["error"] = str(exc)
                            state.archive_job["file"] = "失败"

                threading.Thread(target=_worker, daemon=True).start()
                self._send_json(200, {"started": True, "count": len(queue)})
                return

            if path == "/api/archive/digest":
                aid = str(data.get("id") or "").strip()
                md = str(data.get("digest_md") or "").strip()
                if not state.db.get_archive(aid):
                    self._send_json(404, {"error": "archive not found"})
                    return
                state.db.update_archive_digest(aid, md)
                self._send_json(200, {"ok": True, "id": aid})
                return

            if path == "/api/archive/trash":
                res = trash_archive(root, str(data.get("id") or ""))
                self._send_json(200, {"ok": True, "archive": res})
                return

            if path == "/api/archive/delete":
                aid = str(data.get("id") or "")
                if bool(data.get("permanent", False)):
                    ok = delete_archive(root, aid, delete_zip=bool(data.get("delete_zip", True)))
                    self._send_json(200, {"ok": ok, "trashed": False})
                else:
                    res = trash_archive(root, aid)
                    self._send_json(200, {"ok": True, "trashed": True, "archive": res})
                return

            if path == "/api/trash/restore":
                res = restore_from_trash(root, str(data.get("id") or ""))
                self._send_json(200, {"ok": True, "archive": res})
                return

            if path == "/api/trash/purge":
                ok = purge_trash_archive(root, str(data.get("id") or ""))
                self._send_json(200, {"ok": ok})
                return

            if path == "/api/trash/empty":
                res = empty_trash(root)
                res["freed_human"] = human_bytes(int(res.get("freed_bytes") or 0))
                self._send_json(200, res)
                return

            if path == "/api/restore":
                dest = restore_file(root, str(data.get("archive_id") or ""), str(data.get("rel_path") or ""))
                if data.get("reveal", False):
                    _open_in_explorer(dest, select_file=True)
                self._send_json(200, {"restored_path": str(dest)})
                return

            if path == "/api/restore-all":
                dest_dir = restore_archive(
                    root,
                    archive_id=str(data.get("archive_id") or ""),
                    to_workspace=bool(data.get("to_workspace", False)),
                    semester=str(data.get("semester") or ""),
                )
                if data.get("reveal", False):
                    _open_in_explorer(dest_dir, select_file=False)
                self._send_json(200, {"restored_dir": str(dest_dir), "name": dest_dir.name})
                return

            if path == "/api/restored/clear":
                freed = clear_restored(root)
                self._send_json(200, {"freed_bytes": freed, "freed_human": human_bytes(freed)})
                return

            if path == "/api/style/scan":
                dirs_raw = data.get("dirs") or []
                dirs = [Path(d) for d in dirs_raw if str(d).strip()]
                if not dirs:
                    dirs = [get_workspace_dir(root)]
                res = analyze_style(root, dirs)
                self._send_json(200, res)
                return

            if path == "/api/style/scan-archives":
                ids = data.get("archive_ids")
                res = analyze_style_from_archives(root, archive_ids=ids if isinstance(ids, list) and ids else None)
                self._send_json(200, res)
                return

            if path == "/api/style/sample-pack":
                dirs_raw = data.get("dirs") or []
                dirs = [Path(d) for d in dirs_raw if str(d).strip()]
                ids = data.get("archive_ids")
                pack = export_style_sample_pack(
                    root,
                    dirs=dirs if dirs else None,
                    archive_ids=ids if isinstance(ids, list) and ids else None,
                )
                self._send_json(200, {"sample_pack": pack})
                return

            if path == "/api/style/save":
                p = save_style(root, str(data.get("content") or ""))
                self._send_json(200, {"saved_path": str(p)})
                return

            if path == "/api/obsidian/export":
                out_raw = str(data.get("target_dir") or "").strip()
                out = Path(out_raw) if out_raw else None
                res = export_to_obsidian(root, target_dir=out)
                self._send_json(200, res)
                return

            if path == "/api/export-portable":
                out_raw = str(data.get("target_dir") or "").strip()
                if not out_raw:
                    self._send_json(400, {"error": "请指定导出目标目录"})
                    return
                res = export_portable_bundle(root, Path(out_raw))
                self._send_json(200, res)
                return

            if path == "/api/config/save":
                cfg = load_config(root)
                for k in ("default_semester", "exclude_dirs", "obsidian_export_dir", "skip_large_installer_mb"):
                    if k in data:
                        cfg[k] = data[k]
                save_config(root, cfg)
                self._send_json(200, {"config": cfg})
                return

            if path == "/api/workstations/import-skill":
                res = import_skill_to_shared(
                    root,
                    workstation_id=str(data.get("workstation") or ""),
                    skill_name=str(data.get("name") or ""),
                )
                self._send_json(200, res)
                return

            if path == "/api/workstations/preview":
                actions = preview_workstation_changes(
                    root,
                    targets=list(data.get("targets") or []),
                    sync_skills=bool(data.get("sync_skills", True)),
                    sync_rules=bool(data.get("sync_rules", True)),
                    create_shortcuts=bool(data.get("create_shortcuts", False)),
                )
                self._send_json(200, {"actions": actions})
                return

            if path == "/api/workstations/apply":
                res = apply_workstation_setup(
                    root,
                    targets=list(data.get("targets") or []),
                    sync_skills=bool(data.get("sync_skills", True)),
                    sync_rules=bool(data.get("sync_rules", True)),
                    create_shortcuts=bool(data.get("create_shortcuts", False)),
                )
                self._send_json(200, res)
                return

            self._send_json(404, {"error": f"unknown endpoint: {path}"})

    return Handler


def run_gui(port: int = 0, no_browser: bool = False) -> None:
    root = resolve_root()
    ensure_layout(root)
    web_dir = get_web_dir()
    token = secrets.token_urlsafe(24)
    state = _AppState(root=root, token=token)

    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(state, web_dir))
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"

    serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
    serve_thread.start()

    if no_browser:
        print(f"GARBAGE_CAN_URL={url}", flush=True)
        print(f"GARBAGE_CAN_PORT={actual_port}", flush=True)
        try:
            while not state.shutdown_event.is_set():
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        server.shutdown()
        server.server_close()
        return

    # 首选：原生 WebView2 独立桌面窗口（private_mode=True，绝不拉起 Edge 浏览器或同步任何账号/密码！）
    try:
        import webview  # type: ignore

        storage_dir = get_webview_storage_dir()
        icon_file = web_dir / "icon.ico"
        start_kwargs: dict[str, Any] = {
            "gui": "edgechromium",
            "private_mode": True,
            "storage_path": str(storage_dir),
        }
        if icon_file.is_file():
            start_kwargs["icon"] = str(icon_file)
        webview.create_window(
            f"{__app_name__} · 课程工作站与极简归档",
            url,
            width=1240,
            height=820,
            min_size=(960, 640),
        )
        try:
            webview.start(**start_kwargs)
        except TypeError:
            webview.start(private_mode=True)
        server.shutdown()
        server.server_close()
        return
    except Exception:
        pass

    # 极少数无 WebView2 运行时兜底：访客模式无痕独立窗口（绝不登录账号/同步密码，退出自动清理临时目录）
    browser_exe = _find_app_browser()
    proc: subprocess.Popen | None = None
    guest_dir: Path | None = None
    isolated_mode = False
    if browser_exe:
        guest_dir = Path(tempfile.mkdtemp(prefix="gc_guest_"))
        proc = subprocess.Popen(
            [
                browser_exe,
                "--guest",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={guest_dir}",
                f"--app={url}",
                "--window-size=1240,820",
            ]
        )
        isolated_mode = True
    else:
        webbrowser.open(url)

    try:
        while not state.shutdown_event.is_set():
            time.sleep(0.5)
            if isolated_mode and proc is not None:
                if proc.poll() is not None:
                    with state.lock:
                        has_client = state.seen_client
                        active_sse = state.sse_clients
                        last_disc = state.last_sse_disconnect
                    if not has_client and active_sse == 0:
                        time.sleep(1.0)
                        with state.lock:
                            if state.sse_clients > 0:
                                isolated_mode = False
                                continue
                    if active_sse == 0 and (time.monotonic() - last_disc) > 2.0:
                        break
                    isolated_mode = False
            else:
                with state.lock:
                    seen = state.seen_client
                    active_sse = state.sse_clients
                    last_disc = state.last_sse_disconnect
                if seen and active_sse == 0 and (time.monotonic() - last_disc) > 60.0:
                    break
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        if guest_dir and guest_dir.is_dir():
            safe_rmtree(guest_dir, ignore_errors=True)
