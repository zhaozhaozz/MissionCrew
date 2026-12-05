/* ---- 本地代码仓文件阅览器 ----
   支持:懒加载目录树、文件语法高亮/Markdown/HTML/图片预览、Git 状态与差异对比、
   子目录 Git 仓自动识别与切换、VS Code Git Graph 风格提交图、Git Worktree 识别与切换浏览。 */

const REPO_TREE_WIDTH_KEY = "mc.repoTreeWidth";
const REPO_DETAIL_HEIGHT_KEY = "mc.repoCommitDetailHeight";
const REPO_SHOW_HIDDEN_KEY = "mc.repoShowHidden";
const REPO_HIDE_IGNORED_KEY = "mc.repoHideIgnored";
const REPO_CODE_WRAP_KEY = "mc.repoCodeWrap";
const REPO_DRAWER_WIDTH_KEY = "mc.repoDrawerWidth";

const repoState = {
  projectId: null,
  repoId: null,
  worktree: "",
  mode: "files",            // files | changes | graph | worktrees
  overview: null,
  overviewLoading: false,
  overviewError: "",
  gitFetching: false,
  selectedGitRepo: "",      // 当前选中的 git 仓相对路径("" 表示根)
  // 目录树与文件预览
  treeCache: new Map(),     // dirRelPath -> entry[]
  expandedDirs: new Set(),
  loadingDirs: new Set(),
  showHidden: localStorage.getItem(REPO_SHOW_HIDDEN_KEY) !== "0",
  hideIgnored: localStorage.getItem(REPO_HIDE_IGNORED_KEY) === "1",
  searchQuery: "",
  searchResults: null,
  searchLoading: false,
  selectedFile: null,
  pendingInspectPath: "",   // 路由直达 /resources/.../repos/<id>/<path> 待识别是文件还是目录
  pendingInspectRev: "",    // 路由直达 ?rev=<分支或提交> 预览非当前检出版本
  highlightLines: null,     // { start, end } 行高亮区间
  selectedFileRev: "",      // 非空时预览指定提交版本的历史文件
  selectedFileRevRepo: "",
  fileData: null,
  fileLoading: false,
  fileError: "",
  fileViewMode: "preview",  // preview | raw | diff
  fileDiffStaged: false,
  fileDiffData: null,
  fileDiffLoading: false,
  codeWrap: localStorage.getItem(REPO_CODE_WRAP_KEY) === "1",
  readmeData: null,
  treeWidth: Math.max(190, Math.min(Number(localStorage.getItem(REPO_TREE_WIDTH_KEY)) || 276, 560)),
  // Git 变更状态页
  statusData: null,
  statusLoading: false,
  selectedChange: null,     // { path, repo_path, orig_path, group, status }
  changeDiffData: null,
  changeDiffLoading: false,
  diffStyle: localStorage.getItem("mc.diffStyle") === "split" ? "split" : "inline",
  // Git Graph 页
  graphBranch: "",
  graphSearch: "",
  graphPathFilter: "",
  graphLog: null,
  graphLoading: false,
  graphLoadingMore: false,
  selectedCommitSha: null,
  commitDetail: null,
  commitDetailLoading: false,
  selectedCommitFile: null, // { path, orig_path, status }
  commitFileDiff: null,
  commitFileDiffLoading: false,
  commitDetailHeight: Math.max(180, Math.min(Number(localStorage.getItem(REPO_DETAIL_HEIGHT_KEY)) || 330, 620)),
  // 竞态防抖令牌
  _loadToken: 0,
  _fileToken: 0,
  _diffToken: 0,
  _statusToken: 0,
  _graphToken: 0,
  _commitToken: 0,
  _searchToken: 0,
  _searchTimer: null,
  _graphSearchTimer: null,
};

function resetRepoBrowserState() {
  repoState.projectId = null;
  repoState.repoId = null;
  repoState.worktree = "";
  repoState.mode = "files";
  repoState.overview = null;
  repoState.overviewLoading = false;
  repoState.overviewError = "";
  repoState.gitFetching = false;
  repoState.selectedGitRepo = "";
  repoState.treeCache.clear();
  repoState.expandedDirs.clear();
  repoState.loadingDirs.clear();
  repoState.searchQuery = "";
  repoState.searchResults = null;
  repoState.selectedFile = null;
  repoState.pendingInspectPath = "";
  repoState.pendingInspectRev = "";
  repoState.highlightLines = null;
  repoState.selectedFileRev = "";
  repoState.selectedFileRevRepo = "";
  repoState.fileData = null;
  repoState.fileDiffData = null;
  repoState.readmeData = null;
  repoState.statusData = null;
  repoState.selectedChange = null;
  repoState.changeDiffData = null;
  repoState.graphBranch = "";
  repoState.graphSearch = "";
  repoState.graphPathFilter = "";
  repoState.graphLog = null;
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  closeRepoRemotesPopover("page");
}

function buildRepoResourceUrl(projectId, repoId, relPath = "", { worktree = "", rev = "", lines = null } = {}) {
  const segments = [repoId, ...String(relPath || "").split("/").filter(Boolean)];
  let url = missionCrewResourceUrl(projectId, "repos", ...segments);
  const qsParts = [];
  if (worktree) qsParts.push(`wt=${encodeURIComponent(worktree)}`);
  if (rev) qsParts.push(`rev=${encodeURIComponent(rev)}`);
  if (qsParts.length) url += `?${qsParts.join("&")}`;
  if (lines?.start) {
    url += lines.end > lines.start ? `#L${lines.start}-L${lines.end}` : `#L${lines.start}`;
  }
  return url;
}

function repoBaseApiUrl(projectId = currentProject, repoId = repoState.repoId) {
  return `/api/projects/${encodeURIComponent(projectId)}/resources/${encodeURIComponent(repoId)}`;
}

function repoRawFileUrl(filePath, {
  inline = false, revision = "", gitRepo = "",
  projectId = currentProject, repoId = repoState.repoId, worktree = repoState.worktree,
} = {}) {
  const encoded = String(filePath || "").split("/").filter(Boolean)
    .map(encodeURIComponent).join("/");
  const params = new URLSearchParams();
  if (inline) params.set("inline", "1");
  if (worktree) params.set("worktree", worktree);
  if (revision) params.set("revision", revision);
  if (gitRepo) params.set("git_repo", gitRepo);
  const qs = params.toString();
  return `${repoBaseApiUrl(projectId, repoId)}/raw/${encoded}${qs ? `?${qs}` : ""}`;
}

