"""运行过程事件:适配器实时上报 -> 落库 -> 聊天接口内联展示。"""
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from missioncrew.api import create_app
from missioncrew.collab.chat import ChatEngine
from missioncrew.core.models import Backend, ExecutionConfig
from missioncrew.runtime import adapters

FAKE_STREAM = str(Path(__file__).parent / "fake_stream_cli.py")
FAKE_ACP = str(Path(__file__).parent / "fake_acp_agent.py")


def _collect():
    events = []
    return events, lambda kind, text: events.append((kind, text))


def _cfg(tmp_path, backend, emit):
    return ExecutionConfig(task_id="t", stage_name="chat", backend=backend,
                           prompt="# 聊天协作请求\n测试", workdir=str(tmp_path),
                           timeout=30, emit=emit)


# ---- 存储:同类事件合并追加,换类/超限另起新行 ----

def test_run_event_coalescing(store):
    store.append_run_event(7, "text", "第一段")
    store.append_run_event(7, "text", ",第二段")
    store.append_run_event(7, "tool", "Bash echo\n")
    store.append_run_event(7, "text", "新文本块")
    events = store.run_events(7)
    assert [(e["kind"], e["content"]) for e in events] == [
        ("text", "第一段,第二段"), ("tool", "Bash echo\n"), ("text", "新文本块")]
    # 超过单行上限后另起新行,不无限膨胀
    store.append_run_event(8, "stdout", "x" * store.RUN_EVENT_MAX)
    store.append_run_event(8, "stdout", "y")
    assert len(store._query(
        "SELECT id FROM run_events WHERE run_id=?", (8,))) == 2
    assert store.run_events(8)[0]["content"] == "x" * store.RUN_EVENT_MAX + "y"
    # 长文本仍按物理行分段保存，但读取时恢复为一个完整逻辑事件。
    long_input = "输" * (store.RUN_EVENT_MAX + 17)
    store.append_run_event(9, "input", long_input)
    stored_rows = store._query(
        "SELECT id, content FROM run_events WHERE run_id=? ORDER BY id", (9,))
    assert len(stored_rows) == 2
    saved = store.run_events(9)
    assert len(saved) == 1
    assert saved[0]["content"] == long_input
    assert saved[0]["id"] == stored_rows[-1]["id"]

    # file_change 也不能因 8000 字符边界产生从路径中间开始的新日志卡片。
    long_diff = "diff --git a/file b/file\n" + "x" * store.RUN_EVENT_MAX
    store.append_run_event(13, "file_change", long_diff)
    saved_diff = store.run_events(13)
    assert len(saved_diff) == 1
    assert saved_diff[0]["content"] == long_diff
    # 后台 Agent 生命周期是逐条 JSON 事件，不能像普通文本流一样拼接。
    store.append_run_event(12, "backend_agent", '{"status":"running"}')
    store.append_run_event(12, "backend_agent", '{"status":"completed"}')
    assert [e["content"] for e in store.run_events(12)] == [
        '{"status":"running"}', '{"status":"completed"}']


def test_run_live_output_survives_event_window(store):
    """思考/工具事件把最早输出挤出读取窗口后,实时输出仍是完整拼接。"""
    store.append_run_event(14, "text", "开头段落。")
    for i in range(260):
        store.append_run_event(14, "thinking", f"t{i}")
        store.append_run_event(14, "tool", f"Bash step{i}\n")
    store.append_run_event(14, "text", "结尾段落。")
    window = store.run_events(14)
    assert all(e["content"] != "开头段落。" for e in window
               if e["kind"] == "text")   # 最早输出已被窗口挤出
    assert store.run_live_output(14) == "开头段落。结尾段落。"


def test_run_live_plan_survives_event_window_and_preserves_structured_rows(store):
    """相邻 plan/v1 与 JSON tool 事件不拼接;窗口滚动后 run_live_plan 仍返回最新步骤清单。"""
    p1 = json.dumps({"schema": "plan/v1", "steps": [
        {"title": "Step 1", "status": "in_progress"},
        {"title": "Step 2", "status": "pending"},
    ]}, ensure_ascii=False)
    p2 = json.dumps({"schema": "plan/v1", "steps": [
        {"title": "Step 1", "status": "done"},
        {"title": "Step 2", "status": "in_progress"},
    ]}, ensure_ascii=False)
    store.append_run_event(20, "plan", p1)
    store.append_run_event(20, "plan", p2)
    store.append_run_event(20, "tool", json.dumps({"name": "read_file", "summary": "读取文件：a.py"}))
    store.append_run_event(20, "tool", json.dumps({"name": "read_file", "summary": "读取文件：b.py"}))
    initial = store.run_events(20)
    assert [e["kind"] for e in initial] == ["plan", "plan", "tool", "tool"]

    for i in range(230):
        store.append_run_event(20, "thinking", f"t{i}")
        store.append_run_event(20, "tool_result", f"ok {i}\n")
    assert all(e["kind"] != "plan" for e in store.run_events(20))
    live_plan = store.run_live_plan(20)
    assert live_plan == {
        "schema": "plan/v1",
        "steps": [
            {"title": "Step 1", "status": "done"},
            {"title": "Step 2", "status": "in_progress"},
        ],
    }

    # 兼容重启前记在 tool 里的旧 update_steps
    store.append_run_event(21, "tool", json.dumps({
        "name": "update_steps",
        "input": {"steps": [{"status": "done", "title": "旧任务步骤"}]},
    }, ensure_ascii=False))
    assert store.run_live_plan(21) == {
        "schema": "plan/v1",
        "steps": [{"title": "旧任务步骤", "status": "done"}],
    }

    # run_live_usage 同样不受 200 行窗口限制,始终返回最新的 usage/v1
    u1 = json.dumps({"schema": "usage/v1", "context_used": 120000, "context_window": 200000,
                     "turn": {"input": 4000, "output": 500}})
    store.append_run_event(22, "usage", u1)
    for i in range(230):
        store.append_run_event(22, "thinking", f"t{i}")
        store.append_run_event(22, "tool_result", f"ok {i}\n")
    assert all(e["kind"] != "usage" for e in store.run_events(22))
    assert store.run_live_usage(22)["context_used"] == 120000
    assert store.run_live_usage(22)["context_window"] == 200000


