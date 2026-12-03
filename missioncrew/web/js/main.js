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
  // 所以窄屏时挪回页面外层壳体顶部常驻,保证 ☰ 与标题始终可见
  const appShell = document.getElementById("app-shell") || document.body;
  const topBar = document.getElementById("top-bar");
  const placeTopBar = mobile => mobile ? appShell.prepend(topBar) : sidebar.prepend(topBar);
  placeTopBar(mobileLayout.matches);
  // 移动端 Safari 软键盘弹出时不缩 Layout Viewport,只缩 Visual Viewport 并下移 offsetTop
  // 以露出底部输入框。必须同时把 visualViewport 的 height 与 offsetTop 同步给固定壳层
  // #app-shell(--app-vh / --app-top),否则容器停在 y=0..vv.height 会整页被顶出可视区只剩黑屏
  const NON_TEXT_INPUT_TYPES = new Set([
    "button", "submit", "reset", "checkbox", "radio", "file", "hidden", "image", "range", "color",
  ]);
  const isEditableTarget = el => {
    if (!el || el.nodeType !== 1) return false;
    if (el.isContentEditable) return true;
    const tag = (el.tagName || "").toUpperCase();
    if (tag === "TEXTAREA" || tag === "SELECT") return true;
    if (tag === "INPUT")
      return !NON_TEXT_INPUT_TYPES.has((el.type || "text").toLowerCase());
    return false;
  };
  const revealFocusedInputInScrollBox = target => {
    if (!isEditableTarget(target) || typeof target.closest !== "function") return;
    if (target.closest("#composer, .config-chat-compose, dialog")) return;
    if (typeof getComputedStyle !== "function" || typeof target.getBoundingClientRect !== "function")
      return;
    let box = target.parentElement;
    while (box && box !== appShell && box !== document.body) {
      const oy = getComputedStyle(box).overflowY;
      if ((oy === "auto" || oy === "scroll") && box.scrollHeight > box.clientHeight + 2) {
        const boxRect = box.getBoundingClientRect();
        const elRect = target.getBoundingClientRect();
        const pad = 16;
        if (elRect.bottom > boxRect.bottom - pad)
          box.scrollTop += elRect.bottom - boxRect.bottom + pad;
        else if (elRect.top < boxRect.top + pad)
          box.scrollTop -= boxRect.top - elRect.top + pad;
        return;
      }
      box = box.parentElement;
    }
  };
  let vvBaseHeight = 0;
  let vvLastWidth = 0;
  let vvLastHeight = 0;
  const vvTimers = new Set();
  const clearVvTimers = () => {
    for (const id of vvTimers) clearTimeout(id);
    vvTimers.clear();
  };
  const syncVisualViewport = () => {
    const vv = window.visualViewport;
    const rootEl = document.documentElement;
    const rootStyle = rootEl.style;
    if (!mobileLayout.matches || !vv) {
      rootStyle.removeProperty("--app-vh");
      rootStyle.removeProperty("--app-top");
      delete rootEl.dataset.keyboardOpen;
      vvBaseHeight = 0;
      vvLastWidth = 0;
      vvLastHeight = 0;
      return;
    }
    // 双指手动缩放时不压缩或推移布局壳层,让用户自由缩放浏览
    if (vv.scale && vv.scale > 1.02) return;
    const width = Math.round(vv.width || window.innerWidth || 0);
    const height = Math.max(120, Math.round(vv.height));
    const top = Math.max(0, Math.round(vv.offsetTop || 0));
    if (width !== vvLastWidth) {
      vvLastWidth = width;
      vvBaseHeight = height;
    } else if (height > vvBaseHeight) {
      vvBaseHeight = height;
    }
    const active = document.activeElement;
    const editableFocused = isEditableTarget(active);
    const layoutHeight = window.innerHeight || height;
    const heightDrop = Math.max(layoutHeight - height, vvBaseHeight - height);
    const keyboardOpen = heightDrop > 100
      && (editableFocused || top > 0 || layoutHeight - height > 120);

    // 高度收缩(如软键盘弹起)前先记录聊天区是否原本在底部,收缩后保持贴底显示最新消息
    const wasKeyboardOpen = rootEl.dataset.keyboardOpen === "1";
    const shrinking = vvLastHeight > 0 && height < vvLastHeight - 20;
    const msgs = shrinking ? document.getElementById("msgs") : null;
    const msgsWasBottom = !!(msgs && msgs.clientHeight > 0
      && msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 80);
    const cfgThread = shrinking ? document.getElementById("config-chat-thread") : null;
    const cfgWasBottom = !!(cfgThread && cfgThread.clientHeight > 0
      && cfgThread.scrollHeight - cfgThread.scrollTop - cfgThread.clientHeight < 60);

    const nextVh = `${height}px`;
    const nextTop = `${top}px`;
    if (rootStyle.getPropertyValue("--app-vh") !== nextVh)
      rootStyle.setProperty("--app-vh", nextVh);
    if (rootStyle.getPropertyValue("--app-top") !== nextTop)
      rootStyle.setProperty("--app-top", nextTop);
    if (keyboardOpen) rootEl.dataset.keyboardOpen = "1";
    else delete rootEl.dataset.keyboardOpen;

    vvLastHeight = height;

    if (wasKeyboardOpen && !keyboardOpen && window.scrollY !== 0)
      window.scrollTo?.(0, 0);

    if (shrinking) {
      if (msgsWasBottom && msgs) msgs.scrollTop = msgs.scrollHeight;
      if (cfgWasBottom && cfgThread) cfgThread.scrollTop = cfgThread.scrollHeight;
      if (editableFocused) revealFocusedInputInScrollBox(active);
    }
  };
  const scheduleVvPulses = (delays, { resetScrollIfClosed = false } = {}) => {
    clearVvTimers();
    syncVisualViewport();
    if (typeof requestAnimationFrame === "function")
      requestAnimationFrame(syncVisualViewport);
    for (const ms of delays) {
      const id = setTimeout(() => {
        vvTimers.delete(id);
        if (resetScrollIfClosed && mobileLayout.matches && !isEditableTarget(document.activeElement)) {
          const vv = window.visualViewport;
          const notZoomed = !vv || !vv.scale || vv.scale <= 1.02;
          const keyboardClosed = !vv || ((window.innerHeight || vv.height) - vv.height < 80);
          if (notZoomed && (window.scrollY !== 0 || (keyboardClosed && vv && vv.offsetTop > 0)))
            window.scrollTo?.(0, 0);
        }
        syncVisualViewport();
      }, ms);
      vvTimers.add(id);
    }
  };
  syncVisualViewport();
  window.visualViewport?.addEventListener("resize", syncVisualViewport);
  window.visualViewport?.addEventListener("scroll", syncVisualViewport);
  window.addEventListener("resize", syncVisualViewport);
  window.addEventListener("orientationchange", () => scheduleVvPulses([100, 300]));
  document.addEventListener("focusin", e => {
    if (!mobileLayout.matches || !isEditableTarget(e.target)) return;
    // 兜底 iOS Safari 键盘动画尾帧偶发漏发 visualViewport.scroll 事件
    scheduleVvPulses([60, 180, 360]);
  });
  document.addEventListener("focusout", e => {
    if (!mobileLayout.matches || !isEditableTarget(e.target)) return;
    // 键盘收起后清理 Safari 残留的整页滚动偏移
    scheduleVvPulses([80, 220, 420], { resetScrollIfClosed: true });
  });
  // 选中频道/面板/角色或点击导航后收起抽屉,展开/折叠分区不收起
  sidebar.addEventListener("click", e => {
    if (mobileLayout.matches
        && e.target.closest(".side-item, .side-nav, .role-chip, .sec-act .icon-btn"))
      closeMobileSidebar();
  });
  mobileLayout.addEventListener("change", m => {
    clearVvTimers();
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
