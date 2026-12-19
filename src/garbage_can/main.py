"""Garbage Can 单一总入口：
- 无参数：启动桌面图形界面 App
- --mcp：启动极简 4 工具 stdio MCP Server
- cli <...>：运行命令行接口
"""

from __future__ import annotations

import os
import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if args and args[0] == "--mcp":
        from .mcp_server import run_mcp

        run_mcp()
        return 0

    if args and args[0] == "cli":
        from .cli import run_cli

        return run_cli(args[1:])

    if args and args[0] == "--server-only":
        port = 0
        if len(args) >= 2 and args[1].isdigit():
            port = int(args[1])
        from .gui import run_gui

        run_gui(port=port, no_browser=True)
        return 0

    from .gui import run_gui

    run_gui(port=int(os.environ.get("GARBAGE_CAN_PORT", "0") or "0"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