def test_run_events_pagination_api_full_history(seeded):
    """数据库全量保存过程事件，/api/chat/runs/{id}/events 支持 before_id 游标完整向前翻页。"""
    trigger = seeded.add_message("general", "human", "human", "go", [])
    run_id = seeded.add_chat_run("general", "dev", trigger, trigger, 0)
    for i in range(125):
        seeded.append_run_event(run_id, "tool", json.dumps(
            {"call_id": str(i), "name": "run_command", "summary": f"step {i}"}))
        seeded.append_run_event(run_id, "tool_result", json.dumps(
            {"call_id": str(i), "name": "run_command", "output": f"out {i}"}))

    client = TestClient(create_app())
    collected = []
    before_id = None
    pages = 0
    while True:
        params = {"limit": 100}
        if before_id is not None:
            params["before_id"] = before_id
        d = client.get(f"/api/chat/runs/{run_id}/events", params=params).json()
        pages += 1
        assert d["total_rows"] == 250
        if before_id is None:
            assert "live_output" in d and "live_plan" in d and "live_usage" in d
        else:
            assert "live_output" not in d
        collected = d["events"] + collected
        if not d["has_more"]:
            break
        before_id = d["oldest_id"]
        assert before_id is not None

    assert pages == 3
    assert len(collected) == 250
    assert [e["id"] for e in collected] == sorted(e["id"] for e in collected)
    assert json.loads(collected[0]["content"])["call_id"] == "0"
    assert json.loads(collected[-1]["content"])["output"] == "out 124"


def test_chat_ui_upward_scroll_loads_earlier_events_and_keeps_history_on_poll(seeded):
    """前端向上滚动按 before_id 动态加载更早过程并锚定滚动位置，后续轮询不冲掉已加载历史。"""
    node = shutil.which("node")
    assert node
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
    this.open = true;
    this.scrollHeight = 400;
    this.scrollTop = 300;
    this.clientHeight = 100;
    this.children = [];
    this.parentNode = null;
    this._innerHTML = "";
    this.textContent = "";
    this.listeners = {};
  }
  get childElementCount() { return this._innerHTML ? 1 : 0; }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(val) {
    this._innerHTML = String(val);
    if (this._isRcEvents) {
      this.scrollHeight = 200 + this._innerHTML.length;
      this.clientHeight = 100;
    } else if (this.className.includes("run-live-output")) {
      this._parts = {
        ".body": new FakeEl("div"),
        ".rc-live-state": new FakeEl("span"),
        ".live-usage": new FakeEl("div"),
        ".live-plan": new FakeEl("div"),
        ".live-text": new FakeEl("div"),
        ".live-ask": new FakeEl("div"),
      };
    }
  }
  after(node) { node.parentNode = this.parentNode; this.parentNode.children.push(node); }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter(c => c !== this);
    this.parentNode = null;
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  querySelectorAll() { return []; }
  querySelector(sel) {
    if (sel === ".rc-events") return this._rcEvents;
    if (sel === ".rc-trace-meta") return this._rcTraceMeta || null;
    if (this._parts && this._parts[sel]) return this._parts[sel];
    const m = sel.match(/^\.run-live-output\[data-run-id="(\d+)"\]$/);
    if (m) return this.children.find(c => String(c.dataset.runId) === m[1]) || null;
    return null;
  }
}

const pane = new FakeEl("div");
const cardEl = new FakeEl("details");
cardEl._rcEvents = new FakeEl("div");
cardEl._rcEvents._isRcEvents = true;
cardEl._rcTraceMeta = new FakeEl("span");
cardEl.parentNode = pane;
pane.children.push(cardEl);
const card = { el: cardEl, runStatus: "running", userToggled: false };
const fetchCalls = [];

const page1 = {
  events: [
    // 工具 10 的返回在最新页,调用输入在更早一页
    { id: 201, first_id: 201, kind: "tool_result", content: JSON.stringify({ call_id: "10", name: "read_file", output: "early-output" }) },
    { id: 202, first_id: 202, kind: "tool", content: JSON.stringify({ call_id: "11", name: "run_command", summary: "执行命令：pytest" }) },
  ],
  has_more: true, oldest_id: 201, total_rows: 202,
  live_output: "", live_plan: null, live_usage: null,
};
const olderPage = {
  events: [
    { id: 199, first_id: 199, kind: "thinking", content: "先读取配置" },
    { id: 200, first_id: 200, kind: "tool", content: JSON.stringify({ call_id: "10", name: "read_file", summary: "读取文件：cfg.py", input: { Path: "/cfg.py" } }) },
  ],
  has_more: false, oldest_id: 199, total_rows: 202,
};
const page2Poll = {
  events: [
    ...page1.events,
    { id: 203, first_id: 203, kind: "tool_result", content: JSON.stringify({ call_id: "11", name: "run_command", output: "all green" }) },
  ],
  has_more: true, oldest_id: 201, total_rows: 203,
  live_output: "测试通过", live_plan: null, live_usage: null,
};

let pollIndex = 0;
const context = {
  roleColor: { agy: "#4f5dd5" },
  esc: s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])),
  fmtBody: s => `<p>${s}</p>`,
  syncMessageCopyButton: () => {},
  setInterval: () => 0,
  fetch: async url => {
    fetchCalls.push(url);
    if (url.includes("before_id=201")) return { ok: true, json: async () => olderPage };
    const body = pollIndex++ === 0 ? page1 : page2Poll;
    return { ok: true, json: async () => body };
  },
  document: {
    createElement: tag => new FakeEl(tag),
    getElementById: () => pane,
    querySelectorAll: () => [],
  },
  Date, Map, Set, JSON, encodeURIComponent,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
context._card = card;
vm.runInContext("runCards.set(77, _card);", context);

const run = { id: 77, role_id: "agy", status: "running", created_at: Math.floor(Date.now() / 1000) - 5 };

