<p align="center">
  <img src="assets/icon.png" alt="Garbage Can Logo" width="150" />
</p>

<h1 align="center">垃圾桶 · Garbage Can</h1>

<p align="center">
  <strong>你是否苦于天天不知道 Agent 的项目文件放在那里？</strong>
</p>

<p align="center">
  一个把「新项目热工作区」「期末/结项极简冷归档」「AI 低 Token 检索」「个人代码风格记忆」「跨工作站 Skill 共享」统统塞进同一个桶里的本地桌面小应用。
</p>

<p align="center">
  <img alt="Version" src="https://img.shields.io/badge/version-v1.1.0-blue" />
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4" />
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%2B%20(便携版免装)-3776AB" />
  <img alt="License" src="https://img.shields.io/badge/license-MIT-green" />
</p>

---

## 为什么叫「垃圾桶」？

因为每个同时养着好几个 AI Agent 的人类，电脑迟早都会长成这样：

- 桌面躺着 `新建文件夹(7)`、`lab3_final_v3_真的不改了`、`agent_scratch_2026`；
- C 盘、D 盘、E 盘到处散落着上个学期的 PPT、PDF、`.ipynb`、还有 Agent 顺手拉出来的 800 MB `node_modules`；
- 想让 AI 查一下去年写的某个算法或课件？直接把文件夹糊进上下文——**恭喜，Token 烧光、KV-Cache 当场炸裂**；
- 重装一次系统或换台新电脑？找项目像考古，重配一遍 Antigravity / Codex / DeepSeek Harness (`dsh`) 像搬家；
- 最气的是，不同 AI 各玩各的：昨天在 Codex 里调教好的编码习惯，今天换个工具它又开始给你炫技写三层抽象。

**别折腾断舍离了——全丢进「垃圾桶」吧。**

干活时放 **热工作区（`workspace/`）**，随取随用；干完了一键压扁塞进 **冷桶（`archives/`）**；以后哪天想找，不管是你自己还是你的 AI Agent，伸手进桶里一翻——**毫秒级精准掏出那 1 份文件**，绝不把整座垃圾山倒进聊天窗口！

---

## 桶里装了什么？（核心功能）

| 模块 | 人话说明 |
| :--- | :--- |
| **🔥 热工作区** | 新学期课程/新项目统一安家在 `workspace/`，一键新建（空白 / Python / C++ / 资料目录）、一键开目录/终端、结项一键转进冷桶（默认保留原目录，可选校验后移出）。 |
| **📦 真·一键归档** | 添加一个或多个文件夹，自动扫描预览。**默认除了 ≥30 MB 的大安装包/镜像和纯依赖缓存（`node_modules` / `.venv` / `__pycache__` / `.cache`）外全部收录**——小体积作业 `.exe`、文档、源码统统保留；也支持勾选“不跳过任何文件”。**绝不自动删除你的原文件夹。** |
| **🔍 翻垃圾桶（搜索与找回）** | 内置 `SQLite WAL` + `jieba` 中文分词 `FTS5` + 路径/标签兜底检索。PDF / PPTX / DOCX / XLSX / `.ipynb`（自动剥离巨型 Base64 图片输出）/ 代码 / 二进制文件名全兼容。支持 **O(1) 单文件毫秒级找回**，也支持 **整包还原 / 还原回热工作区**。 |
| **🧠 L1 知识提炼 & Obsidian 冷备** | 可一键导出精简骨架让 AI 浓缩成高密度知识卡片写回冷桶；平时完全不用打开 Obsidian，想汇总备份时点一下按钮单向导出纯 Markdown。 |
| **✍️ 个人手感记忆** | 直接扫描热区文件夹或**流式扫描冷桶里的历史 ZIP**，生成 `<60` 行个人代码偏好规则草稿（也可导出精简手写样本包给 AI 深度精修），一处保存、三端生效。 |
| **🤝 全工作站共享** | 原生适配 **Antigravity**（MCP + 规则插件 + Skill）、**Codex**（MCP + `AGENTS.md` + Skill）、**DeepSeek Harness (`dsh`)**（绝对路径 CLI Skill + `AGENTS.md`），并支持把你散落在各工作站的通用 Skill **双向汇入共享中心**。 |
| **🛡️ 隐私无同步 & 换机零痛苦** | 基于 `pywebview` 原生 **WebView2 隐私模式**（绝不拉起浏览器、绝不同步你的账号和密码！）。**数据库与配置 100% 相对路径**，重装系统/换新电脑只需一键导出纯净迁移包拷走即用。 |

