"""频道附件上传:存进文档库 upload/、附件清单链接、旧附件回读与授权、前端每频道独立草稿/附件保留。"""
import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from missioncrew.api import create_app
from missioncrew.collab.chat import ChatEngine
from missioncrew.collab.documents import (document_resource_url, library_for,
                                          save_chat_upload)
from missioncrew.collab.workspace import channel_uploads_dir

WEB_JS = Path(__file__).resolve().parent.parent / "missioncrew" / "web" / "js"


def test_upload_saves_into_document_library(seeded):
    client = TestClient(create_app())
    r = client.post("/api/chat/general/uploads",
                    params={"filename": "notes.txt"}, content=b"hello")
    assert r.status_code == 200
    data = r.json()
    # 文档库 upload/<YYYY-MM>/<YYYYMMDD-HHMMSS>-<原文件名>,月份目录与文件名日期一致
    match = re.fullmatch(r"upload/(\d{4})-(\d{2})/(\d{4})(\d{2})\d{2}-\d{6}-notes\.txt", data["path"])
    assert match and match.group(1, 2) == match.group(3, 4)
    assert data["name"] == data["path"].rsplit("/", 1)[1]
    assert data["size"] == 5
    assert data["is_image"] is False
    library = library_for("webshop")
    assert library.read_bytes(data["path"]) == b"hello"
    assert library.history(data["path"])   # 每个附件是一个文档版本
    assert data["resource_url"] == document_resource_url("webshop", data["path"])
    assert not channel_uploads_dir("webshop", "general").exists()
    # url 供消息内预览:文档库内联下载,带内容 ETag + no-cache,刷新页面时回 304
    fetched = client.get(data["url"])
    assert fetched.status_code == 200
    assert fetched.content == b"hello"
    assert fetched.headers["Content-Disposition"].startswith("inline")
    assert fetched.headers["Cache-Control"] == "no-cache"
    cached = client.get(data["url"], headers={"If-None-Match": fetched.headers["ETag"]})
    assert cached.status_code == 304
    assert cached.content == b""


def test_upload_sanitizes_filename_and_flags_images(seeded):
    client = TestClient(create_app())
    r = client.post("/api/chat/general/uploads",
                    params={"filename": "../../evil path.png"}, content=b"\x89PNG")
    assert r.status_code == 200
    data = r.json()
    assert data["is_image"] is True
    assert data["name"].endswith("-evil_path.png") and ".." not in data["path"]
    assert data["path"].count("/") == 2
    assert library_for("webshop").read_bytes(data["path"]) == b"\x89PNG"


def test_chat_upload_same_second_same_name_keeps_both(seeded):
    now = datetime(2026, 12, 19, 15, 30, 45)
    first = save_chat_upload("webshop", "a58a14ab.png", b"one", now=now)
    second = save_chat_upload("webshop", "a58a14ab.png", b"two", now=now)
    pasted = save_chat_upload("webshop", "粘贴文本.txt", b"text", now=now)
    assert first == "upload/2026-12/20261219-153045-a58a14ab.png"
    assert second == "upload/2026-12/20261219-153045-a58a14ab-1.png"
    assert pasted == "upload/2026-12/20261219-153045-粘贴文本.txt"
    library = library_for("webshop")
    assert library.read_bytes(first) == b"one" and library.read_bytes(second) == b"two"


def test_upload_rejects_unknown_channel_and_empty_body(seeded):
    client = TestClient(create_app())
    assert client.post("/api/chat/nope/uploads", params={"filename": "a.txt"},
                       content=b"x").status_code == 404
    assert client.post("/api/chat/general/uploads", params={"filename": "a.txt"},
                       content=b"").status_code == 400


def test_download_rejects_missing_or_out_of_dir_names(seeded):
    client = TestClient(create_app())
    assert client.get("/api/chat/general/uploads/missing.txt").status_code == 404
    assert client.get(
        "/api/chat/general/uploads/%2e%2e%2fdb.sqlite3").status_code == 404


