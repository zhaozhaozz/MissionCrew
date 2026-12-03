"""移动端 Safari 交互与性能回归测试:文档列表 ETag、运行卡片懒加载、触摸发送与轮询防重绘。"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from missioncrew.api import create_app
from missioncrew.collab.documents import library_for


ROOT = Path(__file__).resolve().parent.parent
WEB_JS = ROOT / "missioncrew" / "web" / "js"


def test_documents_endpoint_returns_etag_and_accepts_weak_etag(seeded):
    client = TestClient(create_app())
    assert client.put("/api/projects/webshop/documents/file/b/two.md",
                      json={"content": "two"}).status_code == 200
    assert client.put("/api/projects/webshop/documents/file/a/one.md",
                      json={"content": "one"}).status_code == 200
    # 符号链接应被 list_files 跳过，不出现在返回清单里
    lib = library_for("webshop")
    symlink = lib.root / "a" / "link.md"
    symlink.symlink_to(lib.root / "a" / "one.md")

    first = client.get("/api/projects/webshop/documents")
    assert first.status_code == 200
    assert first.headers.get("cache-control") == "no-cache"
    etag = first.headers.get("etag")
    assert etag and etag.startswith('"')
    paths = [item["path"] for item in first.json()["files"]]
    assert paths == ["a/one.md", "b/two.md"]
    assert first.json()["files"][0]["resource_url"] == "/resources/webshop/documents/a/one.md"

    # 强 ETag、代理改写的弱 ETag 及多值列表均命中 304
    assert client.get("/api/projects/webshop/documents",
                      headers={"If-None-Match": etag}).status_code == 304
    assert client.get("/api/projects/webshop/documents",
                      headers={"If-None-Match": f"W/{etag}"}).status_code == 304
    assert client.get("/api/projects/webshop/documents",
                      headers={"If-None-Match": f'"stale", W/{etag}'}).status_code == 304

    # 文档变化后旧 ETag 失效并返回新 ETag
    assert client.put("/api/projects/webshop/documents/file/a/one.md",
                      json={"content": "one-updated"}).status_code == 200
    updated = client.get("/api/projects/webshop/documents",
                         headers={"If-None-Match": etag})
    assert updated.status_code == 200
    assert updated.headers.get("etag") != etag


def test_sync_runs_lazy_loads_collapsed_historical_cards_and_eager_loads_live_runs():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute run-events.js")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class FakeEl {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.open = false;
    this.scrollHeight = 100;
    this.scrollTop = 0;
    this.clientHeight = 100;
    this.children = [];
    this.listeners = {};
    this._innerHTML = "";
    this.textContent = "";
    this.classList = {
      contains: c => this.className.split(/\s+/).includes(c),
      add: () => {},
      remove: () => {},
    };
  }
  get childElementCount() { return this._innerHTML ? 1 : 0; }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(val) {
    this._innerHTML = String(val);
    if (this.tagName === "DETAILS" && this._innerHTML.includes("rc-events")) {
      this._summary = new FakeEl("summary");
      this._rcEvents = new FakeEl("div");
      this._rcEvents.className = "rc-events";
    }
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type) {
    for (const fn of this.listeners[type] || []) fn({ target: this });
  }
  querySelector(sel) {
    if (sel === "summary") return this._summary || null;
    if (sel === ".rc-events") return this._rcEvents || null;
    if (sel === ".rc-trace-meta") return null;
    if (sel.startsWith('[data-msg-id="')) {
      const id = sel.match(/="([^"]+)"/)[1];
      return this._anchors?.[id] || null;
    }
    return null;
  }
  querySelectorAll() { return []; }
  after(node) { this._after = node; }
}

const pane = new FakeEl("div");
pane._anchors = { "1": new FakeEl("div"), "2": new FakeEl("div") };
const fetchCalls = [];
const context = {
  roleColor: { dev: "#3564d7" },
  esc: s => String(s ?? ""),
  fmtBody: s => `<p>${s}</p>`,
  syncMessageCopyButton: () => {},
  setInterval: () => 0,
  fetch: async url => {
    fetchCalls.push(url);
    return {
      ok: true,
      json: async () => ({
        events: [{ id: 1, first_id: 1, kind: "thinking", content: "trace body" }],
        has_more: false, oldest_id: 1, total_rows: 1,
        live_output: "", live_plan: null, live_usage: null,
      }),
    };
  },
  document: {
    hidden: false,
    createElement: tag => new FakeEl(tag),
    getElementById: () => pane,
    querySelectorAll: () => [],
  },
  Date, Map, Set, JSON, encodeURIComponent,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/run-events.js", "utf8"), context);

(async () => {
  const runs = [
    { id: 101, role_id: "dev", status: "done", trigger_message_id: 1, events_size: 4000, created_at: 1000, finished_at: 1010 },
    { id: 102, role_id: "dev", status: "running", trigger_message_id: 2, events_size: 120, created_at: 1020 },
  ];
  context.syncRuns(runs);
  await new Promise(r => setTimeout(r, 20));

  // 折叠的历史卡片(101)开屏不发请求，仅运行中的卡片(102)拉取过程事件
  assert.deepStrictEqual(fetchCalls, ["/api/chat/runs/102/events?limit=200"]);
  const doneCard = vm.runInContext("runCards.get(101)", context);
  assert.strictEqual(doneCard.el.open, false);
  assert.ok(doneCard.el.querySelector(".rc-events").innerHTML.includes("展开查看执行过程"));

  // 用户手动点开历史卡片(101)后才按需拉取并渲染
  doneCard.el.open = true;
  doneCard.el.dispatch("toggle");
  await new Promise(r => setTimeout(r, 20));
  assert.deepStrictEqual(fetchCalls, [
    "/api/chat/runs/102/events?limit=200",
    "/api/chat/runs/101/events?limit=200",
  ]);
  assert.ok(doneCard.el.querySelector(".rc-events").innerHTML.includes("trace body"));

  // 再次轮询 syncRuns 且事件未变化时不会重复请求
  context.syncRuns(runs);
  await new Promise(r => setTimeout(r, 20));
  assert.strictEqual(fetchCalls.length, 2);
  console.log("LAZY_RUN_CARDS_OK");
})().catch(err => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run([node, "-e", script, str(WEB_JS)], text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr
    assert "LAZY_RUN_CARDS_OK" in proc.stdout


def test_touch_friendly_send_button_and_noop_hide_mention_picker():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute sidebar.js")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class FakeEl {
  constructor(id = "") {
    this.id = id;
    this.dataset = {};
    this.hidden = true;
    this.disabled = false;
    this.innerHtmlWrites = 0;
    this._innerHTML = "";
    this.listeners = {};
    this.classList = { contains: () => false, add: () => {}, remove: () => {} };
  }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(v) { this.innerHtmlWrites += 1; this._innerHTML = String(v); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, event = {}) {
    event.preventDefault ||= () => { event.defaultPrevented = true; };
    event.stopImmediatePropagation ||= () => { event.stopped = true; };
    for (const fn of this.listeners[type] || []) fn(event);
    return event;
  }
}

const picker = new FakeEl("mention-picker");
const input = new FakeEl("input");
const wrap = new FakeEl("input-wrap");
const msgs = new FakeEl("msgs");
const elements = { "mention-picker": picker, input, "input-wrap": wrap, msgs };

const context = {
  Node: { TEXT_NODE: 3, ELEMENT_NODE: 1 },
  document: {
    getElementById: id => elements[id] || null,
    querySelector: () => null,
    addEventListener() {},
  },
  window: { addEventListener() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  overview: { channels: [] },
  currentProject: "webshop",
  currentTab: "chat",
  currentChan: null,
  lastMsgId: 0,
  firstMsgId: 0,
  chanHasEarlier: false,
  chanLoadingEarlier: false,
  roleColor: {},
  runCards: new Map(),
  esc: s => String(s ?? ""),
  projRoles: () => [],
  activeProjRoles: () => [],
  projChannels: () => [],
  peerModeProject: () => false,
  imeComposing: () => false,
  Date, Math, Set, Map, JSON,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/sidebar.js", "utf8"), context);

// 1. picker 本就隐藏时，hideMentionPicker 不应改写 DOM（避免 iOS Safari mousedown 吞 click）
picker.hidden = true;
picker.innerHtmlWrites = 0;
context.hideMentionPicker();
assert.strictEqual(picker.innerHtmlWrites, 0);

// picker 处于打开态时才正常关闭并清空
picker.hidden = false;
context.hideMentionPicker();
assert.strictEqual(picker.hidden, true);
assert.strictEqual(picker.innerHtmlWrites, 1);

// 2. bindTouchFriendlySendButton: 短轻点立即触发并抑制幽灵 click；拖动不触发；桌面 click 正常触发
const btn = new FakeEl("chat-send-btn");
let triggerCount = 0;
context.bindTouchFriendlySendButton(btn, () => { triggerCount += 1; });

// 拖动超过 14px 不应触发发送
btn.dispatch("touchstart", { touches: [{ clientX: 100, clientY: 100 }] });
btn.dispatch("touchend", { changedTouches: [{ clientX: 130, clientY: 100 }] });
assert.strictEqual(triggerCount, 0);

// 原地轻点立即触发发送且阻止默认 blur/位移
btn.dispatch("touchstart", { touches: [{ clientX: 100, clientY: 100 }] });
const endEv = btn.dispatch("touchend", { changedTouches: [{ clientX: 104, clientY: 103 }] });
assert.strictEqual(endEv.defaultPrevented, true);
assert.strictEqual(triggerCount, 1);

// 紧随其后的合成 click 被去重拦下
const ghostClick = btn.dispatch("click", {});
assert.strictEqual(ghostClick.stopped, true);
assert.strictEqual(triggerCount, 1);

// mousedown 阻止输入框先失焦
const downEv = btn.dispatch("mousedown", {});
assert.strictEqual(downEv.defaultPrevented, true);

console.log("TOUCH_SEND_OK");
"""
    proc = subprocess.run([node, "-e", script, str(WEB_JS)], text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr
    assert "TOUCH_SEND_OK" in proc.stdout


def test_mobile_safari_visual_viewport_tracks_offset_top_and_prevents_offscreen_push():
    """iOS Safari 弹软键盘时 visualViewport 缩小且 offsetTop>0，必须同步 --app-top 与 --app-vh。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute main.js")

    script = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class StyleBag {
  constructor() { this.map = new Map(); }
  setProperty(k, v) { this.map.set(k, String(v)); }
  getPropertyValue(k) { return this.map.get(k) || ""; }
  removeProperty(k) { this.map.delete(k); }
}

class FakeEl {
  constructor(id = "", tagName = "DIV") {
    this.id = id;
    this.tagName = tagName;
    this.nodeType = 1;
    this.style = new StyleBag();
    this.dataset = {};
    this.hidden = false;
    this.listeners = {};
    this.children = [];
    this.scrollHeight = 1000;
    this.scrollTop = 0;
    this.clientHeight = 400;
    this.isContentEditable = false;
    this.classList = {
      _set: new Set(),
      toggle(c, force) {
        const on = force === undefined ? !this._set.has(c) : Boolean(force);
        if (on) this._set.add(c); else this._set.delete(c);
        return on;
      },
      contains(c) { return this._set.has(c); },
    };
  }
  prepend(child) { this.children.unshift(child); child.parentElement = this; }
  setAttribute() {}
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  closest() { return null; }
}

const appShell = new FakeEl("app-shell");
const sidebar = new FakeEl("sidebar");
const resizer = new FakeEl("side-resizer");
const backdrop = new FakeEl("sidebar-backdrop");
const toggle = new FakeEl("sidebar-toggle");
const topBar = new FakeEl("top-bar", "HEADER");
const msgs = new FakeEl("msgs");
msgs.scrollHeight = 1200;
msgs.clientHeight = 460;
msgs.scrollTop = 720; // 原本贴在底部附近 (1200 - 720 - 460 = 20 < 80)
const input = new FakeEl("input");
input.isContentEditable = true;
input.closest = sel => (sel.includes("#composer") ? {} : null);

const elements = {
  "app-shell": appShell,
  sidebar,
  "side-resizer": resizer,
  "sidebar-backdrop": backdrop,
  "sidebar-toggle": toggle,
  "top-bar": topBar,
  msgs,
  input,
};

const rootEl = new FakeEl("html", "HTML");
const bodyEl = new FakeEl("body", "BODY");

const docListeners = {};
const winListeners = {};
const vvListeners = {};
const mediaListeners = [];
const scrollToCalls = [];
const timeouts = [];

const visualViewport = {
  width: 390,
  height: 664,
  offsetTop: 0,
  scale: 1,
  addEventListener(type, fn) { (vvListeners[type] ||= []).push(fn); },
  dispatch(type) { for (const fn of vvListeners[type] || []) fn(); },
};

const mediaQuery = {
  matches: true,
  addEventListener(type, fn) { if (type === "change") mediaListeners.push(fn); },
  setMatches(val) {
    this.matches = val;
    for (const fn of mediaListeners) fn({ matches: val });
  },
};

const winObj = {
  innerWidth: 390,
  innerHeight: 664,
  scrollY: 0,
  visualViewport,
  scrollTo(x, y) { scrollToCalls.push([x, y]); this.scrollY = y; visualViewport.offsetTop = 0; },
  addEventListener(type, fn) { (winListeners[type] ||= []).push(fn); },
};

const docObj = {
  hidden: false,
  documentElement: rootEl,
  body: bodyEl,
  activeElement: bodyEl,
  getElementById: id => elements[id] || null,
  addEventListener(type, fn) { (docListeners[type] ||= []).push(fn); },
  dispatch(type, ev) { for (const fn of docListeners[type] || []) fn(ev); },
};

const context = {
  window: winObj,
  document: docObj,
  matchMedia: () => mediaQuery,
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  requestAnimationFrame: fn => { fn(); return 1; },
  setTimeout: (fn, ms) => { const entry = { fn, ms, cancelled: false }; timeouts.push(entry); return entry; },
  clearTimeout: entry => { if (entry) entry.cancelled = true; },
  setInterval: () => 0,
  initNotifications: () => {},
  loadOverview: () => Promise.resolve(),
  ensureTraits: () => Promise.resolve(),
  pollRuntimeStatus: () => {},
  pollMessages: () => {},
  pollConfigChat: () => {},
  pollRunCompletions: () => {},
  Math, Set, Map, Date,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/main.js", "utf8"), context);

// 1. 移动端初始态: 顶栏放进 #app-shell, --app-vh=664px, --app-top=0px
assert.strictEqual(appShell.children[0], topBar);
assert.strictEqual(rootEl.style.getPropertyValue("--app-vh"), "664px");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "0px");
assert.strictEqual(rootEl.dataset.keyboardOpen, undefined);

// 2. iOS Safari 点击底部输入框弹中文键盘: Layout Viewport 仍 664, visualViewport 缩成 314 且 offsetTop 跳到 350
docObj.activeElement = input;
docObj.dispatch("focusin", { target: input });
visualViewport.height = 314;
visualViewport.offsetTop = 350;
visualViewport.dispatch("resize");
visualViewport.dispatch("scroll");
assert.strictEqual(rootEl.style.getPropertyValue("--app-vh"), "314px");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "350px");
assert.strictEqual(rootEl.dataset.keyboardOpen, "1");
// 原本贴底的消息列表在高度收缩后仍保持滚在最底
assert.strictEqual(msgs.scrollTop, msgs.scrollHeight);

// 3. 键盘开着时 Safari 触发 visualViewport.scroll 平移或下拉橡皮筋负值
visualViewport.offsetTop = 280;
visualViewport.dispatch("scroll");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "280px");
visualViewport.offsetTop = -24;
visualViewport.dispatch("scroll");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "0px");

// 4. 双指手动放大(scale > 1.02)时不改写 --app-vh 与 --app-top
visualViewport.scale = 1.6;
visualViewport.height = 200;
visualViewport.offsetTop = 120;
visualViewport.dispatch("scroll");
assert.strictEqual(rootEl.style.getPropertyValue("--app-vh"), "314px");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "0px");
visualViewport.scale = 1;

// 5. 收起键盘 + focusout: 恢复全高,清理残留 window.scrollY 并去掉 keyboardOpen 标记
docObj.activeElement = bodyEl;
winObj.scrollY = 140;
visualViewport.height = 664;
visualViewport.offsetTop = 24;
docObj.dispatch("focusout", { target: input });
for (const t of timeouts.splice(0)) { if (!t.cancelled) t.fn(); }
assert.ok(scrollToCalls.some(([x, y]) => x === 0 && y === 0));
assert.strictEqual(rootEl.style.getPropertyValue("--app-vh"), "664px");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "0px");
assert.strictEqual(rootEl.dataset.keyboardOpen, undefined);

// 6. 切回桌面宽屏: 移除 --app-vh 与 --app-top,顶栏回到侧栏内
mediaQuery.setMatches(false);
assert.strictEqual(rootEl.style.getPropertyValue("--app-vh"), "");
assert.strictEqual(rootEl.style.getPropertyValue("--app-top"), "");
assert.strictEqual(sidebar.children[0], topBar);

console.log("VISUAL_VIEWPORT_OK");
"""
    proc = subprocess.run([node, "-e", script, str(WEB_JS)], text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr
    assert "VISUAL_VIEWPORT_OK" in proc.stdout


def test_mobile_safari_css_and_polling_optimizations(seeded):
    client = TestClient(create_app())
    html = client.get("/").text
    css = client.get("/assets/css/app.css").text
    main = client.get("/assets/js/main.js").text
    router = client.get("/assets/js/router.js").text
    channels = client.get("/assets/js/channels.js").text
    diagrams = client.get("/assets/js/diagrams.js").text
    documents = client.get("/assets/js/documents.js").text
    boards = client.get("/assets/js/boards.js").text

    assert "viewport-fit=cover" in html
    assert '<div id="app-shell">' in html
    assert html.index('<div id="app-shell">') < html.index('<div id="app">') < html.index('<div id="toasts"')
    assert 'id="chat-send-btn" type="button" onclick="send()"' in html
    assert 'id="config-chat-send-btn" type="button" onclick="sendConfigChat()"' in html

    assert "height: 100dvh;" in css
    assert "top: var(--app-top, 0px);" in css
    assert "height: var(--app-vh, 100dvh);" in css
    assert 'html[data-keyboard-open="1"] #composer' in css
    assert "touch-action: manipulation;" in css
    assert "font-size: 16px;" in css
    assert "env(safe-area-inset-bottom)" in css
    assert "#sidebar:not(.open) .channel-running-marker i { animation: none; }" in css
    assert ".config-chat { backdrop-filter: none; background: var(--card); }" in css

    assert "window.visualViewport" in main
    assert 'addEventListener("scroll", syncVisualViewport)' in main
    assert 'document.addEventListener("visibilitychange"' in main
    assert "isMobileSidebarClosed" in router and "sidebarSectionCache" in router
    assert "overviewInFlight" in router
    assert ".channel-actions-menu:not([hidden])" in channels
    assert "head.dataset.headSig !== headSig" in channels
    assert "SKIP_OBSERVE_ANCESTOR" in diagrams
    assert "DOC_FILES_BG_TTL_MS" in documents and "docFilesEqual" in documents
    assert 'if (currentTab !== "custom" && !force) return;' in boards