function resolveRepoRelativePath(baseFile, src) {
  const raw = String(src || "").split(/[?#]/, 1)[0];
  let decoded = raw;
  try { decoded = decodeURIComponent(raw); } catch (_) { /* 保留原值 */ }
  const parts = decoded.startsWith("/") || !baseFile
    ? [] : String(baseFile).split("/").slice(0, -1);
  for (const part of decoded.replace(/^\/+/, "").split("/")) {
    if (!part || part === ".") continue;
    if (part === "..") { if (!parts.length) return null; parts.pop(); }
    else parts.push(part);
  }
  return parts.length ? parts.join("/") : null;
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatGitTimestamp(epochSec, compact = true) {
  if (!epochSec) return "";
  const d = new Date(Number(epochSec) * 1000);
  const pad = v => String(v).padStart(2, "0");
  const yyyy = d.getFullYear();
  const mm = pad(d.getMonth() + 1);
  const dd = pad(d.getDate());
  const hh = pad(d.getHours());
  const mi = pad(d.getMinutes());
  if (!compact) return `${yyyy}-${mm}-${dd} ${hh}:${mi}:${pad(d.getSeconds())}`;
  const nowDate = new Date();
  if (yyyy === nowDate.getFullYear()) return `${mm}-${dd} ${hh}:${mi}`;
  return `${yyyy}-${mm}-${dd}`;
}

function gitStatusMeta(code) {
  const map = {
    M: { cls: "st-m", label: "M", title: "已修改" },
    A: { cls: "st-a", label: "A", title: "已新增" },
    D: { cls: "st-d", label: "D", title: "已删除" },
    R: { cls: "st-r", label: "R", title: "已重命名" },
    C: { cls: "st-r", label: "C", title: "已复制" },
    T: { cls: "st-m", label: "T", title: "类型变更" },
    U: { cls: "st-u", label: "U", title: "合并冲突" },
    "?": { cls: "st-q", label: "U", title: "未跟踪" },
  };
  return map[code] || { cls: "st-m", label: code || "", title: code || "" };
}

function repoFileIcon(entry) {
  if (entry.kind === "dir") {
    if (entry.git_repo) return GIT_ICON_SVG;
    return repoState.expandedDirs.has(entry.path) ? "📂" : "📁";
  }
  const name = String(entry.name || "").toLowerCase();
  const ext = name.includes(".") ? name.split(".").pop() : "";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "ico", "avif"].includes(ext)) return "🖼";
  if (["md", "markdown", "mdx"].includes(ext)) return "📝";
  if (["json", "yaml", "yml", "toml", "ini", "xml", "env"].includes(ext)) return "⚙";
  if (["py", "js", "ts", "tsx", "jsx", "go", "rs", "java", "c", "cpp", "h", "cs", "rb", "php", "sh", "html", "css", "scss", "sql"].includes(ext))
    return "📄";
  return "📄";
}

function activeGitRepoObj() {
  const repos = repoState.overview?.git_repos || [];
  if (!repos.length) return null;
  return repos.find(r => r.rel_path === repoState.selectedGitRepo) || repos[0];
}

function repoGitRepoLabel(repo) {
  if (!repo) return "";
  const base = repo.rel_path ? repo.rel_path : `${repo.name || "根目录"} (根)`;
  const br = repo.branch || (repo.detached ? `@${repo.head_short}` : "(未提交)");
  const dirty = repo.dirty ? ` · ${repo.status_counts?.total || 0} 变更` : "";
  const tag = repo.is_submodule ? " [submodule]" : repo.is_linked_worktree ? " [worktree]" : "";
  return `${base} — ${br}${dirty}${tag}`;
}

/* ---- 入口与路由同步 ---- */
async function openRepoBrowser(repoId, options = {}) {
  if (!currentProject || !repoId) return;
  const switchingRepo = repoState.projectId !== currentProject
    || repoState.repoId !== repoId
    || (options.worktree !== undefined && options.worktree !== repoState.worktree);

  if (switchingRepo) {
    closeRepoRemotesPopover("page");
    repoState.projectId = currentProject;
    repoState.repoId = repoId;
    repoState.worktree = options.worktree ?? "";
    repoState.overview = null;
    repoState.overviewError = "";
    repoState.selectedGitRepo = options.gitRepo ?? "";
    repoState.treeCache.clear();
    repoState.expandedDirs.clear();
    repoState.loadingDirs.clear();
    repoState.searchQuery = "";
    repoState.searchResults = null;
    repoState.selectedFile = options.file ?? null;
    repoState.selectedFileRev = "";
    repoState.selectedFileRevRepo = "";
    repoState.fileData = null;
    repoState.fileDiffData = null;
    repoState.readmeData = null;
    repoState.statusData = null;
    repoState.selectedChange = null;
    repoState.changeDiffData = null;
    repoState.graphBranch = "";
    repoState.graphSearch = "";
    repoState.graphPathFilter = "";
    repoState.graphLog = null;
    repoState.selectedCommitSha = null;
    repoState.commitDetail = null;
    repoState.selectedCommitFile = null;
    repoState.commitFileDiff = null;
  } else {
    if (options.gitRepo !== undefined) repoState.selectedGitRepo = options.gitRepo;
    if (options.file !== undefined) repoState.selectedFile = options.file;
  }

  const validModes = new Set(["files", "changes", "graph", "worktrees"]);
  if (options.mode && validModes.has(options.mode)) {
    repoState.mode = options.mode;
  } else if (switchingRepo) {
    repoState.mode = "files";
  }

  if (currentTab !== "repos") {
    switchTab("repos");
  } else {
    renderSidebar();
    if (!options.skipUrlSync) syncUrl();
    await loadRepoBrowserData();
  }
}

async function renderRepoBrowser(force = false) {
  if (currentTab !== "repos") return;
  const project = projObj();
  const repos = project?.repos || [];
  if (!repoState.repoId || !repos.some(r => r.id === repoState.repoId)) {
    if (repos.length) {
      repoState.repoId = repos[0].id;
      repoState.projectId = currentProject;
      repoState.overview = null;
    } else {
      repoState.repoId = null;
      repoState.overview = null;
      renderRepoViewShell();
      return;
    }
  }
  if (force || !repoState.overview || repoState.projectId !== currentProject) {
    repoState.projectId = currentProject;
    await loadRepoBrowserData();
  } else {
    renderRepoViewShell();
  }
}

async function refreshRepoBrowser() {
  if (!repoState.repoId) return;
  repoState.treeCache.clear();
  repoState.statusData = null;
  repoState.graphLog = null;
  repoState.readmeData = null;
  await loadRepoBrowserData(true);
}

function _formatFetchRefSummary(refs, totalCount) {
  const names = (refs || [])
    .map(item => item.local_ref || item.remote_ref || "")
    .filter(Boolean);
  if (!names.length && !totalCount) return "已是最新";
  const count = totalCount || names.length;
  const preview = names.slice(0, 2).join("、");
  return preview
    ? `已更新 ${preview}${names.length > 2 ? ` 等 ${count} 项` : ""}`
    : `已更新 ${count} 项引用`;
}

function _formatGitFetchToast(res) {
  const remLabel = (res?.remotes || []).length === 1 ? ` (${res.remotes[0]})` : "";
  if (!res || res.up_to_date || !res.updated_count) {
    return `Git Fetch${remLabel} 完成：远程已是最新`;
  }
  const refs = (res.updated_refs || [])
    .map(item => item.local_ref || item.remote_ref || "")
    .filter(Boolean);
  const preview = refs.slice(0, 2).join("、");
  const suffix = preview
    ? `（${preview}${refs.length > 2 ? ` 等 ${res.updated_count} 项` : ""}）`
    : `（${res.updated_count} 项引用更新）`;
  return `Git Fetch${remLabel} 完成${suffix}`;
}

function _syncRepoFetchButtons() {
  document.querySelectorAll(".repo-fetch-btn").forEach(btn => {
    const idleLabel = btn.dataset.idleLabel || "↓ Fetch";
    const baseDisabled = btn.dataset.baseDisabled === "1";
    btn.disabled = baseDisabled || repoState.gitFetching;
    btn.textContent = repoState.gitFetching ? "拉取中…" : idleLabel;
  });
}

async function fetchRepoGit({ remote = "", useRevInput = false } = {}) {
  if (!currentProject || !repoState.repoId || repoState.gitFetching) return;
  const projectId = currentProject;
  const repoId = repoState.repoId;
  const gitRepo = repoState.selectedGitRepo || "";
  const worktree = repoState.worktree || "";
  const targetRemote = String(remote || "").trim();
  if (useRevInput) {
    const revInput = document.getElementById("repo-file-rev-input");
    if (revInput) repoState.selectedFileRev = String(revInput.value || "").trim();
  }
  repoState.gitFetching = true;
  _syncRepoFetchButtons();
  _syncRepoRemotesTriggerState();
  let ok = false;
  try {
    const payload = { git_repo: gitRepo, worktree };
    if (targetRemote) payload.remote = targetRemote;
    const res = await api(
      "POST",
      `${repoBaseApiUrl(projectId, repoId)}/git/fetch`,
      payload,
    );
    toast(_formatGitFetchToast(res), "success", 4000);
    ok = true;
  } catch (_) {
    // api() 已弹错
  } finally {
    repoState.gitFetching = false;
    _syncRepoFetchButtons();
    _syncRepoRemotesTriggerState();
  }
  if (ok && currentProject === projectId && repoState.repoId === repoId) {
    await refreshRepoBrowser();
  }
}

/* ---- Remotes 小弹窗(代码仓页与预览侧栏共用) ---- */
const repoRemotesPop = {
  open: false,
  source: "",           // "page" | "drawer"
  projectId: null,
  repoId: null,
  gitRepo: "",
  worktree: "",
  path: "",
  repoName: "",
  branch: "",
  remotes: [],          // [{ name, url, push_url, branch_count, is_upstream }]
  loading: false,
  error: "",
  fetchingRemote: null, // null | "__all__" | "<remote-name>"
  results: {},          // { [remoteName]: { ok, text } }
  _token: 0,
};

function _repoRemotesTargetKey(ctx) {
  return JSON.stringify([
    ctx?.projectId || "",
    ctx?.repoId || "",
    ctx?.gitRepo || "",
    ctx?.worktree || "",
    ctx?.path || "",
  ]);
}

function _getRepoRemotesTriggerEl(source = repoRemotesPop.source) {
  if (source === "page") return document.getElementById("repo-remotes-btn");
  if (source === "drawer") return document.getElementById("repo-drawer-remotes-btn");
  return null;
}

function _repoRemotesTriggerLabel(count, busy) {
  if (busy) return "Remotes · 拉取中…";
  return count > 0
    ? `Remotes<span class="repo-remotes-badge">${count}</span>`
    : "Remotes";
}

function _syncRepoRemotesTriggerState() {
  const pageBtn = document.getElementById("repo-remotes-btn");
  if (pageBtn) {
    const active = repoRemotesPop.open && repoRemotesPop.source === "page";
    const busy = repoState.gitFetching
      || (repoRemotesPop.source === "page" && repoRemotesPop.fetchingRemote !== null);
    const count = (activeGitRepoObj()?.remotes || []).length;
    pageBtn.classList.toggle("active", active);
    pageBtn.setAttribute?.("aria-expanded", String(active));
    pageBtn.innerHTML = _repoRemotesTriggerLabel(count, busy);
  }
  const drawerBtn = document.getElementById("repo-drawer-remotes-btn");
  if (drawerBtn) {
    const active = repoRemotesPop.open && repoRemotesPop.source === "drawer";
    const busy = repoDrawer.fetching
      || (repoRemotesPop.source === "drawer" && repoRemotesPop.fetchingRemote !== null);
    const sameDrawer = repoRemotesPop.source === "drawer"
      && repoRemotesPop.projectId === repoDrawer.projectId
      && repoRemotesPop.repoId === repoDrawer.repoId;
    const count = sameDrawer ? repoRemotesPop.remotes.length : 0;
    drawerBtn.classList.toggle("active", active);
    drawerBtn.setAttribute?.("aria-expanded", String(active));
    drawerBtn.innerHTML = _repoRemotesTriggerLabel(count, busy);
  }
  if (repoRemotesPop.open) {
    positionRepoRemotesPopover();
  }
}

function positionRepoRemotesPopover() {
  const pop = document.getElementById("repo-remotes-pop");
  const btn = _getRepoRemotesTriggerEl();
  if (!pop || !btn || !repoRemotesPop.open || typeof btn.getBoundingClientRect !== "function") return;
  const rect = btn.getBoundingClientRect();
  if (!rect || (rect.width === 0 && rect.height === 0 && rect.bottom === 0 && rect.right === 0)) return;
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 800;
  const popWidth = Math.min(380, Math.max(240, vw - 24));
  const rawRight = Math.max(8, Math.round(vw - rect.right));
  const maxRight = Math.max(8, vw - popWidth - 12);
  const right = Math.min(rawRight, maxRight);
  pop.style.top = `${Math.round(rect.bottom + 6)}px`;
  pop.style.right = `${right}px`;
  pop.style.maxHeight = `${Math.max(160, Math.round(vh - rect.bottom - 18))}px`;
}

function closeRepoRemotesPopover(onlySource = "") {
  if (!repoRemotesPop.open) return;
  if (onlySource && repoRemotesPop.source !== onlySource) return;
  repoRemotesPop.open = false;
  repoRemotesPop._token += 1;
  const pop = document.getElementById("repo-remotes-pop");
  if (pop) {
    pop.hidden = true;
    pop.innerHTML = "";
  }
  _syncRepoRemotesTriggerState();
}

async function toggleRepoRemotesPopover(source = "page") {
  if (repoRemotesPop.open && repoRemotesPop.source === source) {
    closeRepoRemotesPopover();
    return;
  }
  let ctx = null;
  let seedRemotes = [];
  let seedRepoName = "";
  let seedBranch = "";
  let hasSeed = false;

  if (source === "page") {
    if (!currentProject || !repoState.repoId) return;
    const activeGit = activeGitRepoObj();
    ctx = {
      projectId: currentProject,
      repoId: repoState.repoId,
      gitRepo: repoState.selectedGitRepo || "",
      worktree: repoState.worktree || "",
      path: "",
    };
    if (activeGit) {
      hasSeed = true;
      const upRem = activeGit.upstream ? String(activeGit.upstream).split("/")[0] : "";
      seedRemotes = (activeGit.remotes || []).map(r => ({
        name: r.name,
        url: r.url || "",
        push_url: r.push_url || "",
        branch_count: typeof r.branch_count === "number" ? r.branch_count : null,
        is_upstream: Boolean(r.is_upstream || (upRem && r.name === upRem)),
      }));
      seedRepoName = activeGit.name || "";
      seedBranch = activeGit.branch || "";
    }
  } else if (source === "drawer") {
    if (!repoDrawer.open || !repoDrawer.projectId || !repoDrawer.repoId) return;
    ctx = {
      projectId: repoDrawer.projectId,
      repoId: repoDrawer.repoId,
      gitRepo: repoDrawer.data?.git_repo || repoDrawer.data?.file?.git_repo || "",
      worktree: repoDrawer.worktree || "",
      path: repoDrawer.path || "",
    };
    if (repoState.overview && repoState.projectId === ctx.projectId
        && repoState.repoId === ctx.repoId && repoState.worktree === ctx.worktree) {
      const repos = repoState.overview.git_repos || [];
      const match = ctx.gitRepo
        ? repos.find(r => r.rel_path === ctx.gitRepo)
        : (repos.length === 1 ? repos[0] : null);
      if (match) {
        hasSeed = true;
        const upRem = match.upstream ? String(match.upstream).split("/")[0] : "";
        seedRemotes = (match.remotes || []).map(r => ({
          name: r.name,
          url: r.url || "",
          push_url: r.push_url || "",
          branch_count: typeof r.branch_count === "number" ? r.branch_count : null,
          is_upstream: Boolean(r.is_upstream || (upRem && r.name === upRem)),
        }));
        seedRepoName = match.name || "";
        seedBranch = match.branch || "";
      }
    }
  } else {
    return;
  }

  const prevKey = _repoRemotesTargetKey(repoRemotesPop);
  const nextKey = _repoRemotesTargetKey(ctx);
  const changed = prevKey !== nextKey || repoRemotesPop.source !== source;

  repoRemotesPop.open = true;
  repoRemotesPop.source = source;
  repoRemotesPop.projectId = ctx.projectId;
  repoRemotesPop.repoId = ctx.repoId;
  repoRemotesPop.gitRepo = ctx.gitRepo;
  repoRemotesPop.worktree = ctx.worktree;
  repoRemotesPop.path = ctx.path;
  repoRemotesPop.repoName = seedRepoName;
  repoRemotesPop.branch = seedBranch;
  repoRemotesPop.error = "";
  if (changed) {
    repoRemotesPop.results = {};
  }
  if (hasSeed) {
    repoRemotesPop.remotes = seedRemotes;
    repoRemotesPop.loading = false;
  } else if (changed) {
    repoRemotesPop.remotes = [];
    repoRemotesPop.loading = true;
  }

  renderRepoRemotesPopover();
  _syncRepoRemotesTriggerState();
  await loadRepoRemotesList({ silent: hasSeed });
}

async function loadRepoRemotesList({ silent = false } = {}) {
  if (!repoRemotesPop.open || !repoRemotesPop.projectId || !repoRemotesPop.repoId) return;
  const token = ++repoRemotesPop._token;
  const { projectId, repoId, gitRepo, worktree, path } = repoRemotesPop;
  if (!silent) {
    repoRemotesPop.loading = true;
    repoRemotesPop.error = "";
    renderRepoRemotesPopover();
  }
  try {
    const params = new URLSearchParams();
    if (gitRepo) params.set("git_repo", gitRepo);
    if (worktree) params.set("worktree", worktree);
    if (path) params.set("path", path);
    const qs = params.toString();
    const data = await api(
      "GET",
      `${repoBaseApiUrl(projectId, repoId)}/git/remotes${qs ? `?${qs}` : ""}`,
    );
    if (token !== repoRemotesPop._token || !repoRemotesPop.open) return;
    repoRemotesPop.loading = false;
    repoRemotesPop.error = "";
    repoRemotesPop.remotes = Array.isArray(data?.remotes) ? data.remotes : [];
    if (data?.git_repo !== undefined) repoRemotesPop.gitRepo = data.git_repo;
    if (data?.repo_name) repoRemotesPop.repoName = data.repo_name;
    if (data?.branch !== undefined) repoRemotesPop.branch = data.branch;
    if (repoRemotesPop.source === "page") {
      const activeGit = activeGitRepoObj();
      if (activeGit && activeGit.rel_path === repoRemotesPop.gitRepo) {
        activeGit.remotes = repoRemotesPop.remotes;
      }
    }
    renderRepoRemotesPopover();
    _syncRepoRemotesTriggerState();
  } catch (err) {
    if (token !== repoRemotesPop._token || !repoRemotesPop.open) return;
    repoRemotesPop.loading = false;
    if (!silent || !repoRemotesPop.remotes.length) {
      repoRemotesPop.error = err?.detail || err?.message || "读取远程仓库列表失败";
    }
    renderRepoRemotesPopover();
  }
}

async function fetchRepoRemote(remoteName = "") {
  const targetRemote = String(remoteName || "").trim();
  const source = repoRemotesPop.source;
  const projectId = repoRemotesPop.projectId;
  const repoId = repoRemotesPop.repoId;
  if (!projectId || !repoId || !source) return;
  if (repoRemotesPop.fetchingRemote !== null) return;
  if (source === "page" && repoState.gitFetching) return;
  if (source === "drawer" && repoDrawer.fetching) return;

  const gitRepo = repoRemotesPop.gitRepo || "";
  const worktree = repoRemotesPop.worktree || "";
  const path = repoRemotesPop.path || "";
  const targetKey = _repoRemotesTargetKey(repoRemotesPop);

  // 若在错误重试态输入了分支/提交,同步读取以便拉取后立即按新输入重试
  let drawerRev = repoDrawer.revision || "";
  if (source === "page" && repoState.fileError) {
    const revInput = document.getElementById("repo-file-rev-input");
    if (revInput) repoState.selectedFileRev = String(revInput.value || "").trim();
  } else if (source === "drawer" && repoDrawer.error) {
    const revInput = document.getElementById("repo-drawer-rev-input");
    if (revInput) drawerRev = String(revInput.value || "").trim();
  }

  repoRemotesPop.fetchingRemote = targetRemote || "__all__";
  repoRemotesPop.error = "";
  if (targetRemote) delete repoRemotesPop.results[targetRemote];
  else repoRemotesPop.results = {};
  if (source === "page") repoState.gitFetching = true;
  else if (source === "drawer") repoDrawer.fetching = true;
  _syncRepoFetchButtons();
  _syncRepoDrawerFetchButtons();
  _syncRepoRemotesTriggerState();
  renderRepoRemotesPopover();

  const payload = { git_repo: gitRepo, worktree };
  if (path) payload.path = path;
  if (targetRemote) payload.remote = targetRemote;

  let ok = false;
  try {
    const res = await api(
      "POST",
      `${repoBaseApiUrl(projectId, repoId)}/git/fetch`,
      payload,
    );
    toast(_formatGitFetchToast(res), "success", 4000);
    ok = true;
    if (_repoRemotesTargetKey(repoRemotesPop) === targetKey) {
      if (targetRemote) {
        repoRemotesPop.results[targetRemote] = {
          ok: true,
          text: res.up_to_date
            ? "已是最新"
            : _formatFetchRefSummary(res.updated_refs, res.updated_count),
        };
      } else {
        const allRefs = res.updated_refs || [];
        const fetchedNames = (res.remotes && res.remotes.length)
          ? res.remotes
          : repoRemotesPop.remotes.map(r => r.name);
        let matchedAny = false;
        for (const name of fetchedNames) {
          const matched = allRefs.filter(item =>
            String(item.local_ref || "").startsWith(`${name}/`));
          if (matched.length) matchedAny = true;
          repoRemotesPop.results[name] = {
            ok: true,
            text: matched.length
              ? _formatFetchRefSummary(matched, matched.length)
              : "已是最新",
          };
        }
        if (!matchedAny && allRefs.length && fetchedNames.length) {
          const summary = _formatFetchRefSummary(allRefs, res.updated_count);
          for (const name of fetchedNames) {
            repoRemotesPop.results[name] = { ok: true, text: summary };
          }
        }
      }
    }
  } catch (err) {
    if (_repoRemotesTargetKey(repoRemotesPop) === targetKey) {
      const msg = err?.detail || err?.message || "拉取失败";
      if (targetRemote) {
        repoRemotesPop.results[targetRemote] = { ok: false, text: msg };
      } else {
        repoRemotesPop.error = msg;
      }
    }
  } finally {
    repoRemotesPop.fetchingRemote = null;
    if (source === "page") repoState.gitFetching = false;
    else if (source === "drawer") repoDrawer.fetching = false;
    _syncRepoFetchButtons();
    _syncRepoDrawerFetchButtons();
    _syncRepoRemotesTriggerState();
    renderRepoRemotesPopover();
  }

  if (!ok) return;
  if (source === "page") {
    if (currentProject === projectId && repoState.repoId === repoId) {
      await refreshRepoBrowser();
    }
  } else if (source === "drawer") {
    if (repoDrawer.open && repoDrawer.projectId === projectId && repoDrawer.repoId === repoId) {
      await openRepoPreviewDrawer({
        projectId, repoId, path, worktree, revision: drawerRev, lines: repoDrawer.lines,
      });
    }
    if (repoState.projectId === projectId && repoState.repoId === repoId && repoState.overview) {
      void refreshRepoBrowser();
    }
  }
  if (repoRemotesPop.open && _repoRemotesTargetKey(repoRemotesPop) === targetKey) {
    void loadRepoRemotesList({ silent: true });
  }
}

function renderRepoRemotesPopover() {
  const pop = document.getElementById("repo-remotes-pop");
  if (!pop) return;
  if (!repoRemotesPop.open) {
    pop.hidden = true;
    pop.innerHTML = "";
    return;
  }
  const remotes = repoRemotesPop.remotes || [];
  const busy = repoRemotesPop.fetchingRemote !== null
    || (repoRemotesPop.source === "page" && repoState.gitFetching)
    || (repoRemotesPop.source === "drawer" && repoDrawer.fetching);
  const fetchingAll = repoRemotesPop.fetchingRemote === "__all__";
  const subrepoLabel = repoRemotesPop.gitRepo
    ? `<div class="repo-remotes-subrepo" title="${esc(repoRemotesPop.gitRepo)}">${GIT_ICON_SVG} <span>${esc(repoRemotesPop.gitRepo)}</span></div>`
    : "";
  const fetchAllBtn = remotes.length > 1
    ? `<button type="button" class="ghost compact repo-remotes-fetch-all"
         title="对全部远程仓库执行 git fetch --all --prune"
         ${busy ? "disabled" : ""}
         onclick="fetchRepoRemote('')">${fetchingAll ? "拉取中…" : "↓ Fetch 全部"}</button>`
    : "";

  let bodyHtml = "";
  if (repoRemotesPop.loading && !remotes.length) {
    bodyHtml = `<div class="repo-remotes-empty muted">正在读取远程仓库…</div>`;
  } else if (repoRemotesPop.error && !remotes.length) {
    bodyHtml = `<div class="repo-remotes-error">
      <span>${esc(repoRemotesPop.error)}</span>
      <button type="button" class="ghost compact" onclick="loadRepoRemotesList()">重试</button>
    </div>`;
  } else if (!remotes.length) {
    bodyHtml = `<div class="repo-remotes-empty muted">当前 Git 仓库未配置远程仓库</div>`;
  } else {
    const errBanner = repoRemotesPop.error
      ? `<div class="repo-remotes-inline-err">${esc(repoRemotesPop.error)}</div>` : "";
    const rows = remotes.map(r => {
      const isFetchingThis = repoRemotesPop.fetchingRemote === r.name || fetchingAll;
      const resInfo = repoRemotesPop.results?.[r.name];
      const statusHtml = resInfo
        ? `<span class="repo-remote-status ${resInfo.ok ? "ok" : "err"}">${resInfo.ok ? "✓" : "✕"} ${esc(resInfo.text)}</span>`
        : "";
      const brMeta = typeof r.branch_count === "number" && r.branch_count > 0
        ? `<span class="repo-remote-branches">${r.branch_count} 分支</span>` : "";
      return `<li class="repo-remote-item${isFetchingThis ? " fetching" : ""}">
        <button type="button" class="repo-remote-trigger"
          data-remote="${esc(r.name)}"
          title="点击从远程 ${esc(r.name)} 执行 git fetch --prune"
          ${busy ? "disabled" : ""}
          onclick="fetchRepoRemote(this.dataset.remote)">
          <span class="repo-remote-head">
            <span class="repo-remote-name">${esc(r.name)}</span>
            ${r.is_upstream ? `<span class="repo-remote-tag">上游</span>` : ""}
            ${brMeta}
            <span class="repo-remote-fetch-tag">${isFetchingThis ? "拉取中…" : "↓ Fetch"}</span>
          </span>
          <span class="repo-remote-url" title="${esc(r.url || "")}">${esc(r.url || "(无地址)")}</span>
          ${r.push_url ? `<span class="repo-remote-url repo-remote-push" title="Push: ${esc(r.push_url)}">push: ${esc(r.push_url)}</span>` : ""}
          ${statusHtml}
        </button>
      </li>`;
    }).join("");
    bodyHtml = `${errBanner}<ul class="repo-remotes-list">${rows}</ul>`;
  }

  pop.innerHTML = `
    <div class="repo-remotes-pop-head">
      <div class="repo-remotes-title">
        <b>Remotes</b>
        ${remotes.length ? `<span class="repo-remotes-count">${remotes.length} 个</span>` : ""}
      </div>
      <div class="repo-remotes-head-actions">
        ${fetchAllBtn}
        <button type="button" class="repo-remotes-close" aria-label="关闭"
          onclick="closeRepoRemotesPopover()">×</button>
      </div>
    </div>
    ${subrepoLabel}
    ${bodyHtml}`;
  pop.hidden = false;
  positionRepoRemotesPopover();
}

async function loadRepoBrowserData(keepExpanded = false) {
  const token = ++repoState._loadToken;
  const repoId = repoState.repoId;
  const projectId = currentProject;
  if (!projectId || !repoId) { renderRepoViewShell(); return; }

  repoState.overviewLoading = true;
  repoState.overviewError = "";
  renderRepoViewShell();

  try {
    const qs = repoState.worktree ? `?worktree=${encodeURIComponent(repoState.worktree)}` : "";
    const ov = await api("GET", `${repoBaseApiUrl()}/overview${qs}`);
    if (token !== repoState._loadToken || projectId !== currentProject || repoId !== repoState.repoId)
      return;
    repoState.overview = ov;
    repoState.overviewLoading = false;

    const gitRepos = ov.git_repos || [];
    if (gitRepos.length) {
      if (!gitRepos.some(r => r.rel_path === repoState.selectedGitRepo)) {
        repoState.selectedGitRepo = gitRepos[0].rel_path;
      }
    } else {
      repoState.selectedGitRepo = "";
    }

    renderRepoViewShell();
    updateDocumentTitle();

    if (!ov.path_exists || ov.remote_only) return;

    // 按当前模式加载数据
    if (repoState.mode === "files") {
      await loadRepoDirectory("");
      if (keepExpanded) {
        const dirs = [...repoState.expandedDirs].sort((a, b) => a.length - b.length);
        for (const d of dirs) {
          await loadRepoDirectory(d);
        }
      }
      if (repoState.pendingInspectPath) {
        const inspectTarget = repoState.pendingInspectPath;
        const inspectRev = repoState.pendingInspectRev || "";
        repoState.pendingInspectPath = "";
        repoState.pendingInspectRev = "";
        try {
          const qsInspect = new URLSearchParams({ path: inspectTarget });
          if (repoState.worktree) qsInspect.set("worktree", repoState.worktree);
          if (inspectRev) qsInspect.set("revision", inspectRev);
          if (repoState.selectedGitRepo) qsInspect.set("git_repo", repoState.selectedGitRepo);
          const info = await api("GET", `${repoBaseApiUrl()}/inspect?${qsInspect.toString()}`);
          if (token !== repoState._loadToken) return;
          if (info.kind === "dir") {
            repoState.selectedFile = null;
            repoState.fileData = null;
            if (!inspectRev) await revealRepoFolderInTree(info.tree?.path || inspectTarget);
            renderRepoPreviewOnly();
          } else if (info.kind === "file") {
            await openRepoFile(info.file.path, {
              revealInTree: !inspectRev,
              revision: inspectRev,
              gitRepo: info.git_repo || repoState.selectedGitRepo,
              skipUrlSync: true,
              highlightLines: repoState.highlightLines,
            });
          }
        } catch (err) {
          repoState.selectedFile = inspectTarget;
          repoState.selectedFileRev = inspectRev;
          repoState.fileError = err?.detail || `找不到路径: ${inspectTarget}`;
          renderRepoPreviewOnly();
        }
      } else if (repoState.selectedFile) {
        await openRepoFile(repoState.selectedFile, {
          revealInTree: true,
          revision: repoState.selectedFileRev,
          gitRepo: repoState.selectedFileRevRepo,
          skipUrlSync: true,
          highlightLines: repoState.highlightLines,
        });
      } else if (ov.readme_path) {
        void loadRepoReadme(ov.readme_path);
      }
    } else if (repoState.mode === "changes") {
      await loadRepoStatus();
    } else if (repoState.mode === "graph") {
      await loadRepoGitLog(true);
    } else if (repoState.mode === "worktrees") {
      // overview 已包含完整 worktrees 数据
      renderRepoViewShell();
    }
  } catch (e) {
    if (token !== repoState._loadToken) return;
    repoState.overviewLoading = false;
    repoState.overviewError = "加载本地代码仓信息失败";
    renderRepoViewShell();
  }
}

async function setRepoBrowserMode(mode) {
  if (!["files", "changes", "graph", "worktrees"].includes(mode)) return;
  repoState.mode = mode;
  renderRepoViewShell();
  syncUrl();
  if (!repoState.overview?.path_exists) return;
  if (mode === "files") {
    if (!repoState.treeCache.has("")) await loadRepoDirectory("");
    if (repoState.selectedFile && !repoState.fileData) {
      await openRepoFile(repoState.selectedFile, { revealInTree: true, skipUrlSync: true });
    } else if (!repoState.selectedFile && repoState.overview?.readme_path && !repoState.readmeData) {
      void loadRepoReadme(repoState.overview.readme_path);
    }
  } else if (mode === "changes") {
    await loadRepoStatus();
  } else if (mode === "graph") {
    if (!repoState.graphLog) await loadRepoGitLog(true);
  }
}

async function selectRepoGitSubrepo(relPath) {
  closeRepoRemotesPopover("page");
  repoState.selectedGitRepo = relPath;
  repoState.statusData = null;
  repoState.selectedChange = null;
  repoState.changeDiffData = null;
  repoState.graphBranch = "";
  repoState.graphSearch = "";
  repoState.graphPathFilter = "";
  repoState.graphLog = null;
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  renderRepoViewShell();
  syncUrl();
  if (repoState.mode === "changes") await loadRepoStatus();
  else if (repoState.mode === "graph") await loadRepoGitLog(true);
}

async function switchRepoWorktree(wtPath, targetMode = null) {
  closeRepoRemotesPopover("page");
  const nextWt = wtPath === repoState.overview?.main_root ? "" : wtPath;
  repoState.worktree = nextWt;
  repoState.treeCache.clear();
  repoState.expandedDirs.clear();
  repoState.selectedFile = null;
  repoState.selectedFileRev = "";
  repoState.fileData = null;
  repoState.fileDiffData = null;
  repoState.readmeData = null;
  repoState.statusData = null;
  repoState.selectedChange = null;
  repoState.changeDiffData = null;
  repoState.graphBranch = "";
  repoState.graphSearch = "";
  repoState.graphPathFilter = "";
  repoState.graphLog = null;
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  if (targetMode) repoState.mode = targetMode;
  syncUrl();
  await loadRepoBrowserData();
}

/* ---- 目录树加载与搜索 ---- */
async function loadRepoDirectory(dirPath) {
  if (!repoState.repoId || !currentProject) return;
  repoState.loadingDirs.add(dirPath);
  if (repoState.mode === "files") renderRepoTreeOnly();
  try {
    const params = new URLSearchParams({
      path: dirPath,
      show_hidden: repoState.showHidden ? "1" : "0",
    });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const data = await api("GET", `${repoBaseApiUrl()}/tree?${params.toString()}`);
    repoState.treeCache.set(dirPath, data.entries || []);
  } catch (_) {
    /* api() 已弹 toast */
  } finally {
    repoState.loadingDirs.delete(dirPath);
    if (repoState.mode === "files") renderRepoTreeOnly();
  }
}

async function toggleRepoTreeDir(dirPath) {
  if (repoState.expandedDirs.has(dirPath)) {
    repoState.expandedDirs.delete(dirPath);
    renderRepoTreeOnly();
    return;
  }
  repoState.expandedDirs.add(dirPath);
  if (!repoState.treeCache.has(dirPath)) {
    await loadRepoDirectory(dirPath);
  } else {
    renderRepoTreeOnly();
  }
}

function collapseAllRepoDirs() {
  repoState.expandedDirs.clear();
  renderRepoTreeOnly();
}

async function toggleRepoShowHidden() {
  repoState.showHidden = !repoState.showHidden;
  localStorage.setItem(REPO_SHOW_HIDDEN_KEY, repoState.showHidden ? "1" : "0");
  repoState.treeCache.clear();
  await loadRepoDirectory("");
  for (const d of [...repoState.expandedDirs].sort((a, b) => a.length - b.length)) {
    await loadRepoDirectory(d);
  }
}

function toggleRepoHideIgnored() {
  repoState.hideIgnored = !repoState.hideIgnored;
  localStorage.setItem(REPO_HIDE_IGNORED_KEY, repoState.hideIgnored ? "1" : "0");
  renderRepoTreeOnly();
}

async function revealRepoPathInTree(relPath) {
  const parts = String(relPath || "").split("/").filter(Boolean);
  let acc = "";
  for (let i = 0; i < parts.length - 1; i += 1) {
    acc = acc ? `${acc}/${parts[i]}` : parts[i];
    repoState.expandedDirs.add(acc);
    if (!repoState.treeCache.has(acc)) {
      await loadRepoDirectory(acc);
    }
  }
  renderRepoTreeOnly();
  requestAnimationFrame(() => {
    const el = document.querySelector(`#repo-tree-scroll [data-tree-path="${CSS.escape(relPath)}"]`);
    if (el) revealWithinScrollBox(document.getElementById("repo-tree-scroll"), el);
  });
}

async function revealRepoFolderInTree(dirPath) {
  const parts = String(dirPath || "").split("/").filter(Boolean);
  let acc = "";
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part;
    repoState.expandedDirs.add(acc);
    if (!repoState.treeCache.has(acc)) {
      await loadRepoDirectory(acc);
    }
  }
  renderRepoTreeOnly();
  requestAnimationFrame(() => {
    const el = document.querySelector(`#repo-tree-scroll [data-tree-path="${CSS.escape(dirPath)}"]`);
    if (el) revealWithinScrollBox(document.getElementById("repo-tree-scroll"), el);
  });
}