---

## 目录结构（全相对路径，换盘符不翻车）

```text
GarbageCan/
├── app/
│   ├── GarbageCanGUI.exe      # 无黑框原生桌面 App（双击打开 / 桌面快捷方式用）
│   └── GarbageCan.exe         # 控制台版（专供 --mcp 与 cli 管道，共享 _internal/）
├── vault.db                   # SQLite WAL 并发索引库（中文 FTS5 + zlib 压缩切片）
├── workspace/                 # 【热工作区】正在进行的课程与 Agent 项目
├── archives/                  # 【冷桶】标准 UTF-8 ZIP 归档包（换软件也能直接解压）
├── restored/                  # 【翻找区】单文件/整包还原出口（支持一键清空）
├── obsidian-backup/           # 【可选冷备】单向导出的纯 Markdown 汇总
├── shared/
│   ├── rules/coding-style.md  # 个人代码风格偏好（<60 行）
│   └── skills/garbage-can/    # 跨工作站共享通用 Skill 中心
├── vault_config.json          # 默认过滤规则与学期配置
├── Install-NewPC.bat          # 新电脑 / 重装系统一键启动引导
└── README.md
```

---

## 人类快速上手

### 方式一：直接下载便携版（推荐，免装 Python）

1. 前往本仓库右侧 **Releases**，下载最新的 **`GarbageCan-v1.1.0-win64-portable.zip`**。
2. 解压到任意盘符（例如 `D:\GarbageCan` 或 `E:\GarbageCan`）。
3. 双击 `app\GarbageCanGUI.exe`（或 `Install-NewPC.bat`）即可开箱即用。
4. 在「工作站接入」页点击 **「预览即将执行的改动」** → 确认无误后点 **「确认并应用接入」**（修改任何外部配置文件前均会自动生成 `.bak-时间戳` 备份）。

### 方式二：从源码运行 & 自行打包

需要 Python 3.11+（Windows）：

```powershell
git clone https://github.com/RookieVENENO/garbage-can.git
cd garbage-can
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# 跑回归测试
.\.venv\Scripts\pytest -v tests/test_core.py

# 直接从源码启动桌面窗口
$env:PYTHONPATH = "src"
.\.venv\Scripts\python -m garbage_can.main

# 打包双 EXE 独立便携目录（输出在 dist\GarbageCan\，可改名为 app\）
.\.venv\Scripts\pyinstaller --noconfirm --clean build_app.spec
```

> 换新电脑或重装 C 盘时：在 App 的「工作站接入」页点 **「导出纯净换机迁移包」**（会自动剔除 `.venv` / 测试 / 缓存），拷到新电脑任意盘符双击 `Install-NewPC.bat` 点一次接入即可复活。

---

## 🤖 给对方 AI Agent 的使用说明（For AI Agents）

如果你是一位正在帮主人阅读、部署或使用本仓库的 AI Agent，**请直接照下面的 SOP 执行**——少猜、少烧 Token、多省主人的上下文缓存。

### A. 如果主人让你帮忙部署 / 接入这个工具

1. **优先选择便携版或源码构建**：
   - 免折腾：建议主人下载 GitHub Releases 中的 `GarbageCan-v1.1.0-win64-portable.zip` 解压到非系统盘（如 `D:\GarbageCan`）。
   - 若要求从源码构建：创建 `.venv`、安装 `requirements.txt`、运行 `pytest -v tests/test_core.py`，再执行 `pyinstaller --noconfirm --clean build_app.spec`。
