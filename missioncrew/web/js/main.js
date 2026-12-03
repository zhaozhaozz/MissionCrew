/* ---- 侧栏宽度可调:拖拽手柄,宽度跨会话记忆,双击恢复默认 ---- */
(() => {
  const sidebar = document.getElementById("sidebar");
  const resizer = document.getElementById("side-resizer");
  const clamp = w => Math.min(Math.max(w, 170), 480);
  const saved = parseInt(localStorage.getItem("mc.sidebarWidth") || "", 10);
  if (saved) sidebar.style.width = clamp(saved) + "px";
  resizer.addEventListener("dblclick", () => {
    sidebar.style.width = "220px";
    localStorage.removeItem("mc.sidebarWidth");
  });
  resizer.addEventListener("mousedown", e => {
    e.preventDefault();
    resizer.classList.add("dragging");
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    const move = ev => { sidebar.style.width = clamp(ev.clientX) + "px"; };
    const up = () => {
      document.removeEventListener("mousemove", move);
      document.removeEventListener("mouseup", up);
      resizer.classList.remove("dragging");
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      localStorage.setItem("mc.sidebarWidth", parseInt(sidebar.style.width, 10));
    };
    document.addEventListener("mousemove", move);
    document.addEventListener("mouseup", up);
  });
})();

/* ---- 移动端:侧栏改抽屉,点遮罩或选中条目后自动收起 ---- */
(() => {
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const toggle = document.getElementById("sidebar-toggle");
  const mobileLayout = matchMedia("(max-width: 820px)");
  const setOpen = open => {
    sidebar.classList.toggle("open", open);
    backdrop.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    // 移动端抽屉关闭期间跳过了离屏侧栏重绘与文档树拉取,打开时即时补齐
    if (open) {
      if (typeof sidebarDirtyWhileClosed !== "undefined" && sidebarDirtyWhileClosed) renderSidebar();
      if (typeof sideCollapsed !== "undefined" && !sideCollapsed.has("docs"))
        loadDocFiles({ background: true }).then(changed => { if (changed) renderSidebar(); });
    }
  };
  window.toggleMobileSidebar = () => setOpen(!sidebar.classList.contains("open"));
  window.closeMobileSidebar = () => setOpen(false);
  // 顶栏在桌面并入侧栏列(主区占满整高);抽屉模式下它会随侧栏一起藏起来,
  // 所以窄屏时挪回页面顶部常驻,保证 ☰ 与标题始终可见
  const topBar = document.getElementById("top-bar");
  const placeTopBar = mobile => mobile ? document.body.prepend(topBar) : sidebar.prepend(topBar);
  placeTopBar(mobileLayout.matches);
  // 移动端 Safari 软键盘弹出时同步 visualViewport 可视高度到 --app-vh,
  // 让输入栏稳稳贴在键盘上方,减少点“发送”时视口跳动吞掉点击
  const syncVisualViewport = () => {
    const vv = window.visualViewport;
    if (!mobileLayout.matches || !vv) {
      document.documentElement.style.removeProperty("--app-vh");
      return;
    }
    // 双指手动缩放时不压缩布局高度
    if (vv.scale && vv.scale > 1.02) return;
    const next = `${Math.round(vv.height)}px`;
    if (document.documentElement.style.getPropertyValue("--app-vh") !== next)
      document.documentElement.style.setProperty("--app-vh", next);
  };
  syncVisualViewport();
  window.visualViewport?.addEventListener("resize", syncVisualViewport);
  // 选中频道/面板/角色或点击导航后收起抽屉,展开/折叠分区不收起
  sidebar.addEventListener("click", e => {
    if (mobileLayout.matches
        && e.target.closest(".side-item, .side-nav, .role-chip, .sec-act .icon-btn"))
      closeMobileSidebar();
  });
  mobileLayout.addEventListener("change", m => {
    placeTopBar(m.matches);
    syncVisualViewport();
    if (!m.matches) {
      setOpen(false);
      if (typeof sidebarDirtyWhileClosed !== "undefined" && sidebarDirtyWhileClosed) renderSidebar();
    }
  });
})();

initNotifications();
loadOverview();
ensureTraits().catch(() => {});   // 能力标签词表:聊天页的角色悬停卡片开页就要用
pollRuntimeStatus();
setInterval(() => pollMessages({ background: true }), 2000);
setInterval(pollConfigChat, 2000);
setInterval(pollRuntimeStatus, 10000);
setInterval(pollRunCompletions, 5000);   // 只在有项目开启了任务结束通知时才真正请求
setInterval(() => loadOverview({ background: true }).catch(() => {}), 8000);  // 服务重启间隙静默跳过
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  pollMessages();
  pollConfigChat();
  pollRuntimeStatus();
  loadOverview().catch(() => {});
});
