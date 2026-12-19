/* ---- 版本化文档库 ----
   查看/编辑/历史/对比统一由 viewer.js 的 docViewer 渲染，本文件是适配层：
   侧栏目录树、上传、新建文档、以及 docViewer 的数据回调。 */
let docFiles = [];   // 文档库文件清单缓存，供应用侧栏目录树使用
let docFilesVersion = 0;
let docFilesLoadedProject = null;
let docFilesLoadedAt = 0;
let docFilesLoading = null;
const DOC_FILES_BG_TTL_MS = 60000;

function docFilesEqual(prev, next) {
  if (!Array.isArray(prev) || !Array.isArray(next) || prev.length !== next.length) return false;
  for (let i = 0; i < prev.length; i++) {
    const a = prev[i], b = next[i];
    if (a.path !== b.path || a.size !== b.size || a.modified_at !== b.modified_at) return false;
  }
  return true;
}

async function loadDocFiles({ background = false } = {}) {
  // 轻量拉取文件清单以渲染应用侧栏，不渲染文档主区；后台轮询节流且防并发堆积
  if (!currentProject) return false;
  const projectId = currentProject;
  if (background) {
    if (docFilesLoadedProject === projectId && Date.now() - docFilesLoadedAt < DOC_FILES_BG_TTL_MS)
      return false;
    if (docFilesLoading && docFilesLoading.projectId === projectId) return false;
  }
  const prev = docFilesMeta || [];
  const task = (async () => {
    try {
      const d = await api("GET", `/api/projects/${encodeURIComponent(projectId)}/documents`);
      if (projectId !== currentProject) return false;
      const files = Array.isArray(d.files) ? d.files : [];
      const changed = !docFilesEqual(prev, files);
      docFilesMeta = files;
      docFiles = files.map(f => f.path);
      docFilesLoadedProject = projectId;
      docFilesLoadedAt = Date.now();
      if (changed) docFilesVersion += 1;
      return changed;
    } catch (e) { /* ignore */ }
    return false;
  })();
  docFilesLoading = { projectId, promise: task };
  try { return await task; }
  finally {
    if (docFilesLoading?.promise === task) docFilesLoading = null;
  }
}

// ---- 文档库:应用侧栏目录树 + 主区阅读/编辑 ----
let docFilesMeta = [];            // [{path,size,modified_at}]
let docSelected = null;           // 当前选中文件路径
let docMode = "view";             // view | new；查看/编辑模式由 docViewer 管理
const docExpanded = new Set();    // 用户在当前页面显式展开的目录前缀
let docPaneRenderSignature = null;
let documentRefreshToken = 0;
let docPaneContent = null;        // 当前阅读页正文，供配置对话写入工作区快照
let docPaneContentIdentity = null;
let docPaneContentType = null;    // text | binary；二进制与图片页仍可向主控传递文件身份

function currentDocContentIdentity() {
  return JSON.stringify(docMode === "new"
    ? [currentProject, "new"]
    : [currentProject, docSelected, docViewer.mode, docViewer.viewingRevision]);
}

function currentDocPaneSignature() {
  const meta = docFilesMeta.find(file => file.path === docSelected) || null;
  return JSON.stringify([
    currentProject, docSelected, docMode, docViewer.viewingRevision,
    docViewer.historyOpen, meta,
  ]);
}

function docEncode(path) {
  return path.split("/").map(encodeURIComponent).join("/");
}

function expandDocAncestors(path) {
  let prefix = "";
  for (const part of String(path || "").split("/").slice(0, -1)) {
    if (!part) continue;
    prefix = prefix ? `${prefix}/${part}` : part;
    docExpanded.add(prefix);
  }
}

