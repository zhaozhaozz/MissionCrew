/* ---- URL 路由:/<项目>/<视图>[/<频道>](History API,干净 URL),
   刷新与前进后退都能还原;服务端对非 API 路径统一返回本页面 ---- */
const TABS = ["chat", "board", "custom", "task-rules", "docs", "repos", "guidelines", "skills",
              "automations", "recycle-bin", "proj", "runtime-status", "settings"];
let routeApplying = false;

function parseRouteQuery(search) {
  const out = {};
  const raw = String(search || "").replace(/^\?/, "");
  if (!raw) return out;
  for (const part of raw.split("&")) {
    if (!part) continue;
    const eq = part.indexOf("=");
    const k = eq >= 0 ? part.slice(0, eq) : part;
    const v = eq >= 0 ? part.slice(eq + 1) : "";
    try { out[decodeURIComponent(k.replace(/\+/g, " "))] = decodeURIComponent(v.replace(/\+/g, " ")); }
    catch (_) { out[k] = v; }
  }
  return out;
}

function emptyRoute(project = null, tab = "chat") {
  return { project, tab, globalScope: false, chan: null, doc: null, task: null, dashboard: null,
           guideline: undefined, skill: undefined, skillFile: null,
           automation: undefined, section: null,
           repo: null, repoMode: null, repoFile: null, repoPath: "",
           repoGit: "", repoWorktree: "", repoRev: "", repoLines: null };
}