def test_legacy_uploads_dir_stays_readable_for_old_messages(seeded):
    """早期版本的附件留在频道目录:目录存在时仍授权给角色,回读端点照常可用。"""
    client = TestClient(create_app())
    chat = ChatEngine(seeded)
    message = seeded.add_message("general", "human", "human", "@dev 看附件", ["dev"])
    legacy = channel_uploads_dir("webshop", "general")
    assemble = lambda: chat._assemble(seeded.get_channel("general"),  # noqa: E731
                                      seeded.get_role("webshop", "dev"),
                                      seeded.get_backend("std-1"), message)
    assert str(legacy) not in assemble().allowed_dirs  # 无旧附件时不授权空目录

    legacy.mkdir(parents=True)
    (legacy / "1795397272434-old.png").write_bytes(b"old")
    after = assemble()
    assert str(legacy) in after.allowed_dirs
    assert str(legacy) in after.runtime_policy.readable_paths
    fetched = client.get("/api/chat/general/uploads/1795397272434-old.png")
    assert fetched.status_code == 200 and fetched.content == b"old"


# 消息尾部的附件清单:装载 sidebar.js 里真实的 attachmentBlock,喂给它上传接口的真实返回
_ATTACHMENT_BLOCK_SCRIPT = r"""
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[1] + "/sidebar.js", "utf8");
const context = {};
vm.createContext(context);
vm.runInContext(source.match(/function attachmentBlock\(attachments\) \{[\s\S]*?\n\}/)[0], context);
process.stdout.write(JSON.stringify(context.attachmentBlock(JSON.parse(fs.readFileSync(0, "utf8")))));
"""


def test_attachment_block_links_document_library_paths(seeded):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute the browser renderers")
    client = TestClient(create_app())
    image = client.post("/api/chat/general/uploads",
                        params={"filename": "shot.png"}, content=b"\x89PNG").json()
    pasted = client.post("/api/chat/general/uploads",
                         params={"filename": "粘贴文本.txt"}, content=b"long").json()
    # 改版前存进浏览器草稿的附件只有本地绝对路径
    legacy = {"name": "1001-old.txt", "path": "/data/uploads/1001-old.txt", "is_image": False}
    result = subprocess.run([node, "-e", _ATTACHMENT_BLOCK_SCRIPT, str(WEB_JS)],
                            input=json.dumps([image, pasted, legacy]),
                            text=True, capture_output=True, check=True)

    header, *lines = json.loads(result.stdout).split("\n")
    assert header == "[附件] 用户上传了以下文件，已存入项目文档库（链接文字即文档库内路径）："
    # 链接文字是可直接在文档库里读取的路径,链接目标是人可点开的文档资源 URL
    assert lines == [
        f"- 图片: [{image['path']}]({image['resource_url']})",
        f"- 文件: [{pasted['path']}]({pasted['resource_url']})",
        "- 文件: /data/uploads/1001-old.txt",
    ]
    assert "粘贴文本.txt" in pasted["path"]
    assert library_for("webshop").read_bytes(pasted["path"]) == b"long"


