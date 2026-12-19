(() => {
  const TOKEN = window.__GC_TOKEN__ || "";
  let defaultSemester = "2026-Fall";
  let arcPollTimer = null;
  let arcQueue = [];
  let currentArchiveId = "";
  let coldViewMode = "cold"; // "cold" | "trash"
  const hotArchiving = new Set();

  // 图形化冷区文件管理器状态
  const expState = {
    archive: null,
    files: [],
    tree: null,
    currentDir: "",
    expandedDirs: new Set([""]),
    filterText: "",
    filterCat: "",
  };

  // 紧凑 SVG 图标集合
  const SVG_TRASH = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg>`;
  const SVG_FOLDER = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
  const SVG_FILE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>`;
  const SVG_CODE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>`;
  const SVG_TABLE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="3" y1="15" x2="21" y2="15"/><line x1="9" y1="9" x2="9" y2="21"/></svg>`;
  const SVG_TEXT = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="14" y2="17"/></svg>`;
  const SVG_BIN = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>`;

  function fmtDateShort(iso) {
    if (!iso) return "-";
    try {
      const d = new Date(iso);
      if (isNaN(d.getTime())) return String(iso).slice(0, 16);
      const pad = (n) => String(n).padStart(2, "0");
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    } catch (_e) {
      return String(iso).slice(0, 16);
    }
  }

  function catIconMeta(cat) {
    const c = String(cat || "binary").toLowerCase();
    if (c === "pdf") return { cls: "exp-ico-pdf", svg: SVG_FILE, group: "pdf" };
    if (c === "docx" || c === "pptx") return { cls: "exp-ico-doc", svg: SVG_TEXT, group: "doc" };
    if (c === "code" || c === "notebook") return { cls: "exp-ico-code", svg: SVG_CODE, group: "code" };
    if (c === "xlsx") return { cls: "exp-ico-xlsx", svg: SVG_TABLE, group: "xlsx" };
    if (c === "text") return { cls: "exp-ico-text", svg: SVG_TEXT, group: "text" };
    return { cls: "exp-ico-binary", svg: SVG_BIN, group: "binary" };
  }

  const $ = (id) => document.getElementById(id);

  function fmtBytes(n) {
    let v = Math.max(0, Number(n || 0));
    const units = ["B", "KB", "MB", "GB", "TB"];
    for (let i = 0; i < units.length; i++) {
      if (v < 1024 || i === units.length - 1) {
        return i === 0 ? `${Math.round(v)} B` : `${v.toFixed(2)} ${units[i]}`;
      }
      v /= 1024;
    }
    return "0 B";
  }

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg, kind = "") {
    const host = $("toastHost");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    host.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  function setConnState(ok) {
    const dot = $("connDot");
    const txt = $("connText");
    if (!dot || !txt) return;
    if (ok) {
      dot.className = "conn-dot ok";
      txt.textContent = "本地引擎已连接";
    } else {
      dot.className = "conn-dot err";
      txt.textContent = "连接已断开，请重开 App";
    }
  }

  function showConfirm(message, title = "确认操作", checkLabel = "") {
    return new Promise((resolve) => {
      const modal = $("confirmModal");
      $("confirmTitle").textContent = title;
      $("confirmMessage").textContent = message;
      const wrap = $("confirmCheckWrap");
      const chk = $("confirmCheck");
      if (checkLabel) {
        $("confirmCheckLabel").textContent = checkLabel;
        chk.checked = false;
        wrap.classList.remove("hidden");
      } else {
        wrap.classList.add("hidden");
      }
      modal.classList.remove("hidden");
      const cleanup = (ok) => {
        modal.classList.add("hidden");
        $("confirmOk").onclick = null;
        $("confirmCancel").onclick = null;
        resolve({ ok, checked: chk.checked });
      };
      $("confirmOk").onclick = () => cleanup(true);
      $("confirmCancel").onclick = () => cleanup(false);
    });
  }

  function showTextModal({ title, content, readOnly = false, onSave = null }) {
    const modal = $("textModal");
    $("textModalTitle").textContent = title;
    const editor = $("textModalEditor");
    editor.value = content || "";
    editor.readOnly = Boolean(readOnly);
    const saveBtn = $("textModalSave");
    if (onSave) {
      saveBtn.classList.remove("hidden");
      saveBtn.onclick = async () => {
        try {
          await onSave(editor.value);
          modal.classList.add("hidden");
        } catch (e) {
          toast("保存失败：" + e.message, "err");
        }
      };
    } else {
      saveBtn.classList.add("hidden");
      saveBtn.onclick = null;
    }
    $("textModalCopy").onclick = async () => {
      try {
        await navigator.clipboard.writeText(editor.value);
        toast("已复制到剪贴板", "ok");
      } catch (_e) {
        editor.select();
        document.execCommand("copy");
        toast("已复制到剪贴板", "ok");
      }
    };
    $("textModalClose").onclick = () => modal.classList.add("hidden");
    modal.classList.remove("hidden");
  }

  function friendlyNetErr(e) {
    if (e && (e.name === "TypeError" || /failed to fetch/i.test(e.message || ""))) {
      setConnState(false);
      return new Error("无法连接到本地引擎（可能后台已关闭），请关闭当前窗口后重新双击 GarbageCanGUI.exe");
    }
    return e;
  }

  async function apiGet(url) {
    let res;
    try {
      res = await fetch(url, { headers: { "X-GC-Token": TOKEN } });
    } catch (e) {
      throw friendlyNetErr(e);
    }
    const data = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
    setConnState(true);
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(url, body = {}) {
    let res;
    try {
      res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-GC-Token": TOKEN },
        body: JSON.stringify(body),
      });
    } catch (e) {
      throw friendlyNetErr(e);
    }
    const data = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
    setConnState(true);
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function startConnectionMonitor() {
    try {
      const es = new EventSource(`/api/events?token=${encodeURIComponent(TOKEN)}`);
      es.onopen = () => setConnState(true);
      es.onerror = () => {
        fetch("/api/health").then((r) => setConnState(r.ok)).catch(() => setConnState(false));
      };
    } catch (_e) {}
    const check = () =>
      fetch("/api/health", { cache: "no-store" })
        .then((r) => setConnState(r.ok))
        .catch(() => setConnState(false));
    check();
    setInterval(check, 15000);
  }

  // Navigation
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      const tab = btn.dataset.tab;
      $(`tab-${tab}`).classList.add("active");
      if (tab === "hot") loadHot();
      if (tab === "archive") {
        loadArchives();
        loadTrash();
      }
      if (tab === "search") loadArchives();
      if (tab === "style") loadStyle();
      if (tab === "workstations") loadWorkstations();
    });
  });

  async function loadStatus() {
    try {
      const st = await apiGet("/api/status");
      const totalOrig = Number(st.original_bytes || 0) + Number(st.skipped_bytes || 0);
      const saved = Math.max(0, totalOrig - Number(st.compressed_bytes || 0));
      $("statArchives").textContent = st.archive_count;
      $("statFiles").textContent = st.file_count;
      $("statComp").textContent = fmtBytes(st.compressed_bytes);
      $("statSaved").textContent = fmtBytes(saved);
      $("statHot").textContent = st.hot_count;
      const trashCount = Number(st.trash_count || 0);
      if ($("statTrash")) {
        $("statTrash").textContent = trashCount;
        $("statTrash").classList.toggle("stat-trash-active", trashCount > 0);
      }
      if ($("coldCountBadge")) $("coldCountBadge").textContent = st.archive_count;
      if ($("trashCountBadge")) {
        $("trashCountBadge").textContent = trashCount;
        $("trashCountBadge").classList.toggle("has-items", trashCount > 0);
      }
      $("statRoot").textContent = st.root;
      if ($("obsTargetDir") && st.root) {
        $("obsTargetDir").placeholder = `留空则导出到 ${st.root}\\obsidian-backup`;
      }
      if (st.config) {
        defaultSemester = st.config.default_semester || "2026-Fall";
        if (!$("hotNewSemester").value) $("hotNewSemester").value = defaultSemester;
        if (!$("arcSemester").value) $("arcSemester").value = defaultSemester;
        if (!$("arcExcludeDirs").value) $("arcExcludeDirs").value = (st.config.exclude_dirs || []).join(", ");
        if (st.config.skip_large_installer_mb != null) $("arcInstallerMb").value = String(st.config.skip_large_installer_mb);
      }
    } catch (e) {
      toast("状态加载失败：" + e.message, "err");
    }
  }

  async function loadHot() {
    try {
      const data = await apiGet("/api/hot");
      const host = $("hotList");
      if (!data.items.length) {
        host.innerHTML = `<div class="empty-state" style="grid-column:1/-1">热工作区还是空的，点右上角「+ 新建项目」开始新学期课程吧。</div>`;
        return;
      }
      host.innerHTML = data.items
        .map(
          (item) => `
        <div class="hot-card">
          <div class="card-title-row">
            <div class="card-title">${esc(item.name)}</div>
            <span class="badge">${esc(item.semester)}</span>
          </div>
          <div class="card-meta">
            ${item.file_count} 个有效文件 · ${fmtBytes(item.clean_bytes)}（总占 ${fmtBytes(item.total_bytes)}）
          </div>
          <div class="card-meta" style="word-break:break-all">${esc(item.abs_path)}</div>
          <div class="card-btns">
            <button class="btn-secondary btn-sm" data-open="${esc(item.abs_path)}" data-mode="folder">打开目录</button>
            <button class="btn-ghost btn-sm" data-open="${esc(item.abs_path)}" data-mode="terminal">终端</button>
            <button class="btn-primary btn-sm" data-hot-archive="${esc(item.rel_path)}" data-hot-name="${esc(item.name)}" ${hotArchiving.has(item.rel_path) ? "disabled" : ""}>${hotArchiving.has(item.rel_path) ? "归档中..." : "转入冷桶"}</button>
          </div>
        </div>`
        )
        .join("");

      host.querySelectorAll("[data-open]").forEach((b) => {
        b.addEventListener("click", () => {
          apiPost("/api/open-path", { path: b.dataset.open, mode: b.dataset.mode });
        });
      });

      host.querySelectorAll("[data-hot-archive]").forEach((b) => {
        b.addEventListener("click", async () => {
          const relPath = b.dataset.hotArchive;
          if (hotArchiving.has(relPath)) return;
          const name = b.dataset.hotName;
          const ans = await showConfirm(
            `将「${name}」压缩归档入冷桶并移出热工作区？\n校验冷桶 ZIP 完整后会自动清空热区副本，日后随时可「一键解冻」回到热工作区。`,
            "转入冷桶"
          );
          if (!ans.ok) return;
          hotArchiving.add(relPath);
          b.disabled = true;
          b.textContent = "归档中...";
          try {
            const res = await apiPost("/api/hot/archive", {
              rel_path: relPath,
              course: name,
              remove_source: true,
            });
            if (res.remove_warning) {
              console.warn("[GarbageCan]", res.remove_warning);
              toast(`已归档「${name}」(${fmtBytes(res.compressed_bytes)})，但移出热区原目录未删净（可能有文件正被占用）`, "err");
            } else {
              toast(`已转入冷桶「${name}」(${fmtBytes(res.compressed_bytes)})，已移出热区`, "ok");
            }
          } catch (e) {
            toast("归档失败：" + e.message, "err");
          } finally {
            hotArchiving.delete(relPath);
            b.disabled = false;
            b.textContent = "转入冷桶";
            loadHot();
            loadStatus();
            loadArchives();
          }
        });
      });
    } catch (e) {
      toast("热区加载失败：" + e.message, "err");
    }
  }

  // 一键归档队列
  function renderQueue() {
    const wrap = $("arcQueueWrap");
    const list = $("arcQueueList");
    if (!arcQueue.length) {
      wrap.classList.add("hidden");
      $("arcHintText").textContent = "加入文件夹后会自动预览跳过内容";
      return;
    }
    wrap.classList.remove("hidden");
    let totalFiles = 0, totalKeep = 0, totalSkipCount = 0, totalSkipBytes = 0;
    arcQueue.forEach((q) => {
      totalFiles += q.file_count || 0;
      totalKeep += q.keep_bytes || 0;
      totalSkipCount += q.skipped_count || 0;
      totalSkipBytes += q.skipped_bytes || 0;
    });
    $("arcQueueSummary").textContent =
      `待归档队列（${arcQueue.length} 项）· 收录 ${totalFiles} 文件 (${fmtBytes(totalKeep)}) · 跳过 ${totalSkipCount} 项 (${fmtBytes(totalSkipBytes)})`;
    $("arcHintText").textContent = "已就绪，点击右侧按钮一键归档入冷桶";

    list.innerHTML = arcQueue
      .map((q, idx) => {
        const instCount = (q.skipped_installers || []).length;
        const instNote = instCount ? `（含 ${instCount} 个大安装包）` : "";
        return `
        <div class="queue-item">
          <div class="queue-item-info">
            <div class="queue-item-title">${esc(q.name)} <span class="muted">(${esc(q.source_dir)})</span></div>
            <div class="muted">
              收录 ${q.file_count} 文件 (${fmtBytes(q.keep_bytes)}) · 跳过 ${q.skipped_count} 项 (${fmtBytes(q.skipped_bytes)})${instNote}
            </div>
          </div>
          <button class="btn-ghost btn-sm" data-rm-q="${idx}">移除</button>
        </div>`;
      })
      .join("");

    list.querySelectorAll("[data-rm-q]").forEach((b) => {
      b.addEventListener("click", () => {
        arcQueue.splice(Number(b.dataset.rmQ), 1);
        renderQueue();
      });
    });
  }

  async function addFolderToQueue(dirPath) {
    const clean = (dirPath || "").trim();
    if (!clean) return;
    if (arcQueue.some((q) => q.source_dir.toLowerCase() === clean.toLowerCase())) {
      toast("该文件夹已在队列中", "");
      return;
    }
    try {
      const skipMb = Number($("arcInstallerMb").value || 30);
      const prev = await apiPost("/api/archive/preview", {
        source_dir: clean,
        exclude_dirs: $("arcExcludeDirs").value,
        skip_large_installer_mb: isNaN(skipMb) ? 30 : skipMb,
        skip_nothing: $("arcSkipNothing").checked,
      });
      arcQueue.push({
        source_dir: prev.source_dir,
        name: prev.name,
        file_count: prev.file_count,
        keep_bytes: prev.keep_bytes,
        skipped_count: prev.skipped_count,
        skipped_bytes: prev.skipped_bytes,
        skipped_installers: prev.skipped_installers || [],
      });
      renderQueue();
      toast(`已加入队列：${prev.name}（收录 ${prev.file_count} 文件）`, "ok");
    } catch (e) {
      toast("扫描文件夹失败：" + e.message, "err");
    }
  }

  async function rescanQueue() {
    if (!arcQueue.length) return;
    const dirs = arcQueue.map((q) => q.source_dir);
    arcQueue = [];
    for (const d of dirs) {
      await addFolderToQueue(d);
    }
  }

  function switchColdView(mode) {
    coldViewMode = mode === "trash" ? "trash" : "cold";
    const isTrash = coldViewMode === "trash";
    $("btnViewCold").classList.toggle("active", !isTrash);
    $("btnViewTrash").classList.toggle("active", isTrash);
    $("coldArchivesWrap").classList.toggle("hidden", isTrash);
    $("trashArchivesWrap").classList.toggle("hidden", !isTrash);
    $("btnEmptyTrash").classList.toggle("hidden", !isTrash);
    if (isTrash) {
      loadTrash();
    } else {
      loadArchives();
    }
  }

  async function thawArchiveToHot(aid, name) {
    const ans = await showConfirm(
      `将冷归档「${name}」整包解冻还原回热工作区 workspace/？\n（如热区已存在同名目录，会自动加“(解冻)”后缀避免覆盖。）`,
      "一键解冻回工作区"
    );
    if (!ans.ok) return;
    try {
      const r = await apiPost("/api/restore-all", { archive_id: aid, to_workspace: true, reveal: true });
      toast(`已解冻回热工作区：${r.restored_dir}`, "ok");
      loadHot();
      loadStatus();
    } catch (e) {
      toast("解冻失败：" + e.message, "err");
    }
  }

  async function loadArchives() {
    try {
      const data = await apiGet("/api/archives");
      const body = $("archiveTableBody");
      const filter = $("searchArchiveFilter");
      const curVal = filter.value;
      filter.innerHTML = `<option value="">全部归档</option>` +
        data.items.map((a) => `<option value="${esc(a.id)}">${esc(a.semester)} / ${esc(a.name)}</option>`).join("");
      filter.value = curVal;
      if ($("coldCountBadge")) $("coldCountBadge").textContent = data.items.length;

      if (!data.items.length) {
        body.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:24px">冷桶暂无归档</td></tr>`;
        return;
      }
      body.innerHTML = data.items
        .map(
          (a) => `
        <tr>
          <td><strong>${esc(a.name)}</strong><div class="muted">${esc(a.id)}</div></td>
          <td>${esc(a.semester)}</td>
          <td>${esc(a.course || "-")}</td>
          <td>${a.file_count}</td>
          <td>${a.skipped_count} (${fmtBytes(a.skipped_bytes)})</td>
          <td>${fmtBytes(a.compressed_bytes)}</td>
          <td>
            <div class="action-cell">
              <button class="btn-secondary btn-sm btn-with-icon" type="button" data-browse-arch="${esc(a.id)}" title="打开图形化冷区文件管理器">${SVG_FOLDER}<span>浏览</span></button>
              <button class="btn-thaw btn-sm" type="button" data-thaw-arch="${esc(a.id)}" data-thaw-name="${esc(a.name)}" title="整包解冻回到热工作区">解冻</button>
              <button class="btn-icon-danger" type="button" data-trash-arch="${esc(a.id)}" data-trash-name="${esc(a.name)}" title="移入回收站" aria-label="移入回收站">${SVG_TRASH}</button>
            </div>
          </td>
        </tr>`
        )
        .join("");

      body.querySelectorAll("[data-browse-arch]").forEach((b) => {
        b.addEventListener("click", () => openColdExplorer(b.dataset.browseArch));
      });
      body.querySelectorAll("[data-thaw-arch]").forEach((b) => {
        b.addEventListener("click", () => thawArchiveToHot(b.dataset.thawArch, b.dataset.thawName));
      });
      body.querySelectorAll("[data-trash-arch]").forEach((b) => {
        b.addEventListener("click", async () => {
          const name = b.dataset.trashName;
          const ans = await showConfirm(
            `将归档「${name}」移入回收站？\n移入后暂不参与 AI 检索，你随时可以在「回收站」中一键恢复。`,
            "移入回收站"
          );
          if (!ans.ok) return;
          try {
            await apiPost("/api/archive/trash", { id: b.dataset.trashArch });
            toast(`已移入回收站：「${name}」，可随时找回`, "ok");
            if (currentArchiveId === b.dataset.trashArch) {
              closeColdExplorer();
            }
            loadArchives();
            loadTrash();
            loadStatus();
          } catch (e) {
            toast("移入回收站失败：" + e.message, "err");
          }
        });
      });
    } catch (e) {
      toast("归档列表加载失败：" + e.message, "err");
    }
  }

  async function loadTrash() {
    try {
      const data = await apiGet("/api/trash");
      const items = data.items || [];
      const body = $("trashTableBody");
      if ($("trashCountBadge")) {
        $("trashCountBadge").textContent = items.length;
        $("trashCountBadge").classList.toggle("has-items", items.length > 0);
      }
      if (!items.length) {
        body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">回收站是空的，干干净净 ✨</td></tr>`;
        return;
      }
      body.innerHTML = items
        .map(
          (a) => `
        <tr>
          <td><strong>${esc(a.name)}</strong><div class="muted">${esc(a.id)}</div></td>
          <td>${esc(a.semester)}</td>
          <td>${a.file_count}</td>
          <td>${fmtBytes(a.compressed_bytes)}</td>
          <td class="muted">${esc(fmtDateShort(a.deleted_at))}</td>
          <td>
            <div class="action-cell">
              <button class="btn-primary btn-sm" type="button" data-restore-trash="${esc(a.id)}" data-restore-name="${esc(a.name)}">恢复</button>
              <button class="btn-icon-danger" type="button" data-purge-trash="${esc(a.id)}" data-purge-name="${esc(a.name)}" title="彻底删除（不可恢复）" aria-label="彻底删除">${SVG_TRASH}</button>
            </div>
          </td>
        </tr>`
        )
        .join("");

      body.querySelectorAll("[data-restore-trash]").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            await apiPost("/api/trash/restore", { id: b.dataset.restoreTrash });
            toast(`已恢复归档「${b.dataset.restoreName}」回冷桶`, "ok");
            loadTrash();
            loadArchives();
            loadStatus();
          } catch (e) {
            toast("恢复失败：" + e.message, "err");
          }
        });
      });
      body.querySelectorAll("[data-purge-trash]").forEach((b) => {
        b.addEventListener("click", async () => {
          const ans = await showConfirm(
            `彻底删除「${b.dataset.purgeName}」及其冷存 ZIP 包？\n此操作不可撤销，磁盘文件将被永久移除。`,
            "彻底删除归档"
          );
          if (!ans.ok) return;
          try {
            await apiPost("/api/trash/purge", { id: b.dataset.purgeTrash });
            toast(`已彻底删除「${b.dataset.purgeName}」`, "ok");
            loadTrash();
            loadStatus();
          } catch (e) {
            toast("彻底删除失败：" + e.message, "err");
          }
        });
      });
    } catch (e) {
      toast("回收站加载失败：" + e.message, "err");
    }
  }

  // 构建内存目录树
  function buildFileTree(files) {
    const root = { name: "", path: "", dirs: new Map(), files: [], totalFiles: 0, totalBytes: 0 };
    for (const f of files) {
      const parts = String(f.rel_path || "").split("/").filter(Boolean);
      if (!parts.length) continue;
      let node = root;
      node.totalFiles += 1;
      node.totalBytes += Number(f.size_bytes || 0);
      for (let i = 0; i < parts.length - 1; i++) {
        const seg = parts[i];
        const nextPath = node.path ? `${node.path}/${seg}` : seg;
        let child = node.dirs.get(seg);
        if (!child) {
          child = { name: seg, path: nextPath, dirs: new Map(), files: [], totalFiles: 0, totalBytes: 0 };
          node.dirs.set(seg, child);
        }
        child.totalFiles += 1;
        child.totalBytes += Number(f.size_bytes || 0);
        node = child;
      }
      node.files.push({ ...f, fileName: parts[parts.length - 1] });
    }
    return root;
  }

  function findDirNode(tree, path) {
    if (!path) return tree;
    const parts = path.split("/").filter(Boolean);
    let node = tree;
    for (const seg of parts) {
      const next = node.dirs.get(seg);
      if (!next) return null;
      node = next;
    }
    return node;
  }

  function renderExplorerTree() {
    const host = $("expTree");
    if (!expState.tree) {
      host.innerHTML = "";
      return;
    }
    const lines = [];
    const walk = (node, depth) => {
      const isRoot = node.path === "";
      const hasChildren = node.dirs.size > 0;
      const expanded = expState.expandedDirs.has(node.path);
      const active = expState.currentDir === node.path && !expState.filterText && !expState.filterCat;
      const padLeft = 8 + depth * 14;
      const twisty = hasChildren ? (expanded ? "▾" : "▸") : "";
      lines.push(`
        <div class="exp-tree-row ${active ? "active" : ""}" style="padding-left:${padLeft}px" data-tree-path="${esc(node.path)}">
          <span class="exp-twisty" data-tree-toggle="${esc(node.path)}">${twisty}</span>
          <span class="exp-file-icon exp-ico-folder" style="width:18px;height:18px">${SVG_FOLDER}</span>
          <span class="exp-tree-label" title="${esc(isRoot ? "根目录" : node.name)}">${esc(isRoot ? "根目录 (/)" : node.name)}</span>
          <span class="exp-tree-count">${node.totalFiles}</span>
        </div>
      `);
      if (hasChildren && expanded) {
        const sortedDirs = [...node.dirs.values()].sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
        for (const child of sortedDirs) {
          walk(child, depth + 1);
        }
      }
    };
    walk(expState.tree, 0);
    host.innerHTML = lines.join("");

    host.querySelectorAll("[data-tree-toggle]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const p = el.dataset.treeToggle;
        if (!findDirNode(expState.tree, p)?.dirs.size) return;
        if (expState.expandedDirs.has(p)) {
          expState.expandedDirs.delete(p);
        } else {
          expState.expandedDirs.add(p);
        }
        renderExplorerTree();
      });
    });

    host.querySelectorAll("[data-tree-path]").forEach((row) => {
      row.addEventListener("click", () => {
        const p = row.dataset.treePath;
        expState.currentDir = p;
        expState.filterText = "";
        expState.filterCat = "";
        $("expSearchInput").value = "";
        $("expCategoryFilter").value = "";
        expState.expandedDirs.add(p);
        renderExplorerAll();
      });
    });
  }

  function renderExplorerBreadcrumbs() {
    const host = $("expBreadcrumbs");
    const parts = expState.currentDir ? expState.currentDir.split("/").filter(Boolean) : [];
    const crumbs = [`<button type="button" class="exp-crumb ${parts.length ? "" : "current"}" data-crumb="">根目录</button>`];
    let acc = "";
    parts.forEach((seg, idx) => {
      acc = acc ? `${acc}/${seg}` : seg;
      const isLast = idx === parts.length - 1;
      crumbs.push(`<span class="exp-crumb-sep">/</span>`);
      crumbs.push(`<button type="button" class="exp-crumb ${isLast ? "current" : ""}" data-crumb="${esc(acc)}">${esc(seg)}</button>`);
    });
    host.innerHTML = crumbs.join("");
    host.querySelectorAll("[data-crumb]").forEach((btn) => {
      btn.addEventListener("click", () => {
        expState.currentDir = btn.dataset.crumb;
        expState.filterText = "";
        $("expSearchInput").value = "";
        renderExplorerAll();
      });
    });
    $("expBtnUp").disabled = !expState.currentDir;
  }

  function renderExplorerList() {
    const host = $("expList");
    const statusBar = $("expStatusBar");
    const aid = expState.archive?.id || "";
    const q = expState.filterText.trim().toLowerCase();
    const cat = expState.filterCat;

    if (q || cat) {
      const matched = expState.files.filter((f) => {
        if (q && !String(f.rel_path || "").toLowerCase().includes(q)) return false;
        if (cat && catIconMeta(f.category).group !== cat) return false;
        return true;
      });
      if (!matched.length) {
        host.innerHTML = `<div class="exp-empty">没有匹配当前筛选条件的文件。</div>`;
        statusBar.textContent = "筛选结果：0 个文件";
        return;
      }
      const shown = matched.slice(0, 200);
      const totalBytes = matched.reduce((acc, x) => acc + Number(x.size_bytes || 0), 0);
      host.innerHTML = shown
        .map((f) => {
          const ico = catIconMeta(f.category);
          const parts = String(f.rel_path || "").split("/");
          const fname = parts[parts.length - 1];
          const dirPart = parts.slice(0, -1).join("/");
          return `
            <div class="exp-row">
              <div class="exp-name-cell">
                <span class="exp-file-icon ${ico.cls}">${ico.svg}</span>
                <div style="min-width:0">
                  <div class="exp-name-main" title="${esc(f.rel_path)}">${esc(fname)}</div>
                  <div class="exp-name-sub" title="${esc(dirPart)}">${esc(dirPart || "/")}</div>
                </div>
              </div>
              <div class="exp-status-col">${f.has_text ? '<span class="badge badge-ok">可预览</span>' : '<span class="badge badge-warn">二进制</span>'}</div>
              <div class="exp-size-cell">${fmtBytes(f.size_bytes)}</div>
              <div class="exp-ops-cell">
                ${f.has_text ? `<button class="btn-ghost btn-sm" type="button" data-exp-preview="${esc(f.rel_path)}">预览</button>` : ""}
                <button class="btn-primary btn-sm" type="button" data-exp-restore="${esc(f.rel_path)}">找回</button>
              </div>
            </div>`;
        })
        .join("");
      statusBar.textContent = `筛选结果：共 ${matched.length} 个文件（${fmtBytes(totalBytes)}）${matched.length > shown.length ? `，当前显示前 ${shown.length} 条` : ""}`;
    } else {
      const node = findDirNode(expState.tree, expState.currentDir) || expState.tree;
      const dirs = [...node.dirs.values()].sort((a, b) => a.name.localeCompare(b.name, "zh-CN"));
      const files = [...node.files].sort((a, b) => a.fileName.localeCompare(b.fileName, "zh-CN"));
      if (!dirs.length && !files.length) {
        host.innerHTML = `<div class="exp-empty">此目录为空。</div>`;
        statusBar.textContent = "0 项";
        return;
      }
      const rows = [];
      for (const d of dirs) {
        rows.push(`
          <div class="exp-row is-dir" data-exp-dir="${esc(d.path)}">
            <div class="exp-name-cell">
              <span class="exp-file-icon exp-ico-folder">${SVG_FOLDER}</span>
              <div style="min-width:0">
                <div class="exp-name-main" title="${esc(d.name)}">${esc(d.name)}</div>
                <div class="exp-name-sub">文件夹 · ${d.totalFiles} 个文件</div>
              </div>
            </div>
            <div class="exp-status-col"><span class="badge">目录</span></div>
            <div class="exp-size-cell">${fmtBytes(d.totalBytes)}</div>
            <div class="exp-ops-cell">
              <button class="btn-secondary btn-sm" type="button" data-exp-open-dir="${esc(d.path)}">打开</button>
            </div>
          </div>`);
      }
      for (const f of files) {
        const ico = catIconMeta(f.category);
        rows.push(`
          <div class="exp-row" data-exp-file-row="${esc(f.rel_path)}" data-exp-has-text="${f.has_text ? "1" : "0"}">
            <div class="exp-name-cell">
              <span class="exp-file-icon ${ico.cls}">${ico.svg}</span>
              <div style="min-width:0">
                <div class="exp-name-main" title="${esc(f.rel_path)}">${esc(f.fileName)}</div>
                <div class="exp-name-sub">${esc(f.category)}</div>
              </div>
            </div>
            <div class="exp-status-col">${f.has_text ? '<span class="badge badge-ok">可预览</span>' : '<span class="badge badge-warn">二进制</span>'}</div>
            <div class="exp-size-cell">${fmtBytes(f.size_bytes)}</div>
            <div class="exp-ops-cell">
              ${f.has_text ? `<button class="btn-ghost btn-sm" type="button" data-exp-preview="${esc(f.rel_path)}">预览</button>` : ""}
              <button class="btn-primary btn-sm" type="button" data-exp-restore="${esc(f.rel_path)}">找回</button>
            </div>
          </div>`);
      }
      host.innerHTML = rows.join("");
      statusBar.textContent = `当前目录：${dirs.length} 个文件夹，${files.length} 个文件（共 ${fmtBytes(node.totalBytes)}）`;
    }

    host.querySelectorAll("[data-exp-dir]").forEach((row) => {
      row.addEventListener("click", () => {
        const p = row.dataset.expDir;
        expState.currentDir = p;
        expState.expandedDirs.add(p);
        renderExplorerAll();
      });
    });
    host.querySelectorAll("[data-exp-open-dir]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        const p = btn.dataset.expOpenDir;
        expState.currentDir = p;
        expState.expandedDirs.add(p);
        renderExplorerAll();
      });
    });
    host.querySelectorAll("[data-exp-file-row]").forEach((row) => {
      row.addEventListener("dblclick", () => {
        if (row.dataset.expHasText === "1") {
          previewArchiveFile(aid, row.dataset.expFileRow);
        }
      });
    });
    host.querySelectorAll("[data-exp-preview]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        previewArchiveFile(aid, btn.dataset.expPreview);
      });
    });
    host.querySelectorAll("[data-exp-restore]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        doRestore(aid, btn.dataset.expRestore);
      });
    });
  }

  function renderExplorerAll() {
    renderExplorerTree();
    renderExplorerBreadcrumbs();
    renderExplorerList();
  }

  async function previewArchiveFile(aid, relPath) {
    try {
      const res = await apiGet(`/api/archive/file-text?id=${encodeURIComponent(aid)}&rel_path=${encodeURIComponent(relPath)}`);
      showTextModal({
        title: `文件预览：${relPath}`,
        content: res.has_text ? res.text : "（该文件无提取正文，可点「找回」解压查看原文件）",
        readOnly: true,
      });
    } catch (e) {
      toast("预览失败：" + e.message, "err");
    }
  }

  async function openColdExplorer(aid, focusRelPath = "") {
    try {
      const data = await apiGet(`/api/archive/files?id=${encodeURIComponent(aid)}`);
      currentArchiveId = aid;
      expState.archive = data.archive;
      expState.files = data.files || [];
      expState.tree = buildFileTree(expState.files);
      expState.filterText = "";
      expState.filterCat = "";
      expState.expandedDirs = new Set([""]);

      // 定位到指定文件所在目录（例如从搜索结果跳转）
      let startDir = "";
      if (focusRelPath) {
        const parts = String(focusRelPath).split("/").filter(Boolean);
        if (parts.length > 1) {
          parts.pop();
          let acc = "";
          for (const seg of parts) {
            acc = acc ? `${acc}/${seg}` : seg;
            expState.expandedDirs.add(acc);
          }
          startDir = acc;
        }
      }
      expState.currentDir = startDir;

      $("expTitle").textContent = data.archive.name;
      $("expMetaBadge").textContent = `${data.archive.semester} · ${expState.files.length} 个文件`;
      $("expSubMeta").textContent = `ID: ${data.archive.id} · 压缩后 ${fmtBytes(data.archive.compressed_bytes)} · 课程: ${data.archive.course || data.archive.name}`;
      $("expSearchInput").value = "";
      $("expCategoryFilter").value = "";
      $("explorerModal").classList.remove("hidden");
      renderExplorerAll();
    } catch (e) {
      toast("打开冷区文件管理器失败：" + e.message, "err");
    }
  }

  function closeColdExplorer() {
    $("explorerModal").classList.add("hidden");
  }

  async function openArchiveFiles(aid, focusRelPath = "") {
    return openColdExplorer(aid, focusRelPath);
  }

  async function doRestore(aid, relPath) {
    try {
      const res = await apiPost("/api/restore", { archive_id: aid, rel_path: relPath, reveal: true });
      toast(`已精准解压找回：${res.restored_path}`, "ok");
    } catch (e) {
      toast("找回失败：" + e.message, "err");
    }
  }

  async function doSearch() {
    const q = $("searchInput").value.trim();
    const aid = $("searchArchiveFilter").value;
    const host = $("searchResults");
    if (!q) {
      host.innerHTML = "";
      return;
    }
    try {
      const data = await apiGet(`/api/search?q=${encodeURIComponent(q)}&top=20&archive_id=${encodeURIComponent(aid)}`);
      if (!data.items.length) {
        host.innerHTML = `<div class="empty-state">没有找到匹配「${esc(q)}」的内容或文件名。</div>`;
        return;
      }
      host.innerHTML = data.items
        .map(
          (h) => `
        <div class="result-item">
          <div class="result-head">
            <div class="result-title">${esc(h.rel_path)}</div>
            <div class="btn-group">
              <span class="badge">${esc(h.semester)} / ${esc(h.course || h.archive_name)}</span>
              <span class="badge">${esc(h.category)}</span>
            </div>
          </div>
          <div class="result-snippet">${esc(h.snippet)}</div>
          <div class="btn-group">
            <button class="btn-primary btn-sm" data-s-aid="${esc(h.archive_id)}" data-s-path="${esc(h.rel_path)}">一键解压找回</button>
            <button class="btn-secondary btn-sm" data-s-list="${esc(h.archive_id)}" data-s-focus="${esc(h.rel_path)}">在冷区浏览</button>
          </div>
        </div>`
        )
        .join("");

      host.querySelectorAll("[data-s-aid]").forEach((b) => {
        b.addEventListener("click", () => doRestore(b.dataset.sAid, b.dataset.sPath));
      });
      host.querySelectorAll("[data-s-list]").forEach((b) => {
        b.addEventListener("click", () => openColdExplorer(b.dataset.sList, b.dataset.sFocus || ""));
      });
    } catch (e) {
      toast("搜索失败：" + e.message, "err");
    }
  }

  async function loadStyle() {
    try {
      const data = await apiGet("/api/style");
      $("styleEditor").value = data.content || "";
    } catch (e) {
      toast("读取代码偏好失败：" + e.message, "err");
    }
  }

  async function loadWorkstations() {
    try {
      const data = await apiGet("/api/workstations");
      $("wsGrid").innerHTML = data.workstations
        .map(
          (w) => `
        <div class="ws-card">
          <div class="card-title-row">
            <div class="card-title">${esc(w.label)}</div>
            <span class="badge ${w.installed ? "badge-ok" : "badge-warn"}">${w.installed ? "已检测到" : "未安装"}</span>
          </div>
          <div class="card-meta">模式：${esc(w.mode)}</div>
          <div class="card-meta">
            ${w.id !== "dsh" ? `MCP：${w.mcp_connected ? "已接入" : "未接入"} · ` : ""}
            Skill：${w.skill_synced ? "已同步" : "未同步"} ·
            规则：${w.rule_synced ? "已同步" : "未同步"}
          </div>
          <div class="card-meta" style="word-break:break-all">${esc(w.config_dir)}</div>
        </div>`
        )
        .join("");

      const sList = $("sharedSkillsList");
      if (!data.skills.length) {
        sList.innerHTML = `<div class="muted">暂无共享技能，可将任意标准 SKILL.md 技能文件夹放入 shared/skills/。</div>`;
      } else {
        sList.innerHTML = data.skills
          .map(
            (s) => `
          <div class="skill-row">
            <strong>${esc(s.name)}</strong>
            <div class="muted">${esc(s.description || (s.has_skill_md ? "已包含 SKILL.md" : "缺少 SKILL.md"))}</div>
          </div>`
          )
          .join("");
      }

      const extList = $("externalSkillsList");
      const exts = data.external_skills || [];
      if (!exts.length) {
        extList.innerHTML = `<div class="muted">未在其他工作站发现额外技能。</div>`;
      } else {
        extList.innerHTML = exts
          .map(
            (s) => `
          <div class="ext-skill-row">
            <div>
              <strong>${esc(s.name)}</strong> <span class="badge">${esc(s.workstation)}</span>
              ${s.already_shared ? '<span class="badge badge-ok">已在共享中心</span>' : ""}
              <div class="muted">${esc(s.description || s.path)}</div>
            </div>
            <button class="btn-secondary btn-sm" data-imp-ws="${esc(s.workstation)}" data-imp-name="${esc(s.name)}">
              ${s.already_shared ? "重新汇入" : "汇入共享中心"}
            </button>
          </div>`
          )
          .join("");

        extList.querySelectorAll("[data-imp-ws]").forEach((b) => {
          b.addEventListener("click", async () => {
            try {
              const r = await apiPost("/api/workstations/import-skill", {
                workstation: b.dataset.impWs,
                name: b.dataset.impName,
              });
              toast(`已汇入共享中心：${r.name}`, "ok");
              loadWorkstations();
            } catch (e) {
              toast("汇入失败：" + e.message, "err");
            }
          });
        });
      }
    } catch (e) {
      toast("工作站状态加载失败：" + e.message, "err");
    }
  }

  function selectedWsTargets() {
    const t = [];
    if ($("chkWsAntigravity").checked) t.push("antigravity");
    if ($("chkWsCodex").checked) t.push("codex");
    if ($("chkWsDsh").checked) t.push("dsh");
    return t;
  }

  // Event bindings
  $("btnOpenRoot").addEventListener("click", () => apiPost("/api/open-path", { path: "@root" }));
  $("btnQuitApp").addEventListener("click", async () => {
    await apiPost("/api/shutdown", {}).catch(() => {});
    window.close();
  });

  $("btnOpenHotDir").addEventListener("click", () => apiPost("/api/open-path", { path: "@workspace" }));
  $("btnShowNewHot").addEventListener("click", () => $("newHotCard").classList.remove("hidden"));
  $("btnCancelNewHot").addEventListener("click", () => $("newHotCard").classList.add("hidden"));
  $("btnCreateHot").addEventListener("click", async () => {
    const name = $("hotNewName").value.trim();
    if (!name) return toast("请输入项目/课程名", "err");
    try {
      const item = await apiPost("/api/hot/new", {
        semester: $("hotNewSemester").value.trim() || defaultSemester,
        name,
        template: $("hotNewTemplate").value,
      });
      toast(`已创建项目：${item.name}`, "ok");
      $("hotNewName").value = "";
      $("newHotCard").classList.add("hidden");
      loadHot();
      loadStatus();
    } catch (e) {
      toast("创建失败：" + e.message, "err");
    }
  });

  $("btnPickArcDir").addEventListener("click", async () => {
    const r = await apiPost("/api/pick-folder", {});
    if (r.path) await addFolderToQueue(r.path);
  });
  $("btnAddQueuePath").addEventListener("click", async () => {
    const p = $("arcSourceDir").value.trim();
    if (!p) return toast("请先输入文件夹路径", "err");
    await addFolderToQueue(p);
    $("arcSourceDir").value = "";
  });
  $("arcSourceDir").addEventListener("keydown", async (e) => {
    if (e.key === "Enter") $("btnAddQueuePath").click();
  });
  $("btnClearQueue").addEventListener("click", () => {
    arcQueue = [];
    renderQueue();
  });
  $("arcSkipNothing").addEventListener("change", rescanQueue);
  $("arcInstallerMb").addEventListener("change", rescanQueue);

  $("btnRunArc").addEventListener("click", async () => {
    // 若用户直接输入了路径没点「加入队列」，自动帮忙加入
    const typed = $("arcSourceDir").value.trim();
    if (typed) {
      await addFolderToQueue(typed);
      $("arcSourceDir").value = "";
    }
    if (!arcQueue.length) return toast("请先添加要归档的文件夹", "err");

    try {
      const skipMb = Number($("arcInstallerMb").value || 30);
      await apiPost("/api/archive/run", {
        items: arcQueue.map((q) => ({
          source_dir: q.source_dir,
          name: q.name,
          semester: $("arcSemester").value.trim() || defaultSemester,
          course: $("arcCourse").value.trim(),
          tags: $("arcTags").value.trim(),
        })),
        exclude_dirs: $("arcExcludeDirs").value,
        skip_large_installer_mb: isNaN(skipMb) ? 30 : skipMb,
        skip_nothing: $("arcSkipNothing").checked,
      });
      $("arcProgressCard").classList.remove("hidden");
      $("arcProgressTitle").textContent = "正在归档...";
      $("arcProgressFill").style.width = "5%";
      if (arcPollTimer) clearInterval(arcPollTimer);
      arcPollTimer = setInterval(async () => {
        try {
          const job = await apiGet("/api/archive/job");
          const pct = job.total > 0 ? Math.round((job.current / job.total) * 100) : 10;
          $("arcProgressFill").style.width = `${Math.max(5, pct)}%`;
          $("arcProgressFile").textContent = job.total > 0 ? `[${job.current}/${job.total}] ${job.file}` : job.file;
          if (!job.running) {
            clearInterval(arcPollTimer);
            arcPollTimer = null;
            if (job.error) {
              $("arcProgressTitle").textContent = "归档失败";
              toast("归档失败：" + job.error, "err");
            } else {
              const count = (job.results || []).length || 1;
              $("arcProgressTitle").textContent = `归档完成（共 ${count} 项）！`;
              $("arcProgressFill").style.width = "100%";
              toast(`归档成功：共 ${count} 项`, "ok");
              arcQueue = [];
              renderQueue();
              loadArchives();
              loadStatus();
            }
          }
        } catch (_e) {
          clearInterval(arcPollTimer);
        }
      }, 300);
    } catch (e) {
      toast("启动归档失败：" + e.message, "err");
    }
  });

  $("btnViewCold").addEventListener("click", () => switchColdView("cold"));
  $("btnViewTrash").addEventListener("click", () => switchColdView("trash"));
  $("btnEmptyTrash").addEventListener("click", async () => {
    const ans = await showConfirm("确定清空回收站中的所有归档及 ZIP 文件？\n此操作不可撤销，磁盘空间将立即释放。", "清空回收站");
    if (!ans.ok) return;
    try {
      const r = await apiPost("/api/trash/empty", {});
      toast(`已清空回收站（共 ${r.purged_count} 项，释放 ${r.freed_human}）`, "ok");
      loadTrash();
      loadArchives();
      loadStatus();
    } catch (e) {
      toast("清空回收站失败：" + e.message, "err");
    }
  });
  $("btnRefreshArchives").addEventListener("click", () => {
    loadArchives();
    loadTrash();
    loadStatus();
  });

  // 图形化冷区文件管理器事件绑定
  $("expBtnClose").addEventListener("click", closeColdExplorer);
  $("expBtnUp").addEventListener("click", () => {
    if (!expState.currentDir) return;
    const parts = expState.currentDir.split("/").filter(Boolean);
    parts.pop();
    expState.currentDir = parts.join("/");
    renderExplorerAll();
  });
  $("expSearchInput").addEventListener("input", (e) => {
    expState.filterText = e.target.value || "";
    renderExplorerList();
    renderExplorerTree();
  });
  $("expCategoryFilter").addEventListener("change", (e) => {
    expState.filterCat = e.target.value || "";
    renderExplorerList();
    renderExplorerTree();
  });
  $("expBtnThaw").addEventListener("click", () => {
    if (!expState.archive) return;
    thawArchiveToHot(expState.archive.id, expState.archive.name);
  });
  $("expBtnDigest").addEventListener("click", () => $("btnOpenDigestModal").click());
  $("expBtnSkeleton").addEventListener("click", () => $("btnCopySkeleton").click());
  $("expBtnRestoreFull").addEventListener("click", () => $("btnRestoreFull").click());

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("confirmModal").classList.contains("hidden")) {
      $("confirmCancel").click();
    } else if (!$("textModal").classList.contains("hidden")) {
      $("textModal").classList.add("hidden");
    } else if (!$("explorerModal").classList.contains("hidden")) {
      closeColdExplorer();
    }
  });
  $("btnDoSearch").addEventListener("click", doSearch);
  $("searchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") doSearch();
  });
  $("btnOpenRestored").addEventListener("click", () => apiPost("/api/open-path", { path: "@restored" }));
  $("btnClearRestored").addEventListener("click", async () => {
    const ans = await showConfirm("清空临时找回目录 restored/ 中的所有已解压文件？\n冷桶归档不会受影响。", "清空找回区");
    if (!ans.ok) return;
    try {
      const r = await apiPost("/api/restored/clear", {});
      toast(`已清空临时找回区，释放 ${r.freed_human}`, "ok");
    } catch (e) {
      toast("清空失败：" + e.message, "err");
    }
  });
  $("btnCloseArchiveFiles").addEventListener("click", () => $("archiveFilesCard").classList.add("hidden"));

  $("btnOpenDigestModal").addEventListener("click", async () => {
    if (!currentArchiveId) return;
    try {
      const d = await apiGet(`/api/archive/digest?id=${encodeURIComponent(currentArchiveId)}`);
      showTextModal({
        title: `L1 提炼笔记：${d.name}`,
        content: d.digest_md,
        readOnly: false,
        onSave: async (md) => {
          await apiPost("/api/archive/digest", { id: currentArchiveId, digest_md: md });
          toast("已保存 L1 提炼笔记", "ok");
        },
      });
    } catch (e) {
      toast("读取笔记失败：" + e.message, "err");
    }
  });

  $("btnCopySkeleton").addEventListener("click", async () => {
    if (!currentArchiveId) return;
    try {
      const d = await apiGet(`/api/archive/skeleton?id=${encodeURIComponent(currentArchiveId)}`);
      showTextModal({
        title: "待提炼课程骨架（可复制给 AI 浓缩后写回 L1 笔记）",
        content: d.skeleton,
        readOnly: true,
      });
    } catch (e) {
      toast("导出骨架失败：" + e.message, "err");
    }
  });

  $("btnRestoreFull").addEventListener("click", async () => {
    if (!currentArchiveId) return;
    try {
      const r = await apiPost("/api/restore-all", { archive_id: currentArchiveId, to_workspace: false, reveal: true });
      toast(`已还原整包到：${r.restored_dir}`, "ok");
    } catch (e) {
      toast("还原失败：" + e.message, "err");
    }
  });

  $("btnRestoreToHot").addEventListener("click", async () => {
    if (!currentArchiveId) return;
    const ans = await showConfirm("将该归档整包还原回热工作区 workspace/ 中？", "还原回热工作区");
    if (!ans.ok) return;
    try {
      const r = await apiPost("/api/restore-all", { archive_id: currentArchiveId, to_workspace: true, reveal: true });
      toast(`已还原回热工作区：${r.restored_dir}`, "ok");
      loadHot();
      loadStatus();
    } catch (e) {
      toast("还原失败：" + e.message, "err");
    }
  });

  $("btnPickStyleDir").addEventListener("click", async () => {
    const r = await apiPost("/api/pick-folder", {});
    if (!r.path) return;
    try {
      const res = await apiPost("/api/style/scan", { dirs: [r.path] });
      $("styleEditor").value = res.draft_md;
      toast(`已扫描 ${res.scanned_files} 个源码文件并生成草稿（未保存）`, "ok");
    } catch (e) {
      toast("扫描失败：" + e.message, "err");
    }
  });
  $("btnScanHotStyle").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/style/scan", { dirs: [] });
      $("styleEditor").value = res.draft_md;
      toast(`已扫描热区 ${res.scanned_files} 个源码文件并生成草稿（未保存）`, "ok");
    } catch (e) {
      toast("扫描失败：" + e.message, "err");
    }
  });
  $("btnScanColdStyle").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/style/scan-archives", {});
      $("styleEditor").value = res.draft_md;
      toast(`已扫描冷桶 ${res.scanned_files} 个历史源码文件并生成草稿（未保存）`, "ok");
    } catch (e) {
      toast("扫描冷桶失败：" + e.message, "err");
    }
  });
  $("btnExportSamplePack").addEventListener("click", async () => {
    try {
      const res = await apiPost("/api/style/sample-pack", {});
      showTextModal({
        title: "手写代码样本包（复制给 AI 深度提炼风格偏好）",
        content: res.sample_pack,
        readOnly: true,
      });
    } catch (e) {
      toast("导出样本包失败：" + e.message, "err");
    }
  });
  $("btnSaveStyle").addEventListener("click", async () => {
    try {
      await apiPost("/api/style/save", { content: $("styleEditor").value });
      toast("已保存代码偏好规则", "ok");
    } catch (e) {
      toast("保存失败：" + e.message, "err");
    }
  });

  $("btnPickObsDir").addEventListener("click", async () => {
    const r = await apiPost("/api/pick-folder", { initial: $("obsTargetDir").value });
    if (r.path) $("obsTargetDir").value = r.path;
  });
  $("btnExportObs").addEventListener("click", async () => {
    try {
      const r = await apiPost("/api/obsidian/export", { target_dir: $("obsTargetDir").value.trim() });
      toast(`已导出 ${r.exported_notes} 篇笔记 -> ${r.export_dir}`, "ok");
    } catch (e) {
      toast("导出失败：" + e.message, "err");
    }
  });
  $("btnOpenObs").addEventListener("click", () => {
    const custom = $("obsTargetDir").value.trim();
    apiPost("/api/open-path", { path: custom || "@obsidian" });
  });

  $("btnPickPortableDir").addEventListener("click", async () => {
    const r = await apiPost("/api/pick-folder", { initial: $("portableTargetDir").value });
    if (r.path) $("portableTargetDir").value = r.path;
  });
  $("btnExportPortable").addEventListener("click", async () => {
    const target = $("portableTargetDir").value.trim();
    if (!target) return toast("请先指定迁移包导出目录", "err");
    try {
      const r = await apiPost("/api/export-portable", { target_dir: target });
      toast(`已导出纯净迁移包 (${fmtBytes(r.total_bytes)}) -> ${r.target_dir}`, "ok");
    } catch (e) {
      toast("导出迁移包失败：" + e.message, "err");
    }
  });

  $("btnOpenSkillsDir").addEventListener("click", () => apiPost("/api/open-path", { path: "@skills" }));
  $("btnRefreshWs").addEventListener("click", loadWorkstations);
  $("btnPreviewWs").addEventListener("click", async () => {
    const targets = selectedWsTargets();
    try {
      const r = await apiPost("/api/workstations/preview", {
        targets,
        sync_skills: $("chkSyncSkills").checked,
        sync_rules: $("chkSyncRules").checked,
        create_shortcuts: $("chkShortcuts").checked,
      });
      const log = $("wsPreviewLog");
      log.classList.remove("hidden");
      log.textContent = r.actions.length ? r.actions.join("\n") : "（未选中任何工作站或操作）";
    } catch (e) {
      toast("预览失败：" + e.message, "err");
    }
  });
  $("btnApplyWs").addEventListener("click", async () => {
    const targets = selectedWsTargets();
    if (!targets.length && !$("chkShortcuts").checked) return toast("请至少勾选一项", "err");
    const ans = await showConfirm(
      "确认写入所选工作站配置并同步共享技能？\n（修改任何外部文件前都会自动生成 .bak-时间戳 备份。）",
      "确认接入工作站"
    );
    if (!ans.ok) return;
    try {
      const r = await apiPost("/api/workstations/apply", {
        targets,
        sync_skills: $("chkSyncSkills").checked,
        sync_rules: $("chkSyncRules").checked,
        create_shortcuts: $("chkShortcuts").checked,
      });
      toast("接入/同步已完成！", "ok");
      $("wsPreviewLog").classList.remove("hidden");
      $("wsPreviewLog").textContent = JSON.stringify(r, null, 2);
      loadWorkstations();
    } catch (e) {
      toast("接入失败：" + e.message, "err");
    }
  });

  // Boot
  startConnectionMonitor();
  loadStatus();
  loadHot();
  loadArchives();
  loadTrash();
})();