function onRepoSearchInput(value) {
  repoState.searchQuery = value;
  clearTimeout(repoState._searchTimer);
  const trimmed = value.trim();
  if (!trimmed) {
    repoState.searchResults = null;
    repoState.searchLoading = false;
    renderRepoTreeOnly();
    return;
  }
  repoState.searchLoading = true;
  renderRepoTreeOnly();
  repoState._searchTimer = setTimeout(() => void runRepoSearch(trimmed), 220);
}

async function runRepoSearch(query) {
  const token = ++repoState._searchToken;
  try {
    const params = new URLSearchParams({
      q: query,
      show_hidden: repoState.showHidden ? "1" : "0",
      limit: "100",
    });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const data = await api("GET", `${repoBaseApiUrl()}/search?${params.toString()}`);
    if (token !== repoState._searchToken) return;
    repoState.searchResults = data;
  } catch (_) {
    if (token !== repoState._searchToken) return;
    repoState.searchResults = { query, results: [], truncated: false };
  } finally {
    if (token === repoState._searchToken) {
      repoState.searchLoading = false;
      renderRepoTreeOnly();
    }
  }
}

function clearRepoSearch() {
  repoState.searchQuery = "";
  repoState.searchResults = null;
  repoState.searchLoading = false;
  const input = document.getElementById("repo-tree-search");
  if (input) input.value = "";
  renderRepoTreeOnly();
}

/* ---- 文件预览与文件级 Diff / 历史 ---- */
async function loadRepoReadme(readmePath) {
  try {
    const params = new URLSearchParams({ path: readmePath });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const data = await api("GET", `${repoBaseApiUrl()}/file?${params.toString()}`);
    if (repoState.selectedFile) return;
    repoState.readmeData = data;
    if (repoState.mode === "files") renderRepoPreviewOnly();
  } catch (_) { /* 忽略 README 预读失败 */ }
}

async function openRepoFile(filePath, options = {}) {
  const token = ++repoState._fileToken;
  repoState.selectedFile = filePath;
  repoState.highlightLines = options.highlightLines ?? null;
  repoState.selectedFileRev = options.revision || "";
  repoState.selectedFileRevRepo = options.gitRepo ?? "";
  repoState.fileData = null;
  repoState.fileError = "";
  repoState.fileLoading = true;
  repoState.fileDiffData = null;
  repoState.fileViewMode = options.viewMode || "preview";

  if (repoState.mode !== "files") {
    repoState.mode = "files";
    renderRepoViewShell();
  } else {
    renderRepoTreeOnly();
    renderRepoPreviewOnly();
  }
  if (!options.skipUrlSync) syncUrl();
  updateDocumentTitle();

  if (options.revealInTree && !repoState.selectedFileRev) {
    void revealRepoPathInTree(filePath);
  }

  try {
    const params = new URLSearchParams({ path: filePath });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    if (repoState.selectedFileRev) {
      params.set("revision", repoState.selectedFileRev);
      if (repoState.selectedFileRevRepo) params.set("git_repo", repoState.selectedFileRevRepo);
    }
    if (options.full) params.set("full", "1");
    const data = await api("GET", `${repoBaseApiUrl()}/file?${params.toString()}`);
    if (token !== repoState._fileToken) return;
    repoState.fileData = data;
    repoState.fileLoading = false;
    // 默认:Markdown/SVG 预览,HTML 默认源码(可切换预览),普通代码走源码
    if (!options.viewMode) {
      repoState.fileViewMode = (data.kind === "markdown" || data.kind === "svg") ? "preview" : "raw";
    }
    renderRepoPreviewOnly();
  } catch (err) {
    if (token !== repoState._fileToken) return;
    repoState.fileLoading = false;
    repoState.fileError = err?.detail || "读取文件失败";
    renderRepoPreviewOnly();
  }
}

function openRepoFileAtRevision(rev) {
  if (!repoState.selectedFile) return;
  const cleaned = String(rev || "").trim();
  void openRepoFile(repoState.selectedFile, {
    revision: cleaned,
    gitRepo: repoState.selectedGitRepo,
    revealInTree: !cleaned,
    highlightLines: repoState.highlightLines,
  });
}

async function setRepoFileViewMode(mode, staged = null) {
  repoState.fileViewMode = mode;
  if (staged !== null) repoState.fileDiffStaged = staged;
  if (mode === "diff" && repoState.fileData?.git_status) {
    const st = repoState.fileData.git_status;
    if (staged === null) {
      repoState.fileDiffStaged = !st.unstaged && Boolean(st.staged);
    }
    await loadCurrentFileDiff();
    return;
  }
  renderRepoPreviewOnly();
}

async function loadCurrentFileDiff() {
  const file = repoState.fileData;
  if (!file || !file.git_status) return;
  const token = ++repoState._diffToken;
  repoState.fileDiffLoading = true;
  renderRepoPreviewOnly();
  try {
    const st = file.git_status;
    const params = new URLSearchParams({
      path: file.path,
      git_repo: file.git_repo || "",
      staged: repoState.fileDiffStaged ? "1" : "0",
      untracked: st.untracked ? "1" : "0",
    });
    if (st.orig_path) params.set("orig_path", st.orig_path);
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const diff = await api("GET", `${repoBaseApiUrl()}/git/diff?${params.toString()}`);
    if (token !== repoState._diffToken) return;
    repoState.fileDiffData = diff;
  } catch (_) {
    if (token !== repoState._diffToken) return;
    repoState.fileDiffData = null;
  } finally {
    if (token === repoState._diffToken) {
      repoState.fileDiffLoading = false;
      renderRepoPreviewOnly();
    }
  }
}

function toggleRepoCodeWrap() {
  repoState.codeWrap = !repoState.codeWrap;
  localStorage.setItem(REPO_CODE_WRAP_KEY, repoState.codeWrap ? "1" : "0");
  renderRepoPreviewOnly();
}

function setRepoDiffStyle(style) {
  repoState.diffStyle = style === "split" ? "split" : "inline";
  localStorage.setItem("mc.diffStyle", repoState.diffStyle);
  if (repoState.mode === "files") renderRepoPreviewOnly();
  else if (repoState.mode === "changes") renderRepoChangesDiffOnly();
  else if (repoState.mode === "graph") renderCommitDetailOnly();
}

async function openFileGitHistory(filePath, gitRepoRel) {
  repoState.selectedGitRepo = gitRepoRel || "";
  repoState.graphPathFilter = filePath;
  repoState.graphBranch = "";
  repoState.graphSearch = "";
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  repoState.mode = "graph";
  renderRepoViewShell();
  syncUrl();
  await loadRepoGitLog(true);
}

/* ---- Git 状态与变更 Diff 页 ---- */
async function loadRepoStatus() {
  const gitRepo = activeGitRepoObj();
  if (!gitRepo) {
    repoState.statusData = null;
    renderRepoViewShell();
    return;
  }
  const token = ++repoState._statusToken;
  repoState.statusLoading = true;
  renderRepoViewShell();
  try {
    const params = new URLSearchParams({ git_repo: gitRepo.rel_path });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const data = await api("GET", `${repoBaseApiUrl()}/git/status?${params.toString()}`);
    if (token !== repoState._statusToken) return;
    repoState.statusData = data;
    repoState.statusLoading = false;
    // 保留仍存在的选中变更,否则自动选中第一条
    const prev = repoState.selectedChange;
    const stillExists = prev && (data[prev.group] || []).find(item => item.path === prev.path);
    const first = (data.conflicted?.[0] && { ...data.conflicted[0], group: "conflicted" })
      || (data.unstaged?.[0] && { ...data.unstaged[0], group: "unstaged" })
      || (data.staged?.[0] && { ...data.staged[0], group: "staged" })
      || (data.untracked?.[0] && { ...data.untracked[0], group: "untracked" })
      || null;
    if (stillExists) {
      repoState.selectedChange = { ...stillExists, group: prev.group };
      renderRepoViewShell();
      await loadSelectedChangeDiff();
      return;
    }
    repoState.selectedChange = first;
    repoState.changeDiffData = null;
    if (first) {
      renderRepoViewShell();
      await loadSelectedChangeDiff();
      return;
    }
    renderRepoViewShell();
  } catch (_) {
    if (token !== repoState._statusToken) return;
    repoState.statusLoading = false;
    renderRepoViewShell();
  }
}

async function selectRepoChange(group, index) {
  const list = repoState.statusData?.[group] || [];
  const item = list[index];
  if (!item) return;
  repoState.selectedChange = { ...item, group };
  renderRepoViewShell();
  await loadSelectedChangeDiff();
}

async function loadSelectedChangeDiff() {
  const ch = repoState.selectedChange;
  const gitRepo = activeGitRepoObj();
  if (!ch || !gitRepo) return;
  const token = ++repoState._diffToken;
  repoState.changeDiffLoading = true;
  renderRepoChangesDiffOnly();
  try {
    const params = new URLSearchParams({
      path: ch.path,
      git_repo: gitRepo.rel_path,
      staged: ch.group === "staged" ? "1" : "0",
      untracked: ch.group === "untracked" ? "1" : "0",
    });
    if (ch.orig_path) params.set("orig_path", ch.orig_path);
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const diff = await api("GET", `${repoBaseApiUrl()}/git/diff?${params.toString()}`);
    if (token !== repoState._diffToken) return;
    repoState.changeDiffData = diff;
  } catch (_) {
    if (token !== repoState._diffToken) return;
    repoState.changeDiffData = null;
  } finally {
    if (token === repoState._diffToken) {
      repoState.changeDiffLoading = false;
      renderRepoChangesDiffOnly();
    }
  }
}

/* ---- Git Graph 页 ---- */
async function loadRepoGitLog(reset = true) {
  const gitRepo = activeGitRepoObj();
  if (!gitRepo) {
    repoState.graphLog = null;
    renderRepoViewShell();
    return;
  }
  const token = ++repoState._graphToken;
  const skip = reset ? 0 : (repoState.graphLog?.commits?.length || 0);
  if (reset) {
    repoState.graphLoading = true;
    repoState.graphLog = null;
    renderRepoViewShell();
  } else {
    repoState.graphLoadingMore = true;
    renderRepoGraphOnly();
  }
  try {
    const params = new URLSearchParams({
      git_repo: gitRepo.rel_path,
      limit: "100",
      skip: String(skip),
    });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    if (repoState.graphBranch) params.set("branch", repoState.graphBranch);
    if (repoState.graphSearch.trim()) params.set("search", repoState.graphSearch.trim());
    if (repoState.graphPathFilter) params.set("path", repoState.graphPathFilter);
    const data = await api("GET", `${repoBaseApiUrl()}/git/log?${params.toString()}`);
    if (token !== repoState._graphToken) return;
    if (reset || !repoState.graphLog) {
      repoState.graphLog = data;
    } else {
      repoState.graphLog = {
        ...data,
        commits: [...repoState.graphLog.commits, ...(data.commits || [])],
      };
    }
  } catch (_) {
    /* api() 已提示 */
  } finally {
    if (token === repoState._graphToken) {
      repoState.graphLoading = false;
      repoState.graphLoadingMore = false;
      renderRepoViewShell();
    }
  }
}

function setGraphBranchFilter(branch) {
  repoState.graphBranch = branch;
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  void loadRepoGitLog(true);
}

function onGraphSearchInput(value) {
  repoState.graphSearch = value;
  clearTimeout(repoState._graphSearchTimer);
  repoState._graphSearchTimer = setTimeout(() => void loadRepoGitLog(true), 280);
}

