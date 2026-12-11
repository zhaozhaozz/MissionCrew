/* ---- Markdown 数学公式:KaTeX 按需渲染 ----
   miniMarkdown 把块级($$...$$、\[...\]、```math)与行内($...$、\(...\))公式输出为
   .markdown-math 容器并保留源码;这里监听 DOM 变化,页面首次出现公式时才加载 vendor
   里的 KaTeX(样式与脚本均随仓库落库,不走 CDN)。渲染库加载失败或公式语法错误时保留
   源码并标注原因,不影响其余正文。 */
(function () {
  const SCRIPT_URL = "/assets/vendor/katex/katex.min.js";
  const STYLE_URL = "/assets/vendor/katex/katex.min.css";
  const CACHE_LIMIT = 1000;
  const rendered = new Map();   // `${display}\n${source}` → HTML;轮询或流式重绘直接复用
  let library = null;           // Promise<katex | null>,整页只加载一次
  let ready = Boolean(globalThis.katex);

  function ensureStylesheet() {
    const existing = document.head?.querySelector?.('link[data-katex-style="1"]');
    if (existing) return Promise.resolve();
    if (!document.head) return Promise.resolve();
    return new Promise(resolve => {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = STYLE_URL;
      link.setAttribute("data-katex-style", "1");
      link.onload = () => resolve();
      link.onerror = () => resolve();
      document.head.appendChild(link);
    });
  }

  function loadScript() {
    if (globalThis.katex) return Promise.resolve(globalThis.katex);
    if (!document.head) return Promise.resolve(null);
    return new Promise(resolve => {
      const script = document.createElement("script");
      script.src = SCRIPT_URL;
      script.async = true;
      script.onload = () => resolve(globalThis.katex || null);
      script.onerror = () => resolve(null);
      document.head.appendChild(script);
    });
  }

  function loadLibrary() {
    if (globalThis.katex) {
      // 测试或预加载场景已有 katex 全局对象:不阻塞在假 DOM 的 link onload 上
      if (document.head && !document.head.querySelector?.('link[data-katex-style="1"]')) {
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = STYLE_URL;
        link.setAttribute("data-katex-style", "1");
        document.head.appendChild(link);
      }
      return Promise.resolve(globalThis.katex);
    }
    if (!library) {
      library = Promise.all([loadScript(), ensureStylesheet()]).then(([katex]) => {
        if (katex) ready = true;
        return katex || null;
      });
    }
    return library;
  }

  function renderLatex(katex, source, displayMode) {
    const key = `${displayMode ? "block" : "inline"}\n${source}`;
    if (rendered.has(key)) return rendered.get(key);
    // trust:false 禁用 \href/\url/\htmlClass 等 HTML 注入命令;
    // strict:"ignore" 允许公式里直接写中文标签而不刷控制台告警;
    // 每次传空 macros 对象,避免 \gdef 跨消息污染。
    const html = katex.renderToString(source, {
      displayMode,
      throwOnError: true,
      trust: false,
      strict: "ignore",
      maxSize: 50,
      maxExpand: 1000,
      macros: {},
    });
    if (rendered.size >= CACHE_LIMIT) rendered.clear();
    rendered.set(key, html);
    return html;
  }

  function ensureChild(node, className, tag) {
    let child = node.querySelector(`:scope > .${className}`);
    if (!child) {
      child = document.createElement(tag);
      child.className = className;
      node.prepend(child);
    }
    return child;
  }

  function applyRender(node, katex) {
    const sourceEl = node.querySelector(":scope > .markdown-math-source");
    if (!sourceEl) return;
    const isBlockContainer = node.classList.contains("markdown-math-block");
    const displayMode = node.dataset.mathDisplay === "block";
    const source = (sourceEl.textContent || "").trim();
    if (!source) {
      node.dataset.state = "done";
      return;
    }
    try {
      if (!katex) throw new Error("渲染库加载失败");
      const html = renderLatex(katex, source, displayMode);
      const target = ensureChild(node, "markdown-math-rendered", isBlockContainer ? "div" : "span");
      target.innerHTML = html;
      sourceEl.hidden = true;
      node.classList.remove("markdown-math-error-inline");
      if (!isBlockContainer) node.removeAttribute("title");
      node.querySelector(":scope > .markdown-math-error")?.remove();
      node.dataset.state = "done";
    } catch (error) {
      sourceEl.hidden = false;
      node.querySelector(":scope > .markdown-math-rendered")?.remove();
      const message = error?.message || "未知错误";
      if (isBlockContainer) {
        const notice = ensureChild(node, "markdown-math-error", "div");
        notice.textContent = `公式渲染失败：${message}`;
      } else {
        node.classList.add("markdown-math-error-inline");
        node.setAttribute("title", `公式渲染失败：${message}`);
      }
      node.dataset.state = "error";
    }
  }

  async function renderNode(node) {
    if (ready && globalThis.katex) {
      // KaTeX 脚本与样式均已就绪时同步渲染,流式更新与轮询重绘不闪源码
      loadLibrary();
      applyRender(node, globalThis.katex);
      return;
    }
    node.dataset.state = "pending";
    const katex = await loadLibrary();
    if (!node.isConnected) return;
    applyRender(node, katex);
  }

  function scan(root) {
    if (!(root instanceof Element)) return;
    if (root.matches(".markdown-math")) {
      if (!root.dataset.state) renderNode(root);
      return;
    }
    const nodes = root.querySelectorAll(".markdown-math");
    if (!nodes.length) return;
    nodes.forEach(node => { if (!node.dataset.state) renderNode(node); });
  }

  if (typeof document === "undefined" || typeof MutationObserver === "undefined") return;
  globalThis.scanMarkdownMath = scan;
  // 与 diagrams.js 一致:跳过不含 Markdown 正文的区域,并把同帧插入合并到下一帧扫描
  const SKIP_OBSERVE_ANCESTOR =
    "#sidebar, #channel-head, #composer, .rc-events, .rc-elapsed, #runtime-status-view, #toasts";
  let pendingScanRoots = new Set();
  let scanScheduled = false;
  function flushPendingScan() {
    scanScheduled = false;
    const roots = pendingScanRoots;
    pendingScanRoots = new Set();
    roots.forEach(node => { if (node.isConnected) scan(node); });
  }
  new MutationObserver(records => {
    for (const record of records) {
      if (!record.addedNodes.length) continue;
      const target = record.target;
      if (target instanceof Element && target.closest?.(SKIP_OBSERVE_ANCESTOR)) continue;
      for (const node of record.addedNodes) {
        if (node instanceof Element) pendingScanRoots.add(node);
      }
    }
    if (pendingScanRoots.size && !scanScheduled) {
      scanScheduled = true;
      const schedule = typeof requestAnimationFrame === "function"
        ? requestAnimationFrame : (fn => setTimeout(fn, 0));
      schedule(flushPendingScan);
    }
  }).observe(document.body, { childList: true, subtree: true });
  scan(document.body);
})();