# 在 Node VM 里装载真实 sidebar.js,覆盖切页面/切频道/后台上传/刷新持久化/无主控默认点名/删除与失败回退
_CHANNEL_DRAFTS_SCRIPT = r"""
const fs = require("fs");
const vm = require("vm");

function createFakeDom(storageMap) {
  const TEXT_NODE = 3;
  const ELEMENT_NODE = 1;
  class FakeClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    add(...names) { names.forEach(n => this.set.add(n)); }
    remove(...names) { names.forEach(n => this.set.delete(n)); }
    contains(name) { return this.set.has(name); }
    toggle(name, force) {
      const next = force === undefined ? !this.set.has(name) : Boolean(force);
      next ? this.set.add(name) : this.set.delete(name);
      return next;
    }
    setFromString(str) {
      this.set = new Set(String(str || "").split(/\s+/).filter(Boolean));
    }
  }
  class FakeNode {
    constructor(nodeType) {
      this.nodeType = nodeType;
      this.parentNode = null;
      this.childNodes = [];
    }
  }
  class FakeText extends FakeNode {
    constructor(value) { super(TEXT_NODE); this.nodeValue = String(value); }
    get textContent() { return this.nodeValue; }
  }
  class FakeFragment extends FakeNode {
    constructor() { super(11); }
    appendChild(node) { this.append(node); return node; }
    append(...nodes) {
      for (const node of nodes) {
        if (node.nodeType === 11) {
          for (const child of node.childNodes.slice()) this.appendChild(child);
          node.childNodes = [];
        } else {
          node.parentNode = this;
          this.childNodes.push(node);
        }
      }
    }
  }
  class FakeElement extends FakeNode {
    constructor(tagName, id = "") {
      super(ELEMENT_NODE);
      this.tagName = tagName.toUpperCase();
      this.id = id;
      this.dataset = {};
      this.style = {};
      this.attributes = {};
      this.hidden = false;
      this.innerHTML = "";
      this.listeners = {};
      this.focused = false;
      this.classList = new FakeClassList(this);
    }
    get className() { return [...this.classList.set].join(" "); }
    set className(val) { this.classList.setFromString(val); }
    get textContent() {
      if (this.childNodes.length) return this.childNodes.map(c => c.textContent).join("");
      return this._text || "";
    }
    set textContent(val) {
      this._text = String(val ?? "");
      this.childNodes = [];
    }
    appendChild(node) { this.append(node); return node; }
    append(...nodes) {
      for (const node of nodes) {
        if (node.nodeType === 11) {
          for (const child of node.childNodes.slice()) this.appendChild(child);
          node.childNodes = [];
        } else {
          node.parentNode = this;
          this.childNodes.push(node);
        }
      }
    }
    replaceChildren(...nodes) {
      this.childNodes = [];
      this._text = "";
      this.append(...nodes);
    }
    querySelector(sel) {
      if (sel === ".mention-compose")
        return this.childNodes.find(n => n.nodeType === ELEMENT_NODE && n.classList.contains("mention-compose")) || null;
      if (sel === ".mention-compose[data-sticky]")
        return this.childNodes.find(n => n.nodeType === ELEMENT_NODE
          && n.classList.contains("mention-compose") && n.dataset.sticky !== undefined) || null;
      return null;
    }
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
    dispatch(type, event = {}) { (this.listeners[type] || []).forEach(fn => fn(event)); }
    focus() { this.focused = true; }
    contains(node) {
      let cur = node;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    }
    setAttribute(k, v) { this.attributes[k] = String(v); }
  }

  const elements = {
    msgs: new FakeElement("div", "msgs"),
    input: new FakeElement("div", "input"),
    "input-wrap": new FakeElement("div", "input-wrap"),
    "mention-picker": new FakeElement("div", "mention-picker"),
    "composer-attachments": new FakeElement("div", "composer-attachments"),
    "composer-error": new FakeElement("div", "composer-error"),
    "stop-chat-btn": new FakeElement("button", "stop-chat-btn"),
  };
  elements["mention-picker"].hidden = true;
  elements["composer-attachments"].hidden = true;
  elements["composer-error"].hidden = true;

  const doc = {
    activeElement: null,
    getElementById: id => elements[id] || null,
    querySelector: () => null,
    createElement: tag => new FakeElement(tag),
    createTextNode: text => new FakeText(text),
    createDocumentFragment: () => new FakeFragment(),
    createRange: () => ({
      selectNodeContents() {},
      collapse() {},
      cloneRange() { return this; },
    }),
    addEventListener() {},
  };

  const localStorage = {
    getItem: key => (Object.prototype.hasOwnProperty.call(storageMap, key) ? storageMap[key] : null),
    setItem: (key, val) => { storageMap[key] = String(val); },
    removeItem: key => { delete storageMap[key]; },
  };

  const xhrQueue = [];
  class FakeXHR {
    constructor() {
      this.upload = {};
      this.headers = {};
      this.aborted = false;
    }
    open(method, url) { this.method = method; this.url = url; }
    setRequestHeader(k, v) { this.headers[k] = v; }
    send(file) { this.file = file; xhrQueue.push(this); }
    abort() { this.aborted = true; this.onabort?.(); }
    complete(status, body) {
      if (this.aborted) return;
      this.status = status;
      this.response = body;
      this.onload?.();
    }
  }

  const state = {
    switchedTabs: [],
    postedMessages: [],
    pollCount: 0,
    revokedUrls: [],
    failNextSend: false,
    peerMode: false,
    roles: [
      { id: "dev", name: "开发", color: "#3b82f6", enabled: true },
      { id: "expert", name: "专家", color: "#10b981", enabled: true },
    ],
    channels: [
      { id: "general", name: "general", archived: false },
      { id: "webshop:docs-ch", name: "docs-ch", archived: false },
    ],
  };

  const context = {
    Node: { TEXT_NODE, ELEMENT_NODE },
    document: doc,
    window: {
      addEventListener() {},
      getSelection: () => ({ rangeCount: 0, removeAllRanges() {}, addRange() {} }),
    },
    URL: {
      createObjectURL: f => `blob:${f.name}`,
      revokeObjectURL: u => state.revokedUrls.push(u),
    },
    AbortController,
    XMLHttpRequest: FakeXHR,
    localStorage,
    overview: { channels: state.channels },
    currentProject: "webshop",
    currentTab: "chat",
    currentChan: null,
    lastMsgId: 0,
    firstMsgId: 0,
    chanHasEarlier: false,
    chanLoadingEarlier: false,
    roleColor: { dev: "#3b82f6", expert: "#10b981" },
    runCards: new Map(),
    esc: v => String(v ?? "").replace(/[&<>"]/g,
      c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]),
    projRoles: () => state.roles,
    activeProjRoles: () => state.roles.filter(r => r.enabled !== false),
    projChannels: () => state.channels,
    peerModeProject: () => state.peerMode,
    switchTab: tab => { context.currentTab = tab; state.switchedTabs.push(tab); },
    expandChannelGroupOf() {},
    holdChannelFilterFor: () => false,
    releaseChannelFilterHold() {},
    renderSidebar() {},
    syncUrl() {},
    refreshChannelTasks: async () => {},
    toast() {},
    imeComposing: () => false,
    confirmSecretInMessage: async () => true,
    api: async (method, url, body) => {
      if (state.failNextSend) { state.failNextSend = false; throw new Error("network"); }
      state.postedMessages.push({ method, url, body });
      return {};
    },
  };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(process.argv[1] + "/sidebar.js", "utf8"), context);
  // 覆盖 pollMessages 以记录调用并避免真正发 fetch
  context.pollMessages = async () => { state.pollCount += 1; };

  return { context, elements, xhrQueue, state, FakeText, FakeElement };
}

(async () => {
  const storage = {};
  const env = createFakeDom(storage);
  const { context, elements, xhrQueue, state, FakeText } = env;
  const box = elements.input;
  const wrap = elements["composer-attachments"];

  // 1. 进入频道 general,输入含 @dev 的草稿并上传图片
  context.selectChannel("general");
  elements.msgs.innerHTML = "<div class='msg'>history</div>";
  const devMention = context.createComposerMention("dev");
  box.replaceChildren(devMention, new FakeText(" 看一下截图 "));
  box.dispatch("input");

  const uploadGeneral = context.addChatAttachments([
    { name: "shot.png", type: "image/png" },
  ]);
  // 切到文档页,再点击侧栏原频道 general 回来(还在上传中):消息流、草稿、上传中附件都不能丢
  context.switchTab("docs");
  context.selectChannel("general");
  const afterReturnWhileUploading = {
    tab: context.currentTab,
    msgsPreserved: elements.msgs.innerHTML.includes("history"),
    textPreserved: context.readComposerState(box, { trim: false }).content,
    aborted: xhrQueue[0].aborted,
    wrapHidden: wrap.hidden,
    hasUploadingChip: wrap.innerHTML.includes("shot.png"),
  };

  // 上传完成
  xhrQueue[0].complete(200, {
    name: "1001-shot.png", path: "/tmp/general/1001-shot.png",
    size: 42, is_image: true, url: "/api/chat/general/uploads/1001-shot.png",
  });
  await uploadGeneral;

  // 再切去文档页并点侧栏回原频道:已上传图片同样保留
  context.switchTab("docs");
  context.selectChannel("general");
  const afterReturnUploaded = {
    pendingCount: vm.runInContext("pendingUploads.length", context),
    hasImageChip: wrap.innerHTML.includes("/api/chat/general/uploads/1001-shot.png"),
    draft: context.readComposerState(box, { trim: false }),
  };

  // 2. 切到第二个频道 docs-ch:输入框与附件条切为独立空白,输入不同草稿
  context.selectChannel("webshop:docs-ch");
  const docsInitial = {
    content: context.readComposerState(box, { trim: false }).content,
    pendingCount: vm.runInContext("pendingUploads.length", context),
    wrapHidden: wrap.hidden,
    focused: box.focused,
  };
  box.replaceChildren(new FakeText("第二个频道的草稿\n第二行"));
  box.dispatch("input");

  // 切回 general,再切回 docs-ch,验证草稿与附件完全独立且保留尾部空格和结构化 @提及
  context.selectChannel("general");
  const backToGeneral = {
    state: context.readComposerState(box, { trim: false }),
    pendingNames: vm.runInContext("pendingUploads.map(x => x.name)", context),
    mentionNodes: box.childNodes.filter(n => n.nodeType === 1 && n.classList.contains("mention-compose")).length,
  };
  context.selectChannel("webshop:docs-ch");
  const backToDocs = {
    state: context.readComposerState(box, { trim: false }),
    pendingNames: vm.runInContext("pendingUploads.map(x => x.name)", context),
  };

  // 3. 在 general 发起后台上传后立刻切去 docs-ch:不阻塞 docs-ch 发送,后台传完归入 general
  context.selectChannel("general");
  const bgUpload = context.addChatAttachments([{ name: "bg.png", type: "image/png" }]);
  context.selectChannel("webshop:docs-ch");
  const docsSendErrBefore = elements["composer-error"].textContent;
  await context.send();
  const docsSent = state.postedMessages.slice();
  const docsDraftAfterSend = JSON.parse(storage["mc.channelDrafts"] || "{}")["webshop:docs-ch"] || null;

  // general 的后台上传在切走期间完成:不污染 docs-ch,并自动落入 general 草稿
  xhrQueue[1].complete(200, {
    name: "1002-bg.png", path: "/tmp/general/1002-bg.png",
    size: 88, is_image: true, url: "/api/chat/general/uploads/1002-bg.png",
  });
  await bgUpload;
  const docsPendingAfterBg = vm.runInContext("pendingUploads.length", context);
  context.selectChannel("general");
  const generalPendingAfterBg = vm.runInContext("pendingUploads.map(x => x.name)", context);

  // 4. 模拟刷新页面(全新 VM + 复用同一 localStorage):general 的草稿与两个附件均还原
  const reloaded = createFakeDom(storage);
  reloaded.context.selectChannel("general");
  const afterReload = {
    state: reloaded.context.readComposerState(reloaded.elements.input, { trim: false }),
    pendingNames: vm.runInContext("pendingUploads.map(x => x.name)", reloaded.context),
  };

  // 5. 无主控模式:仅有默认点名(data-sticky)时不误存文本草稿,但附件仍保留
  state.peerMode = true;
  storage["mc.stickyMentions"] = JSON.stringify({
    '["webshop","webshop:docs-ch"]': ["expert"],
  });
  context.selectChannel("webshop:docs-ch");
  const stickyAutoText = context.readComposerState(box, { trim: false }).content;
  const stickyImgUpload = context.addChatAttachments([{ name: "only-img.png", type: "image/png" }]);
  xhrQueue[2].complete(200, {
    name: "1003-only-img.png", path: "/tmp/docs/1003-only-img.png",
    size: 10, is_image: true, url: "/api/chat/webshop%3Adocs-ch/uploads/1003-only-img.png",
  });
  await stickyImgUpload;
  context.selectChannel("general");
  const savedDocsPeerDraft = JSON.parse(storage["mc.channelDrafts"] || "{}")["webshop:docs-ch"];
  context.selectChannel("webshop:docs-ch");
  const restoredDocsPeer = {
    content: context.readComposerState(box, { trim: false }).content,
    onlySticky: context.composerHoldsOnlySticky(box),
    pendingNames: vm.runInContext("pendingUploads.map(x => x.name)", context),
  };

  // 6. 删除频道时中止该频道上传并清空其草稿,不影响其他频道
  state.peerMode = false;
  const doomedUpload = context.addChatAttachments([{ name: "doomed.png", type: "image/png" }]);
  context.discardChannelDraft("webshop:docs-ch");
  await doomedUpload;
  const afterDiscard = {
    aborted: xhrQueue[3].aborted,
    docsDraft: JSON.parse(storage["mc.channelDrafts"] || "{}")["webshop:docs-ch"] || null,
    generalDraftKept: Boolean(JSON.parse(storage["mc.channelDrafts"] || "{}")["general"]),
    pendingCleared: vm.runInContext("pendingUploads.length", context),
  };

  // 7. 发送失败时退回原频道草稿(且若期间切去别的频道,不覆盖当前频道输入框)
  context.selectChannel("general");
  const originalApi = context.api;
  let rejectSend;
  let markApiCalled;
  const apiCalled = new Promise(resolve => { markApiCalled = resolve; });
  context.api = () => new Promise((_, reject) => {
    rejectSend = reject;
    markApiCalled();
  });
  const failingSend = context.send();
  await apiCalled;
  context.selectChannel("webshop:docs-ch");
  box.replaceChildren(new FakeText("新频道内容"));
  box.dispatch("input");
  rejectSend(new Error("boom"));
  await failingSend;
  context.api = originalApi;
  const afterFailedSendAcrossChannels = {
    currentDocsContent: context.readComposerState(box, { trim: false }).content,
    currentDocsPending: vm.runInContext("pendingUploads.length", context),
    generalRestoredDraft: JSON.parse(storage["mc.channelDrafts"] || "{}")["general"],
  };

  // 8. 切项目前保存旧频道草稿并重置界面:不丢失旧频道草稿,且清空界面不残留
  context.saveCurrentChannelDraft();
  context.currentChan = null;
  context.resetChatComposerUi();
  const afterProjectReset = {
    uiContent: context.readComposerState(box, { trim: false }).content,
    uiPending: vm.runInContext("pendingUploads.length", context),
    docsDraftKept: JSON.parse(storage["mc.channelDrafts"] || "{}")["webshop:docs-ch"]?.content || "",
  };

  process.stdout.write(JSON.stringify({
    afterReturnWhileUploading,
    afterReturnUploaded,
    docsInitial,
    backToGeneral,
    backToDocs,
    docsSendErrBefore,
    docsSentCount: docsSent.length,
    docsSentContent: docsSent[0]?.body?.content,
    docsDraftAfterSend,
    docsPendingAfterBg,
    generalPendingAfterBg,
    afterReload,
    stickyAutoText,
    savedDocsPeerDraft,
    restoredDocsPeer,
    afterDiscard,
    afterFailedSendAcrossChannels,
    afterProjectReset,
  }));
})();
"""


