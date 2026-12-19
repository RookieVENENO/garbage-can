"""三大 AI 工作站（Antigravity / Codex / DeepSeek Harness）探测、预览、安全备份与 Skill 共享。

安全约束：
- 默认只读探测，绝不擅自改动真实用户配置目录。
- 所有写操作仅在用户显式调用 apply_workstation_setup 时执行，且先自动生成 .bak-<timestamp> 备份。
- 支持传入 home_dir 以便单元测试在临时目录内完整验证。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from .paths import get_skills_dir, get_style_file, get_workspace_dir, normalize_rel_posix, safe_rmtree

STYLE_START = "<!-- GARBAGE_CAN_STYLE_START -->"
STYLE_END = "<!-- GARBAGE_CAN_STYLE_END -->"


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _backup_file(path: Path) -> Path | None:
    if not path.is_file():
        return None
    bak = path.with_name(f"{path.name}.bak-{_timestamp()}")
    shutil.copy2(path, bak)
    return bak


def get_mcp_command(root: Path) -> tuple[str, list[str]]:
    """返回启动 Garbage Can MCP 的 (command, args)。

    无论当前由 GarbageCanGUI.exe（无控制台）还是 GarbageCan.exe 调用，
    始终优先指向控制台版 app/GarbageCan.exe，保证 stdio 管道正常工作。
    """
    exe_candidate = root / "app" / "GarbageCan.exe"
    if exe_candidate.is_file():
        return str(exe_candidate.resolve()), ["--mcp"]
    if getattr(sys, "frozen", False):
        sibling = Path(sys.executable).resolve().parent / "GarbageCan.exe"
        if sibling.is_file():
            return str(sibling), ["--mcp"]
        return str(Path(sys.executable).resolve()), ["--mcp"]
    return sys.executable, ["-m", "garbage_can.main", "--mcp"]


def _ws_dirs(home: Path) -> dict[str, Path]:
    return {
        "antigravity": home / ".gemini" / "config",
        "codex": home / ".codex",
        "dsh": home / ".dsh",
    }


def _skill_exe_cmd(root: Path) -> str:
    """返回可直接在 dsh/终端执行的 GarbageCan.exe 命令行调用字符串。"""
    exe_path = root / "app" / "GarbageCan.exe"
    if exe_path.is_file():
        return f'"{exe_path.resolve()}"'
    return "GarbageCan.exe"


def _render_skill_md(root: Path, text: str) -> str:
    cmd_str = _skill_exe_cmd(root)
    if "__GC_EXE_CMD__" in text:
        return text.replace("__GC_EXE_CMD__", cmd_str)
    # 兼容旧版 SKILL.md 模板中的相对命令
    return re.sub(r"(?<![A-Za-z0-9_\\\"])GarbageCan\.exe(?=\s+cli\b)", cmd_str, text)


def _read_skill_desc(skill_md: Path) -> str:
    if not skill_md.is_file():
        return ""
    lines = skill_md.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    for idx, line in enumerate(lines):
        if line.strip().startswith("description:"):
            val = line.split(":", 1)[1].strip()
            if val in (">-", ">", "|-", "|", ""):
                # 采集 YAML 多行块的首条说明文本
                parts: list[str] = []
                for nxt in lines[idx + 1 : idx + 6]:
                    if nxt.strip() == "---":
                        break
                    if nxt.startswith((" ", "\t")) and nxt.strip():
                        parts.append(nxt.strip())
                    else:
                        break
                return " ".join(parts).strip()
            return val.strip("\"'")
    return ""


def list_shared_skills(root: Path) -> list[dict[str, Any]]:
    sdir = get_skills_dir(root)
    if not sdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for item in sorted(sdir.iterdir()):
        if not item.is_dir() or item.name.startswith("."):
            continue
        skill_md = item / "SKILL.md"
        out.append({"name": item.name, "has_skill_md": skill_md.is_file(), "description": _read_skill_desc(skill_md)})
    return out


def discover_external_skills(root: Path, home_dir: Path | None = None) -> list[dict[str, Any]]:
    """扫描三大工作站现有 skills/ 目录，发现可汇入 shared/skills/ 的通用技能。"""
    home = Path(home_dir).resolve() if home_dir else Path.home()
    dirs = _ws_dirs(home)
    shared_names = {s["name"] for s in list_shared_skills(root)}
    found: list[dict[str, Any]] = []
    for ws_id, base in dirs.items():
        sdir = base / "skills"
        if not sdir.is_dir():
            continue
        for item in sorted(sdir.iterdir()):
            if not item.is_dir() or item.name.startswith("."):
                continue
            if item.name == "garbage-can":
                continue
            skill_md = item / "SKILL.md"
            found.append(
                {
                    "workstation": ws_id,
                    "name": item.name,
                    "path": str(item.resolve()),
                    "has_skill_md": skill_md.is_file(),
                    "description": _read_skill_desc(skill_md),
                    "already_shared": item.name in shared_names,
                }
            )
    return found


def import_skill_to_shared(
    root: Path,
    workstation_id: str,
    skill_name: str,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """将指定工作站里的某个 Skill 复制收录进 shared/skills/（防路径穿越）。"""
    home = Path(home_dir).resolve() if home_dir else Path.home()
    dirs = _ws_dirs(home)
    if workstation_id not in dirs:
        raise ValueError(f"未知工作站: {workstation_id}")
    safe_name = normalize_rel_posix(skill_name)
    if "/" in safe_name or safe_name.startswith("."):
        raise ValueError(f"非法技能名: {skill_name}")
    src = dirs[workstation_id] / "skills" / safe_name
    if not src.is_dir():
        raise FileNotFoundError(f"技能目录不存在: {src}")
    dst = get_skills_dir(root) / safe_name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        if dst.is_symlink():
            dst.unlink()
        else:
            safe_rmtree(dst)
    shutil.copytree(src, dst)
    return {"name": safe_name, "from": str(src), "to": str(dst)}


def detect_workstations(root: Path, home_dir: Path | None = None) -> list[dict[str, Any]]:
    """纯只读探测 Antigravity / Codex / dsh 的安装与接入状态。"""
    home = Path(home_dir).resolve() if home_dir else Path.home()
    dirs = _ws_dirs(home)
    statuses: list[dict[str, Any]] = []

    # 1. Antigravity
    ag = dirs["antigravity"]
    ag_mcp = ag / "mcp_config.json"
    ag_connected = False
    if ag_mcp.is_file():
        try:
            raw_ag = ag_mcp.read_text(encoding="utf-8-sig").strip()
            if raw_ag:
                data = json.loads(raw_ag)
                if isinstance(data, dict):
                    ag_connected = "garbage-can" in data.get("mcpServers", {})
        except Exception:
            pass
    ag_rule_file = ag / "plugins" / "garbage-can-style" / "rules" / "AGENTS.md"
    statuses.append(
        {
            "id": "antigravity",
            "label": "Antigravity",
            "config_dir": str(ag),
            "installed": ag.is_dir(),
            "mcp_connected": ag_connected,
            "skill_synced": (ag / "skills" / "garbage-can" / "SKILL.md").is_file(),
            "rule_synced": ag_rule_file.is_file(),
            "mode": "MCP + 共享 Skill + 规则插件",
        }
    )

    # 2. Codex
    cx = dirs["codex"]
    cx_toml = cx / "config.toml"
    cx_connected = False
    if cx_toml.is_file():
        txt = cx_toml.read_text(encoding="utf-8", errors="replace")
        cx_connected = "[mcp_servers.garbage_can]" in txt or '[mcp_servers."garbage-can"]' in txt
    cx_agents = cx / "AGENTS.md"
    cx_rule_synced = False
    if cx_agents.is_file():
        cx_rule_synced = STYLE_START in cx_agents.read_text(encoding="utf-8", errors="replace")
    statuses.append(
        {
            "id": "codex",
            "label": "Codex",
            "config_dir": str(cx),
            "installed": cx.is_dir(),
            "mcp_connected": cx_connected,
            "skill_synced": (cx / "skills" / "garbage-can" / "SKILL.md").is_file(),
            "rule_synced": cx_rule_synced,
            "mode": "MCP + 共享 Skill + 代码偏好",
        }
    )

    # 3. DeepSeek Harness (dsh)
    dsh = dirs["dsh"]
    dsh_agents = dsh / "AGENTS.md"
    dsh_rule_synced = False
    if dsh_agents.is_file():
        dsh_rule_synced = STYLE_START in dsh_agents.read_text(encoding="utf-8", errors="replace")
    statuses.append(
        {
            "id": "dsh",
            "label": "DeepSeek Harness (dsh)",
            "config_dir": str(dsh),
            "installed": dsh.is_dir(),
            "mcp_connected": False,
            "skill_synced": (dsh / "skills" / "garbage-can" / "SKILL.md").is_file(),
            "rule_synced": dsh_rule_synced,
            "mode": "超短 CLI 共享 Skill + 代码偏好",
        }
    )

    return statuses


def _toml_str(val: str) -> str:
    return json.dumps(val, ensure_ascii=False)


def _upsert_toml_mcp_block(text: str, cmd: str, args: list[str], env_home: str) -> str:
    """以与 Codex 原生配置一致的分段表格式写入并强制通过 tomllib 校验。"""
    block = (
        "[mcp_servers.garbage_can]\n"
        f"command = {_toml_str(cmd)}\n"
        f"args = [{', '.join(_toml_str(a) for a in args)}]\n"
        "\n"
        "[mcp_servers.garbage_can.env]\n"
        f"GARBAGE_CAN_HOME = {_toml_str(env_home)}\n"
    )
    cleaned = text.lstrip("\ufeff")
    # 清除已有的 [mcp_servers.garbage_can] 及其子表（如 .env）
    sub_pattern = re.compile(
        r"(?ms)^\[mcp_servers\.(?:garbage_can|\"garbage-can\")(?:\.[^\]]+)?\]\s*.*?(?=^\[|\Z)"
    )
    cleaned = sub_pattern.sub("", cleaned).rstrip()
    sep = "\n\n" if cleaned else ""
    candidate = cleaned + sep + block
    # 落盘前强校验整份 TOML 语法合法性
    tomllib.loads(candidate)
    return candidate


def _upsert_style_block(text: str, style_md: str) -> str:
    section = f"{STYLE_START}\n{style_md.strip()}\n{STYLE_END}\n"
    pattern = re.compile(
        rf"(?ms){re.escape(STYLE_START)}.*?{re.escape(STYLE_END)}\s*"
    )
    if pattern.search(text):
        return pattern.sub(section, text).rstrip() + "\n"
    sep = "\n\n" if text.strip() else ""
    return text.rstrip() + sep + section


def _sync_skills_to(root: Path, target_skills_dir: Path) -> list[str]:
    src_skills = get_skills_dir(root)
    if not src_skills.is_dir():
        return []
    target_skills_dir.mkdir(parents=True, exist_ok=True)
    synced: list[str] = []
    for item in sorted(src_skills.iterdir()):
        if not item.is_dir():
            continue
        dst = target_skills_dir / item.name
        if dst.exists() or dst.is_symlink():
            if dst.is_symlink():
                dst.unlink()
            else:
                safe_rmtree(dst)
        shutil.copytree(item, dst)
        # 针对 garbage-can 技能动态注入本机实际 GarbageCan.exe 绝对路径
        if item.name == "garbage-can":
            sm = dst / "SKILL.md"
            if sm.is_file():
                rendered = _render_skill_md(root, sm.read_text(encoding="utf-8-sig", errors="replace"))
                sm.write_text(rendered, encoding="utf-8")
        synced.append(item.name)
    return synced


def preview_workstation_changes(
    root: Path,
    targets: list[str],
    sync_skills: bool = True,
    sync_rules: bool = True,
    create_shortcuts: bool = False,
    home_dir: Path | None = None,
) -> list[str]:
    """返回即将执行的外部改动清单，供用户在 UI 确认。"""
    home = Path(home_dir).resolve() if home_dir else Path.home()
    dirs = _ws_dirs(home)
    cmd, args = get_mcp_command(root)
    skills = [s["name"] for s in list_shared_skills(root)]
    actions: list[str] = []

    for tid in targets:
        if tid not in dirs:
            continue
        d = dirs[tid]
        if tid == "antigravity":
            actions.append(f"[Antigravity] 备份并更新 {d / 'mcp_config.json'}（写入 mcpServers.garbage-can -> {cmd} {' '.join(args)}）")
            if sync_rules:
                actions.append(f"[Antigravity] 生成/更新代码偏好规则插件 {d / 'plugins' / 'garbage-can-style' / 'rules' / 'AGENTS.md'}")
        elif tid == "codex":
            actions.append(f"[Codex] 备份并更新 {d / 'config.toml'}（写入 [mcp_servers.garbage_can] -> {cmd} {' '.join(args)}）")
            if sync_rules:
                actions.append(f"[Codex] 备份并更新 {d / 'AGENTS.md'} 内的 Garbage Can 代码偏好区块")
        elif tid == "dsh":
            if sync_rules:
                actions.append(f"[dsh] 备份并更新 {d / 'AGENTS.md'} 内的 Garbage Can 代码偏好区块")
        if sync_skills:
            actions.append(f"[{tid}] 同步共享技能 {skills} -> {d / 'skills'}")

    if create_shortcuts:
        desktop = home / "Desktop"
        actions.append(f"[桌面] 创建快捷方式：{desktop / 'Garbage Can.lnk'} 与 {desktop / 'Garbage Can 热工作区.lnk'}")

    return actions


def _create_windows_shortcut(
    link_path: Path,
    target_path: Path,
    working_dir: Path,
    description: str,
    icon_location: str = "",
) -> None:
    if sys.platform != "win32":
        return
    icon_line = f"$s.IconLocation = {json.dumps(icon_location)}; " if icon_location else ""
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut({json.dumps(str(link_path))}); "
        f"$s.TargetPath = {json.dumps(str(target_path))}; "
        f"$s.WorkingDirectory = {json.dumps(str(working_dir))}; "
        f"$s.Description = {json.dumps(description)}; "
        f"{icon_line}"
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        check=True,
        capture_output=True,
        text=True,
    )


def apply_workstation_setup(
    root: Path,
    targets: list[str],
    sync_skills: bool = True,
    sync_rules: bool = True,
    create_shortcuts: bool = False,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """执行工作站接入/换机一键恢复，修改前自动创建 .bak 备份。"""
    home = Path(home_dir).resolve() if home_dir else Path.home()
    dirs = _ws_dirs(home)
    cmd, args = get_mcp_command(root)
    style_path = get_style_file(root)
    style_md = style_path.read_text(encoding="utf-8") if style_path.is_file() else ""
    env_home = str(root.resolve())

    results: list[dict[str, Any]] = []
    for tid in targets:
        if tid not in dirs:
            continue
        d = dirs[tid]
        d.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {"id": tid, "backups": [], "synced_skills": [], "updated": []}

        if tid == "antigravity":
            mcp_file = d / "mcp_config.json"
            bak = _backup_file(mcp_file)
            if bak:
                entry["backups"].append(str(bak))
            data: dict[str, Any] = {}
            if mcp_file.is_file():
                raw_txt = mcp_file.read_text(encoding="utf-8-sig").strip()
                if raw_txt:
                    loaded = json.loads(raw_txt)
                    if isinstance(loaded, dict):
                        data = loaded
            servers = data.setdefault("mcpServers", {})
            if not isinstance(servers, dict):
                servers = {}
                data["mcpServers"] = servers
            servers["garbage-can"] = {
                "command": cmd,
                "args": args,
                "env": {"GARBAGE_CAN_HOME": env_home},
            }
            mcp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            entry["updated"].append(str(mcp_file))

            if sync_rules and style_md.strip():
                plugin_dir = d / "plugins" / "garbage-can-style"
                rules_dir = plugin_dir / "rules"
                rules_dir.mkdir(parents=True, exist_ok=True)
                pjson = plugin_dir / "plugin.json"
                pjson.write_text(
                    json.dumps(
                        {
                            "name": "garbage-can-style",
                            "description": "Garbage Can 共享个人代码风格偏好",
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                rule_file = rules_dir / "AGENTS.md"
                rule_file.write_text(style_md.strip() + "\n", encoding="utf-8")
                entry["updated"].append(str(rule_file))

        elif tid == "codex":
            toml_file = d / "config.toml"
            bak = _backup_file(toml_file)
            if bak:
                entry["backups"].append(str(bak))
            existing = toml_file.read_text(encoding="utf-8-sig") if toml_file.is_file() else ""
            toml_file.write_text(_upsert_toml_mcp_block(existing, cmd, args, env_home), encoding="utf-8")
            entry["updated"].append(str(toml_file))

            if sync_rules and style_md.strip():
                agents_file = d / "AGENTS.md"
                abak = _backup_file(agents_file)
                if abak:
                    entry["backups"].append(str(abak))
                a_txt = agents_file.read_text(encoding="utf-8") if agents_file.is_file() else ""
                agents_file.write_text(_upsert_style_block(a_txt, style_md), encoding="utf-8")
                entry["updated"].append(str(agents_file))

        elif tid == "dsh":
            if sync_rules and style_md.strip():
                agents_file = d / "AGENTS.md"
                abak = _backup_file(agents_file)
                if abak:
                    entry["backups"].append(str(abak))
                a_txt = agents_file.read_text(encoding="utf-8") if agents_file.is_file() else ""
                agents_file.write_text(_upsert_style_block(a_txt, style_md), encoding="utf-8")
                entry["updated"].append(str(agents_file))

        if sync_skills:
            entry["synced_skills"] = _sync_skills_to(root, d / "skills")

        results.append(entry)

    # 同步一份到热工作区 workspace/AGENTS.md，确保新学期项目全工具自动继承
    ws_agents_updated = ""
    if sync_rules and style_md.strip():
        ws_dir = get_workspace_dir(root)
        ws_dir.mkdir(parents=True, exist_ok=True)
        ws_agents = ws_dir / "AGENTS.md"
        existing_ws = ws_agents.read_text(encoding="utf-8-sig") if ws_agents.is_file() else ""
        ws_agents.write_text(_upsert_style_block(existing_ws, style_md), encoding="utf-8")
        ws_agents_updated = str(ws_agents)

    shortcuts_created: list[str] = []
    if create_shortcuts:
        desktop = home / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        gui_exe = root / "app" / "GarbageCanGUI.exe"
        cli_exe = root / "app" / "GarbageCan.exe"
        app_target = gui_exe if gui_exe.is_file() else (cli_exe if cli_exe.is_file() else (root / "Install-NewPC.bat"))
        lnk1 = desktop / "Garbage Can.lnk"
        icon_loc = f"{app_target},0" if app_target.suffix.lower() == ".exe" else ""
        _create_windows_shortcut(lnk1, app_target, root, "Garbage Can 本地课程工作站与极简归档", icon_location=icon_loc)
        shortcuts_created.append(str(lnk1))
        lnk2 = desktop / "Garbage Can 热工作区.lnk"
        _create_windows_shortcut(lnk2, root / "workspace", root / "workspace", "Garbage Can 新学期热工作区")
        shortcuts_created.append(str(lnk2))

    return {"results": results, "shortcuts_created": shortcuts_created, "workspace_agents": ws_agents_updated}