function clearGraphPathFilter() {
  repoState.graphPathFilter = "";
  void loadRepoGitLog(true);
}

async function selectGraphCommit(sha) {
  if (!sha) return;
  if (sha === "__UNCOMMITTED__") {
    await setRepoBrowserMode("changes");
    return;
  }
  const gitRepo = activeGitRepoObj();
  if (!gitRepo) return;
  repoState.selectedCommitSha = sha;
  repoState.commitDetail = null;
  repoState.commitDetailLoading = true;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  renderRepoGraphOnly();
  renderCommitDetailOnly();

  // 把目标行滚入视野(例如点击父提交链接时)
  requestAnimationFrame(() => {
    const row = document.querySelector(`.gg-row[data-sha="${CSS.escape(sha)}"]`);
    if (row) revealWithinScrollBox(document.getElementById("gg-scroll"), row);
  });

  const token = ++repoState._commitToken;
  try {
    const params = new URLSearchParams({ sha, git_repo: gitRepo.rel_path });
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const detail = await api("GET", `${repoBaseApiUrl()}/git/commit?${params.toString()}`);
    if (token !== repoState._commitToken) return;
    repoState.commitDetail = detail;
    repoState.commitDetailLoading = false;
    if (detail.files?.length) {
      repoState.selectedCommitFile = detail.files[0];
      renderCommitDetailOnly();
      await loadCommitFileDiff();
      return;
    }
    renderCommitDetailOnly();
  } catch (_) {
    if (token !== repoState._commitToken) return;
    repoState.commitDetailLoading = false;
    renderCommitDetailOnly();
  }
}

function closeCommitDetail() {
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  repoState.selectedCommitFile = null;
  repoState.commitFileDiff = null;
  renderRepoGraphOnly();
  renderCommitDetailOnly();
}

async function selectCommitChangedFile(index) {
  const file = repoState.commitDetail?.files?.[index];
  if (!file) return;
  repoState.selectedCommitFile = file;
  renderCommitDetailOnly();
  await loadCommitFileDiff();
}

async function loadCommitFileDiff() {
  const detail = repoState.commitDetail;
  const file = repoState.selectedCommitFile;
  const gitRepo = activeGitRepoObj();
  if (!detail || !file || !gitRepo) return;
  const token = ++repoState._diffToken;
  repoState.commitFileDiffLoading = true;
  renderCommitDetailOnly();
  try {
    const params = new URLSearchParams({
      path: file.path,
      git_repo: gitRepo.rel_path,
      commit: detail.hash,
    });
    if (file.orig_path) params.set("orig_path", file.orig_path);
    if (repoState.worktree) params.set("worktree", repoState.worktree);
    const diff = await api("GET", `${repoBaseApiUrl()}/git/diff?${params.toString()}`);
    if (token !== repoState._diffToken) return;
    repoState.commitFileDiff = diff;
  } catch (_) {
    if (token !== repoState._diffToken) return;
    repoState.commitFileDiff = null;
  } finally {
    if (token === repoState._diffToken) {
      repoState.commitFileDiffLoading = false;
      renderCommitDetailOnly();
    }
  }
}