function resolvedDocumentLink(path) {
  const resource = missionCrewDocumentReference(path);
  if (resource) return resource;
  const raw = String(path || "").split(/[?#]/, 1)[0];
  let decoded = raw;
  try { decoded = decodeURIComponent(raw); } catch (_) { /* 保留原始路径 */ }
  const base = currentTab === "docs" && docSelected && !decoded.startsWith("/")
    ? docSelected.split("/").slice(0, -1) : [];
  const parts = decoded.startsWith("/") ? [] : base;
  for (const part of decoded.replace(/^\/+/, "").split("/")) {
    if (!part || part === ".") continue;
    if (part === "..") parts.pop();
    else parts.push(part);
  }
  const target = parts.join("/");
  return { projectId: currentProject, path: target,
           url: missionCrewDocumentUrl(currentProject, target) };
}

// Markdown 图片等相对路径：相对当前文档目录解析为文档库内路径。
function resolveDocRelativePath(src) {
  const raw = String(src || "").split(/[?#]/, 1)[0];
  let decoded = raw;
  try { decoded = decodeURIComponent(raw); } catch (_) { /* 保留原始路径 */ }
  const parts = decoded.startsWith("/") || !docSelected
    ? [] : docSelected.split("/").slice(0, -1);
  for (const part of decoded.replace(/^\/+/, "").split("/")) {
    if (!part || part === ".") continue;
    if (part === "..") { if (!parts.length) return null; parts.pop(); }
    else parts.push(part);
  }
  return parts.length ? parts.join("/") : null;
}

function openMarkdownDocumentLink(event, path) {
  if ((currentTab === "repos" || event?.target?.closest?.("#repo-drawer"))
      && typeof openRepoMarkdownLink === "function") {
    return openRepoMarkdownLink(event, path);
  }
  event.preventDefault();
  void revealMissionCrewDocument(path);
  return false;
}

async function revealMissionCrewDocument(path) {
  const target = resolvedDocumentLink(path);
  if (!target?.projectId || !overview.projects.some(p => p.id === target.projectId)) {
    toast("找不到 MissionCrew 项目文档", "error");
    return;
  }
  if (target.projectId !== currentProject) {
    const switched = await setProject(target.projectId, false);
    if (switched === false) return;
  }
  await loadDocFiles();
  if (target.path && !docFiles.includes(target.path)) {
    toast(`找不到项目文档：${target.projectId}/${target.path}`, "error");
    return;
  }
  docSelected = target.path || null;
  docMode = "view";
  docViewer.activate();
  configChatSelection = null;
  if (currentTab === "docs") {
    renderSidebar();
    await renderDocPane();
    syncUrl();
  } else {
    switchTab("docs");
  }
}

async function renderDocuments(backgroundRefresh = false) {
  if (!currentProject || currentTab !== "docs") return;
  const projectId = currentProject;
  const refreshToken = ++documentRefreshToken;
  const prevFiles = docFilesMeta;
  // 用户主动进入/切换时，先把主区换成目标文档的页面，再去拉清单：
  // 否则清单与正文加载期间会一直显示上一篇文档
  const primedSignature = backgroundRefresh ? null : primeDocPane();
  const d = await api("GET", `/api/projects/${encodeURIComponent(projectId)}/documents`);
  if (refreshToken !== documentRefreshToken || projectId !== currentProject
      || currentTab !== "docs") return;
  const files = Array.isArray(d.files) ? d.files : [];
  const filesChanged = !docFilesEqual(prevFiles, files);
  docFilesMeta = files;
  docFiles = files.map(f => f.path);
  docFilesLoadedProject = projectId;
  docFilesLoadedAt = Date.now();
  if (filesChanged) docFilesVersion += 1;
  if (docSelected && !docFiles.includes(docSelected) && docMode !== "new") {
    docSelected = null; docMode = "view";
    syncUrl(false);
  }
  if (!backgroundRefresh || filesChanged) renderSidebar();
  const signature = currentDocPaneSignature();
  if (docViewer.hasUnsaved() && docMode !== "new") {
    // 编辑中有未保存修改：保留编辑现场，仅刷新侧栏
    docPaneRenderSignature = signature;
    updateConfigChatContext();
    return;
  }
  if (signature !== primedSignature
      && (!backgroundRefresh || signature !== docPaneRenderSignature))
    await renderDocPane(backgroundRefresh);
  updateConfigChatContext();
}

// 同步地让主区先对应当前选择：新建表单与空态不依赖网络，直接渲染完成并返回其签名
// （清单到达后签名未变就不再重画，避免抹掉正在填写的草稿）；已选文档只放读取占位，
// 正文仍由 renderDocPane 异步装入，返回 null
function primeDocPane() {
  if (docMode === "new" && document.getElementById("doc-new-path"))
    return currentDocPaneSignature();
  if (renderDocPaneShell()) return docPaneRenderSignature;
  docViewer.showLoading();
  return null;
}

function buildDocTree(files) {
  const root = { dirs: {}, files: [] };
  for (const f of files) {
    const parts = f.path.split("/");
    let node = root;
    for (const p of parts.slice(0, -1))
      node = node.dirs[p] ?? (node.dirs[p] = { dirs: {}, files: [] });
    node.files.push({ ...f, name: parts[parts.length - 1] });
  }
  return root;
}

function documentSidebarHtml() {
  const rows = [];
  const walk = (node, prefix, depth) => {
    for (const dir of Object.keys(node.dirs).sort()) {
      const key = prefix ? `${prefix}/${dir}` : dir;
      const closed = !docExpanded.has(key);
      rows.push(`<div class="side-item side-tree-dir" style="padding-left:${22 + depth * 14}px"
          data-dir="${esc(key)}" onclick="toggleDocDir(this.dataset.dir)" title="${esc(key)}">
          <span class="caret">${closed ? "▸" : "▾"}</span>
          <span class="doc-dir-name">📁 ${esc(dir)}</span>
          <span class="channel-item-actions">
            <button class="channel-more" type="button" aria-label="目录操作" title="目录操作"
              onclick="toggleDocDirActions(event,this)">•••</button>
            <span class="channel-actions-menu" hidden onclick="event.stopPropagation()">
              <button type="button" data-dir="${esc(key)}"
                onclick="downloadDocumentDirectory(this.dataset.dir)">下载 ZIP</button>
              <button class="danger-text" type="button" data-dir="${esc(key)}"
                onclick="deleteDocumentDirectory(this.dataset.dir)">删除目录</button>
            </span>
          </span></div>`);
      if (!closed) walk(node.dirs[dir], key, depth + 1);
    }
    for (const f of node.files.sort((a, b) => a.name.localeCompare(b.name))) {
      rows.push(`<div class="side-item ${f.path === docSelected && currentTab === "docs" ? "selected" : ""}"
          style="padding-left:${22 + depth * 14}px" data-path="${esc(f.path)}"
          onclick="openDocFromSidebar(this.dataset.path)" title="${esc(f.path)}">
          📄 ${esc(f.name)}</div>`);
    }
  };
  walk(buildDocTree(docFilesMeta), "", 0);
  return rows.join("")
    || `<div class="side-item" onclick="openNewDocumentFromSidebar()">＋ 新建第一篇文档…</div>`;
}

function toggleDocDirActions(event, button) {
  event.stopPropagation();
  const menu = button.nextElementSibling;
  const opening = menu.hidden;
  document.querySelectorAll(".channel-actions-menu").forEach(item => { item.hidden = true; });
  const filterMenu = document.getElementById("channel-filter-menu");
  if (filterMenu) filterMenu.hidden = true;
  menu.hidden = !opening;
}

function documentDirectoryDownloadUrl(dir) {
  return `/api/projects/${encodeURIComponent(currentProject)}/documents/directory/download/${docEncode(dir)}`;
}

function downloadDocumentDirectory(dir) {
  document.querySelectorAll(".channel-actions-menu").forEach(item => { item.hidden = true; });
  if (!currentProject || !dir) return;
  const link = document.createElement("a");
  link.href = documentDirectoryDownloadUrl(dir);
  link.download = `${dir.split("/").pop() || "documents"}.zip`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

async function deleteDocumentDirectory(dir) {
  document.querySelectorAll(".channel-actions-menu").forEach(item => { item.hidden = true; });
  if (!currentProject || !dir) return;
  const prefix = `${dir}/`;
  const files = docFiles.filter(path => path.startsWith(prefix));
  const preview = files.slice(0, 6).map(path => `• ${path}`).join("\n");
  const more = files.length > 6 ? `\n…另有 ${files.length - 6} 个文档` : "";
  const countText = files.length ? `及其中的 ${files.length} 个文档` : "";
  const body = `将目录「${dir}」${countText}移入项目回收站？（关联的页面对话频道也会移入回收站）`
    + (preview ? `\n\n${preview}${more}` : "");
  if (!await uiConfirm(body, "删除目录")) return;
  const projectId = currentProject;
  const result = await api(
    "DELETE",
    `/api/projects/${encodeURIComponent(projectId)}/documents/directory/${docEncode(dir)}`);
  if (projectId !== currentProject) return;
  for (const key of [...docExpanded]) {
    if (key === dir || key.startsWith(prefix)) docExpanded.delete(key);
  }
  let clearedCurrentChan = false;
  for (const item of result.conversations || []) {
    const channelId = item?.recycle_item?.resource_id;
    if (channelId) {
      discardChannelDraft(channelId);
      if (currentChan === channelId) {
        currentChan = null;
        clearedCurrentChan = true;
      }
      resetConfigChatChannel(channelId);
    }
  }
  if (docSelected && (docSelected === dir || docSelected.startsWith(prefix))) {
    const context = configChatContext();
    if (context) forgetConfigChatBinding(context);
    docSelected = null;
    docMode = "view";
    docViewer.activate();
    configChatSelection = null;
  }
  if (clearedCurrentChan) {
    await loadOverview();
  } else {
    await refreshChannels();
  }
  if (currentTab === "docs") {
    await renderDocuments();
    syncUrl();
  } else {
    await loadDocFiles();
    renderSidebar();
  }
  toast(`已将目录「${dir}」及 ${result.count} 个文档移入回收站`, "success");
}

function toggleDocDir(key) {
  docExpanded.has(key) ? docExpanded.delete(key) : docExpanded.add(key);
  renderSidebar();
}

// ---- 侧栏定位当前文档 ----
// 无论从侧栏、地址栏直链、Markdown 链接、上传还是新建保存打开文档,侧栏都要能看到它:
// 展开「文档」分区与所在目录,并把条目滚进视野。只在所选文档变化时定位一次(以
// 项目+路径为键),之后的轮询重绘、用户手动收起目录或滚动侧栏都不再被打扰
let docSidebarRevealed = null;

function docSidebarRevealKey() {
  return currentTab === "docs" && docSelected ? `${currentProject}\n${docSelected}` : null;
}

// renderSidebar 渲染前调用:展开分区与目录,让条目进入 DOM
function prepareDocSidebarReveal() {
  const key = docSidebarRevealKey();
  if (!key) { docSidebarRevealed = null; return; }
  if (key === docSidebarRevealed) return;
  expandSection("docs");
  expandDocAncestors(docSelected);
}

// renderSidebar 渲染并恢复滚动位置后调用:条目已在 DOM 里才滚动并记为已定位;
// 清单尚未到达时条目不存在,留待下次渲染
function finishDocSidebarReveal() {
  const key = docSidebarRevealKey();
  if (!key || key === docSidebarRevealed) return;
  const item = document.querySelector("#doc-list .side-item.selected");
  if (!item) return;
  if (revealWithinScrollBox(document.getElementById("side-scroll"), item))
    docSidebarRevealed = key;
}

// 新建文档草稿（路径或正文已填写）也算未保存修改。
function docNewDraftDirty() {
  if (docMode !== "new") return false;
  return Boolean(document.getElementById("doc-content")?.value
    || document.getElementById("doc-new-path")?.value);
}
registerViewerDirtyChecker(docNewDraftDirty);

async function confirmDocDiscard() {
  if (docViewer.hasUnsaved() || docNewDraftDirty())
    return uiConfirm("当前文档有尚未保存的修改，离开将丢失这些修改。是否继续？", "未保存的修改");
  return true;
}

async function selectDocument(path) {
  if (!await confirmDocDiscard()) return;
  docSelected = path; docMode = "view";
  configChatSelection = null;
  docViewer.activate();
  renderSidebar(); renderDocPane(); syncUrl();
}

function beginDocumentUpload() {
  if (!currentProject) return;
  if (currentTab !== "docs") switchTab("docs");
  const input = document.getElementById("doc-upload-input");
  if (!input) return;
  input.value = "";
  input.click();
}

// 把单个文件的原始字节上传到文档库路径；overwrite 为 true 时覆盖同名文件、形成新版本。
// 返回 {path, size, resource_url, revision}（内容与现有版本相同时 revision 为空字符串），
// 失败时抛出带服务端说明的错误
async function postDocumentUpload(projectId, path, file, overwrite) {
  const query = new URLSearchParams({ path, overwrite: String(overwrite) });
  const response = await fetch(
    `/api/projects/${encodeURIComponent(projectId)}/documents/upload?${query}`, {
      method: "POST",
      headers: { "Content-Type": file.type || "application/octet-stream" },
      body: file,
    });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || `HTTP ${response.status}`);
  }
  return response.json();
}

function docFileExtension(name) {
  return (/\.([^./]+)$/.exec(String(name || ""))?.[1] || "").toLowerCase();
}

// 文件预览右上角「上传」：用本地文件替换当前文档，路径不变、以新版本写入（历史保留，可恢复）。
// 由 docViewer 的 upload 回调调用；取消或失败时抛错，让查看器保持现状
async function replaceDocumentByUpload(file) {
  const projectId = currentProject, path = docSelected;
  if (!projectId || !path) throw new Error("no document selected");
  const fileExt = docFileExtension(file.name), docExt = docFileExtension(path);
  const extLabel = ext => ext ? `.${ext}` : "无扩展名";
  const extNote = fileExt === docExt ? "" :
    `\n\n注意：所选文件（${extLabel(fileExt)}）与当前文档（${extLabel(docExt)}）的类型不同，`
    + `替换后仍保存为「${path}」。`;
  if (!await uiConfirm(
    `用本地文件「${file.name}」替换文档「${path}」？\n将以新版本写入，历史版本保留，可随时恢复。${extNote}`,
    "上传替换文档")) throw new Error("cancelled");
  let result;
  try {
    result = await postDocumentUpload(projectId, path, file, true);
  } catch (error) {
    toast(`上传替换失败：${error.message || error}`, "error", 7000);
    throw error;
  }
  if (projectId === currentProject) {
    await loadDocFiles();
    renderSidebar();
  }
  if (result.revision)
    toast(`已用「${file.name}」替换文档，新版本 ${result.revision.slice(0, 10)}`, "success", 5000);
  else
    toast("所选文件与当前版本内容相同，未产生新版本", "info", 5000);
}

function currentDocumentDirectory() {
  if (!docSelected) return "";
  return docSelected.split("/").slice(0, -1).join("/");
}

async function uploadDocuments(input) {
  const files = [...(input.files || [])];
  if (!files.length || !currentProject) return;
  const projectId = currentProject;
  try {
    const directory = currentDocumentDirectory();
    const uploads = files.map(file => {
      const filename = file.name.replace(/\\/g, "/").split("/").pop();
      return { file, path: [directory, filename].filter(Boolean).join("/") };
    });
    if (uploads.some(item => !item.path || item.path.split("/")
      .some(part => !part || part === "." || part === ".."))) {
      await uiAlert("上传文件名不合法。");
      return;
    }
    if (new Set(uploads.map(item => item.path)).size !== uploads.length) {
      await uiAlert("选择的文件中有重名文件，请分批上传。");
      return;
    }
    const existing = new Set(docFiles);
    const conflicts = uploads.filter(item => existing.has(item.path)).map(item => item.path);
    if (conflicts.length) {
      const shown = conflicts.slice(0, 8).join("\n");
      const more = conflicts.length > 8 ? `\n…另有 ${conflicts.length - 8} 个` : "";
      const confirmed = await uiConfirm(
        `以下文档已存在，继续会创建覆盖它们的新版本：\n${shown}${more}`,
        "覆盖已有文档");
      if (!confirmed) return;
    }

    const conflictSet = new Set(conflicts);
    const uploaded = [], errors = [];
    for (const item of uploads) {
      try {
        const result = await postDocumentUpload(
          projectId, item.path, item.file, conflictSet.has(item.path));
        uploaded.push(result.path);
      } catch (error) {
        errors.push(`${item.path}: ${error.message || error}`);
      }
    }
    if (projectId !== currentProject) return;
    await renderDocuments();
    if (uploaded.length) {
      docSelected = uploaded[0];
      docMode = "view";
      docViewer.activate();
      renderSidebar();
      await renderDocPane();
      syncUrl();
    }
    if (errors.length) {
      toast(`已上传 ${uploaded.length} 个文件，${errors.length} 个失败：\n${errors.slice(0, 3).join("\n")}`,
        "error", 7000);
    } else {
      toast(`已上传 ${uploaded.length} 个文件并记录文档版本`, "success", 5000);
    }
  } catch (error) {
    toast(`上传失败：${error.message || error}`, "error", 7000);
  } finally {
    input.value = "";
  }
}

async function newDocument() {
  if (!currentProject) return;
  if (!await confirmDocDiscard()) return;
  docSelected = null; docMode = "new";
  configChatSelection = null;
  docViewer.activate();
  renderSidebar();
  renderDocPane();
  syncUrl();
}

async function openNewDocumentFromSidebar() {
  if (!await confirmDocDiscard()) return;
  // 先置状态再切页:切页时 renderDocuments 会同步渲染新建表单,清单到达后不再重画
  docSelected = null; docMode = "new";
  configChatSelection = null;
  docViewer.activate();
  if (currentTab !== "docs") { switchTab("docs"); return; }
  renderSidebar();
  renderDocPane();
  syncUrl();
}

function isMarkdownDoc(path) {
  return /\.(md|markdown)$/i.test(path || "");
}

function isHtmlDoc(path) {
  return /\.html?$/i.test(path || "");
}

// 文档查看类型：Markdown 与 HTML 支持原始/预览切换，其余 UTF-8 文本按行号显示。
function docViewKind(path) {
  if (isMarkdownDoc(path)) return "markdown";
  if (isHtmlDoc(path)) return "html";
  return "text";
}

function documentDownloadUrl(path = docSelected, revision = docViewer.viewingRevision,
                             inline = false) {
  let url = `/api/projects/${encodeURIComponent(currentProject)}/documents/download/${docEncode(path)}`;
  const query = new URLSearchParams();
  if (revision) query.set("revision", revision);
  if (inline) query.set("inline", "1");
  const suffix = query.toString();
  return suffix ? `${url}?${suffix}` : url;
}

async function fetchDocumentPayload(url) {
  const response = await fetch(url);
  if (response.status === 415) return { binary: true, data: null };
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || `读取失败 (${response.status})`);
  }
  return { binary: false, data: await response.json() };
}

/* ---- 统一查看/编辑组件：文档库实例 ---- */
const docViewer = createTextViewer({
  containerId: "doc-pane",
  textareaId: "doc-content",
  editorClass: "doc-editor",
  previewClass: "",
  surfaceClass: "viewer-edit-surface",
  identity: () => JSON.stringify([currentProject, docSelected, docViewer.viewingRevision]),
  // 文件清单里的修改时间+大小作版本标记:文档在别处被改写后,总览轮询拉到新清单
  // 即重新读取正文,不再复用缓存;历史版本内容固定,不参与
  version: () => {
    if (docViewer.viewingRevision) return null;
    const meta = docFilesMeta.find(f => f.path === docSelected);
    return meta ? `${meta.modified_at}:${meta.size}` : null;
  },
  title: () => docSelected || "",
  metaLine: () => {
    const meta = docFilesMeta.find(f => f.path === docSelected);
    return meta
      ? `${formatBytes(meta.size)} · ${new Date(meta.modified_at * 1000).toLocaleString()}` : "";
  },
  editKind: () => isMarkdownDoc(docSelected) ? "markdown" : "text",
  loadView: async revision => {
    docPaneContentIdentity = currentDocContentIdentity();
    if (isViewerImagePath(docSelected)) {
      docPaneContent = null;
      docPaneContentType = "binary";
      configChatSelection = null;
      return { kind: "image" };
    }
    const rev = revision ? `?revision=${encodeURIComponent(revision)}` : "";
    const payload = await fetchDocumentPayload(
      `/api/projects/${encodeURIComponent(currentProject)}/documents/file/${docEncode(docSelected)}${rev}`);
    if (payload.binary) {
      docPaneContent = null;
      docPaneContentType = "binary";
      configChatSelection = null;
      return { kind: "binary" };
    }
    docPaneContent = payload.data.content;
    docPaneContentType = "text";
    return {
      kind: docViewKind(docSelected),
      content: payload.data.content,
    };
  },
  loadEdit: async () => {
    const d = await api("GET",
      `/api/projects/${encodeURIComponent(currentProject)}/documents/file/${docEncode(docSelected)}`);
    docPaneContent = d.content;
    docPaneContentIdentity = currentDocContentIdentity();
    docPaneContentType = "text";
    return d.content;
  },
  save: async content => {
    await api("PUT",
      `/api/projects/${encodeURIComponent(currentProject)}/documents/file/${docEncode(docSelected)}`, {
        content,
        message: `Update ${docSelected} from project document editor`,
      });
    docPaneContent = content;
    expandDocAncestors(docSelected);
    await loadDocFiles();
    renderSidebar();
    toast("文档已保存为新版本", "success");
  },
  listHistory: () => api("GET",
    `/api/projects/${encodeURIComponent(currentProject)}/documents/history?path=${encodeURIComponent(docSelected)}`),
  compare: (from, to) => api("POST",
    `/api/projects/${encodeURIComponent(currentProject)}/documents/compare`, {
      path: docSelected,
      from_revision: from,
      to_revision: to,
    }),
  restore: async revision => {
    if (!await uiConfirm(
      `把 ${docSelected} 恢复到版本 ${revision.slice(0, 10)}?(以新版本写入,历史保留)`))
      throw new Error("cancelled");
    const r = await api("POST",
      `/api/projects/${encodeURIComponent(currentProject)}/documents/restore`,
      { path: docSelected, revision });
    await loadDocFiles();
    renderSidebar();
    toast(`已恢复,新版本 ${r.revision.slice(0, 10)}`, "success");
  },
  extrasHtml: mode => mode === "view"
    ? `<button class="danger" type="button" onclick="deleteDocument()">删除</button>`
    : "",
  downloadUrl: (revision, inline) => documentDownloadUrl(docSelected, revision, inline),
  upload: file => replaceDocumentByUpload(file),
  imageResolver: src => {
    const target = resolveDocRelativePath(src);
    return target ? documentDownloadUrl(target, null, true) : null;
  },
  scrollSelectors: () => ["#doc-pane"],
  onChange: () => updateConfigChatContext(),
});

// 主区的非文档页面（新建表单、空态）：不含 await，DOM 同步更新；返回 true 表示已处理完，
// false 表示当前选择是文档，要由 docViewer 装入正文
function renderDocPaneShell() {
  const pane = document.getElementById("doc-pane");
  if (!pane) return true;
  if (docMode === "new") {
    docPaneContent = "";
    docPaneContentIdentity = currentDocContentIdentity();
    docPaneContentType = "text";
    pane.innerHTML = `
      <div class="doc-head"><b>新建文档</b>
        <button class="action" onclick="saveDocument()">保存新版本</button>
        <button class="ghost" onclick="cancelDocEdit()">取消</button></div>
      <label>文档库内相对路径</label>
      <input type="text" id="doc-new-path" value="" placeholder="specs/design.md" autofocus
        oninput="updateConfigChatContext()">
      <label>正文</label>
      <textarea id="doc-content" class="doc-editor" aria-label="文档正文"></textarea>`;
    document.getElementById("doc-new-path")?.focus();
    docPaneRenderSignature = currentDocPaneSignature();
    updateConfigChatContext();
    return true;
  }
  if (!docSelected) {
    docPaneContent = null;
    docPaneContentIdentity = null;
    docPaneContentType = null;
    pane.innerHTML = `<div class="empty">从左侧目录树选择一个文档查看，或用侧栏「文档」分区的按钮上传、新建文档。</div>`;
    docPaneRenderSignature = currentDocPaneSignature();
    updateConfigChatContext();
    return true;
  }
  return false;
}

async function renderDocPane(preserveScroll = false) {
  if (renderDocPaneShell()) return;
  await docViewer.render(preserveScroll);
  docPaneRenderSignature = currentDocPaneSignature();
}

async function cancelDocEdit() {
  if (docMode === "new") {
    if (docNewDraftDirty() && !await uiConfirm(
      "新建文档尚未保存，取消将丢失已填写的内容。是否继续？", "未保存的修改")) return;
    docSelected = null;
  }
  docMode = "view";
  configChatSelection = null;
  renderSidebar();
  renderDocPane();
}

async function saveDocument() {
  if (docMode !== "new") return;   // 已有文档的保存由 docViewer 处理
  const path = document.getElementById("doc-new-path").value.trim();
  if (!path) { uiAlert("请输入文档库内相对路径"); return; }
  docSelected = path;
  await api("PUT",
    `/api/projects/${encodeURIComponent(currentProject)}/documents/file/${docEncode(path)}`, {
    content: document.getElementById("doc-content").value,
    message: `Update ${path} from project document editor`,
  });
  docMode = "view";
  docViewer.activate();
  await renderDocuments();
  syncUrl();
  toast("文档已保存为新版本", "success");
}

async function deleteDocument() {
  if (!docSelected || !await uiConfirm(
      `将文档「${docSelected}」移入项目回收站？（关联的页面对话频道也会移入回收站）`)) return;
  const context = configChatContext();
  await api("DELETE",
    `/api/projects/${encodeURIComponent(currentProject)}/documents/file/${docEncode(docSelected)}`);
  if (context) forgetConfigChatBinding(context);
  docSelected = null; docMode = "view";
  docViewer.activate();
  configChatSelection = null;
  await refreshChannels();
  await renderDocuments();
  syncUrl();
  toast("文档已移入回收站", "success");
}