(async () => {
  // 1. 首屏拉取最新一页 -> 原 run-card (.rc-events) 显示“加载更早”按钮,不再在实时气泡里重复建第二套执行过程
  assert.strictEqual(await context.renderRunEvents(run, card, pane), true);
  assert.strictEqual(card.hasMore, true);
  assert.strictEqual(card.oldestId, 201);
  assert.ok(cardEl._rcEvents.innerHTML.includes("上滑或点击加载更早记录"));
  assert.strictEqual(pane.querySelector('.run-live-output[data-run-id="77"]'), null);

  // 2. 向上加载更早页 -> 跨页把 tool(200) 和 tool_result(201) 重新配对成同一张卡片,清除 hasMore 并锚定滚动位置
  cardEl._rcEvents.scrollTop = 10;
  const beforeH = cardEl._rcEvents.scrollHeight;
  assert.strictEqual(await context.loadEarlierRunEvents(77), true);
  assert.ok(fetchCalls.some(u => u.includes("before_id=201")));
  assert.strictEqual(card.hasMore, false);
  assert.strictEqual(card.oldestId, 199);
  assert.strictEqual(card.events.length, 4);
  assert.strictEqual(cardEl._rcEvents.scrollTop, 10 + (cardEl._rcEvents.scrollHeight - beforeH));
  const traceHtml = cardEl._rcEvents.innerHTML;
  assert.ok(traceHtml.includes("读取文件：cfg.py") && traceHtml.includes("early-output"));
  assert.ok(!traceHtml.includes("上滑或点击加载更早记录"));
  assert.ok(cardEl._rcTraceMeta.textContent.includes("2 次工具"));

  // 3. 后续实时轮询来了新事件 203 -> 保留之前翻出来的 199/200 历史,不丢不重;实时气泡只放正文
  assert.strictEqual(await context.renderRunEvents(run, card, pane), true);
  assert.deepStrictEqual(Array.from(card.events, e => e.id), [199, 200, 201, 202, 203]);
  assert.strictEqual(card.hasMore, false);
  assert.ok(cardEl._rcEvents.innerHTML.includes("all green"));
  assert.ok(cardEl._rcEvents.innerHTML.includes("读取文件：cfg.py"));
  const bubble = pane.querySelector('.run-live-output[data-run-id="77"]');
  assert.ok(bubble && bubble.querySelector(".live-text").innerHTML.includes("测试通过"));
  assert.ok(!bubble.innerHTML.includes('class="live-trace"'));

  // 4. 跨页被拆开的 8000 字符纯文本段合并回一条逻辑事件
  const stitched = context.concatRunEventPages(
    [{ id: 10, first_id: 10, kind: "thinking", content: "前半段" }],
    [{ id: 11, first_id: 11, kind: "thinking", content: "后半段" }]
  );
  assert.strictEqual(stitched.length, 1);
  assert.strictEqual(stitched[0].content, "前半段后半段");
  assert.strictEqual(stitched[0].id, 11);

  console.log("PAGINATION_UI_OK");
})().catch(err => { console.error(err); process.exit(1); });
"""
    js_path = Path(__file__).resolve().parent.parent / "missioncrew" / "web" / "js" / "run-events.js"
    proc = subprocess.run([node, "-e", script, str(js_path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "PAGINATION_UI_OK" in proc.stdout


def test_duplicate_reply_output_is_removed_exactly(store):
    store.append_run_event(10, "thinking", "先思考\n")
    store.append_run_event(10, "text", "最终回复")
    store.append_run_event(10, "text", "正文\n")
    assert store.remove_duplicate_reply_output(10, "最终回复正文") == 1
    assert [(e["kind"], e["content"]) for e in store.run_events(10)] == [
        ("thinking", "先思考\n")]

    store.append_run_event(11, "stdout", "过程输出\n最终回复\n")
    assert store.remove_duplicate_reply_output(11, "最终回复") == 0
    assert store.run_events(11)[0]["kind"] == "stdout"


def test_legacy_truncated_reply_and_execution_metadata_are_migrated(store):
    trigger = store.add_message("general", "human", "human", "开始核查", [])
    run_id = store.add_chat_run("general", "reviewer", trigger, trigger, 0)
    store.append_run_event(
        run_id, "input",
        "# 聊天协作请求\n固定执行组合:claude/claude-opus-4-8/effort=high\n")
    full_reply = "完整开头：代码流程\n" + "证据正文" * 1200
    store.append_run_event(run_id, "text", full_reply)
    message_id = store.add_message(
        "general", "reviewer", "agent", full_reply[-4000:], [],
        reply_to=trigger, root_id=trigger, depth=1)

    assert store._migrate_chat_messages() == 1
    restored = store.get_message(message_id)
    assert restored["content"] == full_reply
    assert (restored["runtime_id"], restored["model"], restored["effort"]) == (
        "claude", "claude-opus-4-8", "high")
    assert store._migrate_chat_messages() == 0       # 幂等，不重复修改


def test_chat_messages_migration_runs_once_on_startup(tmp_path):
    from missioncrew.core.store import Store

    path = tmp_path / "once.sqlite3"
    s1 = Store(path)
    marker = s1._query(
        "SELECT value FROM schema_meta WHERE key='chat_messages_migrated'"
    )
    assert marker and marker[0]["value"] == "1"

    # 插入一条缺 effort 的现代默认消息后重新打开库，once=True 应直接跳过回填扫描
    trigger = s1.add_message("general", "human", "human", "hello", [])
    run_id = s1.add_chat_run("general", "claude", trigger, trigger, 0)
    s1.append_run_event(
        run_id, "input",
        "# 聊天协作请求\n固定执行组合:claude/sonnet/effort=high\n")
    msg_id = s1.add_message(
        "general", "claude", "agent", "ok", [],
        reply_to=trigger, root_id=trigger, depth=1, runtime_id="claude")

    s2 = Store(path)
    assert s2.get_message(msg_id)["effort"] == ""

    # 显式移除标记后再打开库，应执行一次回填并重新写回标记
    s2._conn.execute("DELETE FROM schema_meta WHERE key='chat_messages_migrated'")
    s2._conn.commit()
    s3 = Store(path)
    assert s3.get_message(msg_id)["effort"] == "high"
    assert s3._query(
        "SELECT value FROM schema_meta WHERE key='chat_messages_migrated'"
    )[0]["value"] == "1"


def test_existing_message_table_gets_execution_metadata_columns(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    con = sqlite3.connect(path)
    con.execute("""CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT NOT NULL, author TEXT NOT NULL, author_type TEXT NOT NULL,
        content TEXT NOT NULL, mentions TEXT DEFAULT '[]',
        reply_to INTEGER, root_id INTEGER, depth INTEGER DEFAULT 0,
        created_at REAL NOT NULL
    )""")
    con.commit()
    con.close()

    from missioncrew.core.store import Store
    legacy = Store(path)
    columns = {row["name"] for row in legacy._query("PRAGMA table_info(messages)")}
    assert {"runtime_id", "model", "effort", "kind", "mention_spans"} <= columns


# ---- CLI 适配器:stream-json 解析出思考/工具/文本,普通 CLI 按行透传 ----

def test_cli_adapter_parses_stream_json_events(tmp_path):
    events, emit = _collect()
    backend = Backend(id="c", name="c", adapter="claude_code")
    cfg = _cfg(tmp_path, backend, emit)
    cfg.env["MISSIONCREW_WORKSPACE"] = str(tmp_path / "harness" / ".missioncrew")
    result = adapters.CliAdapter(
        "claude_code", [sys.executable, FAKE_STREAM, "stream-json"]).run(cfg)
    assert result.success
    assert result.output == "最终回复:OK"          # 回复取 result 事件,不是原始 JSONL
    kinds = [k for k, _ in events]
    assert {"status", "thinking", "tool", "tool_result", "text"} <= set(kinds)
    assert ("thinking", "先复述要求,再执行。") in events
    assert any(k == "tool" and "Bash" in t for k, t in events)
    # thinking_tokens 等 system 子事件不进过程流
    assert not any("thinking_tokens" in t for _, t in events)
    assert (tmp_path / "harness" / ".missioncrew" / "runtime"
            / "last-output-claude_code.log").is_file()
    assert not (tmp_path / ".mc_last_output_claude_code.log").exists()
    assert not (tmp_path / ".missioncrew").exists()


def test_cli_adapter_diagnostic_log_falls_back_to_platform_home(tmp_path, monkeypatch):
    """没有 harness 工作区时诊断日志进平台数据目录,不在 workdir 里建 .missioncrew。"""
    monkeypatch.setenv("MISSIONCREW_HOME", str(tmp_path / "home"))
    events, emit = _collect()
    backend = Backend(id="c", name="c", adapter="claude_code")
    cfg = _cfg(tmp_path / "repo", backend, emit)
    (tmp_path / "repo").mkdir()
    result = adapters.CliAdapter(
        "claude_code", [sys.executable, FAKE_STREAM, "stream-json"]).run(cfg)
    assert result.success
    assert (tmp_path / "home" / "runtime" / "last-output-claude_code.log").is_file()
    assert not (tmp_path / "repo" / ".missioncrew").exists()


def test_cli_adapter_keeps_full_long_stream_reply(tmp_path):
    events, emit = _collect()
    backend = Backend(id="c", name="c", adapter="claude_code")
    result = adapters.CliAdapter(
        "claude_code", [sys.executable, FAKE_STREAM, "long", "stream-json"],
    ).run(_cfg(tmp_path, backend, emit))
    assert len(result.output) > 4000
    assert result.output.startswith("完整开头：不能丢失")


def test_plain_cli_adapter_keeps_more_than_tail_lines(tmp_path):
    events, emit = _collect()
    backend = Backend(id="p", name="p", adapter="pi")
    result = adapters.CliAdapter(
        "pi", [sys.executable, FAKE_STREAM, "plain-long"],
    ).run(_cfg(tmp_path, backend, emit))
    assert result.output.startswith("完整回复第000行")
    assert result.output.endswith("完整回复第499行")


def test_cli_adapter_streams_plain_lines(tmp_path):
    events, emit = _collect()
    backend = Backend(id="p", name="p", adapter="pi")
    result = adapters.CliAdapter(
        "pi", [sys.executable, FAKE_STREAM, "plain", "{prompt}"],
    ).run(_cfg(tmp_path, backend, emit))
    assert result.success and "最终回复" in result.output
    command = next(t for k, t in events if k == "command")
    assert "<输入>" in command and "# 聊天协作请求" not in command
    assert ("input", "# 聊天协作请求\n测试") in events
    assert ("stdout", "第一行进度\n") in events
    assert ("stderr", "警告:示例 stderr\n") in events


def test_plain_cli_execution_accepts_no_deadline(tmp_path):
    events, emit = _collect()
    backend = Backend(id="p", name="p", adapter="pi")
    config = _cfg(tmp_path, backend, emit)
    config.timeout = None

    result = adapters.CliAdapter(
        "pi", [sys.executable, FAKE_STREAM, "plain"]).run(config)

    assert result.success and "最终回复" in result.output


def test_cli_adapter_survives_raising_emit(tmp_path):
    """emit 落库失败只丢事件:读线程不能死,否则管道写满整次执行假死。"""
    def bad_emit(kind, text):
        raise RuntimeError("db unavailable")
    backend = Backend(id="p", name="p", adapter="pi")
    cfg = _cfg(tmp_path, backend, bad_emit)
    cfg.timeout = 15
    result = adapters.CliAdapter(
        "pi", [sys.executable, FAKE_STREAM, "plain"]).run(cfg)
    assert result.success and "最终回复" in result.output


def test_cli_adapter_stream_json_preserves_intermediate_messages_with_divider(tmp_path):
    """CliAdapter stream-json 保留工具调用前的中间文字,以横线分隔并入最终结果。"""
    events, emit = _collect()
    backend = Backend(id="c", name="c", adapter="claude_code")
    result = adapters.CliAdapter(
        "claude_code", [sys.executable, FAKE_STREAM, "stream-multi", "stream-json"],
    ).run(_cfg(tmp_path, backend, emit))
    assert result.success
    assert result.output == "先检查依赖。\n\n---\n\n全部完成。"
    assert "".join(text for kind, text in events if kind == "text") == result.output


def test_stream_json_without_result_falls_back_to_text_blocks(tmp_path):
    """异常中断没等到 result 事件:回复退回已解析文本块,不发原始 JSONL。"""
    events, emit = _collect()
    backend = Backend(id="c", name="c", adapter="claude_code")
    result = adapters.CliAdapter(
        "claude_code", [sys.executable, FAKE_STREAM, "noresult", "stream-json"],
    ).run(_cfg(tmp_path, backend, emit))
    assert result.output == "中断前的部分回复"
    assert '"type"' not in result.output          # 不把 JSONL 泄给频道


def test_opencode_tool_denial_without_final_text_is_failure(tmp_path):
    """OpenCode 正常退出但停在 tool-calls 时，不能把开工句当最终回复。"""
    events, emit = _collect()
    backend = Backend(id="oc", name="OpenCode", adapter="opencode")
    cfg = _cfg(tmp_path, backend, emit)
    cfg.session_key = "project:channel:tester"
    authorized = tmp_path / "authorized"
    authorized.mkdir()
    cfg.allowed_dirs = [str(tmp_path), str(authorized)]
    result = adapters.CliAdapter(
        "opencode",
        [sys.executable, FAKE_STREAM, "opencode-tool-denied", "{prompt}"],
    ).run(cfg)

    assert not result.success
    assert "step_finish.reason=tool-calls" in result.summary
    assert "最后工具 read（/vault/Daily/today.md）失败" in result.summary
    assert "external_directory (/vault/Daily/*)" in result.summary
    assert "auto-rejecting" in result.summary
    assert "本轮已授权根目录" in result.summary
    assert str(tmp_path.resolve()) in result.summary
    assert str(authorized.resolve()) in result.summary
    assert "不得改为搜索共同父目录" in result.summary
    assert "我先开始检查" not in result.output
    assert any(kind == "tool" and "read" in text for kind, text in events)
    assert any(kind == "tool_result" and text.startswith("✗ ")
               for kind, text in events)
    assert any(kind == "status" and "reason=tool-calls" in text
               for kind, text in events)


def test_opencode_uses_text_after_last_tool_as_final_reply(tmp_path):
    """工具失败后若 Agent 已降级并正常 stop，过程中已输出的文字与最终答复以横线连接一并保留。"""
    events, emit = _collect()
    backend = Backend(id="oc", name="OpenCode", adapter="opencode")
    cfg = _cfg(tmp_path, backend, emit)
    cfg.session_key = "project:channel:tester"
    result = adapters.CliAdapter(
        "opencode",
        [sys.executable, FAKE_STREAM, "opencode-recovered", "{prompt}"],
    ).run(cfg)

    assert result.success
    assert result.output == "我先开始检查。\n\n---\n\n已跳过无权限目录，核心任务完成。"
    assert "".join(text for kind, text in events if kind == "text") == result.output


def test_opencode_emits_reasoning_tool_and_step_progress(tmp_path):
    """OpenCode JSON 的已完成阶段应实时映射到现有运行过程事件。"""
    events, emit = _collect()
    backend = Backend(id="oc", name="OpenCode", adapter="opencode")
    cfg = _cfg(tmp_path, backend, emit)
    cfg.session_key = "project:channel:reviewer"
    result = adapters.CliAdapter(
        "opencode",
        [sys.executable, FAKE_STREAM, "opencode-progress", "{prompt}"],
    ).run(cfg)

    assert result.success and result.output == "检查完成。"
    command = next(text for kind, text in events if kind == "command")
    assert "--format json --thinking" in command
    assert ("thinking", "先定位相关实现。\n") in events
    assert any(kind == "tool" and 'bash {\"command\":' in text
               for kind, text in events)
    assert ("tool_result", "one two\n") in events
    statuses = "".join(text for kind, text in events if kind == "status")
    assert "OpenCode 步骤开始" in statuses
    assert "OpenCode 步骤结束 reason=tool-calls" in statuses
    assert "OpenCode 步骤结束 reason=stop" in statuses


def test_cli_adapter_reaps_pipe_holding_grandchildren(tmp_path):
    """子进程退出但孙进程握着管道:按进程组清理,不悬挂、回复不被污染。"""
    import time
    events, emit = _collect()
    backend = Backend(id="p", name="p", adapter="pi")
    cfg = _cfg(tmp_path, backend, emit)
    cfg.timeout = 30
    t0 = time.time()
    result = adapters.CliAdapter(
        "pi", [sys.executable, FAKE_STREAM, "grandchild"]).run(cfg)
    assert time.time() - t0 < 15          # join 超时后组清理,不等满 timeout
    assert result.success and "REAL-ANSWER" in result.output
    n_before = len(events)
    time.sleep(1.5)                       # run 返回后事件不再增长(读线程已结束)
    assert len(events) == n_before


def test_codex_stderr_parsed_into_sections(tmp_path):
    """codex 的 stderr 过程日志分节归类:头部/思考/命令,提示词回显去重,
    回复回显跳过(stdout 已有),tokens used 并入状态。"""
    events, emit = _collect()
    backend = Backend(id="cx", name="cx", adapter="codex")
    result = adapters.CliAdapter(
        "codex", [sys.executable, FAKE_STREAM, "codex"],
    ).run(_cfg(tmp_path, backend, emit))
    assert result.success and result.output == "最终回复正文"
    joined = {k: "".join(t for kk, t in events if kk == k)
              for k in ("input", "status", "thinking", "tool", "tool_result", "stdout")}
    assert "model: gpt-test" in joined["status"]           # 配置头部 -> 状态
    assert joined["input"] == "# 聊天协作请求\n测试"         # 完整输入单独展示
    assert "任务简报" not in str(events)                    # 不用字符数简报替代输入
    assert "很长的提示词回显" not in str(events)             # stderr 回显不重复展示
    assert "tokens used: 12,008" in joined["status"]
    assert "先理解需求再回答" in joined["thinking"]
    assert "exec bash -lc 'echo hi'" in joined["tool"]
    assert "hi" in joined["tool_result"]
    assert "最终回复正文" not in joined["status"]            # codex 节回显被跳过
    assert not any(k == "stderr" for k, _ in events)        # 全部行都被归了类


# ---- ACP 适配器:思考/工具通知与文本块实时上报 ----

def test_acp_adapter_emits_process_events(tmp_path):
    events, emit = _collect()
    backend = Backend(id="kimi", name="k", adapter="kimi")
    result = adapters.AcpAdapter(
        "kimi", [sys.executable, FAKE_ACP],
    ).run(_cfg(tmp_path, backend, emit))
    assert result.success
    kinds = [k for k, _ in events]
    assert {"command", "input", "thinking", "tool", "text"} <= set(kinds)
    assert FAKE_ACP in next(t for k, t in events if k == "command")
    assert ("input", "# 聊天协作请求\n测试") in events
    assert ("thinking", "思考中…") in events
    assert any(k == "tool" and "read_file" in t for k, t in events)
    assert any(k == "status" and "权限请求" in t for k, t in events)


def test_acp_adapter_keeps_full_long_reply(tmp_path, monkeypatch):
    long_reply = "ACP 完整开头\n" + "长回复" * 1600
    monkeypatch.setattr(adapters.acp, "run_prompt",
                        lambda *args, **kwargs: (True, long_reply))
    backend = Backend(id="kimi", name="k", adapter="kimi")
    result = adapters.AcpAdapter(
        "kimi", [sys.executable, FAKE_ACP],
    ).run(_cfg(tmp_path, backend, None))
    assert result.output == long_reply


# ---- 端到端:聊天执行事件落库,经 API 内联提供给前端 ----

def test_chat_run_events_flow_to_api(seeded):
    dev = seeded.get_role("webshop", "dev")
    dev.effort = "high"
    seeded.put_role(dev)
    chat = ChatEngine(seeded, max_workers=2)
    chat.post("general", "human", "@[dev] 看一下这个问题")
    chat.wait_idle()
    client = TestClient(create_app())
    d = client.get("/api/chat/general/messages").json()
    assert d["runs"], "消息接口应返回频道执行记录"
    run = next(r for r in d["runs"] if r["role_id"] == "dev")
    assert run["role_id"] == "dev" and run["status"] == "done"
    assert run["events_size"] > 0
    assert run["trigger_message_id"] == d["messages"][0]["id"]
    events = client.get(f"/api/chat/runs/{run['id']}/events").json()["events"]
    kinds = {e["kind"] for e in events}
    assert {"thinking", "tool"} <= kinds
    assert "text" not in kinds       # 与最终 Agent 回复完全一致，不在过程流重复展示
    dev_message = next(m for m in d["messages"] if m["author"] == "dev")
    assert (dev_message["runtime_id"], dev_message["model"], dev_message["effort"]) == (
        dev.runtime_id, dev.model, "high")
    agent_reply = dev_message["content"]
    assert agent_reply and all(e["content"].strip() != agent_reply for e in events)


def test_chat_ui_renders_usage_events_from_unified_schema(seeded):
    """运行卡片只认 Runtime 层归一的 usage/v1;旧格式或未知结构仍原样展示 JSON。"""
    client = TestClient(create_app())
    js = client.get("/assets/js/run-events.js").text
    css = client.get("/assets/css/app.css").text
    html = client.get("/").text
    assert 'const USAGE_SCHEMA = "usage/v1"' in js
    assert "renderUsagePayload" in js and "usageInlineSummary(payload.usage)" in js
    assert '{ turn: "本轮", total: "累计" }' in js and "payload.context_window" in js
    # 上下文条优先用 Runtime 报的当前占用,一轮多次请求的合计只作退路
    assert "usageNumber(payload.context_used) || usageNumber(turn.total)" in js
    # 前端不再认识各工具的私有字段名,工具知识留在 runtime 层
    for key in ("cachedInputTokens", "cacheRead", "total_tokens", "cache_read_input_tokens"):
        assert key not in js, key
    assert "friendly ? friendly.html : esc(JSON.stringify(payload, null, 2))" in js
    assert 'class="ru-raw"' in js and ".ru-raw pre" in css and ".ru-track.critical i" in css
    # 运行卡片渲染被聊天与配置聊天共用,必须先于 sidebar.js 加载
    assert html.index("/assets/js/run-events.js") < html.index("/assets/js/sidebar.js")


def test_chat_ui_live_output_shows_elapsed_time(seeded):
    """运行中的过程卡片与实时输出框头部均按 created_at 起算并每秒刷新已用时长。"""
    client = TestClient(create_app())
    run_js = client.get("/assets/js/run-events.js").text
    css = client.get("/assets/css/app.css").text
    assert "function fmtElapsed(seconds)" in run_js and "function tickRunElapsed()" in run_js
    assert "function runElapsedHtml(run)" in run_js
    assert "setInterval(tickRunElapsed, 1000)" in run_js
    assert 'class="rc-elapsed" data-since="${esc(run.created_at)}"' in run_js
    assert "live && run.created_at ? ` · 已用 ${runElapsedHtml(run)}`" in run_js
    assert ".run-card .rc-elapsed" in css and ".run-live-output .rc-elapsed" in css
    node = shutil.which("node")
    if node:
        script = "\n".join([
            "const roleColor = { dev: '#123456' };",
            "const esc = s => String(s ?? '');",
            "const setInterval = () => 0;",
            "const els = [];",
            "const document = { querySelectorAll: () => els };",
            "let fakeNow = 1065_000;",
            "Date.now = () => fakeNow;",
            run_js,
            """
            const runningHtml = runSummary({
              id: 7, role_id: "dev", backend_id: "claude", model: "sonnet", effort: "high",
              status: "running", created_at: 1000,
            });
            const queuedHtml = runSummary({
              id: 8, role_id: "dev", backend_id: "", status: "queued", created_at: 1060,
            });
            const doneHtml = runSummary({
              id: 9, role_id: "dev", backend_id: "claude", model: "sonnet",
              status: "done", created_at: 1000, finished_at: 1125,
            });
            const el = { dataset: { since: "1000" }, textContent: "" };
            els.push(el);
            fakeNow = 1090_000;
            tickRunElapsed();
            process.stdout.write(JSON.stringify({
              runningHtml, queuedHtml, doneHtml, ticked: el.textContent,
            }));
            """,
        ])
        out = json.loads(subprocess.run(
            [node, "-e", script], text=True, capture_output=True, check=True).stdout)
        assert '· 运行中 · 已用 <span class="rc-elapsed" data-since="1000">1m05s</span>' in out["runningHtml"]
        assert '· 排队中 · 已用 <span class="rc-elapsed" data-since="1060">5s</span>' in out["queuedHtml"]
        assert "rc-elapsed" not in out["doneHtml"] and "· 已完成 · 2m05s" in out["doneHtml"]
        assert out["ticked"] == "1m30s"


def test_chat_ui_shows_execution_combo_and_folds_long_replies(seeded):
    client = TestClient(create_app())
    js = client.get("/assets/js/sidebar.js").text
    run_js = client.get("/assets/js/run-events.js").text
    css = client.get("/assets/css/app.css").text
    html = client.get("/").text
    assert "agentExecutionLabel" in js
    assert "runtime=${message.runtime_id" in js
    assert "model=${message.model" in js
    assert "effort=${message.effort" in js
    assert "MESSAGE_FOLD_AT" in js and "toggleMessageBody" in js
    assert "renderRunEvent" in run_js and "latestEventId" in run_js
    assert "backend_agent" in run_js and "renderBackendAgent" in run_js
    assert 'details.lt-item[data-trace-key]' in run_js
    assert (".re-fold { border:" in css
            and "padding: 0 8px 8px;\n             white-space: normal;" in css)
    assert 'flex: none; white-space: nowrap;' in css
    assert "RUN_INPUT_FOLD_AT" not in js
    assert "/clear-context" in js and 'm.kind === "context_boundary"' in js
    assert "清除上下文" in html
    assert 'id="stop-chat-btn"' in html and "stopChannelAgents" in js
    assert "/api/chat/${currentChan}/stop" in js
    assert 'stopped: "已停止"' in run_js and ".rc-dot.stopped" in css
    assert "updateChatRunControls(d.active_runs || [])" in js
    assert 'id="input" contenteditable="true"' in html and 'id="mention-picker"' in html
    assert "composerPayload" in js and "mention_spans" in js
    assert "mention legal-mention mention-compose" in js
    assert "单个角色直接执行，多个角色交给主控协调" in html
    assert "多选由主控协调" in js
    assert "appendAgentToolReceipt" in js and "mergeAdjacentAgentToolGroups" in js
    assert "agentToolGroupsMatch" in js and "message.context?.agent_tool" in js
    assert 'm.kind === "agent_tool"' in js
    assert '"MissionCrew Tool"' in js
    assert "count > 1 ? \"连续\"" in js
    assert ".agent-tool-details" in css and ".agent-tool-item + .agent-tool-item" in css
    assert ".msg .body.markdown-body { white-space: normal; }" in css
    assert ".mention.legal-mention" in css and "cursor: default" in css
    assert ".re-backend-agent" in css and ".rba-status.completed" in css
    assert '<span class="via">agent</span>' not in js


def test_chat_ui_live_bubble_renders_plan_checklist_and_activity(seeded):
    """原 run-card 升级为 Harness 工具配对过程视图，实时气泡只展示上下文用量、步骤清单与正文(无重复过程)。"""
    client = TestClient(create_app())
    run_js = client.get("/assets/js/run-events.js").text
    css = client.get("/assets/css/app.css").text
    assert 'const PLAN_SCHEMA = "plan/v1"' in run_js
    assert ".lu-bar" in css and ".live-block" in css
    assert ".lt-tool.is-running" in css and ".lt-io.is-err .lt-code" in css
    assert ".rp-step.is-in-progress" in css
    assert 'class="live-trace"' not in run_js
    # 无外框极简时间线 + 常规块级流(防 flex-column 挤压重叠)
    assert ".rc-events { display: block;" in css
    assert ".lt-list, .rc-trace-list { display: block; }" in css
    assert "border: 0; border-radius: 0; background: transparent;" in css

    node = shutil.which("node")
    assert node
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
    this.open = true;
    this.scrollHeight = 100;
    this.scrollTop = 0;
    this.clientHeight = 100;
    this.children = [];
    this.parentNode = null;
    this._innerHTML = "";
    this.textContent = "";
  }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(val) {
    this._innerHTML = String(val);
    if (this.className.includes("run-live-output")) {
      this._parts = {
        ".body": new FakeEl("div"),
        ".rc-live-state": new FakeEl("span"),
        ".live-usage": new FakeEl("div"),
        ".live-plan": new FakeEl("div"),
        ".live-text": new FakeEl("div"),
        ".live-ask": new FakeEl("div"),
      };
    }
  }
  after(node) { node.parentNode = this.parentNode; this.parentNode.children.push(node); }
  remove() {
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter(c => c !== this);
    this.parentNode = null;
  }
  addEventListener() {}
  querySelectorAll() { return []; }
  querySelector(sel) {
    if (sel === ".rc-events") return this._rcEvents;
    if (sel === ".rc-trace-meta") return this._rcMeta;
    if (this._parts && this._parts[sel]) return this._parts[sel];
    const m = sel.match(/^\.run-live-output\[data-run-id="(\d+)"\]$/);
    if (m) return this.children.find(c => String(c.dataset.runId) === m[1]) || null;
    return null;
  }
}

const pane = new FakeEl("div");
const cardEl = new FakeEl("details");
cardEl._rcEvents = new FakeEl("div");
cardEl._rcMeta = new FakeEl("span");
cardEl.parentNode = pane;
pane.children.push(cardEl);
const card = { el: cardEl, runStatus: "running", userToggled: false };
const copiedArgs = [];

const context = {
  roleColor: { agy: "#4f5dd5" },
  esc: s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])),
  fmtBody: s => `<p>${s}</p>`,
  syncMessageCopyButton: (_, text) => copiedArgs.push(text),
  setInterval: () => 0,
  document: {
    createElement: tag => new FakeEl(tag),
    querySelectorAll: () => [],
  },
  Date,
  Map,
  Set,
  JSON,
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);

const run = { id: 42, role_id: "agy", status: "running", created_at: Math.floor(Date.now() / 1000) - 5 };

// 1. run-card 直接渲染 Harness 工具输入/输出配对与上下文用量；实时气泡展示用量与步骤清单(不重复工具列表)
const plan1 = {
  schema: "plan/v1",
  steps: [
    { title: "检查远端日志", status: "in_progress" },
    { title: "修复并验证", status: "pending" },
  ],
};
const usage1 = {
  schema: "usage/v1",
  context_used: 128000,
  context_window: 200000,
  turn: { input: 3500, output: 600, cache_read: 124500 },
  cost_usd: 0.04,
};
const evs1 = [
  { id: 1, kind: "thinking", content: "先并行检查日志与仓库状态" },
  { id: 2, kind: "tool", content: JSON.stringify({ call_id: "10", name: "run_command", summary: "执行命令：git status", input: { CommandLine: "git status" } }) },
  { id: 3, kind: "tool", content: JSON.stringify({ call_id: "11", name: "read_file", summary: "读取文件：src/main.py", input: { Path: "/repo/src/main.py" } }) },
  // 11 先于 10 完成 -> 精确配对到 read_file，run_command 仍保持执行中
  { id: 4, kind: "tool_result", content: JSON.stringify({ call_id: "11", name: "read_file", output: "120 lines" }) },
];
context.paintRunCardBody(run, card, evs1, usage1);
context.syncRunLiveOutput(run, card, pane, evs1, "", plan1, usage1);
const bubble = pane.querySelector('.run-live-output[data-run-id="42"]');
assert.ok(bubble);
// 不强行折叠 run-card，且气泡内无重复的 live-trace
assert.strictEqual(cardEl.open, true);
assert.strictEqual(bubble.querySelector(".rc-live-state").textContent, "运行中 · 步骤 0/2");

// run-card 内直接展示配对工具输入/输出与上下文条
const rcHtml = cardEl._rcEvents.innerHTML;
assert.ok(rcHtml.includes("128k / 200k") && rcHtml.includes("64%"));
assert.ok(rcHtml.includes("120 lines") && rcHtml.includes("git status"));
assert.ok(rcHtml.includes("先并行检查日志与仓库状态"));
assert.ok(cardEl._rcMeta.textContent.includes("2 次工具") && cardEl._rcMeta.textContent.includes("执行命令：git status"));

// 实时气泡展示上下文窗口、用量条与可折叠步骤清单
const usageHtml = bubble.querySelector(".live-usage").innerHTML;
assert.strictEqual(bubble.querySelector(".live-usage").hidden, false);
assert.ok(usageHtml.includes("128k / 200k") && usageHtml.includes("64%"));
assert.ok(usageHtml.includes("3,500") && usageHtml.includes("$0.04"));
const planHtml = bubble.querySelector(".live-plan").innerHTML;
assert.strictEqual(bubble.querySelector(".live-plan").hidden, false);
assert.ok(planHtml.includes("live-plan-box") && planHtml.includes("检查远端日志"));
assert.strictEqual(bubble.querySelector(".live-text").hidden, true);

// 2. 10 报错结束 + 步骤推进 + 出现正文 + 仅有 context_used 无 context_window 的用量
const plan2 = {
  schema: "plan/v1",
  steps: [
    { title: "检查远端日志", status: "done" },
    { title: "修复并验证", status: "in_progress" },
  ],
};
const usage2 = {
  schema: "usage/v1",
  context_used: 324000,
  turn: { input: 6000, output: 1200, cache_read: 318000 },
};
const evs2 = [
  ...evs1,
  { id: 5, kind: "tool_result", content: JSON.stringify({ call_id: "10", name: "run_command", error: { message: "permission denied" } }) },
  { id: 6, kind: "text", content: "已完成日志排查，正在修复代码。" },
];
context.paintRunCardBody(run, card, evs2, usage2);
context.syncRunLiveOutput(run, card, pane, evs2, "已完成日志排查，正在修复代码。", plan2, usage2);
assert.strictEqual(pane.children.filter(c => c.className.includes("run-live-output")).length, 1);
assert.strictEqual(bubble.querySelector(".rc-live-state").textContent, "运行中 · 步骤 1/2");
assert.ok(bubble.querySelector(".live-usage").innerHTML.includes("324k"));
assert.ok(cardEl._rcEvents.innerHTML.includes("permission denied"));
assert.ok(cardEl._rcMeta.textContent.includes("1 失败"));
assert.strictEqual(bubble.querySelector(".live-text").hidden, false);
assert.ok(bubble.querySelector(".live-text").innerHTML.includes("已完成日志排查"));

// 3. 普通文本型工具(Claude/Codex/pi)按 FIFO 配对并识别退出码
const plainPaired = context.pairRunTraceItems([
  { id: 10, kind: "tool", content: 'Bash {"command":"pytest -q"}\n' },
  { id: 11, kind: "tool_result", content: "1 failed\n" },
  { id: 12, kind: "status", content: "命令结束 exit=1 status=failed\n" },
]);
assert.strictEqual(plainPaired.length, 1);
assert.strictEqual(plainPaired[0].name, "Bash");
assert.strictEqual(plainPaired[0].inputText, "pytest -q");
assert.strictEqual(plainPaired[0].outputText, "1 failed");
assert.strictEqual(plainPaired[0].state, "error");

// 3b. Codex 历史多行命令(含 heredoc / import { ... } / if / fi)合并成单条 Bash,
//     无输出命令按"命令结束 exit=0"收口,JSON 原文 stdout 不误判为空结构化信封
const codexLegacy = context.pairRunTraceItems([
  { id: 20, kind: "tool", content: 'Bash /usr/bin/zsh -lc "node - <<\'EOF\'\nimport { readFileSync } from \'node:fs\';\nif [ -z \\"$id\\" ]; then\n  exit 1\nfi\nEOF"\n' },
  { id: 21, kind: "tool_result", content: '{"assistant_egress":true,"ok":1}\n' },
  { id: 22, kind: "status", content: "命令结束 exit=0 status=completed\n" },
  { id: 23, kind: "tool", content: 'Bash /usr/bin/zsh -lc "echo silent\nls"\n' },
  { id: 24, kind: "status", content: "命令结束 exit=0 status=completed\n" },
], "running");
assert.strictEqual(codexLegacy.length, 2);
assert.strictEqual(codexLegacy[0].name, "Bash");
assert.ok(codexLegacy[0].inputText.includes("import { readFileSync }") && codexLegacy[0].inputText.includes("EOF\""));
assert.strictEqual(codexLegacy[0].outputText, '{"assistant_egress":true,"ok":1}');
assert.strictEqual(codexLegacy[0].state, "done");
assert.strictEqual(codexLegacy[1].name, "Bash");
assert.strictEqual(codexLegacy[1].state, "done");

// 3c. Codex 新结构化 JSON 工具 + 流式 outputDelta + item/completed 合并到同一卡片,无孤儿
const codexStructured = context.pairRunTraceItems([
  { id: 30, kind: "tool", content: JSON.stringify({ name: "Bash", call_id: "c1", input: { command: "echo 1\necho 2" } }) },
  { id: 31, kind: "tool_result", content: "1\n" },
  { id: 32, kind: "tool_result", content: "2\n" },
  { id: 33, kind: "tool_result", content: JSON.stringify({ name: "Bash", call_id: "c1", output: "", error: "退出码 1" }) },
], "running");
assert.strictEqual(codexStructured.length, 1);
assert.strictEqual(codexStructured[0].inputText, "echo 1\necho 2");
assert.strictEqual(codexStructured[0].outputText, "1\n2");
assert.strictEqual(codexStructured[0].errorText, "退出码 1");
assert.strictEqual(codexStructured[0].state, "error");

// 3d. Grok / ACP 结构化多行命令:同 call_id 的 tool_call + tool_call_update 原地合并为单卡片,
//     多行命令以原文(非 JSON 转义 \n)展示并正确配对输出
const grokStructured = context.pairRunTraceItems([
  { id: 40, kind: "tool", content: JSON.stringify({ name: "run_terminal_command", call_id: "call-a-0", input: { command: "echo line1\necho line2", description: "Echo two lines" } }) },
  { id: 41, kind: "tool", content: JSON.stringify({ name: "run_terminal_command", call_id: "call-a-0", summary: "Execute `echo line1` (+1 行)", input: { variant: "Bash", command: "echo line1\necho line2", description: "Echo two lines", is_background: false } }) },
  { id: 42, kind: "tool_result", content: JSON.stringify({ name: "run_terminal_command", call_id: "call-a-0", output: "line1\nline2\n" }) },
], "running");
assert.strictEqual(grokStructured.length, 1);
assert.strictEqual(grokStructured[0].name, "run_terminal_command");
assert.strictEqual(grokStructured[0].title, "Execute `echo line1` (+1 行)");
assert.ok(grokStructured[0].inputText.startsWith("echo line1\necho line2"));
assert.ok(!grokStructured[0].inputText.includes("\\n"));
assert.strictEqual(grokStructured[0].outputText, "line1\nline2\n");
assert.strictEqual(grokStructured[0].state, "done");

// 3e. Grok 历史纯文本多行命令(Execute `...` 含内嵌反引号/空行、[bg] 收尾、并行工具与 call-uuid completed)
//     保持每个工具调用一张卡片,不把多行命令每行拆成独立命令
const grokLegacy = context.pairRunTraceItems([
  { id: 50, kind: "tool", content: "run_terminal_command\nExecute `python3 << 'PY'\nold1 = \"合入 `main` 遵循人类指示\"\n\nprint(old1)\nPY`\n" },
  { id: 51, kind: "tool", content: "call-d4a048d7-a738-4562-9e5a-acffe68b0746-47 completed\n" },
  { id: 52, kind: "tool", content: "grep\nautomation\\.save|enabled\nrun_terminal_command\nExecute `export NO_COLOR=1\necho two`\n" },
  { id: 53, kind: "tool", content: "call-d4a048d7-a738-4562-9e5a-acffe68b0746-48 completed\n[bg] export NO_COLOR=1\necho two (call-978) completed\n" },
  { id: 54, kind: "tool", content: "read_file\nRead `/repo/docs/guide.md`\n" },
  { id: 55, kind: "tool", content: "call-d4a048d7-a738-4562-9e5a-acffe68b0746-49 completed\n" },
], "running");
assert.strictEqual(grokLegacy.length, 4);
assert.strictEqual(grokLegacy[0].name, "run_terminal_command");
assert.ok(grokLegacy[0].title.includes("python3 << 'PY'") && grokLegacy[0].title.includes("(+3 行)"));
assert.ok(grokLegacy[0].inputText.includes("合入 `main`") && grokLegacy[0].inputText.endsWith("PY"));
assert.strictEqual(grokLegacy[0].state, "done");
assert.strictEqual(grokLegacy[1].name, "grep");
assert.strictEqual(grokLegacy[1].inputText, "automation\\.save|enabled");
assert.strictEqual(grokLegacy[1].state, "done");
assert.strictEqual(grokLegacy[2].name, "run_terminal_command");
assert.strictEqual(grokLegacy[2].inputText, "export NO_COLOR=1\necho two");
assert.strictEqual(grokLegacy[2].state, "done");
assert.strictEqual(grokLegacy[3].name, "read_file");
assert.strictEqual(grokLegacy[3].title, "read_file · docs/guide.md");
assert.strictEqual(grokLegacy[3].state, "done");

// 4. 运行结束 -> 移除动态气泡
card.runStatus = "done";
context.syncRunLiveOutput({ ...run, status: "done" }, card, pane, evs2, "done", plan2, usage2);
assert.strictEqual(pane.querySelector('.run-live-output[data-run-id="42"]'), null);
console.log("LIVE_BUBBLE_OK");
"""
    js_path = Path(__file__).resolve().parent.parent / "missioncrew" / "web" / "js" / "run-events.js"
    proc = subprocess.run([node, "-e", script, str(js_path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "LIVE_BUBBLE_OK" in proc.stdout

