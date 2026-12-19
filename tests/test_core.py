"""Garbage Can 核心引擎、相对路径迁移、安全解压与工作站 Mock 集成测试。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import fitz
import openpyxl
import pytest
from docx import Document
from pptx import Presentation

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from garbage_can.archiver import (
    archive_directory,
    clear_restored,
    delete_archive,
    export_archive_skeleton,
    export_portable_bundle,
    restore_archive,
    restore_file,
    scan_preview,
)
from garbage_can.db import VaultDB
from garbage_can.obsidian_export import export_to_obsidian
from garbage_can.paths import DEFAULT_CONFIG, DEFAULT_SKILL_MD, ensure_layout, get_db_path, normalize_rel_posix
from garbage_can.style_analyzer import analyze_style, analyze_style_from_archives, export_style_sample_pack
from garbage_can.workspace import archive_hot_project, create_hot_project, list_hot_projects
from garbage_can.workstations import (
    apply_workstation_setup,
    detect_workstations,
    discover_external_skills,
    get_mcp_command,
    import_skill_to_shared,
    preview_workstation_changes,
)


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _build_rich_sample(sample_dir: Path) -> dict[str, str]:
    """创建包含 PDF/PPTX/DOCX/XLSX/IPYNB/PY/CPP/MD/Binary/node_modules 的综合测试项目。"""
    sample_dir.mkdir(parents=True, exist_ok=True)

    # 1. PDF
    pdf_path = sample_dir / "slides" / "os_deadlock.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Banker Algorithm and Deadlock Prevention Lab 2026")
    doc.save(str(pdf_path))
    doc.close()

    # 2. PPTX
    pptx_path = sample_dir / "slides" / "chapter3.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "操作系统死锁专题"
    slide.placeholders[1].text = "必要条件：互斥、请求与保持、不可剥夺、循环等待。银行家算法避免死锁。"
    prs.save(str(pptx_path))

    # 3. DOCX
    docx_path = sample_dir / "notes" / "review.docx"
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    wdoc = Document()
    wdoc.add_paragraph("红黑树是一种自平衡二叉搜索树，查询时间复杂度稳定。")
    wdoc.save(str(docx_path))

    # 4. XLSX
    xlsx_path = sample_dir / "data" / "scores.xlsx"
    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Grades"
    ws.append(["StudentID", "Topic", "Score"])
    ws.append(["2026001", "VirtualMemory", 96])
    wb.save(str(xlsx_path))

    # 5. IPYNB with huge fake base64 image output
    ipynb_path = sample_dir / "hw" / "experiment.ipynb"
    ipynb_path.parent.mkdir(parents=True, exist_ok=True)
    nb_data = {
        "cells": [
            {"cell_type": "markdown", "source": ["# 傅里叶变换实验记录\n", "验证频谱泄露现象。"]},
            {
                "cell_type": "code",
                "source": ["import numpy as np\n", "def compute_fft_peak(sig):\n", "    return int(np.argmax(np.abs(np.fft.fft(sig))))\n"],
                "outputs": [{"output_type": "display_data", "data": {"image/png": "BASE64_" + "A" * 100000}}],
            },
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    ipynb_path.write_text(json.dumps(nb_data, ensure_ascii=False), encoding="utf-8")

    # 6. Python code
    py_path = sample_dir / "src" / "scheduler.py"
    py_path.parent.mkdir(parents=True, exist_ok=True)
    py_path.write_text(
        '"""进程调度器作业。"""\n'
        "import collections\n\n"
        "def round_robin_schedule(task_queue: list[str], quantum: int) -> list[str]:\n"
        "    # 使用队列模拟时间片轮转调度\n"
        "    queue = collections.deque(task_queue)\n"
        "    order: list[str] = []\n"
        "    while queue:\n"
        "        cur = queue.popleft()\n"
        "        order.append(cur)\n"
        "    return order\n",
        encoding="utf-8",
    )

    # 7. C++ code
    cpp_path = sample_dir / "src" / "rbtree.cpp"
    cpp_path.write_text(
        "// 红黑树节点旋转实现\n"
        "#include <iostream>\n"
        "int main() { std::cout << \"C++ RBTree Demo\\n\"; return 0; }\n",
        encoding="utf-8",
    )

    # 8. Binary asset
    bin_path = sample_dir / "assets" / "circuit_schematic_v2.bin"
    bin_path.parent.mkdir(parents=True, exist_ok=True)
    bin_path.write_bytes(b"\x00\x01\x02\x03GARBAGE_BINARY_ASSET" * 20)

    # 9. Junk directory (must be skipped!)
    junk_dir = sample_dir / "node_modules" / "huge_pkg"
    junk_dir.mkdir(parents=True, exist_ok=True)
    (junk_dir / "bundle.js").write_text("x" * 200_000, encoding="utf-8")

    return {
        "slides/chapter3.pptx": _sha256(pptx_path),
        "hw/experiment.ipynb": _sha256(ipynb_path),
        "assets/circuit_schematic_v2.bin": _sha256(bin_path),
        "src/rbtree.cpp": _sha256(cpp_path),
    }


def test_archive_search_restore_and_relocation(tmp_path: Path) -> None:
    vault_root = tmp_path / "GarbageCan_A"
    ensure_layout(vault_root)
    sample = tmp_path / "orig_os_course"
    hashes = _build_rich_sample(sample)

    # 预览跳过垃圾目录
    prev = scan_preview(sample, exclude_dirs=["node_modules"])
    assert prev["skipped_count"] == 1
    assert prev["skipped_bytes"] >= 200_000
    assert prev["file_count"] == 8

    # 正式归档（绝不删除源文件）
    arch = archive_directory(
        root=vault_root,
        source_dir=sample,
        name="操作系统2026",
        semester="2026-Fall",
        course="Operating Systems",
        tags="死锁,期末",
    )
    assert arch["id"].startswith("gc_")
    assert arch["skipped_count"] == 1
    assert (sample / "node_modules" / "huge_pkg" / "bundle.js").is_file()  # 源文件仍在

    # ipynb 输出的巨型 Base64 不应被塞进正文索引
    db = VaultDB(get_db_path(vault_root))
    nb_txt = db.get_file_text(arch["id"], "hw/experiment.ipynb") or ""
    assert "compute_fft_peak" in nb_txt
    assert "BASE64_AAAA" not in nb_txt

    # 多场景检索验证
    assert db.search("死锁", top_k=3), "中文短词 '死锁' 应命中"
    assert db.search("红黑树", top_k=3), "DOCX 中文 '红黑树' 应命中"
    assert db.search("VirtualMemory", top_k=3), "XLSX 单元格应命中"
    assert db.search("Banker", top_k=3), "PDF 英文应命中"
    assert db.search("compute_fft_peak", top_k=3), "ipynb 代码函数应命中"
    assert db.search("round_robin_schedule", top_k=3), "Python 函数应命中"
    assert db.search("C++", top_k=3), "C++ 特殊符号查询不应报错且应命中"
    assert db.search("circuit_schematic_v2", top_k=3), "二进制文件名应命中"

    # 单文件解压校验 SHA256 一致
    for rel, expected_sha in hashes.items():
        restored = restore_file(vault_root, arch["id"], rel)
        assert restored.is_file()
        assert _sha256(restored) == expected_sha

    # Zip Slip 拦截
    for bad in ("../secret.txt", "slides/../../evil.txt", "C:/Windows/win.ini", "/etc/passwd"):
        with pytest.raises(ValueError):
            normalize_rel_posix(bad)
        with pytest.raises(ValueError):
            restore_file(vault_root, arch["id"], bad)

    # 相对路径整体迁移测试：把整个根目录改名搬走，不改 DB 照样可搜、可读、可解压！
    relocated = tmp_path / "Moved_To_New_Drive_Sim" / "GarbageCan_B"
    relocated.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(vault_root), str(relocated))

    db2 = VaultDB(get_db_path(relocated))
    assert db2.search("银行家算法", top_k=3)
    restored2 = restore_file(relocated, arch["id"], "slides/chapter3.pptx")
    assert _sha256(restored2) == hashes["slides/chapter3.pptx"]

    # Obsidian 单向导出
    obs_res = export_to_obsidian(relocated)
    assert obs_res["exported_notes"] == 1
    assert Path(obs_res["index_file"]).is_file()

    # 清空临时找回目录不影响归档包
    assert clear_restored(relocated) > 0
    assert restore_file(relocated, arch["id"], "src/rbtree.cpp").is_file()

    # 删除归档
    assert delete_archive(relocated, arch["id"], delete_zip=True)
    assert db2.list_archives() == []


def test_hot_workspace_and_style_analyzer(tmp_path: Path) -> None:
    root = tmp_path / "GC"
    ensure_layout(root)

    proj = create_hot_project(root, "2027-Spring", "算法作业", template="python")
    assert Path(proj["abs_path"]).is_dir()
    hot_items = list_hot_projects(root)
    assert len(hot_items) == 1
    assert hot_items[0]["name"] == "算法作业"

    # 写一点带中文注释与类型注解的 Python 代码
    (Path(proj["abs_path"]) / "src" / "dp.py").write_text(
        "import math\n\n"
        "def knapsack_solve(weight_list: list[int], cap: int) -> int:\n"
        "    # 动态规划求解背包问题\n"
        "    return 0\n",
        encoding="utf-8",
    )

    style = analyze_style(root, [Path(proj["abs_path"])])
    assert style["scanned_files"] >= 2
    assert "Python" in style["languages"]
    assert "中文注释" in style["draft_md"]

    # 热区一键转冷桶（保留源目录）
    arch = archive_hot_project(root, proj["rel_path"], course="算法", tags="dp", remove_source=False)
    assert arch["id"].startswith("gc_")
    assert Path(proj["abs_path"]).is_dir()


def test_workstations_mock_safe_backup_and_idempotency(tmp_path: Path) -> None:
    root = tmp_path / "GC"
    ensure_layout(root)
    fake_home = tmp_path / "FakeHome"
    (fake_home / ".gemini" / "config").mkdir(parents=True)
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"existing": {"command": "foo"}}}, indent=2),
        encoding="utf-8",
    )
    (fake_home / ".codex").mkdir(parents=True)
    (fake_home / ".codex" / "config.toml").write_text(
        'model = "o3"\n\n[mcp_servers.other]\ncommand = "bar"\n',
        encoding="utf-8",
    )
    (fake_home / ".codex" / "AGENTS.md").write_text("# Original Codex Rules\n", encoding="utf-8")
    (fake_home / ".dsh").mkdir(parents=True)
    (fake_home / ".dsh" / "AGENTS.md").write_text("# Original DSH Rules\n", encoding="utf-8")

    # 预览只读
    actions = preview_workstation_changes(root, ["antigravity", "codex", "dsh"], home_dir=fake_home)
    assert len(actions) >= 5

    # 应用两次验证幂等性与备份
    apply_workstation_setup(root, ["antigravity", "codex", "dsh"], create_shortcuts=False, home_dir=fake_home)
    apply_workstation_setup(root, ["antigravity", "codex", "dsh"], create_shortcuts=False, home_dir=fake_home)

    # 验证原有配置保留且无重复区块
    ag_cfg = json.loads((fake_home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert "existing" in ag_cfg["mcpServers"]
    assert "garbage-can" in ag_cfg["mcpServers"]
    assert list((fake_home / ".gemini" / "config").glob("mcp_config.json.bak-*"))

    cx_toml = (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert "[mcp_servers.other]" in cx_toml
    assert cx_toml.count("[mcp_servers.garbage_can]") == 1

    cx_agents = (fake_home / ".codex" / "AGENTS.md").read_text(encoding="utf-8")
    assert "# Original Codex Rules" in cx_agents
    assert cx_agents.count("GARBAGE_CAN_STYLE_START") == 1

    dsh_agents = (fake_home / ".dsh" / "AGENTS.md").read_text(encoding="utf-8")
    assert "# Original DSH Rules" in dsh_agents
    assert dsh_agents.count("GARBAGE_CAN_STYLE_START") == 1

    # 探测状态应全部显示已同步
    st = {x["id"]: x for x in detect_workstations(root, home_dir=fake_home)}
    assert st["antigravity"]["mcp_connected"] and st["antigravity"]["skill_synced"]
    assert st["codex"]["mcp_connected"] and st["codex"]["skill_synced"] and st["codex"]["rule_synced"]
    assert st["dsh"]["skill_synced"] and st["dsh"]["rule_synced"]


def test_workstations_empty_json_complex_toml_and_console_cmd(tmp_path: Path) -> None:
    """回归测试：空 mcp_config.json（0字节）、复杂嵌套 TOML 语法强校验、始终选用控制台版 GarbageCan.exe。"""
    import tomllib

    root = tmp_path / "GC"
    ensure_layout(root)
    (root / "app").mkdir(parents=True, exist_ok=True)
    (root / "app" / "GarbageCan.exe").write_bytes(b"MZ")
    (root / "app" / "GarbageCanGUI.exe").write_bytes(b"MZ")

    cmd, args = get_mcp_command(root)
    assert cmd.endswith("GarbageCan.exe") and "GUI" not in cmd
    assert args == ["--mcp"]

    fake_home = tmp_path / "FakeHome2"
    (fake_home / ".gemini" / "config").mkdir(parents=True)
    # 模拟真实场景：0 字节空文件
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_bytes(b"")

    (fake_home / ".codex").mkdir(parents=True)
    complex_toml = (
        '[model_providers.custom]\nbase_url = "https://example.com"\n\n'
        '[mcp_servers.node_repl]\ncommand = "node"\nargs = ["server.js"]\n\n'
        '[mcp_servers.node_repl.env]\nFOO = "bar"\n\n'
        '[plugins."pdf@openai-primary-runtime"]\nenabled = true\n'
    )
    (fake_home / ".codex" / "config.toml").write_text(complex_toml, encoding="utf-8")

    # 连续应用两次，校验 TOML 合法、原节保留、无重复节
    apply_workstation_setup(root, ["antigravity", "codex"], home_dir=fake_home)
    apply_workstation_setup(root, ["antigravity", "codex"], home_dir=fake_home)

    ag_data = json.loads((fake_home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert ag_data["mcpServers"]["garbage-can"]["command"].endswith("GarbageCan.exe")

    cx_raw = (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
    parsed = tomllib.loads(cx_raw)
    assert parsed["mcp_servers"]["node_repl"]["env"]["FOO"] == "bar"
    assert parsed["mcp_servers"]["garbage_can"]["command"].endswith("GarbageCan.exe")
    assert parsed["mcp_servers"]["garbage_can"]["env"]["GARBAGE_CAN_HOME"] == str(root.resolve())
    assert cx_raw.count("[mcp_servers.garbage_can]") == 1
    assert cx_raw.count("[mcp_servers.garbage_can.env]") == 1
    assert parsed["plugins"]["pdf@openai-primary-runtime"]["enabled"] is True


def test_gui_http_all_endpoints_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """端到端逐一调用 GUI HTTP API 所有核心端点。"""
    import re
    import threading
    import time
    import urllib.request
    from http.server import ThreadingHTTPServer
    from garbage_can.gui import _AppState, _make_handler
    from garbage_can.paths import get_web_dir

    root = tmp_path / "GC_HTTP"
    ensure_layout(root)
    sample = tmp_path / "src_http"
    sample.mkdir()
    (sample / "algo.py").write_text("def binary_search(arr: list[int], t: int) -> int:\n    # 二分查找\n    return -1\n", encoding="utf-8")

    token = "test-secret-token"
    state = _AppState(root=root, token=token)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state, get_web_dir()))
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _get(path: str):
        req = urllib.request.Request(base + path, headers={"X-GC-Token": token})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def _post(path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            base + path,
            data=data,
            headers={"X-GC-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    try:
        # 首页 HTML 正确注入 token（且不破坏变量名 window.__GC_TOKEN__）
        with urllib.request.urlopen(base + "/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            assert resp.status == 200
            assert f'window.__GC_TOKEN__ = "{token}";' in html
            assert "__GC_TOKEN_VALUE__" not in html
            assert "connDot" in html and "confirmModal" in html

        assert _get("/api/health")[1]["ok"] is True
        assert _get("/api/status")[1]["hot_count"] == 0
        assert _post("/api/hot/new", {"semester": "2026-Fall", "name": "DemoProj", "template": "python"})[0] == 200
        assert len(_get("/api/hot")[1]["items"]) == 1

        prev_st, prev = _post("/api/archive/preview", {"source_dir": str(sample)})
        assert prev_st == 200 and prev["file_count"] == 1

        assert _post("/api/archive/run", {"source_dir": str(sample), "name": "Algo", "semester": "2026-Fall", "course": "CS"})[1]["started"] is True
        aid = ""
        for _ in range(40):
            job = _get("/api/archive/job")[1]
            if not job["running"]:
                assert not job["error"], job["error"]
                aid = job["result"]["id"]
                break
            time.sleep(0.1)
        assert aid.startswith("gc_")

        assert len(_get("/api/archives")[1]["items"]) == 1
        assert _get(f"/api/archive/files?id={aid}")[1]["files"][0]["rel_path"] == "algo.py"
        hits = _get("/api/search?q=binary_search")[1]["items"]
        assert hits and hits[0]["archive_id"] == aid
        assert Path(_post("/api/restore", {"archive_id": aid, "rel_path": "algo.py", "reveal": False})[1]["restored_path"]).is_file()

        st_scan = _post("/api/style/scan", {"dirs": [str(sample)]})[1]
        assert st_scan["scanned_files"] == 1
        assert Path(_post("/api/style/save", {"content": st_scan["draft_md"]})[1]["saved_path"]).is_file()
        assert _get("/api/style")[1]["content"].strip().startswith("#")

        obs = _post("/api/obsidian/export", {})[1]
        assert obs["exported_notes"] == 1

        ws = _get("/api/workstations")[1]
        assert len(ws["workstations"]) == 3
        ws_prev = _post("/api/workstations/preview", {"targets": ["antigravity", "codex", "dsh"], "sync_skills": True, "sync_rules": True, "create_shortcuts": False})[1]
        assert len(ws_prev["actions"]) >= 5
    finally:
        server.shutdown()
        server.server_close()


def test_v11_installer_filter_full_restore_cold_style_skill_sync_and_portable(tmp_path: Path) -> None:
    """全面验证 v1.1 新增能力：
    1. 大型安装包(>=30MB)跳过、小作业产物(.exe <30MB)及 build/ 目录默认保留；skip_nothing 全量打包
    2. 整包还原（到 restored/ 与热工作区 workspace/）
    3. 冷桶流式代码风格扫描 + 手写样本包导出 + 待提炼骨架导出
    4. Antigravity 规则插件、workspace/AGENTS.md、dsh 绝对路径 SKILL.md 渲染
    5. 外部 Skill 发现与汇入 shared/skills/
    6. 纯净换机迁移包导出（自动剔除 .venv / tests）
    """
    root = tmp_path / "GC_V11"
    ensure_layout(root)
    (root / "app").mkdir(exist_ok=True)
    (root / "app" / "GarbageCan.exe").write_bytes(b"MZ")
    (root / ".venv").mkdir(exist_ok=True)
    (root / ".venv" / "dummy.bin").write_bytes(b"X" * 1000)

    src = tmp_path / "CourseFull"
    (src / "build").mkdir(parents=True)
    (src / "build" / "lab1.exe").write_bytes(b"MZ" * 1024)  # 小作业成品，必须保留！
    (src / "setup_huge.exe").write_bytes(b"Z" * (32 * 1024 * 1024))  # 32MB 大安装包，默认跳过！
    (src / "node_modules" / "pkg").mkdir(parents=True)
    (src / "node_modules" / "pkg" / "a.js").write_text("console.log(1)", encoding="utf-8")
    (src / "main.py").write_text("def solve_hw(nums: list[int]) -> int:\n    # 作业核心求解\n    return sum(nums)\n", encoding="utf-8")

    prev = scan_preview(src, root=root)
    assert prev["file_count"] == 2  # build/lab1.exe + main.py
    assert len(prev["skipped_installers"]) == 1
    assert prev["skipped_installers"][0]["rel_path"] == "setup_huge.exe"

    # skip_nothing=True 时全部收录
    prev_all = scan_preview(src, root=root, skip_nothing=True)
    assert prev_all["file_count"] == 4
    assert prev_all["skipped_count"] == 0

    arch = archive_directory(root, src, name="CS101", semester="2026-Fall", course="CS101")
    assert arch["file_count"] == 2

    # 整包还原到 restored 与热工作区
    full_dir = restore_archive(root, arch["id"], to_workspace=False)
    assert (full_dir / "build" / "lab1.exe").is_file()
    hot_dir = restore_archive(root, arch["id"], to_workspace=True, semester="2027-Spring")
    assert (hot_dir / "main.py").is_file() and "workspace" in str(hot_dir)

    # 骨架 + 冷桶流式代码风格 + 样本包
    skel = export_archive_skeleton(root, arch["id"])
    assert "solve_hw" in skel and "gc_save_digest" in skel
    cold_style = analyze_style_from_archives(root)
    assert cold_style["scanned_files"] == 1 and "Python" in cold_style["languages"]
    sample_pack = export_style_sample_pack(root, archive_ids=[arch["id"]])
    assert "solve_hw" in sample_pack

    # Antigravity 规则插件 + dsh 绝对路径 SKILL.md + 外部 Skill 发现汇入
    fake_home = tmp_path / "HomeV11"
    ext_skill = fake_home / ".codex" / "skills" / "my-helper"
    ext_skill.mkdir(parents=True)
    (ext_skill / "SKILL.md").write_text("---\nname: my-helper\ndescription: 自定义通用技能\n---\n内容\n", encoding="utf-8")
    (fake_home / ".dsh").mkdir(parents=True)
    (fake_home / ".gemini" / "config").mkdir(parents=True)
    (fake_home / ".gemini" / "config" / "mcp_config.json").write_bytes(b"")

    ext_list = discover_external_skills(root, home_dir=fake_home)
    assert any(x["name"] == "my-helper" and not x["already_shared"] for x in ext_list)
    import_skill_to_shared(root, "codex", "my-helper", home_dir=fake_home)

    apply_workstation_setup(root, ["antigravity", "codex", "dsh"], sync_skills=True, sync_rules=True, home_dir=fake_home)
    assert (fake_home / ".gemini" / "config" / "plugins" / "garbage-can-style" / "plugin.json").is_file()
    assert (fake_home / ".gemini" / "config" / "plugins" / "garbage-can-style" / "rules" / "AGENTS.md").is_file()
    assert (root / "workspace" / "AGENTS.md").is_file()

    # dsh 技能里必须包含实际绝对路径，而不是裸 GarbageCan.exe
    dsh_skill = (fake_home / ".dsh" / "skills" / "garbage-can" / "SKILL.md").read_text(encoding="utf-8")
    assert str((root / "app" / "GarbageCan.exe").resolve()) in dsh_skill
    assert "__GC_EXE_CMD__" not in dsh_skill
    # my-helper 也应同步到 dsh 与 Antigravity
    assert (fake_home / ".dsh" / "skills" / "my-helper" / "SKILL.md").is_file()
    assert (fake_home / ".gemini" / "config" / "skills" / "my-helper" / "SKILL.md").is_file()

    # 纯净迁移包剔除 .venv
    bundle_dir = tmp_path / "PortableOut"
    rep = export_portable_bundle(root, bundle_dir)
    assert (bundle_dir / "app" / "GarbageCan.exe").is_file()
    assert (bundle_dir / "vault.db").is_file()
    assert not (bundle_dir / ".venv").exists()
    assert "app/" in rep["copied_items"]


def test_stdio_mcp_handshake_and_tools(tmp_path: Path) -> None:
    """验证真实 stdio MCP 子进程握手：stdout 无杂讯、仅 4 个紧凑工具、4 工具调用全部成功。"""
    vault_root = tmp_path / "GC_MCP"
    ensure_layout(vault_root)
    sample = tmp_path / "sample_mcp"
    sample.mkdir()
    (sample / "os_note.md").write_text("# 进程同步\n信号量与管程用于解决互斥问题。\n", encoding="utf-8")
    arch = archive_directory(vault_root, sample, name="OS Notes", semester="2026-Fall", course="OS")

    env = os.environ.copy()
    env["GARBAGE_CAN_HOME"] = str(vault_root)
    env["PYTHONPATH"] = str(SRC_DIR)
    env["PYTHONUTF8"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-m", "garbage_can.main", "--mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def _send_and_recv(msg: dict) -> dict:
        proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert line, f"Unexpected EOF from MCP server; stderr={proc.stderr.read() if proc.stderr else ''}"
        return json.loads(line)

    try:
        init_res = _send_and_recv(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            }
        )
        assert "result" in init_res

        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        list_res = _send_and_recv({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = list_res["result"]["tools"]
        tool_names = [t["name"] for t in tools]
        assert tool_names == ["gc_catalog", "gc_search", "gc_read", "gc_restore", "gc_save_digest"]
        schema_chars = len(json.dumps(tools, ensure_ascii=False))
        assert schema_chars < 2200, f"MCP tools schema too bulky: {schema_chars} chars"

        cat_res = _send_and_recv({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "gc_catalog", "arguments": {}}})
        assert arch["id"] in cat_res["result"]["content"][0]["text"]

        sea_res = _send_and_recv({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "gc_search", "arguments": {"query": "信号量", "top_k": 3}}})
        assert "os_note.md" in sea_res["result"]["content"][0]["text"]

        read_res = _send_and_recv({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "gc_read", "arguments": {"archive_id": arch["id"], "file_path": "os_note.md"}}})
        assert "信号量" in read_res["result"]["content"][0]["text"]

        rest_res = _send_and_recv({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "gc_restore", "arguments": {"archive_id": arch["id"], "file_path": "os_note.md"}}})
        assert "Restored:" in rest_res["result"]["content"][0]["text"]

        dig_res = _send_and_recv({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "gc_save_digest", "arguments": {"archive_id": arch["id"], "digest_md": "# 浓缩摘要\n核心考点：信号量与管程"}}})
        assert "Digest updated:" in dig_res["result"]["content"][0]["text"]
        assert "浓缩摘要" in VaultDB(get_db_path(vault_root)).get_archive(arch["id"])["digest_md"]
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_hot_archive_readonly_git_and_concurrency(tmp_path: Path, monkeypatch) -> None:
    """回归测试：
    1. 热区项目含 Windows 只读 .git/objects 文件时，转入冷桶并移出热区可自动解除只读并完整清理
    2. L1 摘要文件清单节选中业务文件排在 .git/ 文件之前
    3. 清理热区原目录失败时不抛出异常、不误报归档失败，并返回 remove_warning
    4. 同一项目并发归档会被互斥锁拦截
    """
    import os
    import stat
    import zipfile
    import garbage_can.workspace as ws_mod
    from garbage_can.paths import from_rel

    root = tmp_path / "GC_RO_GIT"
    ensure_layout(root)

    proj = root / "workspace" / "2026-Fall" / "SE_Proj"
    (proj / "src").mkdir(parents=True)
    (proj / "README.md").write_text("# SE_Proj\n课程项目说明\n", encoding="utf-8")
    (proj / "src" / "main.py").write_text("def run() -> None:\n    print('ok')\n", encoding="utf-8")
    git_obj = proj / ".git" / "objects" / "04" / "fc1d99504edc74cc4ba5744f2d18ef39530c1d"
    git_obj.parent.mkdir(parents=True)
    git_obj.write_bytes(b"readonly-git-object")
    os.chmod(git_obj, stat.S_IREAD)
    git_hook = proj / ".git" / "hooks" / "pre-commit.sample"
    git_hook.parent.mkdir(parents=True)
    git_hook.write_text("#!/bin/sh\necho hook\n", encoding="utf-8")

    rel_path = "workspace/2026-Fall/SE_Proj"
    res = ws_mod.archive_hot_project(root, rel_path, course="SE", remove_source=True)
    assert res["id"].startswith("gc_")
    assert res["removed_source"] is True
    assert res["remove_warning"] == ""
    assert not proj.exists()

    zp = from_rel(root, res["zip_rel_path"])
    assert zp.is_file()
    with zipfile.ZipFile(zp, "r") as zf:
        assert zf.testzip() is None

    digest = res["digest_md"]
    assert digest.index("README.md") < digest.index(".git/")
    assert digest.index("src/main.py") < digest.index(".git/")

    # 验证清理异常降级不假报归档失败
    proj2 = root / "workspace" / "2026-Fall" / "SE_Locked"
    proj2.mkdir(parents=True)
    (proj2 / "note.md").write_text("hello locked\n", encoding="utf-8")

    def _fail_rmtree(_path, ignore_errors=False):
        raise PermissionError("locked by editor")

    monkeypatch.setattr(ws_mod, "safe_rmtree", _fail_rmtree)
    res2 = ws_mod.archive_hot_project(root, "workspace/2026-Fall/SE_Locked", course="SE", remove_source=True)
    assert res2["id"].startswith("gc_")
    assert res2["removed_source"] is False
    assert "locked" in res2["remove_warning"]
    assert proj2.is_dir()

    # 验证并发重入互斥锁拦截
    lock = ws_mod._get_path_lock(proj2)
    assert lock.acquire(blocking=False)
    try:
        try:
            ws_mod.archive_hot_project(root, "workspace/2026-Fall/SE_Locked", course="SE", remove_source=False)
            raise AssertionError("Expected RuntimeError for concurrent archive")
        except RuntimeError as exc:
            assert "正在归档中" in str(exc)
    finally:
        lock.release()


def test_v12_trash_migration_default_hot_move_and_thaw_conflict(tmp_path: Path) -> None:
    """v1.2 回归测试：
    1. 旧版 vault.db（缺少 deleted_at / orig_zip_rel_path）自动无损迁移并保留老记录
    2. archive_hot_project 默认 remove_source=True（校验 ZIP 后直接移出热区）
    3. 一键解冻回热工作区保留原空格名，同名已存在且非空时自动加 (解冻) 后缀防覆盖
    4. 回收站软删除（移动 ZIP 到 trash/，对搜索/list/stats 隐身）、恢复、清空、HTTP API 端到端
    """
    import sqlite3
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    from garbage_can.archiver import empty_trash, restore_from_trash, trash_archive
    from garbage_can.gui import _AppState, _make_handler
    from garbage_can.paths import from_rel, get_trash_dir, get_web_dir

    # 1. 模拟旧版无 deleted_at 列的 vault.db 自动迁移
    legacy_root = tmp_path / "GC_LEGACY"
    ensure_layout(legacy_root)
    legacy_db = get_db_path(legacy_root)
    conn = sqlite3.connect(str(legacy_db))
    conn.execute(
        """
        CREATE TABLE archives (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, semester TEXT NOT NULL,
            course TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '',
            zip_rel_path TEXT NOT NULL, source_name TEXT NOT NULL DEFAULT '',
            original_bytes INTEGER NOT NULL DEFAULT 0, skipped_bytes INTEGER NOT NULL DEFAULT 0,
            compressed_bytes INTEGER NOT NULL DEFAULT 0, file_count INTEGER NOT NULL DEFAULT 0,
            skipped_count INTEGER NOT NULL DEFAULT 0, digest_md TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO archives VALUES ('gc_old1','LegacyCourse','2025-Fall','Old','', 'archives/2025-Fall/old.zip','Old',10,0,5,1,0,'old','2025-12-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    migrated_db = VaultDB(legacy_db)
    old_rows = migrated_db.list_archives()
    assert len(old_rows) == 1 and old_rows[0]["id"] == "gc_old1"
    assert old_rows[0]["deleted_at"] == "" and old_rows[0]["orig_zip_rel_path"] == ""

    # 2. 热工作区默认直接转入冷桶并移出热区
    root = tmp_path / "GC_V12"
    ensure_layout(root)
    proj = root / "workspace" / "2026-Fall" / "comp 3810sef"
    (proj / "src").mkdir(parents=True)
    (proj / "slides").mkdir(parents=True)
    (proj / "src" / "server.py").write_text("def start_server() -> None:\n    # 云计算后端入口\n    pass\n", encoding="utf-8")
    (proj / "slides" / "lec1.md").write_text("# Cloud Computing\n分布式与容器化\n", encoding="utf-8")

    arch = archive_hot_project(root, "workspace/2026-Fall/comp 3810sef", course="Cloud")
    aid = arch["id"]
    assert arch["removed_source"] is True
    assert not proj.exists()
    assert list_hot_projects(root) == []

    # 3. 一键解冻保留原空格名 + 同名非空自动防覆盖
    thaw1 = restore_archive(root, aid, to_workspace=True)
    assert thaw1.name == "comp 3810sef"
    assert (thaw1 / "src" / "server.py").is_file()
    (thaw1 / "my_edit.txt").write_text("do not overwrite", encoding="utf-8")

    thaw2 = restore_archive(root, aid, to_workspace=True)
    assert thaw2.name == "comp 3810sef (解冻)"
    assert (thaw2 / "slides" / "lec1.md").is_file()
    assert (thaw1 / "my_edit.txt").read_text(encoding="utf-8") == "do not overwrite"

    # 4. 回收站软删除与 AI/搜索完全隔离
    db = VaultDB(get_db_path(root))
    assert db.search("容器化", top_k=3)
    trashed = trash_archive(root, aid)
    assert trashed["deleted_at"] != ""
    assert trashed["zip_rel_path"].startswith("trash/")
    assert from_rel(root, trashed["zip_rel_path"]).is_file()
    assert db.list_archives() == []
    assert len(db.list_archives(only_deleted=True)) == 1
    assert db.get_archive(aid) is None
    assert db.get_archive(aid, include_deleted=True) is not None
    assert db.search("容器化", top_k=3) == []
    st_t = db.stats()
    assert st_t["archive_count"] == 0 and st_t["trash_count"] == 1 and st_t["chunk_count"] == 0

    # 恢复回冷桶
    restored = restore_from_trash(root, aid)
    assert restored["deleted_at"] == ""
    assert restored["zip_rel_path"].startswith("archives/")
    assert from_rel(root, restored["zip_rel_path"]).is_file()
    assert len(db.list_archives()) == 1
    assert db.list_archives(only_deleted=True) == []
    assert db.search("容器化", top_k=3)
    assert db.stats()["trash_count"] == 0

    # 5. HTTP API 端到端（file-text、trash、restore、empty）
    token = "v12-token"
    state = _AppState(root=root, token=token)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state, get_web_dir()))
    base = f"http://127.0.0.1:{server.server_address[1]}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    def _get(path: str):
        req = urllib.request.Request(base + path, headers={"X-GC-Token": token})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(path: str, payload: dict):
        req = urllib.request.Request(
            base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"X-GC-Token": token, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        ft = _get(f"/api/archive/file-text?id={aid}&rel_path=src/server.py")
        assert ft["has_text"] is True and "start_server" in ft["text"]

        # 默认 delete 端点也安全进入回收站
        dres = _post("/api/archive/delete", {"id": aid})
        assert dres["ok"] is True and dres["trashed"] is True
        assert len(_get("/api/trash")["items"]) == 1
        assert _get("/api/archives")["items"] == []
        assert _get("/api/status")["trash_count"] == 1

        _post("/api/trash/restore", {"id": aid})
        assert len(_get("/api/archives")["items"]) == 1
        assert _get("/api/trash")["items"] == []

        _post("/api/archive/trash", {"id": aid})
        emp = _post("/api/trash/empty", {})
        assert emp["purged_count"] == 1 and emp["freed_bytes"] > 0
        assert _get("/api/trash")["items"] == []
        assert _get("/api/archives")["items"] == []
        assert list(get_trash_dir(root).iterdir()) == []
    finally:
        server.shutdown()
        server.server_close()
