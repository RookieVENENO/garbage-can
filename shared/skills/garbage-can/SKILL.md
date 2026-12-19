---
name: garbage-can
description: 检索 Garbage Can 历史课程归档与单文件解压找回。查旧课件、历史作业或代码时使用。
---

优先使用 MCP 工具 `gc_catalog`、`gc_search`、`gc_read`、`gc_restore`、`gc_save_digest` 按需检索，每次控制 `top_k<=3`。
若当前工作站无 MCP，改用命令行：
- 目录：`__GC_EXE_CMD__ cli catalog`
- 检索：`__GC_EXE_CMD__ cli search "<关键词>" --top 3`
- 读摘要：`__GC_EXE_CMD__ cli read <archive_id>`
- 找回单文件：`__GC_EXE_CMD__ cli restore <archive_id> "<rel_path>"`