/* ---- 拖拽调整列宽与提交详情高度 ---- */
function startRepoTreeResize(event) {
  if (event.button !== 0) return;
  event.preventDefault();
  const pane = document.getElementById("repo-tree-pane");
  if (!pane) return;
  const startX = event.clientX;
  const startWidth = pane.getBoundingClientRect().width;
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
  const move = ev => {
    repoState.treeWidth = Math.max(190, Math.min(startWidth + ev.clientX - startX, 560));
    pane.style.width = `${repoState.treeWidth}px`;
  };
  const stop = () => {
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    localStorage.setItem(REPO_TREE_WIDTH_KEY, String(Math.round(repoState.treeWidth)));
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", stop);
    window.removeEventListener("pointercancel", stop);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", stop);
  window.addEventListener("pointercancel", stop);
}

function resetRepoTreeWidth() {
  repoState.treeWidth = 276;
  localStorage.removeItem(REPO_TREE_WIDTH_KEY);
  const pane = document.getElementById("repo-tree-pane");
  if (pane) pane.style.width = `${repoState.treeWidth}px`;
}

function startCommitDetailResize(event) {
  if (event.button !== 0) return;
  event.preventDefault();
  const panel = document.getElementById("gg-commit-detail");
  if (!panel) return;
  const startY = event.clientY;
  const startHeight = panel.getBoundingClientRect().height;
  document.body.style.cursor = "ns-resize";
  document.body.style.userSelect = "none";
  const move = ev => {
    repoState.commitDetailHeight = Math.max(180, Math.min(startHeight + (startY - ev.clientY), 680));
    panel.style.height = `${repoState.commitDetailHeight}px`;
  };
  const stop = () => {
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    localStorage.setItem(REPO_DETAIL_HEIGHT_KEY, String(Math.round(repoState.commitDetailHeight)));
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", stop);
    window.removeEventListener("pointercancel", stop);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", stop);
  window.addEventListener("pointercancel", stop);
}

async function copyRepoText(text, label = "内容") {
  const ok = await copyTextToClipboard(text);
  toast(ok ? `已复制${label}` : "复制失败", ok ? "success" : "error", 2000);
}

/* ---- 视图渲染 ---- */
function renderRepoViewShell() {
  const root = document.getElementById("repo-view");
  if (!root) return;
  const project = projObj();
  const resource = (project?.repos || []).find(r => r.id === repoState.repoId);
  if (!resource) {
    root.innerHTML = `<div class="repo-empty-page">
      <div class="empty">当前项目尚未添加本地代码仓。</div>
      <button class="action" type="button" onclick="quickAddResource()">＋ 添加本地代码仓</button>
    </div>`;
    return;
  }

  const ov = repoState.overview;
  if (repoState.overviewLoading && !ov) {
    root.innerHTML = `${repoTopbarHtml(resource, null)}
      <div class="viewer-loading" role="status" aria-label="正在加载代码仓"><i></i></div>`;
    return;
  }

  if (ov?.remote_only) {
    closeRepoRemotesPopover("page");
    root.innerHTML = `${repoTopbarHtml(resource, ov)}
      <div class="repo-empty-page">
        <h3>${esc(resource.name || resource.id)}</h3>
        <p class="muted">该代码仓只配置了远程地址，没有绑定本地目录，无法直接阅览本地文件。</p>
        ${resource.remote ? `<p><code>${esc(resource.remote)}</code></p>` : ""}
        <button class="ghost" type="button" onclick="gotoProjSection('res-table')">前往本地代码仓管理</button>
      </div>`;
    return;
  }

  if (ov && !ov.path_exists) {
    closeRepoRemotesPopover("page");
    root.innerHTML = `${repoTopbarHtml(resource, ov)}
      <div class="repo-empty-page">
        <h3>本地目录不存在</h3>
        <p class="muted">配置的路径 <code>${esc(resource.path)}</code> 当前在磁盘上不存在或已被移动。</p>
        <button class="ghost" type="button" onclick="gotoProjSection('res-table')">前往本地代码仓管理</button>
      </div>`;
    return;
  }

  if (repoState.overviewError && !ov) {
    closeRepoRemotesPopover("page");
    root.innerHTML = `${repoTopbarHtml(resource, null)}
      <div class="repo-empty-page">
        <p class="muted">${esc(repoState.overviewError)}</p>
        <button class="ghost" type="button" onclick="refreshRepoBrowser()">重试</button>
      </div>`;
    return;
  }

  let bodyHtml = "";
  if (repoState.mode === "files") {
    bodyHtml = `<div class="repo-split">
      <aside class="repo-tree-pane" id="repo-tree-pane" style="width:${repoState.treeWidth}px">
        <div class="repo-tree-tools">
          <div class="repo-search-box">
            <input type="text" id="repo-tree-search" value="${esc(repoState.searchQuery)}"
              placeholder="搜索文件名或路径…" oninput="onRepoSearchInput(this.value)">
            ${repoState.searchQuery ? `<button type="button" class="repo-search-clear" title="清除搜索"
              onclick="clearRepoSearch()">×</button>` : ""}
          </div>
          <div class="repo-tree-actions">
            <button type="button" class="ghost compact ${repoState.showHidden ? "active" : ""}"
              title="显示/隐藏点文件(.env, .github 等)" onclick="toggleRepoShowHidden()">.*</button>
            <button type="button" class="ghost compact ${repoState.hideIgnored ? "active" : ""}"
              title="隐藏/显示 .gitignore 忽略项" onclick="toggleRepoHideIgnored()">过滤忽略</button>
            <button type="button" class="ghost compact" title="折叠全部目录"
              onclick="collapseAllRepoDirs()">收起</button>
          </div>
        </div>
        ${repoSubreposStripHtml(ov)}
        <div class="repo-tree-scroll" id="repo-tree-scroll">${repoTreeContentHtml()}</div>
      </aside>
      <div class="repo-resizer" onpointerdown="startRepoTreeResize(event)"
        ondblclick="resetRepoTreeWidth()" title="拖动调整目录树宽度，双击恢复默认"></div>
      <section class="repo-preview-pane" id="repo-preview-pane">${repoPreviewContentHtml()}</section>
    </div>`;
  } else if (repoState.mode === "changes") {
    bodyHtml = repoChangesPageHtml();
  } else if (repoState.mode === "graph") {
    bodyHtml = repoGraphPageHtml();
  } else if (repoState.mode === "worktrees") {
    bodyHtml = repoWorktreesPageHtml();
  }

  root.innerHTML = `${repoTopbarHtml(resource, ov)}<div class="repo-body">${bodyHtml}</div>`;
  if (ov && !(ov.git_repos || []).length) closeRepoRemotesPopover("page");
  _syncRepoRemotesTriggerState();
  if (repoState.mode === "files") {
    postProcessRepoPreview();
  }
}

function repoTopbarHtml(resource, ov) {
  const gitRepos = ov?.git_repos || [];
  const activeGit = activeGitRepoObj();
  const totalChanges = gitRepos.reduce((sum, r) => sum + (r.status_counts?.total || 0), 0);
  const totalWorktrees = (ov?.worktrees || []).length;
  const activeChanges = activeGit?.status_counts?.total || 0;
  const showSubrepoPicker = gitRepos.length > 1;
  const browsePath = ov?.browse_root || resource.path || resource.remote || "";

  let branchBadge = "";
  if (activeGit) {
    const brName = activeGit.branch || (activeGit.detached ? `HEAD@${activeGit.head_short}` : "(空仓库)");
    const ab = (activeGit.ahead || activeGit.behind)
      ? `<span class="repo-ab">${activeGit.ahead ? `↑${activeGit.ahead}` : ""}${activeGit.behind ? ` ↓${activeGit.behind}` : ""}</span>`
      : "";
    branchBadge = `<span class="repo-branch-pill" title="${esc(activeGit.upstream ? `追踪 ${activeGit.upstream}` : "当前分支")}">
      ${GIT_ICON_SVG} <b>${esc(brName)}</b>${ab}</span>`;
  }

  const wtBanner = ov?.is_worktree_view
    ? `<div class="repo-wt-banner">
        <span class="repo-wt-info">
          <span>正在浏览 Worktree：<b>${esc(ov.active_worktree?.branch || ov.active_worktree?.name || "")}</b></span>
          <code title="${esc(ov.browse_root)}">${esc(ov.browse_root)}</code>
        </span>
        <button class="ghost compact" type="button" data-path="${esc(ov.main_root || "")}"
          onclick="switchRepoWorktree(this.dataset.path)">返回主路径</button>
      </div>` : "";

  const subrepoSelect = showSubrepoPicker
    ? `<select class="repo-subrepo-sel" title="切换子目录 Git 仓库"
         onchange="selectRepoGitSubrepo(this.value)">
         ${gitRepos.map(r => `<option value="${esc(r.rel_path)}" ${r.rel_path === activeGit?.rel_path ? "selected" : ""}>${esc(repoGitRepoLabel(r))}</option>`).join("")}
       </select>` : "";

  const modeDisabled = !ov?.path_exists || ov?.remote_only;
  const noGit = !gitRepos.length;
  const activeRemotes = activeGit?.remotes || [];
  const remoteCount = activeRemotes.length;
  const remoteNames = activeRemotes.map(r => r.name).join(", ");
  const remotesActive = repoRemotesPop.open && repoRemotesPop.source === "page";
  const remotesBusy = repoState.gitFetching
    || (repoRemotesPop.source === "page" && repoRemotesPop.fetchingRemote !== null);

  return `<div class="repo-topbar">
    <div class="repo-topbar-main">
      <div class="repo-title-group">
        <span class="repo-title-icon">${gitRepos.length ? GIT_ICON_SVG : repoIcon(resource)}</span>
        <strong class="repo-title-name" title="${esc(resource.name || resource.id)}">${esc(resource.name || resource.id)}</strong>
        ${browsePath ? `<button type="button" class="repo-path-chip" title="点击复制路径：${esc(browsePath)}"
          data-copy="${esc(browsePath)}" onclick="copyRepoText(this.dataset.copy, '路径')">${esc(browsePath)}</button>` : ""}
        ${branchBadge}
        ${subrepoSelect}
      </div>
      <div class="repo-topbar-controls">
        <div class="repo-mode-tabs" role="tablist" aria-label="代码仓视图">
          <button type="button" role="tab" class="${repoState.mode === "files" ? "active" : ""}"
            ${modeDisabled ? "disabled" : ""} onclick="setRepoBrowserMode('files')">文件</button>
          <button type="button" role="tab" class="${repoState.mode === "changes" ? "active" : ""}"
            ${modeDisabled || noGit ? "disabled" : ""} onclick="setRepoBrowserMode('changes')">
            变更${(showSubrepoPicker ? totalChanges : activeChanges) ? `<span class="repo-tab-badge">${showSubrepoPicker ? totalChanges : activeChanges}</span>` : ""}
          </button>
          <button type="button" role="tab" class="${repoState.mode === "graph" ? "active" : ""}"
            ${modeDisabled || noGit ? "disabled" : ""} onclick="setRepoBrowserMode('graph')">Git 记录</button>
          <button type="button" role="tab" class="${repoState.mode === "worktrees" ? "active" : ""}"
            ${modeDisabled || noGit ? "disabled" : ""} onclick="setRepoBrowserMode('worktrees')">
            Worktree${totalWorktrees ? `<span class="repo-tab-badge">${totalWorktrees}</span>` : ""}
          </button>
        </div>
        ${!noGit ? `<button id="repo-remotes-btn"
          class="ghost compact repo-remotes-btn${remotesActive ? " active" : ""}" type="button"
          aria-haspopup="dialog" aria-controls="repo-remotes-pop"
          aria-expanded="${remotesActive ? "true" : "false"}"
          title="${remoteCount ? `查看远程仓库并执行 git fetch（${esc(remoteNames)}）` : "查看远程仓库"}"
          ${modeDisabled ? "disabled" : ""}
          onclick="event.stopPropagation();toggleRepoRemotesPopover('page')">${_repoRemotesTriggerLabel(remoteCount, remotesBusy)}</button>` : ""}
        <button class="ghost compact" type="button" title="刷新代码仓与 Git 状态"
          onclick="refreshRepoBrowser()">↻ 刷新</button>
        <button class="ghost compact" type="button" title="管理项目代码仓"
          onclick="gotoProjSection('res-table')">⚙</button>
      </div>
    </div>
    ${wtBanner}
  </div>`;
}

/* ---- 子目录 Git 仓库识别条 ---- */
function repoSubreposStripHtml(ov) {
  const repos = ov?.git_repos || [];
  const subrepos = repos.filter(r => r.rel_path);
  if (!subrepos.length) return "";
  const active = activeGitRepoObj();
  return `<details class="repo-subrepos-box" open>
    <summary><span>${GIT_ICON_SVG} 已识别 Git 仓库</span><span class="count">${repos.length}</span></summary>
    <div class="repo-subrepos-list">
      ${repos.map(r => {
        const selected = active && r.rel_path === active.rel_path;
        const br = r.branch || (r.detached ? `@${r.head_short}` : "(空)");
        const cnt = r.status_counts?.total || 0;
        const label = r.rel_path || `${r.name} (根)`;
        return `<div class="repo-subrepo-item ${selected ? "selected" : ""}" title="${esc(r.abs_path)}">
          <button type="button" class="repo-subrepo-jump" data-rel="${esc(r.rel_path)}"
            onclick="jumpToSubrepo(this.dataset.rel)">
            <span class="repo-subrepo-path">${esc(label)}</span>
            <span class="repo-subrepo-branch">${esc(br)}</span>
            ${cnt ? `<span class="repo-dirty-pill">${cnt}</span>` : ""}
          </button>
          <button type="button" class="repo-subrepo-graph" title="查看该仓库 Git 记录"
            data-rel="${esc(r.rel_path)}" onclick="openSubrepoGraph(this.dataset.rel)">图</button>
        </div>`;
      }).join("")}
    </div>
  </details>`;
}

async function jumpToSubrepo(relPath) {
  await selectRepoGitSubrepo(relPath);
  if (relPath) await revealRepoFolderInTree(relPath);
}

async function openSubrepoGraph(relPath) {
  repoState.selectedGitRepo = relPath;
  repoState.graphBranch = "";
  repoState.graphSearch = "";
  repoState.graphPathFilter = "";
  repoState.graphLog = null;
  repoState.selectedCommitSha = null;
  repoState.commitDetail = null;
  await setRepoBrowserMode("graph");
}

/* ---- 目录树渲染 ---- */
function renderRepoTreeOnly() {
  const box = document.getElementById("repo-tree-scroll");
  if (!box) return;
  const scrollTop = box.scrollTop;
  box.innerHTML = repoTreeContentHtml();
  box.scrollTop = scrollTop;
}

function repoTreeContentHtml() {
  if (repoState.searchQuery.trim()) {
    if (repoState.searchLoading) return `<div class="muted repo-tree-hint">正在搜索…</div>`;
    const list = repoState.searchResults?.results || [];
    if (!list.length) return `<div class="muted repo-tree-hint">没有匹配的文件或目录</div>`;
    const rows = list.map(item => {
      const selected = item.kind === "file" && item.path === repoState.selectedFile && !repoState.selectedFileRev;
      const parent = item.path.includes("/") ? item.path.slice(0, item.path.lastIndexOf("/")) : "";
      if (item.kind === "dir") {
        return `<div class="rt-row" data-path="${esc(item.path)}"
          onclick="clearRepoSearch();revealRepoFolderInTree(this.dataset.path)">
          <span class="rt-icon">📁</span>
          <span class="rt-name">${esc(item.name)}</span>
          ${parent ? `<span class="rt-sub">${esc(parent)}</span>` : ""}</div>`;
      }
      return `<div class="rt-row ${selected ? "selected" : ""}" data-path="${esc(item.path)}"
        onclick="openRepoFile(this.dataset.path, { revealInTree: true })">
        <span class="rt-icon">${repoFileIcon(item)}</span>
        <span class="rt-name">${esc(item.name)}</span>
        ${parent ? `<span class="rt-sub">${esc(parent)}</span>` : ""}</div>`;
    }).join("");
    const trunc = repoState.searchResults?.truncated
      ? `<div class="muted repo-tree-hint">仅显示前 ${list.length} 条匹配，请输入更精确关键词</div>` : "";
    return rows + trunc;
  }

  if (repoState.loadingDirs.has("") && !repoState.treeCache.has("")) {
    return `<div class="muted repo-tree-hint">正在读取目录树…</div>`;
  }
  const rootEntries = repoState.treeCache.get("");
  if (!rootEntries) return `<div class="muted repo-tree-hint">正在准备目录…</div>`;
  if (!rootEntries.length) return `<div class="muted repo-tree-hint">目录为空</div>`;

  const rows = [];
  const walk = (dirPath, depth) => {
    const entries = repoState.treeCache.get(dirPath) || [];
    for (const entry of entries) {
      if (repoState.hideIgnored && entry.ignored) continue;
      const pad = 10 + depth * 14;
      if (entry.kind === "dir") {
        const expanded = repoState.expandedDirs.has(entry.path);
        const loading = repoState.loadingDirs.has(entry.path);
        const dirSt = entry.dir_status ? gitStatusMeta(entry.dir_status) : null;
        const gitBadge = entry.git_repo && entry.git_repo_info
          ? `<span class="rt-git-badge" title="子目录 Git 仓库（点击查看其 Git 记录）"
               data-rel="${esc(entry.path)}"
               onclick="event.stopPropagation();openSubrepoGraph(this.dataset.rel)">${esc(entry.git_repo_info.branch || "git")}${entry.git_repo_info.dirty ? "•" : ""}</span>`
          : "";
        rows.push(`<div class="rt-row rt-dir${entry.ignored ? " ignored" : ""}${dirSt ? ` ${dirSt.cls}` : ""}"
          style="padding-left:${pad}px" data-tree-path="${esc(entry.path)}"
          onclick="toggleRepoTreeDir(this.dataset.treePath)" title="${esc(entry.path)}">
          <span class="rt-caret">${expanded ? "▾" : "▸"}</span>
          <span class="rt-icon">${repoFileIcon(entry)}</span>
          <span class="rt-name">${esc(entry.name)}</span>
          ${gitBadge}
          ${dirSt ? `<span class="rt-dir-dot ${dirSt.cls}" title="包含未提交变更 (${dirSt.title})"></span>` : ""}
        </div>`);
        if (expanded) {
          if (loading && !repoState.treeCache.has(entry.path)) {
            rows.push(`<div class="muted rt-loading" style="padding-left:${pad + 20}px">加载中…</div>`);
          } else {
            const children = repoState.treeCache.get(entry.path) || [];
            if (!children.length) {
              rows.push(`<div class="muted rt-loading" style="padding-left:${pad + 20}px">(空目录)</div>`);
            } else {
              walk(entry.path, depth + 1);
            }
          }
        }
      } else {
        const selected = entry.path === repoState.selectedFile && !repoState.selectedFileRev;
        const st = entry.git_status ? gitStatusMeta(entry.git_status) : null;
        rows.push(`<div class="rt-row rt-file${selected ? " selected" : ""}${entry.ignored ? " ignored" : ""}${st ? ` ${st.cls}` : ""}"
          style="padding-left:${pad + 15}px" data-tree-path="${esc(entry.path)}"
          onclick="openRepoFile(this.dataset.treePath)" title="${esc(entry.path)}">
          <span class="rt-icon">${repoFileIcon(entry)}</span>
          <span class="rt-name">${esc(entry.name)}</span>
          ${st ? `<span class="rt-status ${st.cls}" title="${esc(st.title)}">${esc(st.label)}</span>` : ""}
        </div>`);
      }
    }
  };
  walk("", 0);
  return rows.join("") || `<div class="muted repo-tree-hint">当前过滤条件下无可见文件</div>`;
}

/* ---- 文件预览主区 ---- */
function renderRepoPreviewOnly() {
  const pane = document.getElementById("repo-preview-pane");
  if (!pane) return;
  pane.innerHTML = repoPreviewContentHtml();
  postProcessRepoPreview();
}

function postProcessRepoPreview(container = document.getElementById("repo-preview-pane")) {
  if (!container) return;
  if (typeof renderMarkdownDiagrams === "function") {
    void renderMarkdownDiagrams(container);
  }
  const hlLine = container.querySelector(".text-line.line-hl");
  if (hlLine) {
    const surface = hlLine.closest(".repo-file-surface");
    if (surface) requestAnimationFrame(() => revealWithinScrollBox(surface, hlLine));
  }
}

function repoLandingHtml() {
  const ov = repoState.overview;
  const gitRepos = ov?.git_repos || [];
  const totalChanges = gitRepos.reduce((sum, r) => sum + (r.status_counts?.total || 0), 0);
  const totalWts = (ov?.worktrees || []).length;
  const summaryCards = `<div class="repo-landing-cards">
    <div class="repo-stat-card">
      <small>检测到的 Git 仓库</small>
      <strong>${gitRepos.length}</strong>
      <span>${gitRepos.length > 1 ? "含子目录仓库" : gitRepos.length === 1 ? (gitRepos[0].branch || "Git 仓") : "普通目录"}</span>
    </div>
    <div class="repo-stat-card ${totalChanges ? "clickable" : ""}" ${totalChanges ? `onclick="setRepoBrowserMode('changes')"` : ""}>
      <small>工作区变更</small>
      <strong>${totalChanges}</strong>
      <span>${totalChanges ? "点击查看差异 →" : "工作区干净"}</span>
    </div>
    <div class="repo-stat-card ${gitRepos.length ? "clickable" : ""}" ${gitRepos.length ? `onclick="setRepoBrowserMode('graph')"` : ""}>
      <small>Git 提交记录</small>
      <strong>${gitRepos.length ? "Git Graph" : "—"}</strong>
      <span>${gitRepos.length ? "查看分支提交图 →" : "无 Git 记录"}</span>
    </div>
    <div class="repo-stat-card ${totalWts ? "clickable" : ""}" ${totalWts ? `onclick="setRepoBrowserMode('worktrees')"` : ""}>
      <small>Git Worktree</small>
      <strong>${totalWts}</strong>
      <span>${totalWts ? "列出并切换 Worktree →" : "无 Worktree"}</span>
    </div>
  </div>`;

  let readmeHtml = "";
  if (repoState.readmeData && repoState.readmeData.content) {
    const rd = repoState.readmeData;
    const body = rd.kind === "markdown"
      ? `<article class="markdown-body repo-markdown">${markdownPreviewHtml(rd.content, {
          imageResolver: src => {
            const resolved = resolveRepoRelativePath(rd.path, src);
            return resolved ? repoRawFileUrl(resolved, { inline: true }) : null;
          },
        })}</article>`
      : highlightedCodeLinesHtml(rd.content, rd.language, { wrap: repoState.codeWrap });
    readmeHtml = `<div class="repo-readme-card">
      <div class="repo-readme-head">
        <span>📝 ${esc(rd.path)}</span>
        <button type="button" class="ghost compact" data-path="${esc(rd.path)}"
          onclick="openRepoFile(this.dataset.path)">在预览器打开</button>
      </div>
      <div class="repo-readme-body">${body}</div>
    </div>`;
  } else {
    readmeHtml = `<div class="empty" style="margin-top:24px">从左侧目录树选择文件以预览内容。</div>`;
  }

  return `<div class="repo-landing">${summaryCards}${readmeHtml}</div>`;
}

function repoPreviewContentHtml() {
  if (!repoState.selectedFile) return repoLandingHtml();
  if (repoState.fileLoading) {
    return `<div class="repo-file-head"><strong>${esc(repoState.selectedFile)}</strong></div>
      <div class="viewer-loading" role="status" aria-label="正在读取文件"><i></i></div>`;
  }
  if (repoState.fileError || !repoState.fileData) {
    const errText = repoState.fileError || "无法预览该文件";
    const hasGit = Boolean(repoState.overview?.git_repos?.length);
    const hasRemotes = Boolean(activeGitRepoObj()?.remotes?.length);
    return `<div class="repo-file-head"><strong>${esc(repoState.selectedFile)}</strong></div>
      <div class="repo-empty-page">
        <div class="repo-drawer-error-box">
          <div class="repo-drawer-error-text">${esc(errText)}</div>
          <button type="button" class="ghost compact" data-copy="${esc(errText)}"
            onclick="copyRepoText(this.dataset.copy, '错误信息')">复制错误</button>
        </div>
        ${hasGit ? `<div class="repo-drawer-rev-try">
          <label class="muted" for="repo-file-rev-input">按其他分支 / 标签 / 提交预览该路径：</label>
          <div class="repo-drawer-rev-row">
            <input type="text" id="repo-file-rev-input" value="${esc(repoState.selectedFileRev || "")}"
              placeholder="例如 origin/release_v0.1.14 或 commit SHA"
              onkeydown="if(event.key==='Enter'&&!imeComposing(event))openRepoFileAtRevision(this.value)">
            <button type="button" class="action compact"
              onclick="openRepoFileAtRevision(document.getElementById('repo-file-rev-input').value)">查看</button>
            ${hasRemotes ? `<button type="button" class="ghost compact repo-fetch-btn"
              data-idle-label="↓ Fetch 后重试" data-base-disabled="0"
              title="执行 git fetch 拉取远程分支与提交后再预览"
              ${repoState.gitFetching ? "disabled" : ""}
              onclick="fetchRepoGit({ useRevInput: true })">${repoState.gitFetching ? "拉取中…" : "↓ Fetch 后重试"}</button>` : ""}
          </div>
        </div>` : ""}
      </div>`;
  }

  const f = repoState.fileData;
  const parts = f.path.split("/");
  let acc = "";
  const crumbs = parts.map((seg, idx) => {
    acc = acc ? `${acc}/${seg}` : seg;
    const isLast = idx === parts.length - 1;
    if (isLast) return `<span class="repo-crumb current">${esc(seg)}</span>`;
    return `<button type="button" class="repo-crumb" data-dir="${esc(acc)}"
      onclick="revealRepoFolderInTree(this.dataset.dir)">${esc(seg)}</button><span class="repo-crumb-sep">/</span>`;
  }).join("");

  const st = f.git_status;
  const stMeta = st ? gitStatusMeta(st.status) : null;
  const canPreview = f.kind === "markdown" || f.kind === "html" || f.kind === "svg";
  const hasDiff = Boolean(st && st.has_diff && !f.revision);
  const canHistory = f.git_repo !== null && f.git_repo !== undefined && !f.revision;

  const worktreeFilePath = f.revision && f.git_repo ? `${f.git_repo}/${f.path}` : f.path;
  const revLabel = f.revision && /^[0-9a-f]{40}$/i.test(f.revision) ? f.revision.slice(0, 10) : f.revision;
  const revBanner = f.revision
    ? `<div class="repo-rev-banner">
        <span>正在预览 Git 版本 <code>${esc(revLabel)}</code> 中的文件快照</span>
        <button type="button" class="ghost compact" data-path="${esc(worktreeFilePath)}"
          onclick="openRepoFile(this.dataset.path, { revealInTree: true })">返回当前工作区文件</button>
      </div>` : "";

  const truncBanner = f.truncated
    ? `<div class="repo-trunc-banner">
        <span>文件较大（总计 ${esc(formatBytes(f.size))}），当前仅展示前部分内容。</span>
        <button type="button" class="ghost compact" data-path="${esc(f.path)}"
          data-rev="${esc(f.revision || "")}" data-repo="${esc(f.git_repo || "")}"
          onclick="openRepoFile(this.dataset.path, { full: true, revision: this.dataset.rev, gitRepo: this.dataset.repo })">加载更多（上限 5 MB）</button>
      </div>` : "";

  const rawUrl = repoRawFileUrl(f.path, { inline: false, revision: f.revision, gitRepo: f.git_repo || "" });
  const inlineUrl = repoRawFileUrl(f.path, { inline: true, revision: f.revision, gitRepo: f.git_repo || "" });
  const shareUrl = buildRepoResourceUrl(currentProject, repoState.repoId, f.path, {
    worktree: repoState.worktree, rev: f.revision || "", lines: repoState.highlightLines,
  });

  const headHtml = `<div class="repo-file-head">
    <div class="repo-file-crumbs">${crumbs}</div>
    <button type="button" class="ghost compact" title="复制相对路径"
      data-copy="${esc(f.path)}" onclick="copyRepoText(this.dataset.copy, '文件路径')">复制路径</button>
    <button type="button" class="ghost compact" title="复制站内可点击预览链接"
      data-copy="${esc(shareUrl)}" onclick="copyRepoText(this.dataset.copy, '预览链接')">复制链接</button>
    ${stMeta ? `<span class="repo-st-pill ${stMeta.cls}" title="${esc(stMeta.title)}">${esc(stMeta.title)} (${esc(stMeta.label)})</span>` : ""}
    <span class="muted repo-file-meta">${esc(formatBytes(f.size))}${f.lines ? ` · ${f.lines} 行` : ""}${f.language ? ` · ${esc(f.language)}` : ""}</span>
    <span class="guideline-toolbar-spacer"></span>
    ${canPreview ? `<div class="guideline-view-toggle">
      <button type="button" class="ghost compact ${repoState.fileViewMode === "preview" ? "active" : ""}"
        onclick="setRepoFileViewMode('preview')">预览</button>
      <button type="button" class="ghost compact ${repoState.fileViewMode === "raw" ? "active" : ""}"
        onclick="setRepoFileViewMode('raw')">源码</button>
    </div>` : ""}
    ${hasDiff ? `<button type="button" class="ghost compact ${repoState.fileViewMode === "diff" ? "active" : ""}"
      onclick="setRepoFileViewMode(repoState.fileViewMode === 'diff' ? '${canPreview ? "preview" : "raw"}' : 'diff')">Diff</button>` : ""}
    ${canHistory ? `<button type="button" class="ghost compact" data-path="${esc(f.path)}" data-repo="${esc(f.git_repo || "")}"
      onclick="openFileGitHistory(this.dataset.path, this.dataset.repo)">文件历史</button>` : ""}
    ${(f.kind === "text" || repoState.fileViewMode === "raw") ? `<button type="button" class="ghost compact ${repoState.codeWrap ? "active" : ""}"
      onclick="toggleRepoCodeWrap()">换行</button>` : ""}
    <a class="ghost compact repo-download-btn" href="${esc(rawUrl)}" download>下载</a>
  </div>${revBanner}${truncBanner}`;

  let contentHtml = "";
  if (repoState.fileViewMode === "diff" && hasDiff) {
    const bothStagedAndUnstaged = Boolean(st.staged && st.unstaged);
    const diffBar = `<div class="repo-diff-toolbar">
      ${bothStagedAndUnstaged ? `<div class="guideline-view-toggle">
        <button type="button" class="ghost compact ${!repoState.fileDiffStaged ? "active" : ""}"
          onclick="setRepoFileViewMode('diff', false)">未暂存</button>
        <button type="button" class="ghost compact ${repoState.fileDiffStaged ? "active" : ""}"
          onclick="setRepoFileViewMode('diff', true)">已暂存</button>
      </div>` : `<span class="muted">${st.untracked ? "未跟踪新文件" : repoState.fileDiffStaged ? "已暂存变更" : "工作区变更"}</span>`}
      ${repoState.fileDiffData ? `<span class="gd-stat"><b class="added">+${repoState.fileDiffData.additions}</b> <b class="removed">-${repoState.fileDiffData.deletions}</b></span>` : ""}
      <span class="guideline-toolbar-spacer"></span>
      ${diffStyleToggleHtml()}
    </div>`;
    const diffBody = repoState.fileDiffLoading
      ? `<div class="viewer-loading"><i></i></div>`
      : renderRepoDiffByStyle(repoState.fileDiffData);
    contentHtml = `<div class="repo-file-surface repo-diff-surface">${diffBar}${diffBody}</div>`;
  } else if (f.kind === "image") {
    contentHtml = `<div class="repo-file-surface repo-media-surface">
      <div class="doc-image"><img src="${esc(inlineUrl)}" alt="${esc(f.name)}"
        style="cursor:zoom-in" onclick="openImagePreview(this.src, this.alt)"></div>
    </div>`;
  } else if (f.kind === "svg" && repoState.fileViewMode === "preview") {
    contentHtml = `<div class="repo-file-surface repo-media-surface">
      <div class="doc-image"><img src="${esc(inlineUrl)}" alt="${esc(f.name)}"
        style="cursor:zoom-in" onclick="openImagePreview(this.src, this.alt)"></div>
    </div>`;
  } else if (f.kind === "audio") {
    contentHtml = `<div class="repo-file-surface repo-media-surface">
      <audio controls src="${esc(inlineUrl)}" style="width:100%;max-width:520px"></audio>
    </div>`;
  } else if (f.kind === "video") {
    contentHtml = `<div class="repo-file-surface repo-media-surface">
      <video controls src="${esc(inlineUrl)}" style="max-width:100%;max-height:70vh;border-radius:8px"></video>
    </div>`;
  } else if (f.kind === "pdf") {
    contentHtml = `<div class="repo-file-surface repo-html-surface">
      <iframe title="${esc(f.name)}" src="${esc(inlineUrl)}"></iframe>
    </div>`;
  } else if (f.kind === "binary") {
    contentHtml = `<div class="repo-file-surface"><div class="empty">
      二进制或非 UTF-8 文件（${esc(formatBytes(f.size))}），无法在线文本预览。请点击右上角「下载」查看原文件。
    </div></div>`;
  } else if (f.kind === "markdown" && repoState.fileViewMode === "preview") {
    const mdHtml = markdownPreviewHtml(f.content || "", {
      imageResolver: src => {
        const resolved = resolveRepoRelativePath(f.path, src);
        return resolved ? repoRawFileUrl(resolved, { inline: true, revision: f.revision, gitRepo: f.git_repo || "" }) : null;
      },
    });
    contentHtml = `<div class="repo-file-surface repo-md-surface"><article class="markdown-body">${mdHtml}</article></div>`;
  } else if (f.kind === "html" && repoState.fileViewMode === "preview") {
    contentHtml = `<div class="repo-file-surface repo-html-surface">
      <iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
        referrerpolicy="no-referrer" title="${esc(f.name)}" src="${esc(inlineUrl)}"></iframe>
    </div>`;
  } else {
    contentHtml = `<div class="repo-file-surface repo-code-surface">
      ${highlightedCodeLinesHtml(f.content || "", f.language, {
        wrap: repoState.codeWrap,
        highlightLines: repoState.highlightLines,
      })}
    </div>`;
  }

  return headHtml + contentHtml;
}

function diffStyleToggleHtml() {
  return `<div class="guideline-view-toggle" aria-label="差异视图方式">
    <button type="button" class="ghost compact ${repoState.diffStyle === "inline" ? "active" : ""}"
      onclick="setRepoDiffStyle('inline')">行内</button>
    <button type="button" class="ghost compact ${repoState.diffStyle === "split" ? "active" : ""}"
      onclick="setRepoDiffStyle('split')">并排</button>
  </div>`;
}

function renderRepoDiffByStyle(diff) {
  return repoState.diffStyle === "split"
    ? renderGitSplitDiffHtml(diff)
    : renderGitInlineDiffHtml(diff);
}

/* ---- Git 状态/变更页渲染 ---- */
function repoChangesPageHtml() {
  const gitRepo = activeGitRepoObj();
  if (!gitRepo) {
    return `<div class="repo-empty-page"><div class="empty">当前目录及其子目录未检测到 Git 仓库。</div></div>`;
  }
  if (repoState.statusLoading && !repoState.statusData) {
    return `<div class="viewer-loading" role="status" aria-label="正在加载 Git 状态"><i></i></div>`;
  }
  const st = repoState.statusData;
  if (!st) {
    return `<div class="repo-empty-page"><div class="empty">未获取到 Git 状态</div></div>`;
  }

  const groups = [
    { key: "conflicted", title: "合并冲突", items: st.conflicted || [] },
    { key: "staged", title: "已暂存的更改", items: st.staged || [] },
    { key: "unstaged", title: "未暂存的更改", items: st.unstaged || [] },
    { key: "untracked", title: "未跟踪的文件", items: st.untracked || [] },
  ];

  const listHtml = groups.filter(g => g.items.length).map(g => {
    const rows = g.items.map((item, idx) => {
      const selected = repoState.selectedChange
        && repoState.selectedChange.group === g.key
        && repoState.selectedChange.path === item.path;
      const meta = gitStatusMeta(item.status);
      const name = item.path.split("/").pop();
      const dir = item.path.includes("/") ? item.path.slice(0, item.path.lastIndexOf("/")) : "";
      return `<div class="rc-file-row ${selected ? "selected" : ""}"
        onclick="selectRepoChange('${g.key}', ${idx})" title="${esc(item.orig_path ? `${item.orig_path} → ${item.path}` : item.path)}">
        <span class="rt-status ${meta.cls}">${esc(meta.label)}</span>
        <span class="rc-file-name">${esc(name)}</span>
        ${dir ? `<span class="rc-file-dir">${esc(dir)}</span>` : ""}
      </div>`;
    }).join("");
    return `<details class="rc-group" open>
      <summary><span>${esc(g.title)}</span><span class="count">${g.items.length}</span></summary>
      <div class="rc-group-list">${rows}</div>
    </details>`;
  }).join("") || `<div class="empty" style="padding:28px 16px">工作区干净，没有未提交的变更。</div>`;

  const repoInfo = st.repo;
  const brLabel = repoInfo.branch || (repoInfo.detached ? `HEAD@${repoInfo.head_short}` : "(空仓库)");

  return `<div class="repo-split">
    <aside class="repo-changes-list">
      <div class="rc-head">
        <div>
          <strong>${GIT_ICON_SVG} ${esc(brLabel)}</strong>
          ${repoInfo.upstream ? `<span class="muted">→ ${esc(repoInfo.upstream)}</span>` : ""}
        </div>
        <span class="muted">共 ${st.counts?.total || 0} 项</span>
      </div>
      ${st.truncated ? `<div class="repo-trunc-banner">变更文件过多，仅列出前 ${st.counts?.total || 0} 项</div>` : ""}
      <div class="rc-scroll">${listHtml}</div>
    </aside>
    <section class="repo-changes-diff" id="repo-changes-diff">${repoChangesDiffHtml()}</section>
  </div>`;
}

function renderRepoChangesDiffOnly() {
  const box = document.getElementById("repo-changes-diff");
  if (box) box.innerHTML = repoChangesDiffHtml();
}

function repoChangesDiffHtml() {
  const ch = repoState.selectedChange;
  if (!ch) {
    return `<div class="empty" style="margin:auto">选择左侧变更文件查看差异。</div>`;
  }
  const groupNames = { conflicted: "冲突", staged: "已暂存", unstaged: "工作区", untracked: "未跟踪" };
  const diff = repoState.changeDiffData;
  const canOpenFile = ch.status !== "D";
  const head = `<div class="repo-diff-toolbar">
    <span class="repo-st-pill ${gitStatusMeta(ch.status).cls}">${esc(groupNames[ch.group] || ch.group)} · ${esc(ch.status)}</span>
    <strong class="rc-diff-path" title="${esc(ch.path)}">${esc(ch.orig_path ? `${ch.orig_path} → ${ch.path}` : ch.path)}</strong>
    ${diff ? `<span class="gd-stat"><b class="added">+${diff.additions}</b> <b class="removed">-${diff.deletions}</b></span>` : ""}
    <span class="guideline-toolbar-spacer"></span>
    ${canOpenFile ? `<button type="button" class="ghost compact" data-path="${esc(ch.path)}"
      onclick="openRepoFile(this.dataset.path, { revealInTree: true })">查看文件</button>` : ""}
    ${diffStyleToggleHtml()}
  </div>`;
  if (repoState.changeDiffLoading) {
    return head + `<div class="viewer-loading"><i></i></div>`;
  }
  const trunc = diff?.truncated ? `<div class="repo-trunc-banner">差异过大，已截断显示。</div>` : "";
  return head + trunc + `<div class="rc-diff-body">${renderRepoDiffByStyle(diff)}</div>`;
}

/* ---- Git Graph 页渲染 ---- */
function repoGraphPageHtml() {
  const gitRepo = activeGitRepoObj();
  if (!gitRepo) {
    return `<div class="repo-empty-page"><div class="empty">当前目录及其子目录未检测到 Git 仓库。</div></div>`;
  }
  const log = repoState.graphLog;
  const branches = log?.branches || { local: [], remote: [], tags: [] };

  const branchOptions = [`<option value="">全部分支与标签</option>`];
  if (branches.local?.length) {
    branchOptions.push(`<optgroup label="本地分支">${branches.local.map(b =>
      `<option value="${esc(b.name)}" ${repoState.graphBranch === b.name ? "selected" : ""}>${b.is_head ? "★ " : ""}${esc(b.name)}</option>`).join("")}</optgroup>`);
  }
  if (branches.remote?.length) {
    branchOptions.push(`<optgroup label="远程分支">${branches.remote.map(b =>
      `<option value="${esc(b.name)}" ${repoState.graphBranch === b.name ? "selected" : ""}>${esc(b.name)}</option>`).join("")}</optgroup>`);
  }
  if (branches.tags?.length) {
    branchOptions.push(`<optgroup label="标签">${branches.tags.map(t =>
      `<option value="${esc(t.name)}" ${repoState.graphBranch === t.name ? "selected" : ""}>🏷 ${esc(t.name)}</option>`).join("")}</optgroup>`);
  }

  const toolbar = `<div class="gg-toolbar">
    <select class="gg-branch-sel" aria-label="筛选分支" onchange="setGraphBranchFilter(this.value)">
      ${branchOptions.join("")}
    </select>
    <div class="gg-search-wrap">
      <input type="text" id="gg-search-input" value="${esc(repoState.graphSearch)}"
        placeholder="搜索提交信息、作者、分支或 SHA…"
        oninput="onGraphSearchInput(this.value)"
        onkeydown="if(event.key==='Enter'&&!imeComposing(event))loadRepoGitLog(true)">
    </div>
    ${repoState.graphPathFilter ? `<span class="gg-filter-chip">
      <span>文件: <code>${esc(repoState.graphPathFilter)}</code></span>
      <button type="button" title="清除文件筛选" onclick="clearGraphPathFilter()">×</button>
    </span>` : ""}
    <span class="guideline-toolbar-spacer"></span>
    ${log ? `<span class="muted">已加载 ${log.commits?.length || 0} 条提交</span>` : ""}
    <button type="button" class="ghost compact" onclick="loadRepoGitLog(true)">↻ 刷新记录</button>
  </div>`;

  return `<div class="gg-page">
    ${toolbar}
    <div class="gg-main">
      <div class="gg-scroll" id="gg-scroll">${repoGraphRowsHtml()}</div>
      <div class="gg-commit-detail${repoState.selectedCommitSha ? "" : " hidden"}"
        id="gg-commit-detail" style="height:${repoState.commitDetailHeight}px">
        ${commitDetailPanelHtml()}
      </div>
    </div>
  </div>`;
}

function renderRepoGraphOnly() {
  const box = document.getElementById("gg-scroll");
  if (!box) return;
  const scrollTop = box.scrollTop;
  box.innerHTML = repoGraphRowsHtml();
  box.scrollTop = scrollTop;
}

function renderCommitDetailOnly() {
  const panel = document.getElementById("gg-commit-detail");
  if (!panel) return;
  panel.classList.toggle("hidden", !repoState.selectedCommitSha);
  panel.innerHTML = commitDetailPanelHtml();
}

function renderGraphRefBadgesHtml(refs, laneColor) {
  const grouped = groupGitGraphRefs(refs);
  if (!grouped.length) return "";
  return grouped.map(r => {
    if (r.kind === "head" || r.kind === "local") {
      const remHtml = (r.remotes || []).length
        ? `<span class="gg-ref-rem">${esc(r.remotes.join(", "))}</span>` : "";
      const headCls = r.is_head ? " is-head" : "";
      return `<span class="gg-ref gg-ref-branch${headCls}" style="--ref-color:${esc(laneColor)}"
        title="${esc(r.is_head ? `当前 HEAD 分支: ${r.name}` : `本地分支: ${r.name}`)}">
        <span class="gg-ref-name">${r.is_head ? "● " : ""}${esc(r.name)}</span>${remHtml}</span>`;
    }
    if (r.kind === "remote") {
      return `<span class="gg-ref gg-ref-remote" style="--ref-color:${esc(laneColor)}"
        title="远程分支: ${esc(r.name)}">${esc(r.name)}</span>`;
    }
    if (r.kind === "tag") {
      return `<span class="gg-ref gg-ref-tag" title="标签: ${esc(r.name)}">🏷 ${esc(r.name)}</span>`;
    }
    return `<span class="gg-ref gg-ref-other">${esc(r.label || r.name)}</span>`;
  }).join("");
}

function repoGraphRowsHtml() {
  if (repoState.graphLoading) {
    return `<div class="viewer-loading" role="status" aria-label="正在加载 Git 记录"><i></i></div>`;
  }
  const log = repoState.graphLog;
  if (!log) return `<div class="empty">正在准备 Git 记录…</div>`;
  if (log.unborn) {
    return `<div class="empty" style="padding:36px">该仓库尚未产生任何提交（空仓库）。</div>`;
  }
  const rawCommits = log.commits || [];
  if (!rawCommits.length) {
    return `<div class="empty" style="padding:36px">没有符合筛选条件的提交记录。</div>`;
  }

  const isFiltered = Boolean(repoState.graphSearch.trim() || repoState.graphPathFilter);
  const showUncommitted = !isFiltered && !repoState.graphBranch
    && (log.uncommitted?.total || 0) > 0;
  const inputList = showUncommitted
    ? [{
        hash: "__UNCOMMITTED__",
        short_hash: "*",
        parents: log.head ? [log.head] : [],
        refs: [],
        subject: `未提交的变更 (${log.uncommitted.total})`,
        author_name: "工作区",
        author_time: 0,
        isUncommitted: true,
      }, ...rawCommits]
    : rawCommits;

  const layout = computeGitGraphLayout(inputList, { isFiltered });
  const graphColW = Math.max(48, layout.svgWidth + 8);

  const headRow = `<div class="gg-header" style="--gg-graph-w:${graphColW}px">
    <span class="gg-col-graph">图形</span>
    <span class="gg-col-desc">提交说明</span>
    <span class="gg-col-date">时间</span>
    <span class="gg-col-author">作者</span>
    <span class="gg-col-hash">Commit</span>
  </div>`;

  const rowsHtml = inputList.map((c, idx) => {
    const rowLayout = layout.rows[idx];
    const isHead = !c.isUncommitted && log.head && c.hash === log.head;
    const selected = c.hash === repoState.selectedCommitSha;
    const svg = renderGitGraphRowSvg(rowLayout, layout.svgWidth, isHead);
    const refsHtml = c.isUncommitted ? "" : renderGraphRefBadgesHtml(c.refs, rowLayout.color);
    const dateShort = c.isUncommitted ? "未提交" : formatGitTimestamp(c.author_time, true);
    const dateFull = c.isUncommitted ? "当前工作区未提交的更改" : formatGitTimestamp(c.author_time, false);
    const hashBtn = c.isUncommitted
      ? `<span class="gg-hash muted">*</span>`
      : `<button type="button" class="gg-hash" title="点击复制完整哈希 ${esc(c.hash)}"
           onclick="event.stopPropagation();copyRepoText('${esc(c.hash)}', '提交哈希')">${esc(c.short_hash)}</button>`;
    return `<div class="gg-row${selected ? " selected" : ""}${c.isUncommitted ? " uncommitted" : ""}${isHead ? " is-head" : ""}"
      style="--gg-graph-w:${graphColW}px" data-sha="${esc(c.hash)}"
      onclick="selectGraphCommit(this.dataset.sha)">
      <span class="gg-col-graph">${svg}</span>
      <span class="gg-col-desc" title="${esc(c.subject)}">${refsHtml}<span class="gg-subject">${esc(c.subject)}</span></span>
      <span class="gg-col-date" title="${esc(dateFull)}">${esc(dateShort)}</span>
      <span class="gg-col-author" title="${esc(c.author_email || c.author_name)}">${esc(c.author_name)}</span>
      <span class="gg-col-hash">${hashBtn}</span>
    </div>`;
  }).join("");

  const moreBtn = log.has_more
    ? `<div class="gg-more"><button type="button" class="ghost compact" ${repoState.graphLoadingMore ? "disabled" : ""}
        onclick="loadRepoGitLog(false)">${repoState.graphLoadingMore ? "正在加载…" : "加载更多提交"}</button></div>`
    : `<div class="gg-end muted">已显示全部 ${rawCommits.length} 条提交</div>`;

  return headRow + `<div class="gg-rows">${rowsHtml}</div>` + moreBtn;
}

function commitDetailPanelHtml() {
  if (!repoState.selectedCommitSha) return "";
  const handle = `<div class="gg-detail-resizer" onpointerdown="startCommitDetailResize(event)"
    title="拖动调整提交详情面板高度"></div>`;
  if (repoState.commitDetailLoading && !repoState.commitDetail) {
    return `${handle}<div class="gg-detail-bar">
      <strong>提交 <code>${esc(repoState.selectedCommitSha.slice(0, 10))}</code></strong>
      <button type="button" class="ghost compact" onclick="closeCommitDetail()">×</button>
    </div><div class="viewer-loading"><i></i></div>`;
  }
  const d = repoState.commitDetail;
  if (!d) {
    return `${handle}<div class="gg-detail-bar">
      <strong>提交详情</strong>
      <button type="button" class="ghost compact" onclick="closeCommitDetail()">×</button>
    </div><div class="empty">无法读取提交详情</div>`;
  }

  const parentsHtml = (d.parents || []).map(p =>
    `<button type="button" class="gg-parent-link" data-sha="${esc(p)}"
      onclick="selectGraphCommit(this.dataset.sha)" title="跳转到父提交 ${esc(p)}">${esc(p.slice(0, 7))}</button>`
  ).join(" ") || `<span class="muted">无（根提交）</span>`;

  const files = d.files || [];
  const filesHtml = files.map((f, idx) => {
    const selected = repoState.selectedCommitFile && repoState.selectedCommitFile.path === f.path;
    const meta = gitStatusMeta(f.status);
    const stat = f.binary
      ? `<span class="muted">bin</span>`
      : `<span class="gg-fstat">${f.additions ? `<i class="added">+${f.additions}</i>` : ""}${f.deletions ? `<i class="removed">-${f.deletions}</i>` : ""}</span>`;
    return `<div class="gg-cfile ${selected ? "selected" : ""}" onclick="selectCommitChangedFile(${idx})"
      title="${esc(f.orig_path ? `${f.orig_path} → ${f.path}` : f.path)}">
      <span class="rt-status ${meta.cls}">${esc(meta.label)}</span>
      <span class="gg-cfile-path">${esc(f.orig_path ? `${f.orig_path} → ${f.path}` : f.path)}</span>
      ${stat}
    </div>`;
  }).join("") || `<div class="empty" style="padding:14px">此提交未修改任何文件</div>`;

  const activeFile = repoState.selectedCommitFile;
  const gitRepoRel = activeGitRepoObj()?.rel_path || "";
  const canViewRevFile = activeFile && activeFile.status !== "D";
  const diffSection = !activeFile
    ? `<div class="empty" style="margin:auto">选择左侧文件查看提交差异</div>`
    : `<div class="repo-diff-toolbar">
        <strong class="rc-diff-path" title="${esc(activeFile.path)}">${esc(activeFile.orig_path ? `${activeFile.orig_path} → ${activeFile.path}` : activeFile.path)}</strong>
        ${repoState.commitFileDiff ? `<span class="gd-stat"><b class="added">+${repoState.commitFileDiff.additions}</b> <b class="removed">-${repoState.commitFileDiff.deletions}</b></span>` : ""}
        <span class="guideline-toolbar-spacer"></span>
        ${canViewRevFile ? `<button type="button" class="ghost compact"
          data-path="${esc(activeFile.path)}" data-rev="${esc(d.hash)}" data-repo="${esc(gitRepoRel)}"
          onclick="openRepoFile(this.dataset.path, { revision: this.dataset.rev, gitRepo: this.dataset.repo })">查看此版本文件</button>` : ""}
        ${diffStyleToggleHtml()}
      </div>
      <div class="gg-detail-diff-body">
        ${repoState.commitFileDiffLoading ? `<div class="viewer-loading"><i></i></div>` : renderRepoDiffByStyle(repoState.commitFileDiff)}
      </div>`;

  return `${handle}
    <div class="gg-detail-bar">
      <div class="gg-detail-title">
        <strong>${esc(d.subject)}</strong>
        ${renderGraphRefBadgesHtml(d.refs, "var(--accent)")}
      </div>
      <div class="gg-detail-actions">
        <button type="button" class="ghost compact"
          onclick="copyRepoText('${esc(d.hash)}', '完整哈希')"><code>${esc(d.short_hash)}</code> 复制</button>
        <button type="button" class="ghost compact" title="关闭详情" onclick="closeCommitDetail()">✕</button>
      </div>
    </div>
    <div class="gg-detail-meta">
      <span>作者: <b>${esc(d.author_name)}</b> &lt;${esc(d.author_email)}&gt; · ${esc(formatGitTimestamp(d.author_time, false))}</span>
      <span>父提交: ${parentsHtml}</span>
      <span>变更: <b>${d.stats?.files || 0}</b> 个文件 (<b class="added">+${d.stats?.additions || 0}</b> / <b class="removed">-${d.stats?.deletions || 0}</b>)</span>
    </div>
    ${d.body ? `<pre class="gg-detail-body">${esc(d.body)}</pre>` : ""}
    <div class="gg-detail-split">
      <div class="gg-detail-files">${filesHtml}</div>
      <div class="gg-detail-diff">${diffSection}</div>
    </div>`;
}

/* ---- Git Worktree 识别与切换页 ---- */
function repoWorktreesPageHtml() {
  const ov = repoState.overview;
  const gitRepos = ov?.git_repos || [];
  if (!gitRepos.length) {
    return `<div class="repo-empty-page"><div class="empty">当前目录及其子目录未检测到 Git 仓库或 Worktree。</div></div>`;
  }

  // 按已去重的 git 仓分组展示 Worktrees
  const seen = new Set();
  const groups = [];
  for (const r of gitRepos) {
    const key = (r.worktrees || []).map(w => w.path).sort().join("|") || r.abs_path;
    if (seen.has(key)) continue;
    seen.add(key);
    groups.push({
      title: r.rel_path ? `${r.rel_path}` : `${r.name} (根目录)`,
      worktrees: r.worktrees || [],
    });
  }

  const sections = groups.map(g => {
    const cards = g.worktrees.map(wt => {
      const canBrowse = wt.exists && !wt.bare;
      const brLabel = wt.bare ? "(bare)"
        : wt.branch ? wt.branch
        : wt.detached ? `HEAD 分离 @${wt.head_short}`
        : "(空仓库)";
      const badges = [
        wt.is_main ? `<span class="pill wt-pill-main">主工作树</span>` : `<span class="pill wt-pill-linked">链接工作树</span>`,
        wt.is_browsing ? `<span class="pill wt-pill-active">当前浏览</span>` : "",
        wt.locked ? `<span class="pill wt-pill-warn" title="${esc(wt.locked_reason || "已锁定")}">已锁定</span>` : "",
        wt.prunable || !wt.exists ? `<span class="pill wt-pill-bad" title="${esc(wt.prunable_reason || "工作树目录不存在")}">目录缺失</span>` : "",
        wt.exists && !wt.bare
          ? (wt.dirty
              ? `<span class="pill wt-pill-warn">${wt.changes_count} 处未提交变更</span>`
              : `<span class="pill wt-pill-ok">干净</span>`)
          : "",
      ].filter(Boolean).join("");

      return `<div class="wt-card ${wt.is_browsing ? "active" : ""}">
        <div class="wt-card-head">
          <div class="wt-card-title">
            ${GIT_ICON_SVG}
            <strong>${esc(brLabel)}</strong>
            ${wt.head_short ? `<code class="wt-sha">${esc(wt.head_short)}</code>` : ""}
            <span class="wt-badges">${badges}</span>
          </div>
          <div class="wt-card-actions">
            ${canBrowse ? `
              <button type="button" class="${wt.is_browsing ? "ghost" : "action"} compact"
                data-path="${esc(wt.path)}" onclick="switchRepoWorktree(this.dataset.path, 'files')">
                ${wt.is_browsing ? "打开文件树" : "切换浏览"}</button>
              <button type="button" class="ghost compact"
                data-path="${esc(wt.path)}" onclick="switchRepoWorktree(this.dataset.path, 'changes')">变更</button>
              <button type="button" class="ghost compact"
                data-path="${esc(wt.path)}" onclick="switchRepoWorktree(this.dataset.path, 'graph')">Git 记录</button>
            ` : `<span class="muted">不可浏览</span>`}
          </div>
        </div>
        <div class="wt-card-path">
          <code>${esc(wt.path)}</code>
          <button type="button" class="ghost compact" data-copy="${esc(wt.path)}"
            onclick="copyRepoText(this.dataset.copy, 'Worktree 路径')">复制</button>
        </div>
        ${wt.subject ? `<div class="wt-card-subject muted">最新提交：${esc(wt.subject)}</div>` : ""}
        ${wt.locked && wt.locked_reason ? `<div class="wt-card-note">锁定原因：${esc(wt.locked_reason)}</div>` : ""}
        ${wt.prunable && wt.prunable_reason ? `<div class="wt-card-note bad">状态提示：${esc(wt.prunable_reason)}</div>` : ""}
      </div>`;
    }).join("");

    return `<section class="wt-group">
      ${groups.length > 1 ? `<h3>${GIT_ICON_SVG} ${esc(g.title)} <span class="count">${g.worktrees.length}</span></h3>` : ""}
      <div class="wt-list">${cards || `<div class="empty">未检测到 Worktree</div>`}</div>
    </section>`;
  }).join("");

  return `<div class="repo-worktrees-page">
    <div class="wt-intro">
      <div>
        <h2>Git Worktree 列表</h2>
        <p class="muted">自动识别当前代码仓及其子目录 Git 仓库关联的全部 Worktree。点击「切换浏览」可在对应 Worktree 中查看目录树、预览文件、对比变更与查看 Git 提交图。</p>
      </div>
      ${ov?.is_worktree_view ? `<button type="button" class="ghost compact" data-path="${esc(ov.main_root || "")}"
        onclick="switchRepoWorktree(this.dataset.path)">返回主路径</button>` : ""}
    </div>
    ${sections}
  </div>`;
}

/* 在代码仓 Markdown 预览中点击相对链接时,直接跳转到代码仓内对应文件 */
function openRepoMarkdownLink(event, target) {
  event.preventDefault();
  if (event?.target?.closest?.("#repo-drawer") && repoDrawer.open) {
    const baseFile = repoDrawer.data?.kind === "file" ? repoDrawer.data.file.path : repoDrawer.path;
    const resolved = resolveRepoRelativePath(baseFile, target);
    if (!resolved) return false;
    void openRepoPreviewDrawer({
      projectId: repoDrawer.projectId,
      repoId: repoDrawer.repoId,
      path: resolved,
      worktree: repoDrawer.worktree,
      revision: repoDrawer.revision,
      lines: null,
    });
    return false;
  }
  const baseFile = repoState.selectedFile || repoState.readmeData?.path || "";
  const resolved = resolveRepoRelativePath(baseFile, target);
  if (!resolved) return false;
  void openRepoFile(resolved, { revealInTree: true });
  return false;
}

/* ---- 右侧代码仓文件/目录预览侧栏(从消息等处点击 /resources/<project>/repos/... 弹出) ---- */
const repoDrawer = {
  open: false,
  projectId: null,
  repoId: null,
  path: "",
  worktree: "",
  revision: "",
  lines: null,
  showHidden: localStorage.getItem(REPO_SHOW_HIDDEN_KEY) !== "0",
  viewMode: "preview",      // preview | raw | diff
  diffStaged: false,
  codeWrap: localStorage.getItem(REPO_CODE_WRAP_KEY) === "1",
  width: Math.max(320, Math.min(Number(localStorage.getItem(REPO_DRAWER_WIDTH_KEY)) || 520, 960)),
  loading: false,
  fetching: false,
  error: "",
  data: null,               // /inspect 返回体
  diffData: null,
  diffLoading: false,
  _token: 0,
  _diffToken: 0,
};

function _syncRepoDrawerVisibility() {
  const drawer = document.getElementById("repo-drawer");
  const backdrop = document.getElementById("repo-drawer-backdrop");
  if (!drawer) return;
  drawer.hidden = !repoDrawer.open;
  drawer.style.width = `${repoDrawer.width}px`;
  if (backdrop) backdrop.hidden = !repoDrawer.open;
}

function closeRepoPreviewDrawer() {
  if (!repoDrawer.open) return;
  closeRepoRemotesPopover("drawer");
  repoDrawer.open = false;
  repoDrawer.fetching = false;
  repoDrawer._token += 1;
  repoDrawer._diffToken += 1;
  _syncRepoDrawerVisibility();
}

function _drawerCanFetch() {
  if (!repoDrawer.projectId || !repoDrawer.repoId) return false;
  const project = (typeof overview !== "undefined" && Array.isArray(overview?.projects))
    ? overview.projects.find(p => p.id === repoDrawer.projectId)
    : (typeof projObj === "function" && repoDrawer.projectId === currentProject ? projObj() : null);
  const res = repoDrawer.data?.resource || (project?.repos || []).find(r => r.id === repoDrawer.repoId);
  if (res && !res.path) return false;
  if (res?.kind === "git") return true;
  if (repoDrawer.revision) return true;
  if (repoDrawer.data?.git_repo) return true;
  const f = repoDrawer.data?.file;
  if (f && f.git_repo !== null && f.git_repo !== undefined) return true;
  if (repoDrawer.data?.tree?.entries?.some(e => e.git_repo)) return true;
  return false;
}

function _syncRepoDrawerFetchButtons() {
  document.querySelectorAll(".repo-drawer-fetch-btn").forEach(btn => {
    const idleLabel = btn.dataset.idleLabel || "↓ Fetch";
    const baseDisabled = btn.dataset.baseDisabled === "1";
    btn.disabled = baseDisabled || repoDrawer.fetching;
    btn.textContent = repoDrawer.fetching ? "拉取中…" : idleLabel;
  });
}

async function fetchRepoDrawerGit({ remote = "", useRevInput = false } = {}) {
  if (!repoDrawer.open || !repoDrawer.projectId || !repoDrawer.repoId || repoDrawer.fetching) return;
  const projectId = repoDrawer.projectId;
  const repoId = repoDrawer.repoId;
  const path = repoDrawer.path || "";
  const worktree = repoDrawer.worktree || "";
  const lines = repoDrawer.lines || null;
  const targetRemote = String(remote || "").trim();
  let revision = repoDrawer.revision || "";
  if (useRevInput) {
    const revInput = document.getElementById("repo-drawer-rev-input");
    if (revInput) revision = String(revInput.value || "").trim();
  }
  const gitRepo = repoDrawer.data?.git_repo || repoDrawer.data?.file?.git_repo || "";

  repoDrawer.fetching = true;
  _syncRepoDrawerFetchButtons();
  _syncRepoRemotesTriggerState();
  let ok = false;
  try {
    const payload = { git_repo: gitRepo, worktree, path };
    if (targetRemote) payload.remote = targetRemote;
    const res = await api(
      "POST",
      `${repoBaseApiUrl(projectId, repoId)}/git/fetch`,
      payload,
    );
    toast(_formatGitFetchToast(res), "success", 4000);
    ok = true;
  } catch (_) {
    // api() 已弹错
  } finally {
    repoDrawer.fetching = false;
    _syncRepoDrawerFetchButtons();
    _syncRepoRemotesTriggerState();
  }
  if (!ok) return;
  if (repoDrawer.open && repoDrawer.projectId === projectId && repoDrawer.repoId === repoId) {
    await openRepoPreviewDrawer({ projectId, repoId, path, worktree, revision, lines });
  }
  if (repoState.projectId === projectId && repoState.repoId === repoId && repoState.overview) {
    void refreshRepoBrowser();
  }
}

async function openRepoPreviewDrawer(source, options = {}) {
  let projectId, repoId, path, worktree, revision, lines;
  if (source?.segments) {
    projectId = source.projectId;
    repoId = source.segments[0] || "";
    path = source.segments.slice(1).join("/");
    worktree = source.query?.wt || "";
    revision = source.query?.rev || "";
    lines = source.lines || null;
  } else {
    projectId = source?.projectId || currentProject;
    repoId = source?.repoId || "";
    path = source?.path || "";
    worktree = source?.worktree || "";
    revision = source?.revision || "";
    lines = source?.lines || null;
  }
  if (!projectId || !repoId) {
    toast("无法解析代码仓预览链接", "error");
    return;
  }
  // 若是从 Task 详情等顶层模态弹窗中点击的链接,先收起弹窗以免遮住侧栏
  if (typeof dlg !== "undefined" && dlg?.open && typeof closeTaskDialog === "function") {
    closeTaskDialog(false);
  }

  const switchingDrawerTarget = repoDrawer.projectId !== projectId
    || repoDrawer.repoId !== repoId
    || repoDrawer.worktree !== worktree
    || repoDrawer.path !== path;
  if (switchingDrawerTarget) closeRepoRemotesPopover("drawer");

  repoDrawer.open = true;
  repoDrawer.projectId = projectId;
  repoDrawer.repoId = repoId;
  repoDrawer.path = path;
  repoDrawer.worktree = worktree;
  repoDrawer.revision = revision;
  repoDrawer.lines = lines;
  repoDrawer.loading = true;
  repoDrawer.fetching = false;
  repoDrawer.error = "";
  repoDrawer.data = null;
  repoDrawer.diffData = null;
  repoDrawer.viewMode = "preview";
  _syncRepoDrawerVisibility();
  renderRepoDrawer();

  const token = ++repoDrawer._token;
  try {
    const params = new URLSearchParams({
      path,
      show_hidden: repoDrawer.showHidden ? "1" : "0",
    });
    if (worktree) params.set("worktree", worktree);
    if (revision) params.set("revision", revision);
    if (options.full) params.set("full", "1");
    const data = await api("GET", `${repoBaseApiUrl(projectId, repoId)}/inspect?${params.toString()}`);
    if (token !== repoDrawer._token || !repoDrawer.open) return;
    repoDrawer.data = data;
    repoDrawer.loading = false;
    if (data.kind === "file") {
      const k = data.file?.kind;
      repoDrawer.viewMode = (k === "markdown" || k === "svg") && !lines ? "preview" : "raw";
    }
    renderRepoDrawer();
  } catch (err) {
    if (token !== repoDrawer._token || !repoDrawer.open) return;
    repoDrawer.loading = false;
    repoDrawer.error = err?.detail || "无法读取该本地文件或目录（可能已移动、删除或不属于当前项目代码仓）";
    renderRepoDrawer();
  }
}

function openRepoDrawerInFullPage() {
  if (!repoDrawer.projectId || !repoDrawer.repoId) return;
  const targetUrl = buildRepoResourceUrl(
    repoDrawer.projectId,
    repoDrawer.repoId,
    repoDrawer.path,
    { worktree: repoDrawer.worktree, rev: repoDrawer.revision, lines: repoDrawer.lines },
  );
  closeRepoPreviewDrawer();
  if (!targetUrl) return;
  history.pushState(null, "", targetUrl);
  void applyRoute();
}

function openRepoDrawerAtRevision(revInput) {
  const rev = String(revInput || "").trim();
  void openRepoPreviewDrawer({
    projectId: repoDrawer.projectId,
    repoId: repoDrawer.repoId,
    path: repoDrawer.path,
    worktree: repoDrawer.worktree,
    revision: rev,
    lines: repoDrawer.lines,
  });
}

async function setRepoDrawerViewMode(mode, staged = null) {
  repoDrawer.viewMode = mode;
  if (staged !== null) repoDrawer.diffStaged = staged;
  if (mode === "diff" && repoDrawer.data?.kind === "file" && repoDrawer.data.file?.git_status) {
    const st = repoDrawer.data.file.git_status;
    if (staged === null) repoDrawer.diffStaged = !st.unstaged && Boolean(st.staged);
    const token = ++repoDrawer._diffToken;
    repoDrawer.diffLoading = true;
    renderRepoDrawer();
    try {
      const f = repoDrawer.data.file;
      const params = new URLSearchParams({
        path: f.path,
        git_repo: f.git_repo || "",
        staged: repoDrawer.diffStaged ? "1" : "0",
        untracked: st.untracked ? "1" : "0",
      });
      if (st.orig_path) params.set("orig_path", st.orig_path);
      if (repoDrawer.worktree) params.set("worktree", repoDrawer.worktree);
      const diff = await api(
        "GET", `${repoBaseApiUrl(repoDrawer.projectId, repoDrawer.repoId)}/git/diff?${params.toString()}`);
      if (token !== repoDrawer._diffToken || !repoDrawer.open) return;
      repoDrawer.diffData = diff;
    } catch (_) {
      if (token !== repoDrawer._diffToken) return;
      repoDrawer.diffData = null;
    } finally {
      if (token === repoDrawer._diffToken) {
        repoDrawer.diffLoading = false;
        renderRepoDrawer();
      }
    }
    return;
  }
  renderRepoDrawer();
}

function toggleRepoDrawerCodeWrap() {
  repoDrawer.codeWrap = !repoDrawer.codeWrap;
  localStorage.setItem(REPO_CODE_WRAP_KEY, repoDrawer.codeWrap ? "1" : "0");
  renderRepoDrawer();
}

function toggleRepoDrawerHidden() {
  repoDrawer.showHidden = !repoDrawer.showHidden;
  localStorage.setItem(REPO_SHOW_HIDDEN_KEY, repoDrawer.showHidden ? "1" : "0");
  void openRepoPreviewDrawer({
    projectId: repoDrawer.projectId,
    repoId: repoDrawer.repoId,
    path: repoDrawer.path,
    worktree: repoDrawer.worktree,
    revision: repoDrawer.revision,
    lines: repoDrawer.lines,
  });
}

function startRepoDrawerResize(event) {
  if (event.button !== 0) return;
  event.preventDefault();
  const drawer = document.getElementById("repo-drawer");
  if (!drawer) return;
  const startX = event.clientX;
  const startWidth = drawer.getBoundingClientRect().width;
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
  const move = ev => {
    const maxW = Math.min(960, Math.floor(window.innerWidth * 0.78));
    repoDrawer.width = Math.max(320, Math.min(startWidth + (startX - ev.clientX), maxW));
    drawer.style.width = `${repoDrawer.width}px`;
    if (repoRemotesPop.open && repoRemotesPop.source === "drawer") {
      positionRepoRemotesPopover();
    }
  };
  const stop = () => {
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    localStorage.setItem(REPO_DRAWER_WIDTH_KEY, String(Math.round(repoDrawer.width)));
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", stop);
    window.removeEventListener("pointercancel", stop);
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", stop);
  window.addEventListener("pointercancel", stop);
}

function resetRepoDrawerWidth() {
  repoDrawer.width = 520;
  localStorage.removeItem(REPO_DRAWER_WIDTH_KEY);
  const drawer = document.getElementById("repo-drawer");
  if (drawer) drawer.style.width = `${repoDrawer.width}px`;
}

function _drawerNavigate(nextPath) {
  void openRepoPreviewDrawer({
    projectId: repoDrawer.projectId,
    repoId: repoDrawer.repoId,
    path: nextPath,
    worktree: repoDrawer.worktree,
    revision: repoDrawer.revision,
    lines: null,
  });
}

function renderRepoDrawer() {
  const root = document.getElementById("repo-drawer");
  if (!root || !repoDrawer.open) return;

  const res = repoDrawer.data?.resource;
  const repoLabel = res?.name || repoDrawer.repoId || "代码仓";
  const shareUrl = buildRepoResourceUrl(
    repoDrawer.projectId, repoDrawer.repoId, repoDrawer.path,
    { worktree: repoDrawer.worktree, rev: repoDrawer.revision, lines: repoDrawer.lines },
  );

  // 可点击面包屑:仓根 / 目录 / 文件
  const pathParts = String(repoDrawer.path || "").split("/").filter(Boolean);
  let acc = "";
  const crumbItems = [
    `<button type="button" class="repo-crumb${pathParts.length ? "" : " current"}"
      onclick="_drawerNavigate('')">${esc(repoLabel)}</button>`,
  ];
  for (let i = 0; i < pathParts.length; i += 1) {
    acc = acc ? `${acc}/${pathParts[i]}` : pathParts[i];
    const isLast = i === pathParts.length - 1;
    crumbItems.push(`<span class="repo-crumb-sep">/</span>`);
    if (isLast) {
      crumbItems.push(`<span class="repo-crumb current">${esc(pathParts[i])}</span>`);
    } else {
      crumbItems.push(`<button type="button" class="repo-crumb" data-path="${esc(acc)}"
        onclick="_drawerNavigate(this.dataset.path)">${esc(pathParts[i])}</button>`);
    }
  }

  const canFetch = _drawerCanFetch();
  if (!canFetch) closeRepoRemotesPopover("drawer");
  const drawerRemotesActive = repoRemotesPop.open && repoRemotesPop.source === "drawer";
  const drawerRemotesBusy = repoDrawer.fetching
    || (repoRemotesPop.source === "drawer" && repoRemotesPop.fetchingRemote !== null);
  const sameDrawerRemotes = repoRemotesPop.source === "drawer"
    && repoRemotesPop.projectId === repoDrawer.projectId
    && repoRemotesPop.repoId === repoDrawer.repoId;
  const drawerRemoteCount = sameDrawerRemotes ? repoRemotesPop.remotes.length : 0;
  const headHtml = `<div class="repo-drawer-resizer" onpointerdown="startRepoDrawerResize(event)"
      ondblclick="resetRepoDrawerWidth()" title="拖动调整侧栏宽度，双击恢复默认"></div>
    <div class="repo-drawer-head">
      <div class="repo-drawer-title">
        <span class="repo-drawer-icon">${res?.kind === "git" ? GIT_ICON_SVG : "📁"}</span>
        <div class="repo-file-crumbs">${crumbItems.join("")}</div>
      </div>
      <div class="repo-drawer-actions">
        ${canFetch ? `<button id="repo-drawer-remotes-btn" type="button"
          class="ghost compact repo-remotes-btn${drawerRemotesActive ? " active" : ""}"
          aria-haspopup="dialog" aria-controls="repo-remotes-pop"
          aria-expanded="${drawerRemotesActive ? "true" : "false"}"
          title="查看远程仓库并执行 git fetch"
          ${repoDrawer.loading ? "disabled" : ""}
          onclick="event.stopPropagation();toggleRepoRemotesPopover('drawer')">${_repoRemotesTriggerLabel(drawerRemoteCount, drawerRemotesBusy)}</button>` : ""}
        <button type="button" class="action compact" title="在正式代码仓阅览页面打开"
          onclick="openRepoDrawerInFullPage()">完整页 ↗</button>
        <button type="button" class="ghost compact" title="关闭预览侧栏 (Esc)"
          onclick="closeRepoPreviewDrawer()">✕</button>
      </div>
    </div>`;

  const wtBanner = repoDrawer.worktree
    ? `<div class="repo-wt-banner">
        <span>Worktree: <code>${esc(repoDrawer.data?.active_worktree?.branch || repoDrawer.worktree)}</code></span>
      </div>` : "";
  const revBanner = repoDrawer.revision
    ? `<div class="repo-rev-banner">
        <span>Git 分支/提交快照：<code>${esc(repoDrawer.revision)}</code></span>
        <button type="button" class="ghost compact"
          onclick="openRepoDrawerAtRevision('')">查看当前工作区</button>
      </div>` : "";

  if (repoDrawer.loading) {
    root.innerHTML = `${headHtml}${wtBanner}${revBanner}<div class="viewer-loading" role="status" aria-label="正在加载预览"><i></i></div>`;
    _syncRepoRemotesTriggerState();
    return;
  }
  if (repoDrawer.error || !repoDrawer.data) {
    const errText = repoDrawer.error || "无法预览该路径";
    root.innerHTML = `${headHtml}${wtBanner}${revBanner}
      <div class="repo-empty-page">
        <div class="repo-drawer-error-box">
          <div class="repo-drawer-error-text">${esc(errText)}</div>
          <button type="button" class="ghost compact" data-copy="${esc(errText)}"
            onclick="copyRepoText(this.dataset.copy, '错误信息')">复制错误</button>
        </div>
        <div class="repo-drawer-rev-try">
          <label class="muted" for="repo-drawer-rev-input">按其他分支 / 标签 / 提交预览该路径：</label>
          <div class="repo-drawer-rev-row">
            <input type="text" id="repo-drawer-rev-input" value="${esc(repoDrawer.revision || "")}"
              placeholder="例如 origin/release_v0.1.14 或 commit SHA"
              onkeydown="if(event.key==='Enter'&&!imeComposing(event))openRepoDrawerAtRevision(this.value)">
            <button type="button" class="action compact"
              onclick="openRepoDrawerAtRevision(document.getElementById('repo-drawer-rev-input').value)">查看</button>
            ${canFetch ? `<button type="button" class="ghost compact repo-drawer-fetch-btn"
              data-idle-label="↓ Fetch 后重试" data-base-disabled="0"
              title="执行 git fetch 拉取远程分支与提交后重试"
              ${repoDrawer.fetching ? "disabled" : ""}
              onclick="fetchRepoDrawerGit({ useRevInput: true })">${repoDrawer.fetching ? "拉取中…" : "↓ Fetch 后重试"}</button>` : ""}
          </div>
        </div>
        <button type="button" class="ghost compact" onclick="openRepoDrawerInFullPage()">前往代码仓页查看</button>
      </div>`;
    _syncRepoRemotesTriggerState();
    return;
  }

  let bodyHtml = "";
  if (repoDrawer.data.kind === "dir") {
    const tree = repoDrawer.data.tree || {};
    const entries = tree.entries || [];
    const subBar = `<div class="repo-drawer-subbar">
      <span class="muted">目录 · ${entries.length} 项</span>
      <span class="guideline-toolbar-spacer"></span>
      <button type="button" class="ghost compact ${repoDrawer.showHidden ? "active" : ""}"
        title="显示/隐藏点文件" onclick="toggleRepoDrawerHidden()">.*</button>
      <button type="button" class="ghost compact" data-copy="${esc(shareUrl)}"
        onclick="copyRepoText(this.dataset.copy, '预览链接')">复制链接</button>
    </div>`;
    const parentRow = tree.parent !== null && tree.parent !== undefined
      ? `<div class="rt-row rt-dir" data-path="${esc(tree.parent)}" onclick="_drawerNavigate(this.dataset.path)">
          <span class="rt-icon">⬆</span><span class="rt-name">上一级目录</span></div>` : "";
    const entryRows = entries.map(entry => {
      if (entry.kind === "dir") {
        const dirSt = entry.dir_status ? gitStatusMeta(entry.dir_status) : null;
        const gitBadge = entry.git_repo && entry.git_repo_info
          ? `<span class="rt-git-badge">${esc(entry.git_repo_info.branch || "git")}${entry.git_repo_info.dirty ? "•" : ""}</span>` : "";
        return `<div class="rt-row rt-dir${entry.ignored ? " ignored" : ""}${dirSt ? ` ${dirSt.cls}` : ""}"
          data-path="${esc(entry.path)}" onclick="_drawerNavigate(this.dataset.path)" title="${esc(entry.path)}">
          <span class="rt-icon">${entry.git_repo ? GIT_ICON_SVG : "📁"}</span>
          <span class="rt-name">${esc(entry.name)}</span>
          ${gitBadge}
          ${dirSt ? `<span class="rt-dir-dot ${dirSt.cls}"></span>` : ""}
        </div>`;
      }
      const st = entry.git_status ? gitStatusMeta(entry.git_status) : null;
      return `<div class="rt-row rt-file${entry.ignored ? " ignored" : ""}${st ? ` ${st.cls}` : ""}"
        data-path="${esc(entry.path)}" onclick="_drawerNavigate(this.dataset.path)" title="${esc(entry.path)}">
        <span class="rt-icon">${repoFileIcon(entry)}</span>
        <span class="rt-name">${esc(entry.name)}</span>
        <span class="muted repo-drawer-size">${esc(formatBytes(entry.size))}</span>
        ${st ? `<span class="rt-status ${st.cls}" title="${esc(st.title)}">${esc(st.label)}</span>` : ""}
      </div>`;
    }).join("") || `<div class="empty" style="padding:20px">目录为空</div>`;
    bodyHtml = `${subBar}<div class="repo-drawer-dirlist">${parentRow}${entryRows}</div>`;
  } else {
    const f = repoDrawer.data.file;
    const st = f.git_status;
    const stMeta = st ? gitStatusMeta(st.status) : null;
    const canPreview = f.kind === "markdown" || f.kind === "html" || f.kind === "svg";
    const hasDiff = Boolean(st && st.has_diff);
    const rawUrl = repoRawFileUrl(f.path, {
      inline: false, projectId: repoDrawer.projectId, repoId: repoDrawer.repoId,
      worktree: repoDrawer.worktree, revision: repoDrawer.revision, gitRepo: f.git_repo || "",
    });
    const inlineUrl = repoRawFileUrl(f.path, {
      inline: true, projectId: repoDrawer.projectId, repoId: repoDrawer.repoId,
      worktree: repoDrawer.worktree, revision: repoDrawer.revision, gitRepo: f.git_repo || "",
    });
    const lineTag = repoDrawer.lines?.start
      ? `<span class="pill">L${repoDrawer.lines.start}${repoDrawer.lines.end > repoDrawer.lines.start ? `-${repoDrawer.lines.end}` : ""}</span>` : "";

    const subBar = `<div class="repo-drawer-subbar">
      ${stMeta ? `<span class="repo-st-pill ${stMeta.cls}">${esc(stMeta.title)}</span>` : ""}
      ${lineTag}
      <span class="muted">${esc(formatBytes(f.size))}${f.lines ? ` · ${f.lines} 行` : ""}${f.language ? ` · ${esc(f.language)}` : ""}</span>
      <span class="guideline-toolbar-spacer"></span>
      ${canPreview ? `<div class="guideline-view-toggle">
        <button type="button" class="ghost compact ${repoDrawer.viewMode === "preview" ? "active" : ""}"
          onclick="setRepoDrawerViewMode('preview')">预览</button>
        <button type="button" class="ghost compact ${repoDrawer.viewMode === "raw" ? "active" : ""}"
          onclick="setRepoDrawerViewMode('raw')">源码</button>
      </div>` : ""}
      ${hasDiff ? `<button type="button" class="ghost compact ${repoDrawer.viewMode === "diff" ? "active" : ""}"
        onclick="setRepoDrawerViewMode(repoDrawer.viewMode === 'diff' ? '${canPreview ? "preview" : "raw"}' : 'diff')">Diff</button>` : ""}
      ${(f.kind === "text" || repoDrawer.viewMode === "raw") ? `<button type="button" class="ghost compact ${repoDrawer.codeWrap ? "active" : ""}"
        onclick="toggleRepoDrawerCodeWrap()">换行</button>` : ""}
      <button type="button" class="ghost compact" data-copy="${esc(f.path)}"
        onclick="copyRepoText(this.dataset.copy, '文件路径')">路径</button>
      <a class="ghost compact repo-download-btn" href="${esc(rawUrl)}" download>下载</a>
    </div>`;

    const truncBanner = f.truncated
      ? `<div class="repo-trunc-banner">
          <span>大文件仅展示前部（共 ${esc(formatBytes(f.size))}）</span>
          <button type="button" class="ghost compact"
            onclick="openRepoPreviewDrawer({ projectId: repoDrawer.projectId, repoId: repoDrawer.repoId, path: repoDrawer.path, worktree: repoDrawer.worktree, revision: repoDrawer.revision, lines: repoDrawer.lines }, { full: true })">加载更多</button>
        </div>` : "";

    let surface = "";
    if (repoDrawer.viewMode === "diff" && hasDiff) {
      const both = Boolean(st.staged && st.unstaged);
      const bar = `<div class="repo-diff-toolbar">
        ${both ? `<div class="guideline-view-toggle">
          <button type="button" class="ghost compact ${!repoDrawer.diffStaged ? "active" : ""}"
            onclick="setRepoDrawerViewMode('diff', false)">未暂存</button>
          <button type="button" class="ghost compact ${repoDrawer.diffStaged ? "active" : ""}"
            onclick="setRepoDrawerViewMode('diff', true)">已暂存</button>
        </div>` : `<span class="muted">${st.untracked ? "未跟踪新文件" : repoDrawer.diffStaged ? "已暂存变更" : "工作区变更"}</span>`}
        ${repoDrawer.diffData ? `<span class="gd-stat"><b class="added">+${repoDrawer.diffData.additions}</b> <b class="removed">-${repoDrawer.diffData.deletions}</b></span>` : ""}
      </div>`;
      const diffBody = repoDrawer.diffLoading
        ? `<div class="viewer-loading"><i></i></div>`
        : renderGitInlineDiffHtml(repoDrawer.diffData);
      surface = `<div class="repo-file-surface repo-diff-surface">${bar}${diffBody}</div>`;
    } else if (f.kind === "image" || (f.kind === "svg" && repoDrawer.viewMode === "preview")) {
      surface = `<div class="repo-file-surface repo-media-surface">
        <div class="doc-image"><img src="${esc(inlineUrl)}" alt="${esc(f.name)}"
          style="cursor:zoom-in" onclick="openImagePreview(this.src, this.alt)"></div>
      </div>`;
    } else if (f.kind === "audio") {
      surface = `<div class="repo-file-surface repo-media-surface"><audio controls src="${esc(inlineUrl)}" style="width:100%"></audio></div>`;
    } else if (f.kind === "video") {
      surface = `<div class="repo-file-surface repo-media-surface"><video controls src="${esc(inlineUrl)}" style="max-width:100%;max-height:60vh;border-radius:8px"></video></div>`;
    } else if (f.kind === "pdf") {
      surface = `<div class="repo-file-surface repo-html-surface"><iframe title="${esc(f.name)}" src="${esc(inlineUrl)}"></iframe></div>`;
    } else if (f.kind === "binary") {
      surface = `<div class="repo-file-surface"><div class="empty">二进制文件（${esc(formatBytes(f.size))}），请点击「下载」查看。</div></div>`;
    } else if (f.kind === "markdown" && repoDrawer.viewMode === "preview") {
      const mdHtml = markdownPreviewHtml(f.content || "", {
        imageResolver: src => {
          const resolved = resolveRepoRelativePath(f.path, src);
          return resolved ? repoRawFileUrl(resolved, {
            inline: true, projectId: repoDrawer.projectId, repoId: repoDrawer.repoId,
            worktree: repoDrawer.worktree, revision: repoDrawer.revision, gitRepo: f.git_repo || "",
          }) : null;
        },
      });
      surface = `<div class="repo-file-surface repo-md-surface"><article class="markdown-body">${mdHtml}</article></div>`;
    } else if (f.kind === "html" && repoDrawer.viewMode === "preview") {
      surface = `<div class="repo-file-surface repo-html-surface">
        <iframe sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
          referrerpolicy="no-referrer" title="${esc(f.name)}" src="${esc(inlineUrl)}"></iframe>
      </div>`;
    } else {
      surface = `<div class="repo-file-surface repo-code-surface">
        ${highlightedCodeLinesHtml(f.content || "", f.language, {
          wrap: repoDrawer.codeWrap,
          highlightLines: repoDrawer.lines,
        })}
      </div>`;
    }
    bodyHtml = `${subBar}${truncBanner}${surface}`;
  }

  root.innerHTML = `${headHtml}${wtBanner}${revBanner}${bodyHtml}`;
  _syncRepoRemotesTriggerState();
  postProcessRepoPreview(root);
}

if (typeof document !== "undefined") {
  document.addEventListener("click", event => {
    if (!repoRemotesPop.open) return;
    const pop = document.getElementById("repo-remotes-pop");
    if (pop && event.composedPath?.().includes(pop)) return;
    if (event.target?.closest?.("#repo-remotes-pop, #repo-remotes-btn, #repo-drawer-remotes-btn")) return;
    closeRepoRemotesPopover();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !document.querySelector("dialog[open]")) {
      if (repoRemotesPop.open) {
        closeRepoRemotesPopover();
        return;
      }
      if (repoDrawer.open) {
        closeRepoPreviewDrawer();
      }
    }
  });
}
if (typeof window !== "undefined") {
  window.addEventListener("resize", () => {
    if (repoRemotesPop.open) positionRepoRemotesPopover();
  });
}