def test_channel_drafts_and_attachments_survive_navigation_and_isolate_channels():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute the browser script")
    result = subprocess.run(
        [node, "-e", _CHANNEL_DRAFTS_SCRIPT, str(WEB_JS)],
        text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)

    # 1. 切到文档再点侧栏原频道:上传中/已上传图片、草稿和消息流均保留
    assert data["afterReturnWhileUploading"] == {
        "tab": "chat",
        "msgsPreserved": True,
        "textPreserved": "@dev 看一下截图 ",
        "aborted": False,
        "wrapHidden": False,
        "hasUploadingChip": True,
    }
    assert data["afterReturnUploaded"]["pendingCount"] == 1
    assert data["afterReturnUploaded"]["hasImageChip"] is True
    assert data["afterReturnUploaded"]["draft"] == {
        "content": "@dev 看一下截图 ",
        "mentions": [{"role_id": "dev", "start": 0, "end": 4}],
    }

    # 2. 每个频道拥有独立草稿与附件,切换时不抢焦点且保留空白与结构化提及
    assert data["docsInitial"] == {
        "content": "",
        "pendingCount": 0,
        "wrapHidden": True,
        "focused": False,
    }
    assert data["backToGeneral"] == {
        "state": {
            "content": "@dev 看一下截图 ",
            "mentions": [{"role_id": "dev", "start": 0, "end": 4}],
        },
        "pendingNames": ["1001-shot.png"],
        "mentionNodes": 1,
    }
    assert data["backToDocs"] == {
        "state": {"content": "第二个频道的草稿\n第二行", "mentions": []},
        "pendingNames": [],
    }

    # 3. 频道 A 后台上传不阻塞频道 B 发送,完成后只归入频道 A
    assert data["docsSendErrBefore"] == ""
    assert data["docsSentCount"] == 1
    assert data["docsSentContent"] == "第二个频道的草稿\n第二行"
    assert data["docsDraftAfterSend"] is None
    assert data["docsPendingAfterBg"] == 0
    assert data["generalPendingAfterBg"] == ["1001-shot.png", "1002-bg.png"]

    # 4. 刷新页面后草稿与已上传附件从 localStorage 还原
    assert data["afterReload"] == {
        "state": {
            "content": "@dev 看一下截图 ",
            "mentions": [{"role_id": "dev", "start": 0, "end": 4}],
        },
        "pendingNames": ["1001-shot.png", "1002-bg.png"],
    }

    # 5. 无主控模式默认点名(data-sticky)不误存成文本草稿,但图片附件照常保留
    assert data["stickyAutoText"] == "@expert "
    assert data["savedDocsPeerDraft"]["content"] == ""
    assert [a["name"] for a in data["savedDocsPeerDraft"]["attachments"]] == ["1003-only-img.png"]
    assert data["restoredDocsPeer"] == {
        "content": "@expert ",
        "onlySticky": True,
        "pendingNames": ["1003-only-img.png"],
    }

    # 6. 删除频道中止其上传并清草稿,不影响其他频道
    assert data["afterDiscard"] == {
        "aborted": True,
        "docsDraft": None,
        "generalDraftKept": True,
        "pendingCleared": 0,
    }

    # 7. 发送失败时若已切去别的频道,退回原频道草稿而不污染当前频道
    assert data["afterFailedSendAcrossChannels"]["currentDocsContent"] == "新频道内容"
    assert data["afterFailedSendAcrossChannels"]["currentDocsPending"] == 0
    restored = data["afterFailedSendAcrossChannels"]["generalRestoredDraft"]
    assert restored["content"] == "@dev 看一下截图"
    assert restored["mentions"] == [{"role_id": "dev", "start": 0, "end": 4}]
    assert [a["name"] for a in restored["attachments"]] == ["1001-shot.png", "1002-bg.png"]

    # 8. 切项目重置界面时不丢失旧频道已存草稿,且路由与频道删除均接入草稿生命周期
    assert data["afterProjectReset"] == {
        "uiContent": "",
        "uiPending": 0,
        "docsDraftKept": "新频道内容",
    }
    router_js = (WEB_JS / "router.js").read_text(encoding="utf-8")
    channels_js = (WEB_JS / "channels.js").read_text(encoding="utf-8")
    assert "saveCurrentChannelDraft();" in router_js
    assert "resetChatComposerUi();" in router_js
    assert "discardChannelDraft(id);" in channels_js