2. **接入工作站前，必须先向主人说明改动清单并取得明确同意，且修改前自动生成 `.bak-时间戳` 备份**：
   - **Antigravity**：
     - MCP 配置：`~/.gemini/config/mcp_config.json` 中合并 `mcpServers["garbage-can"]`（**注意**：`command` 必须指向控制台版 `GarbageCan.exe`，不要指向无控制台的 `GarbageCanGUI.exe`！）：
       ```json
       {
         "mcpServers": {
           "garbage-can": {
             "command": "<ROOT>\\app\\GarbageCan.exe",
             "args": ["--mcp"],
             "env": { "GARBAGE_CAN_HOME": "<ROOT>" }
           }
         }
       }
       ```
     - 共享 Skill：复制 `shared/skills/*` 至 `~/.gemini/config/skills/`。
     - 代码偏好规则插件：创建 `~/.gemini/config/plugins/garbage-can-style/plugin.json` 与 `rules/AGENTS.md`。
   - **Codex**：
     - MCP 配置：在 `~/.codex/config.toml` 中合并并校验 TOML 语法合法：
       ```toml
       [mcp_servers.garbage_can]
       command = "<ROOT>\\app\\GarbageCan.exe"
       args = ["--mcp"]

       [mcp_servers.garbage_can.env]
       GARBAGE_CAN_HOME = "<ROOT>"
       ```
     - 共享 Skill：复制 `shared/skills/*` 至 `~/.codex/skills/`。
     - 代码偏好：在 `~/.codex/AGENTS.md` 中用 `<!-- GARBAGE_CAN_STYLE_START -->` ... `<!-- GARBAGE_CAN_STYLE_END -->` 标记块幂等更新。
   - **DeepSeek Harness (`dsh`) / 其他无 MCP 的命令行 Agent**：
     - 共享 Skill：复制 `shared/skills/garbage-can/SKILL.md` 至 `~/.dsh/skills/garbage-can/SKILL.md`，并将占位符 `__GC_EXE_CMD__` 替换为实际带引号的 `GarbageCan.exe` 绝对路径。
     - 代码偏好：同样以标记块幂等更新 `~/.dsh/AGENTS.md`。
   - *最省事的接入方法*：直接引导主人在 GUI 的「工作站接入」页先点「预览即将执行的改动」，确认后再点「确认并应用接入」即可全自动安全完成。

### B. 日常翻桶查资料的省 Token 铁律（MCP / CLI 双协议）

> **核心原则：永远“渐进式按需取用”，严禁一次性把整份归档或大文件读进上下文。**

#### 1. MCP 模式（5 个极简工具，总声明仅 ~480 tokens）

| 工具 | 何时调用 | 关键约束 |
| :--- | :--- | :--- |
| `gc_catalog(semester="")` | 不确定有什么归档时第一步调用 | 返回极简 ID/学期/课程/文件数清单 |
| `gc_search(query, top_k=3, archive_id="")` | 搜知识点、函数名、报错或二进制文件名 | 默认 `top_k=3`，别一上来开 20 |
| `gc_read(archive_id, file_path="", offset=0, limit=2000)` | `file_path` 留空读 L1 浓缩摘要；传入路径读单文件文本切片 | 大文件按 `offset`/`limit` 分段读 |
| `gc_restore(archive_id, file_path)` | 需查看原 PDF 图表、运行原代码或交回主人原文件时 | 只解压那 **1 个** 原文件到 `restored/` |
| `gc_save_digest(archive_id, digest_md)` | 帮主人把某门课提炼出高密度笔记后 | 写回冷桶，下次再查只花几百 Token |

#### 2. CLI 模式（无 MCP 工作站直接跑命令）

将 `<EXE>` 替换为本机 `app\GarbageCan.exe` 的绝对路径（所有查询子命令均支持前置 `--json` 输出）：

```powershell
# 看状态与目录
"<EXE>" cli status
"<EXE>" cli catalog

# 毫秒级搜索（中英文 + 特殊符号如 C++ + 二进制文件名）
"<EXE>" cli search "银行家算法" --top 3

# 读 L1 摘要 / 读单文件文本切片
"<EXE>" cli read <archive_id>
"<EXE>" cli read <archive_id> "notes/deadlock.md" --offset 0 --limit 2000

# 精准找回单个原文件 / 整包还原（加 --to-workspace 直接回热工作区）
"<EXE>" cli restore <archive_id> "slides/ch3.pptx"
"<EXE>" cli restore-all <archive_id> --to-workspace --semester 2027-Spring

# 导出待提炼骨架 & 写回 L1 浓缩笔记
"<EXE>" cli export-skeleton <archive_id> --max-chars 12000
"<EXE>" cli save-digest <archive_id> --file digest.md

# 流式扫描冷桶历史代码生成风格偏好 / 单向导出 Obsidian 备份 / 导出纯净换机包
"<EXE>" cli style-scan-archives
"<EXE>" cli export-obsidian
"<EXE>" cli export-portable "E:\Backup\GarbageCan_Portable"
```

#### 3. 给 Agent 的安全守则

- **绝不擅自删除主人的源文件夹**：`archive` 子命令默认永不删源，除非主人明确要求。
- **尊重 `coding-style.md`**：写作业/项目代码前遵循同步到规则里的个人偏好，不强行炫技或重构老师脚手架。
- **把新项目建在 `workspace/` 里**：以后再也不会出现“Agent 把项目拉到了神秘角落导致主人找不着”的惨剧！

---

## License

[MIT License](LICENSE) © 2026 [RookieVENENO](https://github.com/RookieVENENO)