function parsePath() {
  // 兼容旧的 hash 链接(/#/default/settings):路径为根时读 hash
  const raw = location.pathname !== "/"
    ? `${location.pathname}${location.search || ""}${location.hash || ""}`
    : (location.hash || "").replace(/^#/, "");
  const resource = missionCrewResourceReference(raw);
  if (resource) {
    const route = emptyRoute(resource.projectId);
    const [id, ...rest] = resource.segments;
    if (resource.type === "documents") {
      route.tab = "docs"; route.doc = resource.segments.join("/") || null;
    } else if (resource.type === "channels") {
      route.tab = "chat"; route.chan = id || null;
    } else if (resource.type === "tasks") {
      route.tab = "board"; route.task = id || null;
    } else if (resource.type === "dashboards") {
      // 自动处理规则页挂在内置任务看板下:/dashboards/tasks/auto-rules
      route.tab = !id || id === "tasks"
        ? (id === "tasks" && rest[0] === "auto-rules" ? "task-rules" : "board") : "custom";
      route.dashboard = id || "tasks";
    } else if (resource.type === "guidelines") {
      route.tab = "guidelines"; route.guideline = id || null;
    } else if (resource.type === "skills") {
      route.tab = "skills"; route.skill = id || null;
      route.skillFile = rest.join("/") || null;
    } else if (resource.type === "repos") {
      route.tab = "repos";
      route.repo = id || null;
      route.repoPath = rest.join("/") || "";
      route.repoMode = resource.query?.mode || "files";
      route.repoGit = resource.query?.git || "";
      route.repoWorktree = resource.query?.wt || "";
      route.repoRev = resource.query?.rev || "";
      route.repoLines = resource.lines || null;
    } else if (resource.type === "automations") {
      route.tab = "automations"; route.automation = id || null;
    } else if (resource.type === "recycle-bin") {
      route.tab = "recycle-bin";
    } else if (resource.type === "settings") {
      // 项目设置页:/settings/<分区> 打开后滚到页面上 id 为 sec-proj-<分区> 的区块
      route.tab = "proj"; route.section = id || null;
    }
    return route;
  }
  const parts = raw.split(/[?#]/, 1)[0].replace(/^\/+/, "").split("/").map(value => {
    try { return decodeURIComponent(value); } catch (_) { return value; }
  });
  if (parts[0] === "global-settings" && parts[1] === "guidelines") {
    return { ...emptyRoute(null, "guidelines"), globalScope: true, guideline: parts[2] || null };
  }
  if (parts[0] === "global-settings" && parts[1] === "skills") {
    return { ...emptyRoute(null, "skills"), globalScope: true,
             skill: parts[2] || null, skillFile: parts.slice(3).filter(Boolean).join("/") || null };
  }
  const isRepos = parts[1] === "repos";
  const query = isRepos ? parseRouteQuery(location.search) : {};
  return { ...emptyRoute(parts[0] || null,
             TABS.includes(parts[1]) ? parts[1] : "chat"),
           chan: parts.slice(2).join("/") || null,
           repo: isRepos ? (parts[2] || null) : null,
           repoMode: isRepos ? (query.mode || null) : null,
           repoFile: isRepos ? (query.file || null) : null,
           repoGit: isRepos ? (query.git || "") : "",
           repoWorktree: isRepos ? (query.wt || "") : "" };
}

/* ---- 浏览器标签标题:<当前条目>-<项目>-MissionCrew,过长的部分截断成「...」。
   条目按页签取当前打开的频道/任务/面板/文档/准则/Skill/自动化,没有具体条目时用
   页面名;随 URL 同步与侧栏重绘更新,名字异步加载到位后也会补上。 ---- */
const TITLE_ITEM_MAX = 20;
const TITLE_PROJECT_MAX = 16;

function titlePart(text, max) {
  const chars = Array.from(String(text || "").trim());
  if (chars.length <= max) return chars.join("");
  return chars.slice(0, max).join("").trimEnd() + "...";
}

function currentTitleItem() {
  const shortId = id => String(id || "").replace(`${currentProject}:`, "");
  switch (currentTab) {
    case "chat": {
      const channel = (overview.channels || []).find(item => item.id === currentChan);
      return channel ? `#${channel.name || shortId(channel.id)}` : "频道";
    }
    case "board":
      return currentTaskDetail?.task?.title || "任务看板";
    case "custom": {
      const board = projBoards().find(item => item.id === currentCustomBoard);
      return board ? (board.name || shortId(board.id)) : "自定义面板";
    }
    case "task-rules": return "自动处理规则";
    case "docs":
      return docSelected ? docSelected.split("/").pop() : "文档";
    case "repos": {
      const rs = typeof repoState !== "undefined" ? repoState : null;
      const repo = (projObj()?.repos || []).find(item => item.id === rs?.repoId);
      if (rs?.mode === "files" && rs?.selectedFile)
        return rs.selectedFile.split("/").pop();
      return repo ? (repo.name || repo.id) : "本地代码仓";
    }
    case "guidelines":
      if (typeof guidelineScope !== "undefined" && guidelineScope === "global")
        return selectedGuidelineName ? `${selectedGuidelineName} (全局准则)` : "全局准则";
      return selectedGuidelineName || "准则";
    case "skills": {
      const isGlobal = typeof skillScope !== "undefined" && skillScope === "global";
      const list = isGlobal ? globalSkills() : effectiveProjSkills();
      const skill = list.find(item => item.id === selectedSkillId);
      if (isGlobal) return skill ? `${skill.name || skill.id} (全局 Skill)` : "全局 Skill";
      return skill ? (skill.name || skill.id) : "Skill";
    }
    case "automations": {
      const automation = projAutomations().find(item => item.id === selectedAutomationId);
      return automation ? (automation.name || shortId(automation.id)) : "自动化";
    }
    case "recycle-bin": return "项目回收站";
    case "proj": return "项目设置";
    case "runtime-status": return "运行状态";
    case "settings": return "全局设置";
    default: return "";
  }
}

function isGlobalConfigSubpage() {
  return (currentTab === "guidelines" && typeof guidelineScope !== "undefined" && guidelineScope === "global")
    || (currentTab === "skills" && typeof skillScope !== "undefined" && skillScope === "global");
}

function updateDocumentTitle() {
  const project = projObj();
  const parts = isGlobalConfigSubpage()
    ? [titlePart(currentTitleItem(), TITLE_ITEM_MAX)]
    : currentProject
      ? [titlePart(currentTitleItem(), TITLE_ITEM_MAX),
         titlePart(project?.name || currentProject, TITLE_PROJECT_MAX)]
      : [];
  // 页面在后台期间结束的任务数作前缀,回到页面清零(见 notifications.js)
  document.title = notifyTitlePrefix() + [...parts.filter(Boolean), "MissionCrew"].join("-");
}

function syncUrl(push = true) {
  updateDocumentTitle();
  // 首次路由还原完成前不写 URL:否则加载期的默认频道选择会先把
  // 原始地址(如 /default/settings)覆写成 chat,刷新就回不去了
  if (!routeRestored || routeApplying || (!currentProject && !isGlobalConfigSubpage())) return;
  let path = currentProject ? `/${encodeURIComponent(currentProject)}/${currentTab}` : "/";
  if (currentTab === "chat" && currentChan)
    path = missionCrewResourceUrl(currentProject, "channels",
      currentChan.replace(`${currentProject}:`, ""));
  if (currentTab === "board")
    path = currentTaskId
      ? missionCrewResourceUrl(currentProject, "tasks", currentTaskId)
      : missionCrewResourceUrl(currentProject, "dashboards", "tasks");
  if (currentTab === "task-rules")
    path = missionCrewResourceUrl(currentProject, "dashboards", "tasks", "auto-rules");
  if (currentTab === "custom")
    path = missionCrewResourceUrl(currentProject, "dashboards",
      ...(currentCustomBoard ? [currentCustomBoard.replace(`${currentProject}:`, "")] : []));
  if (currentTab === "docs" && docMode !== "new" && !docViewer.viewingRevision)
    path = missionCrewDocumentUrl(currentProject, docSelected || "");
  if (currentTab === "repos") {
    const rs = typeof repoState !== "undefined" ? repoState : null;
    const segments = [];
    if (rs?.repoId) {
      segments.push(rs.repoId);
      if (rs.mode === "files" && rs.selectedFile) {
        segments.push(...String(rs.selectedFile).split("/").filter(Boolean));
      }
    }
    path = missionCrewResourceUrl(currentProject, "repos", ...segments);
    const qsParts = [];
    if (rs?.mode && rs.mode !== "files") qsParts.push(`mode=${encodeURIComponent(rs.mode)}`);
    if (rs?.selectedGitRepo) qsParts.push(`git=${encodeURIComponent(rs.selectedGitRepo)}`);
    if (rs?.worktree) qsParts.push(`wt=${encodeURIComponent(rs.worktree)}`);
    if (rs?.mode === "files" && rs?.selectedFileRev) qsParts.push(`rev=${encodeURIComponent(rs.selectedFileRev)}`);
    if (qsParts.length) path += `?${qsParts.join("&")}`;
    if (rs?.mode === "files" && rs?.selectedFile && rs?.highlightLines?.start) {
      const hl = rs.highlightLines;
      path += hl.end > hl.start ? `#L${hl.start}-L${hl.end}` : `#L${hl.start}`;
    }
  }
  if (currentTab === "guidelines") {
    path = typeof guidelineScope !== "undefined" && guidelineScope === "global"
      ? "/global-settings/guidelines" + (selectedGuidelineName ? `/${encodeURIComponent(selectedGuidelineName)}` : "")
      : missionCrewResourceUrl(currentProject, "guidelines",
          ...(selectedGuidelineName ? [selectedGuidelineName] : []));
  }
  if (currentTab === "skills") {
    path = typeof skillScope !== "undefined" && skillScope === "global"
      ? "/global-settings/skills" + (selectedSkillId ? `/${encodeURIComponent(selectedSkillId)}` : "")
        + (selectedSkillId && skillOpenFile
          ? "/" + skillOpenFile.split("/").map(encodeURIComponent).join("/") : "")
      : missionCrewResourceUrl(currentProject, "skills",
          ...(selectedSkillId ? [selectedSkillId] : []),
          ...(selectedSkillId && skillOpenFile ? skillOpenFile.split("/") : []));
  }
  if (currentTab === "automations")
    path = missionCrewResourceUrl(currentProject, "automations",
      ...(selectedAutomationId
        ? [selectedAutomationId.replace(`${currentProject}:`, "")] : []));
  if (currentTab === "recycle-bin")
    path = missionCrewResourceUrl(currentProject, "recycle-bin");
  if (currentTab === "proj")
    path = missionCrewResourceUrl(currentProject, "settings");
  const currentFull = location.pathname + (location.search || "") + (location.hash || "");
  if (currentFull === path) return;
  if (push) history.pushState(null, "", path);      // 用户操作:产生历史记录
  else history.replaceState(null, "", path);        // 规范化:不产生历史记录
}

async function applyRoute() {
  const r = parsePath();
  if (!r.globalScope) {
    if (!r.project) { syncUrl(false); return; }
    if (!overview.projects.some(p => p.id === r.project)) {
      syncUrl(false);
      return;
    }
  }
  routeApplying = true;
  try {
    // 任一步骤被未保存修改守卫取消时，跳过后续切换，最后统一把 URL 规范回当前状态
    let cancelled = false;
    if (!r.globalScope && r.project !== currentProject) {
      const switched = await setProject(r.project, false);
      if (switched === false) cancelled = true;   // 用户选择保留未保存修改，取消跳转
    }

    if (!cancelled && !r.globalScope && r.tab === "chat") {
      const findChannel = () => projChannels().find(item =>
        item.id === r.chan || item.id === `${r.project}:${r.chan}`)
        || (!r.chan ? projChannels()[0] : null);
      let channel = findChannel();
      if (!channel && r.chan && channelFilter !== "all") {
        // 当前筛选的列表里取不到(如归档频道):按全部重拉再找;是否放宽筛选由下面统一判定,
        // 仍找不到(已删除或写错)就按原筛选重拉,不留下任何改动
        const previous = channelFilter;
        channelFilter = "all";
        await refreshChannels();
        channel = findChannel();
        channelFilter = previous;
        if (!channel) await refreshChannels();
      }
      // 目标频道在所选筛选之外时临时放宽(不保存);先于 selectChannel,它才不会立刻还原
      if (channel) holdChannelFilterFor(channel);
      if (channel && channel.id !== currentChan) selectChannel(channel.id, false);
    }

    const documentChanged = r.tab === "docs" && r.doc !== docSelected;
    if (!cancelled && documentChanged && !await confirmDocDiscard()) cancelled = true;
    const nextGuidelineScope = r.globalScope ? "global" : "project";
    const guidelineChanged = r.tab === "guidelines"
      && (nextGuidelineScope !== guidelineScope
          || (r.guideline && selectedGuidelineName !== undefined && r.guideline !== selectedGuidelineName));
    if (!cancelled && guidelineChanged && !await guidelineViewer.confirmDiscard())
      cancelled = true;
    const routeAutomation = r.tab === "automations" ? projAutomations().find(item =>
      item.id === r.automation || item.id === `${r.project}:${r.automation}`) : null;
    const automationChanged = r.tab === "automations" && automationEditingId !== undefined
      && (routeAutomation?.id ?? null) !== automationEditingId;
    if (!cancelled && automationChanged && !await confirmAutomationDiscard()) cancelled = true;
    if (!cancelled) {
    if (r.tab === "docs") {
      docSelected = r.doc;
      docMode = "view";
      docViewer.activate();
    }
    if (r.tab === "repos" && typeof repoState !== "undefined") {
      const repos = projObj()?.repos || [];
      const targetRepoId = repos.some(item => item.id === r.repo)
        ? r.repo : (repos[0]?.id || null);
      const repoChanged = repoState.repoId !== targetRepoId
        || repoState.worktree !== (r.repoWorktree || "")
        || repoState.projectId !== currentProject;
      if (repoChanged) {
        resetRepoBrowserState();
        repoState.projectId = currentProject;
        repoState.repoId = targetRepoId;
        repoState.worktree = r.repoWorktree || "";
      }
      repoState.mode = ["files", "changes", "graph", "worktrees"].includes(r.repoMode)
        ? r.repoMode : "files";
      repoState.selectedGitRepo = r.repoGit || "";
      repoState.selectedFile = r.repoFile || null;
      repoState.pendingInspectPath = r.repoPath || "";
      repoState.pendingInspectRev = r.repoRev || "";
      repoState.highlightLines = r.repoLines || null;
      repoState.selectedFileRev = r.repoRev || "";
    }
    if (r.tab === "custom") {
      const board = projBoards().find(item =>
        item.id === r.dashboard || item.id === `${r.project}:${r.dashboard}`);
      currentCustomBoard = board?.id || null;
      customBoardEditing = false;
      boardEditorVisible = false;
    }
    if (r.tab === "guidelines") {
      const pool = r.globalScope ? globalGuidelines() : effectiveProjGuidelines();
      const next = pool.some(item => item.name === r.guideline) ? r.guideline : undefined;
      if (nextGuidelineScope !== guidelineScope || next !== selectedGuidelineName) {
        guidelineScope = nextGuidelineScope;
        selectedGuidelineName = next;
        guidelineViewer.activate();
      }
    }
    if (r.tab === "skills") {
      const nextSkillScope = r.globalScope ? "global" : "project";
      if (nextSkillScope !== skillScope) {
        skillScope = nextSkillScope;
        skillLibraryInfo = null;
      }
      resetSkillHistoryState();
      const pool = r.globalScope ? globalSkills() : effectiveProjSkills();
      selectedSkillId = pool.some(item => item.id === r.skill) ? r.skill : undefined;
      skillOpenFile = selectedSkillId ? r.skillFile : null;
    }
    if (r.tab === "automations") {
      if (automationChanged) clearAutomationEditState();
      selectedAutomationId = routeAutomation?.id;
    }

    if (r.tab !== "board" || !r.task) closeTaskDialog(false);
    if (r.tab !== currentTab) switchTab(r.tab, { keepScope: true });
    else if (documentChanged) await renderDocuments();
    else if (r.tab === "repos") await renderRepoBrowser(true);
    else if (r.tab === "custom") renderCustomBoards(true);
    else if (r.tab === "guidelines") renderGuidelinesPage(true);
    else if (r.tab === "skills") renderSkillsPage(true);
    else if (r.tab === "automations") renderAutomationPage(true);
    else if (r.tab === "recycle-bin") renderRecycleBin(true);

    if (r.tab === "board" && r.task) {
      await ensureTasksLoaded();
      let task = projTasks().find(item => item.id === r.task);
      if (!task && taskFilter !== "all") {
        // 直链归档任务:当前筛选的列表里取不到,切到全部并重拉后再试
        taskFilter = "all";
        localStorage.setItem("mc.taskFilter", taskFilter);
        await refreshTasks();
        renderBoard();
        task = projTasks().find(item => item.id === r.task);
      }
      if (task) await openTask(task.id, false);
    }
    if (r.tab === "proj" && r.section) revealProjSection(r.section);
    }
  } finally {
    routeApplying = false;
  }
  syncUrl(false);   // 规范化(清掉无效项目/资源段、旧 hash)
}

function openMissionCrewResourceLink(event, target) {
  // 带修饰键的点击交还浏览器(新标签页/新窗口打开完整页面)
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return true;
  event.preventDefault();
  const resource = missionCrewResourceReference(target);
  if (!resource || !overview.projects.some(project => project.id === resource.projectId)) {
    toast("找不到 MissionCrew 资源", "error");
    return false;
  }
  // 本项目的 Task 链接在当前页面上直接弹出详情，不切到任务看板；
  // 只有在看板页上才把 Task 写进 URL，与点看板卡片一致
  const [taskId] = resource.segments;
  if (resource.type === "tasks" && taskId && resource.projectId === currentProject) {
    openTask(taskId, currentTab === "board").catch(() => {});
    return false;
  }
  // 本地代码仓文件/目录链接:在消息或其他页面点击时从右侧弹出预览侧栏,不打断当前上下文;
  // 侧栏顶部可一键跳转到正式的代码仓阅览页
  if (resource.type === "repos" && resource.segments[0]
      && currentTab !== "repos" && typeof openRepoPreviewDrawer === "function") {
    openRepoPreviewDrawer(resource);
    return false;
  }
  history.pushState(null, "", resource.url);
  void applyRoute();
  return false;
}

/* 页面地址链接(/<项目>/<页面>):与资源链接一样在当前页内跳转。 */
function openMissionCrewPageLink(event, target) {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return true;
  event.preventDefault();
  const page = missionCrewPageReference(target);
  // 第一段不是项目:它其实是文档库里从根写起的路径,照文档链接处理
  if (!page || !overview.projects.some(project => project.id === page.projectId))
    return openMarkdownDocumentLink(event, target);
  history.pushState(null, "", page.url);
  void applyRoute();
  return false;
}

/* 项目设置页滚到指定分区。区块本身是静态的,但上方的表单和表格是异步填充的,
   填完会把目标往下推,所以等一拍再滚(与侧栏的 gotoProjSection 同一做法)。 */
function revealProjSection(section) {
  if (!/^[\w-]+$/.test(section)) return;
  setTimeout(() => scrollToSec(`sec-proj-${section}`), 300);
}

window.addEventListener("popstate", applyRoute);

async function setProject(id, updateRoute = true) {
  if (id !== currentProject && !await confirmDiscardUnsaved()) {
    // 用户取消：还原顶部项目选择框，保持当前项目
    const select = document.getElementById("proj-sel");
    if (select && currentProject) select.value = currentProject;
    return false;
  }
  currentProject = id;
  localStorage.setItem("mc.project", id);
  releaseChannelFilterHold(null, { refresh: false });   // 新项目的频道按所选筛选拉取
  await loadProjectScope();   // 角色/频道/面板等项目内数据换成新项目的
  saveCurrentChannelDraft();
  currentChan = null; lastMsgId = 0; lastMsgDate = "";
  firstMsgId = 0; chanHasEarlier = false;
  resetChatComposerUi();
  currentCustomBoard = null; customBoardEditing = false; boardEditMode = false;
  if (typeof guidelineScope !== "undefined") guidelineScope = "project";
  selectedGuidelineName = undefined;
  guidelineViewer.reset();
  if (typeof skillScope !== "undefined") skillScope = "project";
  selectedSkillId = undefined;
  selectedAutomationId = undefined;
  automationEditingId = undefined;
  automationInitialFormSnapshot = "";
  resetSkillHistoryState();
  skillMarkdownMode = "preview";
  skillOpenFile = null;
  skillLibraryInfo = null;
  skillFolderImportOpen = false;
  recycleBinItems = [];
  configChatSelection = null;
  clearConfigChatUploads();
  configEditorDirty.guidelines = false;
  configEditorDirty.skills = false;
  document.getElementById("msgs").innerHTML = "";
  roleColor = Object.fromEntries(projRoles().map(r => [r.id, r.color || "#888"]));
  docFiles = []; docFilesMeta = []; docSelected = null;
  if (typeof docFilesVersion === "number") docFilesVersion += 1;
  if (typeof docFilesLoadedProject !== "undefined") {
    docFilesLoadedProject = null;
    docFilesLoadedAt = 0;
  }
  docMode = "view";
  docViewer.reset();
  docExpanded.clear();
  if (typeof resetRepoBrowserState === "function") resetRepoBrowserState();
  if (typeof closeRepoPreviewDrawer === "function") closeRepoPreviewDrawer();
  closeTaskDialog(false);
  renderSidebar(); renderBoard(); renderCustomBoards(); renderTaskRulesPage();
  if (currentTab === "proj") renderProjSettings();
  if (currentTab === "docs") renderDocuments();
  else if (currentTab === "repos" && typeof renderRepoBrowser === "function") renderRepoBrowser(true);
  else if (currentTab === "automations") renderAutomationPage(true);
  else if (currentTab === "recycle-bin") renderRecycleBin(true);
  else if (!sideCollapsed.has("docs") && !isMobileSidebarClosed())
    loadDocFiles().then(changed => { if (changed) renderSidebar(); });
  renderProjectConfigPage(currentTab, true);
  const chans = projChannels();
  if (chans.length) selectChannel(chans[0].id, false);
  if (updateRoute) syncUrl();
  return true;
}

function switchTab(tab, options = {}) {
  const previousTab = currentTab;
  if (!options.keepScope) {
    if (tab === "guidelines" && typeof guidelineScope !== "undefined" && guidelineScope === "global") {
      guidelineScope = "project";
      selectedGuidelineName = undefined;
      guidelineViewer.activate();
    }
    if (tab === "skills" && typeof skillScope !== "undefined" && skillScope === "global") {
      skillScope = "project";
      selectedSkillId = undefined;
      resetSkillHistoryState();
      skillOpenFile = null;
      skillLibraryInfo = null;
    }
  }
  currentTab = tab;
  if (previousTab !== tab) configChatSelection = null;
  if (previousTab === "repos" && tab !== "repos" && typeof closeRepoRemotesPopover === "function") {
    closeRepoRemotesPopover("page");
  }
  // 看板自己取数;任务列表(直链详情等用)不参与其他页面的轮询,进入看板时拉一次
  if (tab === "board" && previousTab !== "board") {
    renderBoard();
    void refreshTasks();
  }
  document.getElementById("chat-view").style.display = tab === "chat" ? "flex" : "none";
  document.getElementById("board-view").style.display = tab === "board" ? "flex" : "none";
  document.getElementById("custom-view").style.display = tab === "custom" ? "block" : "none";
  document.getElementById("task-rules-view").style.display =
    tab === "task-rules" ? "block" : "none";
  document.getElementById("docs-view").style.display = tab === "docs" ? "block" : "none";
  const repoViewEl = document.getElementById("repo-view");
  if (repoViewEl) repoViewEl.style.display = tab === "repos" ? "flex" : "none";
  document.getElementById("guidelines-view").style.display = tab === "guidelines" ? "block" : "none";
  document.getElementById("skills-view").style.display = tab === "skills" ? "block" : "none";
  document.getElementById("automations-view").style.display =
    tab === "automations" ? "block" : "none";
  document.getElementById("recycle-bin-view").style.display =
    tab === "recycle-bin" ? "block" : "none";
  document.getElementById("proj-view").style.display = tab === "proj" ? "block" : "none";
  document.getElementById("runtime-status-view").style.display =
    tab === "runtime-status" ? "block" : "none";
  document.getElementById("settings-view").style.display = tab === "settings" ? "block" : "none";
  // 全局设置是独立导航项；项目设置是 ⚙；项目内容位于可折叠分区。
  // 任务看板是面板分区中的内置项，因此 board/custom/task-rules 都激活面板标题。
  const isGlobalSub = isGlobalConfigSubpage();
  document.getElementById("nav-settings").classList.toggle("active", tab === "settings" || isGlobalSub);
  document.getElementById("nav-recycle-bin").classList.toggle(
    "active", tab === "recycle-bin");
  document.getElementById("nav-runtime-status").classList.toggle(
    "active", tab === "runtime-status");
  document.getElementById("proj-cfg").classList.toggle("active", tab === "proj");
  document.getElementById("sec-channels").classList.toggle("active", tab === "chat");
  document.getElementById("sec-boards").classList.toggle(
    "active", tab === "board" || tab === "custom" || tab === "task-rules");
  document.getElementById("sec-docs").classList.toggle("active", tab === "docs");
  document.getElementById("sec-resources")?.classList.toggle("active", tab === "repos");
  document.getElementById("sec-guides").classList.toggle("active", tab === "guidelines" && !isGlobalSub);
  document.getElementById("sec-skills").classList.toggle("active", tab === "skills" && !isGlobalSub);
  document.getElementById("sec-automations").classList.toggle("active", tab === "automations");
  if (tab === "chat") {
    void refreshChannelTasks();
    if (typeof refreshChatCredentials === "function") void refreshChatCredentials();
  }
  if (tab === "proj") renderProjSettings();
  if (tab === "custom") renderCustomBoards(true);
  if (tab === "task-rules") renderTaskRulesPage(true);
  if (tab === "docs") renderDocuments();
  if (tab === "repos" && typeof closeRepoPreviewDrawer === "function") closeRepoPreviewDrawer();
  if (tab === "repos" && typeof renderRepoBrowser === "function") renderRepoBrowser();
  if (tab === "automations") renderAutomationPage(true);
  if (tab === "recycle-bin") renderRecycleBin();
  renderProjectConfigPage(tab);
  renderSidebar();
  if (tab === "settings") renderGlobalSettings();
  if (tab === "runtime-status") renderRuntimeStatus(true);
  updateConfigChatContext();
  syncUrl();
}

/* ---- 分层加载 ----
   /api/overview 只含全局数据(projects/backends/role_templates/global_guidelines/global_skills);
   角色/面板/数据源/自动化/全局停用项走项目内总览,频道/任务按当前筛选状态另取。
   每个加载器在响应落地时校验项目与筛选未变,避免竞态覆盖。 */
async function loadProjectScope() {
  if (!currentProject) {
    overview.roles = []; overview.channels = []; overview.boards = [];
    overview.board_sources = []; overview.automations = []; overview.tasks = [];
    overview.disabled_global_guidelines = []; overview.disabled_global_skills = [];
    channelCounts = null; taskCounts = null; tasksScopeKey = null;
    return;
  }
  const project = currentProject;
  const [scope] = await Promise.all([
    fetch(`/api/projects/${encodeURIComponent(project)}/overview`)
      .then(r => r.ok ? r.json() : null),
    refreshChannels(),
    // 任务列表只在任务看板打开时参与轮询,其余页面不拉取;
    // 聊天页只拉当前频道绑定的 Task(服务端按频道过滤)
    currentTab === "board" ? refreshTasks() : null,
    currentTab === "chat" ? refreshChannelTasks() : null,
    currentTab === "chat" && typeof refreshChatCredentials === "function"
      ? refreshChatCredentials() : null,
  ]);
  if (!scope || project !== currentProject) return;
  overview.roles = scope.roles;
  overview.boards = scope.boards;
  overview.board_sources = scope.board_sources || [];
  overview.automations = scope.automations;
  overview.disabled_global_guidelines = scope.disabled_global_guidelines || [];
  overview.disabled_global_skills = scope.disabled_global_skills || [];
}

async function refreshChannels() {
  if (!currentProject) return;
  const project = currentProject, filter = channelFilter;
  const r = await fetch(`/api/projects/${encodeURIComponent(project)}` +
    `/channels?scope=${encodeURIComponent(filter)}`);
  if (!r.ok) return;
  const data = await r.json();
  if (project !== currentProject || filter !== channelFilter) return;
  overview.channels = data.channels;
  channelCounts = data.counts;
}

async function refreshTasks() {
  if (!currentProject) return;
  const project = currentProject, filter = taskFilter;
  const r = await fetch(`/api/projects/${encodeURIComponent(project)}` +
    `/tasks?scope=${encodeURIComponent(filter)}`);
  if (!r.ok) return;
  const data = await r.json();
  if (project !== currentProject || filter !== taskFilter) return;
  overview.tasks = data.tasks;
  taskCounts = data.counts;
  tasksScopeKey = `${project}:${filter}`;
}

async function ensureTasksLoaded() {
  if (tasksScopeKey !== `${currentProject}:${taskFilter}`) await refreshTasks();
}

let overviewInFlight = null;
let overviewPendingForce = false;

async function loadOverview({ background = false } = {}) {
  if (background && typeof document !== "undefined" && document.hidden) return;
  if (overviewInFlight) {
    if (!background) overviewPendingForce = true;
    return overviewInFlight;
  }
  const run = (async () => {
    const global = await (await fetch("/api/overview")).json();
    overview.projects = global.projects;
    overview.backends = global.backends;
    overview.role_templates = global.role_templates;
    overview.global_guidelines = global.global_guidelines || [];
    overview.global_skills = global.global_skills || [];
    const sel = document.getElementById("proj-sel");
    if (!overview.projects.length) {
      const emptyOpt = `<option>(无项目)</option>`;
      if (sidebarSectionCache.projSel !== emptyOpt) {
        sidebarSectionCache.projSel = emptyOpt;
        sel.innerHTML = emptyOpt;
      }
      currentProject = null;
      await loadProjectScope();
      renderSidebar(); renderBoard(); renderCustomBoards();
      updateConfigChatContext();
      if (!routeRestored && parsePath().globalScope) {
        routeRestored = true;
        applyRoute();
      }
      return;
    }
    // 项目优先级:URL hash > localStorage > 第一个项目
    const want = parsePath();
    if (want.project && overview.projects.some(p => p.id === want.project))
      currentProject = want.project;
    if (!overview.projects.some(p => p.id === currentProject))
      currentProject = overview.projects[0].id;
    await loadProjectScope();
    const selHtml = overview.projects.map(p =>
      `<option value="${esc(p.id)}" ${p.id === currentProject ? "selected" : ""}>${esc(p.name || p.id)}</option>`).join("");
    if (sidebarSectionCache.projSel !== selHtml) {
      sidebarSectionCache.projSel = selHtml;
      sel.innerHTML = selHtml;
    } else if (sel.value !== currentProject) {
      sel.value = currentProject;
    }
    roleColor = Object.fromEntries(projRoles().map(r => [r.id, r.color || "#888"]));
    renderSidebar(); renderBoard(); renderCustomBoards(); renderTaskRulesPage();
    if (currentTab === "docs" && docMode !== "new") renderDocuments(true);
    else if (currentTab === "automations") renderAutomationPage(true);
    else if (!sideCollapsed.has("docs") && !isMobileSidebarClosed())
      loadDocFiles({ background }).then(changed => { if (changed) renderSidebar(); });
    renderProjectConfigPage(currentTab);
    updateConfigChatContext();
    const chans = projChannels();
    if ((!currentChan || !chans.some(c => c.id === currentChan)) && chans.length)
      selectChannel(chans[0].id, false);
    if (!routeRestored) {         // 刷新后还原到 URL 指定的视图/频道
      routeRestored = true;
      applyRoute();
    }
  })();
  overviewInFlight = run;
  try {
    return await run;
  } finally {
    if (overviewInFlight === run) overviewInFlight = null;
    if (overviewPendingForce) {
      overviewPendingForce = false;
      void loadOverview();
    }
  }
}

// 侧栏各可折叠分区的状态跨会话记忆。
const sideCollapsed = new Set(JSON.parse(localStorage.getItem("mc.sideCollapsed") || "[]"));
const sidebarSectionCache = {};
let sidebarDirtyWhileClosed = false;

function isMobileSidebarClosed() {
  if (typeof matchMedia !== "function") return false;
  if (!matchMedia("(max-width: 820px)").matches) return false;
  const sidebar = document.getElementById("sidebar");
  return Boolean(sidebar && !sidebar.classList.contains("open"));
}

function toggleSection(sec) {
  sideCollapsed.has(sec) ? sideCollapsed.delete(sec) : sideCollapsed.add(sec);
  localStorage.setItem("mc.sideCollapsed", JSON.stringify([...sideCollapsed]));
  renderSidebar();
  if (sec === "docs" && !sideCollapsed.has("docs"))
    loadDocFiles({ background: true }).then(changed => { if (changed) renderSidebar(); });
}

// 程序性展开分区(如定位到分区内某条目),与手动展开一样记住;由调用方随后渲染侧栏
function expandSection(sec) {
  if (!sideCollapsed.delete(sec)) return;
  localStorage.setItem("mc.sideCollapsed", JSON.stringify([...sideCollapsed]));
}

function _secState(sec, listId, countId, count) {
  const closed = sideCollapsed.has(sec);
  const head = document.getElementById(`sec-${sec}`);
  const caret = head?.querySelector(".caret");
  const nextCaret = closed ? "▸" : "▾";
  if (caret && caret.textContent !== nextCaret) caret.textContent = nextCaret;
  const cnt = document.getElementById(countId);
  const nextCount = count ? String(count) : "";
  if (cnt && cnt.textContent !== nextCount) cnt.textContent = nextCount;
  const list = document.getElementById(listId);
  const nextDisplay = closed ? "none" : "block";
  if (list && list.style.display !== nextDisplay) list.style.display = nextDisplay;
  return closed;
}

function syncSidebarHtml(cacheKey, elementId, html) {
  if (sidebarSectionCache[cacheKey] === html) return false;
  sidebarSectionCache[cacheKey] = html;
  document.getElementById(elementId).innerHTML = html;
  return true;
}

function renderRoleBar() {
  const roleHelp = document.getElementById("role-help-text");
  const helpText = peerModeProject()
    ? "输入 @ 后从列表选择角色；本项目没有主控，必须 @ 至少一个角色，多个角色各自启动；"
      + "发送后本频道记住所点角色，自动带到下一条开头，点其他角色即切换"
    : "输入 @ 后从列表选择角色；单个角色直接执行，多个角色交给主控协调";
  if (roleHelp && roleHelp.textContent !== helpText) roleHelp.textContent = helpText;
  const roleBarKey = JSON.stringify([
    currentProject || "",
    activeProjRoles().map(r => [r.id, r.name || "", r.color || "#888"]),
  ]);
  if (sidebarSectionCache.roleBarKey !== roleBarKey) {
    sidebarSectionCache.roleBarKey = roleBarKey;
    document.getElementById("role-bar").innerHTML = activeProjRoles().map(r =>
      `<button data-role-id="${esc(r.id)}" data-role-card="${esc(r.id)}"
         onclick="insertMention(this.dataset.roleId)">
         <span class="role-dot" style="background:${esc(r.color || "#888")}"></span>@${esc(r.id)} ${esc(r.name)}
         <span class="role-running-marker" data-runtime-project="${esc(currentProject || "")}"
           data-runtime-role="${esc(r.id)}" hidden><i></i>运行中</span>
         <span class="role-background-marker" data-runtime-project="${esc(currentProject || "")}"
           data-runtime-role="${esc(r.id)}" hidden></span></button>`).join("");
  }
}

function renderSidebar() {
  updateDocumentTitle();   // 名字随总览轮询到位,标题一起刷新
  renderNotifyButton();
  renderRoleBar();
  renderChannelState();
  // 移动端侧栏抽屉关闭时只更新可见的标题/角色栏/频道头,抽屉内列表延迟到打开抽屉时再画
  if (isMobileSidebarClosed()) {
    sidebarDirtyWhileClosed = true;
    refreshRuntimeIndicators();
    return;
  }
  sidebarDirtyWhileClosed = false;
  const scrollState = captureScrollPositions(["#side-scroll"]);
  let sidebarMutated = false;
  prepareDocSidebarReveal();   // 新打开的文档:先展开其分区与目录,渲染后再滚进视野
  // 频道 -> 聊天
  const chans = visibleProjChannels();
  if (!_secState("channels", "chan-list", "cnt-channels", chans.length)) {
    const chanKey = JSON.stringify([
      currentProject || "", currentTab === "chat" ? (currentChan || "") : "", channelFilter,
      [...collapsedChannelGroups],
      chans.map(c => [c.id, c.name || "", Boolean(c.archived), c.purpose || "",
                      c.content_kind || "", c.content_key || ""]),
    ]);
    if (sidebarSectionCache.chanKey !== chanKey) {
      sidebarSectionCache.chanKey = chanKey;
      document.getElementById("chan-list").innerHTML = channelSidebarHtml(chans)
        || `<div class="empty" style="padding-left:20px">该筛选下暂无频道</div>`;
      sidebarMutated = true;
    } else {
      refreshChannelRunningMarkers();
      refreshChannelCallbackMarkers();
    }
  }
  renderChannelFilter();
  // 面板 -> 内置任务看板 + 项目自定义面板。
  const panels = projPanels();
  if (!_secState("boards", "board-list", "cnt-boards", panels.length)) {
    // 自动处理规则是项目级配置,挂在内置任务看板下;有规则时才显示入口
    const ruleCount = projTaskRules().length;
    const rulesItem = ruleCount
      ? `<div class="side-item panel-item panel-subitem ${currentTab === "task-rules" ? "selected" : ""}"
              onclick="openTaskRulesPage()" title="新建任务命中条件时自动派发的规则">
           <span class="panel-name">⚡ 自动处理规则</span><span class="panel-count">${ruleCount}</span></div>`
      : "";
    const panelItems = panels.map(panel => panel.builtin
      ? `<div class="side-item panel-item ${currentTab === "board" ? "selected" : ""}"
              data-kind="tasks" data-id="${esc(panel.id)}"
              onclick="openPanelFromSidebar(this.dataset.kind,this.dataset.id)"
              title="${esc(panel.description)}"><span class="panel-name">▦ ${esc(panel.name)}</span><span class="builtin-badge">内置</span></div>${rulesItem}`
      : `<div class="side-item panel-item ${panel.id === currentCustomBoard && currentTab === "custom" ? "selected" : ""}"
              data-kind="custom" data-id="${esc(panel.id)}"
              onclick="openPanelFromSidebar(this.dataset.kind,this.dataset.id)"
              title="${esc(panel.description || "")}"><span class="panel-name">${panel.kind === "taskboard" ? "▤" : "▦"} ${esc(panel.name || panel.id)}</span>
          <span class="channel-item-actions">
            <button class="channel-more" type="button" aria-label="面板操作" title="面板操作"
              onclick="togglePanelActions(event,this)">•••</button>
            <span class="channel-actions-menu" hidden onclick="event.stopPropagation()">
              <button type="button" data-id="${esc(panel.id)}"
                onclick="editPanelFromSidebar(this.dataset.id)">编辑面板</button>
              <button class="danger-text" type="button" data-id="${esc(panel.id)}"
                onclick="deletePanelFromSidebar(this.dataset.id)">删除面板</button>
            </span>
          </span></div>`
    ).join("");
    const emptyAction = !currentProject
      ? `<div class="empty" style="padding-left:20px">暂无面板</div>`
      : projBoards().length ? ""
      : `<div class="side-item" onclick="openNewBoardDialog()">＋ 新建面板…</div>`;
    if (syncSidebarHtml("boards", "board-list", panelItems + emptyAction)) sidebarMutated = true;
  }
  // 文档 -> 文档库视图
  if (!_secState("docs", "doc-list", "cnt-docs", docFiles.length)) {
    const docKey = JSON.stringify([
      currentProject || "", typeof docFilesVersion === "number" ? docFilesVersion : 0,
      currentTab === "docs" ? (docSelected || "") : "", [...docExpanded],
    ]);
    if (sidebarSectionCache.docKey !== docKey) {
      sidebarSectionCache.docKey = docKey;
      document.getElementById("doc-list").innerHTML = documentSidebarHtml();
      sidebarMutated = true;
    }
  }
  // 本地代码仓 -> 本地代码仓文件/Git 阅览视图;git 管理的仓库带 git 图标与远程地址提示
  const res = projObj()?.repos || [];
  if (!_secState("resources", "resource-list", "cnt-resources", res.length)) {
    const resHtml = res.map(r => {
      const selected = currentTab === "repos" && typeof repoState !== "undefined" && repoState.repoId === r.id;
      return `<div class="side-item ${selected ? "selected" : ""}" data-id="${esc(r.id)}"
            onclick="openRepoBrowser(this.dataset.id)"
            title="${esc(repoKindLabel(r))}\n${esc(r.path || "")}${r.remote ? "\n远程: " + esc(r.remote) : ""}">
         ${repoIcon(r)} ${esc(r.name || r.id)}</div>`;
    }).join("")
      || `<div class="side-item" onclick="quickAddResource()">＋ 添加本地路径或 git 仓…</div>`;
    if (syncSidebarHtml("resources", "resource-list", resHtml)) sidebarMutated = true;
  }
  // 准则 -> 全页逐篇编辑（包含继承的全局准则与项目准则）
  const guides = effectiveProjGuidelines();
  if (!_secState("guides", "guide-list", "cnt-guides", guides.length)) {
    const guidesHtml = guides.map(g => {
      const badge = g.inherited ? `<span class="side-scope-pill">全局</span>`
        : g.overridden ? `<span class="side-scope-pill overridden">覆盖</span>` : "";
      const title = (g.description || g.name) +
        (g.inherited ? "\n继承自全局准则" : g.overridden ? "\n已在本项目覆盖全局准则" : "");
      const selected = g.name === selectedGuidelineName && currentTab === "guidelines"
        && (typeof guidelineScope === "undefined" || guidelineScope === "project");
      return `<div class="side-item side-item-scoped ${selected ? "selected" : ""}" data-name="${esc(g.name)}"
            onclick="openGuidelineFromSidebar(this.dataset.name)" title="${esc(title)}">
         <span class="side-item-label">📜 ${esc(g.name)}${g.enabled === false ? " (停用)" : ""}</span>${badge}</div>`;
    }).join("")
      || `<div class="side-item" onclick="quickNewGuideline()">＋ 写第一篇项目准则…</div>`;
    if (syncSidebarHtml("guides", "guide-list", guidesHtml)) sidebarMutated = true;
  }
  // Skill -> 全页逐个编辑（包含继承的全局 Skill 与项目 Skill）
  const skills = effectiveProjSkills();
  if (!_secState("skills", "skill-list", "cnt-skills", skills.length)) {
    const skillsHtml = skills.map(s => {
      const badge = s.inherited ? `<span class="side-scope-pill">全局</span>`
        : s.overridden ? `<span class="side-scope-pill overridden">覆盖</span>` : "";
      const title = (s.description || s.id) +
        (s.inherited ? "\n继承自全局 Skill" : s.overridden ? "\n已在本项目覆盖全局 Skill" : "");
      const selected = s.id === selectedSkillId && currentTab === "skills"
        && (typeof skillScope === "undefined" || skillScope === "project");
      return `<div class="side-item side-item-scoped ${selected ? "selected" : ""}" data-id="${esc(s.id)}"
            onclick="openSkillFromSidebar(this.dataset.id)" title="${esc(title)}">
         <span class="side-item-label">⚡ ${esc(s.name || s.id)}${s.enabled === false ? " (停用)" : ""}</span>${badge}</div>`;
    }).join("")
      || `<div class="side-item" onclick="quickNewSkill()">＋ 添加第一个 Skill…</div>`;
    if (syncSidebarHtml("skills", "skill-list", skillsHtml)) sidebarMutated = true;
  }
  // 自动化 -> 独立详情页。
  const automations = projAutomations();
  if (!_secState("automations", "automation-list", "cnt-automations", automations.length)) {
    const autoHtml = automations.map(automationSidebarItem).join("")
      || `<div class="side-item" onclick="openAutomationEditor(null)">＋ 新建自动化脚本…</div>`;
    if (syncSidebarHtml("automations", "automation-list", autoHtml)) sidebarMutated = true;
  }
  // 角色 -> 聊天 @(主控带标记);无主控项目改提示文字
  const orch = projObj()?.orchestrator_role_id;
  if (!_secState("roles", "role-list", "cnt-roles", projRoles().length)) {
    const rolesHtml = projRoles().map(r => {
      const disabled = r.enabled === false;
      return `<div class="role-chip" style="padding-left:20px" data-role-id="${esc(r.id)}"
            ${disabled ? `aria-disabled="true"` :
              `onclick="insertMention(this.dataset.roleId)"`}
            title="${esc(disabled ? roleDisabledReason(r) : r.description)}">
         <span class="role-dot" style="background:${esc(r.color || "#888")}"></span>
         <span>@${esc(r.id)}</span><small>${esc(r.name)}</small>
         ${r.id === orch ? `<span class="pill" style="color:var(--warn);border-color:var(--warn)">主控</span>` : ""}
         ${r.manual_only ? `<span class="pill">仅人工</span>` : ""}
         ${disabled ? `<span class="pill">${r.usage_auto_disabled ? "用量停用" : "停用"}</span>` : ""}</div>`;
    }).join("");
    if (syncSidebarHtml("roles", "role-list", rolesHtml)) sidebarMutated = true;
  }
  refreshRuntimeIndicators();
  if (sidebarMutated) restoreScrollPositions(scrollState);
  finishDocSidebarReveal();
}
