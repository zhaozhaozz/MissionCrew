/* 运行过程卡片:Agent 运行的实时状态与过程事件(命令/思考/工具/用量/权限交互),
   内联在触发消息之后,可折叠、实时刷新。频道聊天(sidebar.js)与项目配置聊天
   (project-configs.js)通过 syncRuns 共用这套渲染,须在两者之前加载。 */
const runCards = new Map();   // run_id -> {el, key, userToggled}
const RUN_EVENT_META = {
  command:     { label: "命令", cls: "re-command" },
  input:       { label: "输入", cls: "re-input" },
  thinking:    { label: "思考", cls: "re-thinking" },
  tool:        { label: "工具", cls: "re-tool" },
  tool_result: { label: "结果", cls: "re-tool" },
  plan:        { label: "计划", cls: "re-plan" },
  file_change: { label: "文件", cls: "re-file" },
  usage:       { label: "用量", cls: "re-status" },
  permission_request: { label: "权限", cls: "re-interaction" },
  user_input_request: { label: "提问", cls: "re-interaction" },
  backend_agent: { label: "后端 Agent", cls: "re-backend-agent" },
  text:        { label: "输出", cls: "re-text" },
  stdout:      { label: "输出", cls: "re-tool" },
  // stderr 是多数 Agent CLI 的进度/日志通道(codex 连思考都走这里),
  // 不是错误:中性展示,失败与否由卡片头部的状态与错误摘要表达
  stderr:      { label: "日志", cls: "re-log" },
  status:      { label: "状态", cls: "re-status" },
};
function runSummary(run) {
  // 排队时并入另一次运行的记录:自己没有执行过程,只说明去向并可跳到那次运行
  if (run.status === "merged")
    return `<span class="rc-dot merged">●</span>
      <b style="color:${roleColor[run.role_id] || "var(--muted)"}">@${esc(run.role_id)}</b>
      <span class="muted">排队时已合并,与其他消息在同一轮处理</span>
      ${run.merged_into ? `<button class="rc-jump" data-run-id="${run.merged_into}"
        onclick="jumpToRunCard(event, this)">查看那一轮</button>` : ""}`;
  const st = { queued: "排队中", running: "运行中", waiting_user: "等待用户",
               done: "已完成", failed: "失败", stopped: "已停止" }[run.status] || run.status;
  const live = ["queued", "running", "waiting_user"].includes(run.status);
  const secs = live && run.created_at ? ` · 已用 ${runElapsedHtml(run)}`
    : run.finished_at ? ` · ${fmtElapsed(Math.max(1, Math.round(run.finished_at - run.created_at)))}` : "";
  // 执行组合:runtime · model(/effort);旧记录没盖章时只显示 runtime
  const combo = [
    run.backend_id ? esc(run.backend_id) : "…",
    run.model ? esc(run.model) + (run.effort ? `/${esc(run.effort)}` : "") : "",
  ].filter(Boolean).join(" · ");
  return `<span class="rc-dot ${live ? "live" : run.status}">●</span>
    <b style="color:${roleColor[run.role_id] || "var(--muted)"}">@${esc(run.role_id)}</b>
    <span class="muted">${combo} · ${st}${secs}${
      run.merged_count ? ` · 合并处理 ${run.merged_count + 1} 条消息` : ""}</span>
    ${run.error ? `<span class="rc-err">${esc(run.error).slice(0, 120)}</span>` : ""}
    ${live ? `<button class="rc-stop" data-run-id="${run.id}" title="停止本次运行并终止其 Runtime 进程(原生会话保留)"
      onclick="stopChatRun(event, this.dataset.runId)">停止</button>` : ""}`;
}

// 从并入记录跳到实际执行的那次运行;卡片不在已加载的消息范围内时给出提示
function jumpToRunCard(event, button) {
  event.preventDefault();
  const pane = button.closest(".run-card")?.parentElement;
  const target = pane?.querySelector(`.run-card[data-run-id="${button.dataset.runId}"]`);
  if (!target) { toast("那次运行不在当前已加载的消息里", "info"); return; }
  target.scrollIntoView({ behavior: "smooth", block: "center" });
  target.classList.remove("rc-flash");
  void target.offsetWidth;   // 重新触发高亮动画
  target.classList.add("rc-flash");
}

async function stopChatRun(event, runId) {
  // summary 上的点击默认会折叠/展开卡片,先拦下来
  event.preventDefault();
  event.stopPropagation();
  if (!await uiConfirm(
      "停止这次 Agent 运行,并终止它的 Runtime 进程?原生会话 ID 会保留,已完成的文件修改不会自动回滚。",
      "停止本次运行")) return;
  try {
    const result = await api("POST", `/api/chat/runs/${runId}/stop`);
    toast(result.stopped_runtimes
      ? `已停止 @${result.role_id} 的运行,并终止 ${result.stopped_runtimes} 个 Runtime 进程`
      : `已停止 @${result.role_id} 的运行`,
      result.runtime_errors ? "error" : "success");
  } catch (e) { /* api() 已提示错误 */ }
  await pollMessages();
}

function parseStructuredRunEvent(event) {
  try { return JSON.parse(event.content); } catch (_) { return null; }
}

function interactionDetails(payload) {
  const details = payload.details || {};
  const label = payload.tool || details.reason || details.command || payload.request_type || "Runtime 请求";
  const raw = Object.keys(details).length ? JSON.stringify(details, null, 2) : "";
  return `<div class="ri-title">${esc(label)}</div>` +
    (raw ? `<details class="ri-details"><summary>查看请求详情</summary><pre>${esc(raw)}</pre></details>` : "");
}

function renderBackendAgent(payload) {
  const status = payload.status || "running";
  const statusLabel = { running: "运行中", waiting: "等待后台 Agent",
    progress: "执行中", completed: "已完成", failed: "失败", stopped: "已停止" }[status] || status;
  const description = payload.description || payload.agent_type || "Claude backend Agent";
  const summary = payload.summary ? `<div class="rba-summary">${esc(payload.summary)}</div>` : "";
  const details = [payload.agent_type, payload.last_tool_name ? `工具：${payload.last_tool_name}` : "",
    payload.pending ? `剩余：${payload.pending}` : "",
    usageInlineSummary(payload.usage)].filter(Boolean).join(" · ");
  return `<div class="rba-head"><b>${esc(description)}</b><span class="rba-status ${esc(status)}">${esc(statusLabel)}</span></div>` +
    (details ? `<div class="muted">${esc(details)}</div>` : "") + summary;
}

function renderPermissionRequest(run, event, payload) {
  const status = payload.status || "pending";
  const pending = status === "pending";
  const statusLabel = { pending: "等待决定", auto_approved: "MissionCrew YOLO 已自动批准",
    denied: "已按策略拒绝", resolved: `已处理：${payload.decision || ""}`,
    timeout: "等待超时，已取消", stopped: "频道运行已停止" }[status] || status;
  const actions = !pending ? "" : `<div class="ri-actions">
    <button onclick="sendRuntimeInteraction(${run.id},'${esc(payload.request_id)}','approve')">批准一次</button>
    ${payload.can_approve_session ? `<button onclick="sendRuntimeInteraction(${run.id},'${esc(payload.request_id)}','approve_session')">本会话批准</button>` : ""}
    <button class="danger" onclick="sendRuntimeInteraction(${run.id},'${esc(payload.request_id)}','deny')">拒绝</button>
  </div>`;
  return `<span class="ri-status ${esc(status)}">${esc(statusLabel)}</span>
    ${interactionDetails(payload)}${actions}`;
}

/* scope 区分渲染面(card=过程卡片 / live=实时输出框):同一提问在两处各有一份表单,
   单选/多选按 name 分组,不带命名空间会被浏览器当成同一组而互相清空 */
function renderUserInputRequest(run, event, payload, scope = "card") {
  const pending = (payload.status || "pending") === "pending";
  const questions = (payload.questions || []).map((question, index) => {
    const qid = String(question.id ?? index);
    const inputType = question.isSecret ? "password" : "text";
    const optionType = question.multiSelect ? "checkbox" : "radio";
    const options = (question.options || []).map(option => `<label class="ri-option">
      <input type="${optionType}" name="ri-${esc(scope)}-${esc(payload.request_id)}-${esc(qid)}"
        value="${esc(option.label || option)}"> <span>${esc(option.label || option)}</span>
      ${option.description ? `<small>${esc(option.description)}</small>` : ""}</label>`).join("");
    return `<div class="ri-question" data-question-id="${esc(qid)}">
      <b>${esc(question.header || `问题 ${index + 1}`)}</b>
      <div>${esc(question.question || "")}</div>${options}
      <input class="ri-other" type="${inputType}" placeholder="${options ? "其他回答（可选）" : "请输入回答"}">
    </div>`;
  }).join("");
  const status = payload.status || "pending";
  const actions = pending ? `<div class="ri-actions">
    <button class="action" onclick="submitRuntimeAnswers(${run.id},'${esc(payload.request_id)}',this)">提交回答</button>
    <button onclick="sendRuntimeInteraction(${run.id},'${esc(payload.request_id)}','cancel')">取消</button>
  </div>` : `<div class="ri-status ${esc(status)}">${{
    timeout: "等待超时，已取消", stopped: "频道运行已停止",
  }[status] || "回答已提交"}</div>`;
  return `${questions}${actions}`;
}

/* ---- 待处理交互 ----
   提问/权限请求会把运行挂成 waiting_user,读者不一定展开过程卡片;实时输出框
   把尚未处理的请求连同正文一起显示,在框内就能作答。 */
const INTERACTION_KINDS = new Set(["user_input_request", "permission_request"]);
function pendingInteractions(events) {
  return events.filter(e => INTERACTION_KINDS.has(e.kind))
    .map(e => ({ event: e, payload: parseStructuredRunEvent(e) }))
    .filter(item => item.payload && (item.payload.status || "pending") === "pending");
}

function renderLiveInteraction(run, { event, payload }) {
  const body = event.kind === "permission_request"
    ? renderPermissionRequest(run, event, payload)
    : renderUserInputRequest(run, event, payload, "live");
  return `<div class="re-interaction" data-request-id="${esc(payload.request_id)}">` +
    `<span class="re-k">${esc(RUN_EVENT_META[event.kind].label)}</span>${body}</div>`;
}

function liveStateLabel(asks, plan = null) {
  if (asks.length)
    return asks.some(a => a.event.kind === "user_input_request") ? "等待用户回答" : "等待用户决定";
  if (plan?.steps?.length) {
    const st = planStats(plan);
    return `运行中 · 步骤 ${st.done}/${st.total}`;
  }
  return "运行中";
}

/* ---- 执行步骤 / 计划事件 (plan/v1) ----
   各 Runtime(Antigravity update_steps、Codex turn/plan/updated、Claude TodoWrite)
   在源头归一成 plan/v1;此处同时兼容重启前已落库的旧步骤数组与 update_steps 载荷,
   既用于过程卡片内的折叠项,也用于运行中动态气泡(.run-live-output)的实时进度清单。 */
const PLAN_SCHEMA = "plan/v1";
const PLAN_STATUS_NORMALIZE = {
  pending: "pending", todo: "pending", not_started: "pending", queued: "pending",
  in_progress: "in_progress", inprogress: "in_progress", "in-progress": "in_progress",
  running: "in_progress", active: "in_progress", working: "in_progress",
  done: "done", completed: "done", complete: "done", finished: "done", success: "done",
  skipped: "skipped", cancelled: "skipped", canceled: "skipped", ignored: "skipped",
  failed: "failed", error: "failed",
};
const PLAN_STATUS_META = {
  done:        { icon: "✓", label: "已完成", cls: "done" },
  in_progress: { icon: "●", label: "进行中", cls: "in-progress" },
  pending:     { icon: "○", label: "待执行", cls: "pending" },
  skipped:     { icon: "⊘", label: "已跳过", cls: "skipped" },
  failed:      { icon: "✕", label: "失败",   cls: "failed" },
};

function parsePlanPayload(raw) {
  if (!raw) return null;
  let parsed = raw;
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return null;
    try { parsed = JSON.parse(trimmed); } catch (_) { return null; }
  }
  if (!parsed || typeof parsed !== "object") return null;
  let items = null;
  let explanation = "";
  if (Array.isArray(parsed)) {
    items = parsed;
  } else if (parsed.schema === PLAN_SCHEMA && Array.isArray(parsed.steps)) {
    items = parsed.steps;
    explanation = String(parsed.explanation || "").trim();
  } else if (parsed.name === "update_steps" && Array.isArray(parsed.input?.steps)) {
    items = parsed.input.steps;
  } else if (Array.isArray(parsed.plan)) {
    items = parsed.plan;
    explanation = String(parsed.explanation || "").trim();
  }
  if (!items || !items.length) return null;
  const steps = [];
  for (const item of items) {
    if (typeof item === "string" && item.trim()) {
      steps.push({ title: item.trim(), status: "pending" });
    } else if (item && typeof item === "object") {
      const title = String(item.title || item.step || item.content || item.activeForm || "").trim();
      if (!title) continue;
      const key = String(item.status || "pending").trim().toLowerCase();
      steps.push({ title, status: PLAN_STATUS_NORMALIZE[key] || "pending" });
    }
  }
  if (!steps.length) return null;
  return explanation ? { schema: PLAN_SCHEMA, steps, explanation } : { schema: PLAN_SCHEMA, steps };
}

function planStats(plan) {
  const steps = plan?.steps || [];
  const total = steps.length;
  const done = steps.filter(s => s.status === "done" || s.status === "skipped").length;
  const current = steps.find(s => s.status === "in_progress") || null;
  const failed = steps.find(s => s.status === "failed") || null;
  const percent = total ? Math.round(done / total * 100) : 0;
  return { total, done, current, failed, percent };
}

function planPreviewText(plan) {
  const { total, done, current, failed } = planStats(plan);
  if (failed) return `步骤 ${done}/${total} · 失败：${failed.title}`;
  if (current) return `步骤 ${done}/${total} · 进行中：${current.title}`;
  if (total && done === total) return `步骤 ${done}/${total} · 已全部完成`;
  return `步骤 ${done}/${total}`;
}

function renderPlanPayload(plan) {
  const { total, done, percent } = planStats(plan);
  const noteHtml = plan.explanation ? `<div class="rp-note">${esc(plan.explanation)}</div>` : "";
  const itemsHtml = plan.steps.map(step => {
    const meta = PLAN_STATUS_META[step.status] || PLAN_STATUS_META.pending;
    return `<li class="rp-step is-${meta.cls}">` +
      `<span class="rp-mark" title="${esc(meta.label)}" aria-hidden="true">${meta.icon}</span>` +
      `<span class="rp-text">${esc(step.title)}</span></li>`;
  }).join("");
  return `<div class="rp">` +
    `<div class="rp-head"><span class="rp-title">执行步骤</span>` +
    `<span class="rp-count">${done}/${total}</span>` +
    `<div class="rp-bar" role="progressbar" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100">` +
    `<i style="width:${percent}%"></i></div></div>` +
    `${noteHtml}<ol class="rp-list">${itemsHtml}</ol></div>`;
}

function extractLivePlan(events, livePlan) {
  const fromApi = parsePlanPayload(livePlan);
  if (fromApi) return fromApi;
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev.kind === "plan" || ev.kind === "tool") {
      const parsed = parsePlanPayload(ev.content);
      if (parsed) return parsed;
    }
  }
  return null;
}

function extractLiveUsage(events, liveUsage) {
  if (isUsagePayload(liveUsage)) return liveUsage;
  for (let i = events.length - 1; i >= 0; i--) {
    const ev = events[i];
    if (ev.kind !== "usage") continue;
    const payload = parseStructuredRunEvent(ev);
    if (isUsagePayload(payload)) return payload;
  }
  return null;
}

function clipTraceText(text, maxLen = 6000) {
  const raw = String(text ?? "");
  if (raw.length <= maxLen) return raw;
  return `${raw.slice(0, maxLen)}\n…（共 ${raw.length.toLocaleString()} 字符，已折叠尾部）`;
}

function firstLineClip(text, maxLen = 76) {
  const line = String(text ?? "").trim().split(/\r?\n/, 1)[0].trim();
  if (!line) return "";
  return line.length <= maxLen ? line : line.slice(0, maxLen - 1) + "…";
}

function shortPathTail(value) {
  const raw = String(value || "").trim().replace(/\\/g, "/").replace(/\/+$/, "");
  if (!raw) return "";
  const parts = raw.split("/").filter(Boolean);
  return parts.length > 2 ? parts.slice(-2).join("/") : raw;
}

function formatToolInputText(input) {
  if (input === null || input === undefined) return "";
  if (typeof input === "string") return input.trim();
  if (typeof input === "object") {
    const keys = Object.keys(input);
    if (!keys.length) return "";
    // 只有单个命令行/正文字符串参数时直接展示原文,比转义 JSON 清晰得多
    if (keys.length === 1 && typeof input[keys[0]] === "string"
        && ["command", "cmd", "CommandLine"].includes(keys[0])) {
      return input[keys[0]].trim();
    }
    return JSON.stringify(input, null, 2);
  }
  return String(input);
}

function inferToolTitle(name, input) {
  const cleanName = String(name || "tool").trim();
  if (input && typeof input === "object") {
    const cmd = input.command || input.cmd || input.CommandLine;
    if (typeof cmd === "string" && cmd.trim()) return `${cleanName} · ${firstLineClip(cmd, 68)}`;
    const path = input.file_path || input.path || input.Path || input.TargetFile || input.AbsolutePath;
    if (typeof path === "string" && path.trim()) return `${cleanName} · ${shortPathTail(path)}`;
    const q = input.query || input.Query || input.pattern || input.Pattern || input.url || input.Url || input.description || input.Description;
    if (typeof q === "string" && q.trim()) return `${cleanName} · ${firstLineClip(q, 64)}`;
  } else if (typeof input === "string" && input.trim()) {
    return `${cleanName} · ${firstLineClip(input, 68)}`;
  }
  return cleanName;
}

function parsePlainToolLine(line) {
  const trimmed = line.trim();
  if (!trimmed) return null;
  const sp = trimmed.search(/\s/);
  if (sp < 0) return { name: trimmed, arg: null, inputText: "" };
  const name = trimmed.slice(0, sp);
  const rest = trimmed.slice(sp + 1).trim();
  if (rest.startsWith("{") || rest.startsWith("[")) {
    try {
      const obj = JSON.parse(rest);
      return { name, arg: obj, inputText: formatToolInputText(obj) };
    } catch (_) { /* 截断的 JSON 原样展示 */ }
  }
  return { name, arg: rest, inputText: rest };
}

/* 把扁平过程事件流按时间配对为结构化时间线:
   每次工具调用(tool)与对应的返回(tool_result)合并成同一张卡片,
   同时归并 thinking / file_change / backend_agent / 后台等待状态。 */
function pairRunTraceItems(events) {
  const items = [];
  const pendingByCallId = new Map();
  const pendingByName = new Map();
  const pendingQueue = [];
  const agentItems = new Map();
  let lastMatchedTool = null;

  const enqueueTool = item => {
    items.push(item);
    pendingQueue.push(item);
    if (item.callId) pendingByCallId.set(item.callId, item);
    if (item.name) {
      if (!pendingByName.has(item.name)) pendingByName.set(item.name, []);
      pendingByName.get(item.name).push(item);
    }
  };

  const removeFromPending = item => {
    if (!item) return;
    if (item.callId && pendingByCallId.get(item.callId) === item) pendingByCallId.delete(item.callId);
    const qi = pendingQueue.indexOf(item);
    if (qi >= 0) pendingQueue.splice(qi, 1);
    if (item.name && pendingByName.has(item.name)) {
      const list = pendingByName.get(item.name);
      const ni = list.indexOf(item);
      if (ni >= 0) list.splice(ni, 1);
    }
  };

  const takePending = (callId, name) => {
    let target = callId ? pendingByCallId.get(callId) : null;
    if (!target && name && pendingByName.get(name)?.length) {
      target = pendingByName.get(name)[0];
    }
    if (!target && pendingQueue.length) {
      target = pendingQueue[0];
    }
    if (target) removeFromPending(target);
    return target || null;
  };

  for (const ev of events) {
    if (ev.kind === "thinking") {
      const raw = String(ev.content || "").trim();
      if (!raw) continue;
      const lines = raw.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
      const preview = firstLineClip((lines[lines.length - 1] || raw).replace(/^#+\s*|\*\*/g, ""), 82);
      items.push({ type: "thinking", key: `think:${ev.id}`, preview, text: raw });
      continue;
    }

    if (ev.kind === "tool") {
      if (parsePlanPayload(ev.content)) continue;   // update_steps 由 .live-plan 独立展示
      const payload = parseStructuredRunEvent(ev);
      if (payload && typeof payload === "object") {
        const name = String(payload.name || "tool").trim();
        const callId = payload.call_id ? String(payload.call_id) : "";
        const title = (typeof payload.summary === "string" && payload.summary.trim())
          ? payload.summary.trim() : inferToolTitle(name, payload.input);
        const inputText = formatToolInputText(payload.input);
        enqueueTool({
          type: "tool", key: `tool:${callId || ev.id}`, callId, name, title,
          inputText, outputText: "", errorText: "", state: "running",
        });
      } else {
        const lines = String(ev.content || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        lines.forEach((line, idx) => {
          // ACP 工具状态更新: "<label> completed|failed" 归并到同标签进行中卡片
          const acpDone = line.match(/^(.+?)\s+(completed|failed|in_progress|pending)$/);
          if (acpDone) {
            const [, label, st] = acpDone;
            const existing = pendingByName.get(label)?.[0];
            if (existing) {
              if (st === "completed" || st === "failed") {
                existing.state = st === "failed" ? "error" : "done";
                removeFromPending(existing);
                lastMatchedTool = existing;
              }
              return;
            }
            if (st === "completed" || st === "failed") {
              items.push({
                type: "tool", key: `tool:${ev.id}:${idx}`, callId: "", name: label, title: label,
                inputText: "", outputText: "", errorText: st === "failed" ? "执行失败" : "",
                state: st === "failed" ? "error" : "done",
              });
              return;
            }
            enqueueTool({
              type: "tool", key: `tool:${ev.id}:${idx}`, callId: "", name: label, title: label,
              inputText: "", outputText: "", errorText: "", state: "running",
            });
            return;
          }
          const parsed = parsePlainToolLine(line);
          if (!parsed) return;
          enqueueTool({
            type: "tool", key: `tool:${ev.id}:${idx}`, callId: "", name: parsed.name,
            title: inferToolTitle(parsed.name, parsed.arg),
            inputText: parsed.inputText, outputText: "", errorText: "", state: "running",
          });
        });
      }
      continue;
    }

    if (ev.kind === "tool_result") {
      const payload = parseStructuredRunEvent(ev);
      if (payload && typeof payload === "object") {
        const name = String(payload.name || "").trim();
        const callId = payload.call_id ? String(payload.call_id) : "";
        const hasErr = Boolean(payload.error);
        const errText = hasErr
          ? (typeof payload.error === "string" ? payload.error
            : payload.error.message || JSON.stringify(payload.error, null, 2))
          : "";
        const outText = typeof payload.output === "string" ? payload.output
          : (payload.output != null ? JSON.stringify(payload.output, null, 2) : "");
        const target = takePending(callId, name);
        if (target) {
          target.outputText = outText;
          target.errorText = errText;
          target.state = hasErr ? "error" : "done";
          lastMatchedTool = target;
        } else {
          const orphan = {
            type: "tool", key: `tr:${callId || ev.id}`, callId, name: name || "tool",
            title: name ? `工具结果 · ${name}` : "工具结果",
            inputText: "", outputText: outText, errorText: errText,
            state: hasErr ? "error" : "done",
          };
          items.push(orphan);
          lastMatchedTool = orphan;
        }
      } else {
        const raw = String(ev.content || "").trim();
        if (!raw) continue;
        const isErr = raw.startsWith("✗ ");
        const cleanOut = isErr ? raw.slice(2) : raw;
        const target = takePending("", "");
        if (target) {
          target.outputText = target.outputText ? `${target.outputText}\n${cleanOut}` : cleanOut;
          if (isErr) target.errorText = cleanOut;
          target.state = isErr ? "error" : "done";
          lastMatchedTool = target;
        } else if (lastMatchedTool) {
          // 连续流式输出增量(如 Codex commandExecution outputDelta)拼到上一条命令结果
          lastMatchedTool.outputText = lastMatchedTool.outputText
            ? `${lastMatchedTool.outputText}\n${cleanOut}` : cleanOut;
          if (isErr) { lastMatchedTool.errorText = cleanOut; lastMatchedTool.state = "error"; }
        } else {
          items.push({
            type: "tool", key: `tr:${ev.id}`, callId: "", name: "tool", title: "工具输出",
            inputText: "", outputText: cleanOut, errorText: isErr ? cleanOut : "",
            state: isErr ? "error" : "done",
          });
        }
      }
      continue;
    }

    if (ev.kind === "file_change") {
      const raw = String(ev.content || "").trim();
      if (!raw) continue;
      items.push({ type: "file", key: `file:${ev.id}`, title: firstLineClip(raw, 76), text: raw });
      continue;
    }

    if (ev.kind === "backend_agent") {
      const payload = parseStructuredRunEvent(ev);
      if (!payload) continue;
      const key = `agent:${payload.task_id || payload.tool_use_id || payload.description || ev.id}`;
      const existing = agentItems.get(key);
      if (existing) {
        existing.payload = payload;
      } else {
        const node = { type: "agent", key, payload };
        agentItems.set(key, node);
        items.push(node);
      }
      continue;
    }

    if (ev.kind === "status" || ev.kind === "stderr") {
      const raw = String(ev.content || "").trim();
      if (!raw) continue;
      // Codex 命令结束退出码回填到对应命令卡片
      const exitMatch = raw.match(/命令结束\s+exit=(\d+)/);
      if (exitMatch && lastMatchedTool) {
        if (exitMatch[1] !== "0") {
          lastMatchedTool.state = "error";
          if (!lastMatchedTool.errorText) lastMatchedTool.errorText = `退出码 ${exitMatch[1]}`;
        }
        continue;
      }
      if (raw.includes("等待后台任务")) {
        const line = raw.split(/\r?\n/).filter(Boolean).pop() || raw;
        const prev = items[items.length - 1];
        if (prev?.type === "status" && prev.text === line) continue;
        items.push({ type: "status", key: `st:${ev.id}`, tone: "wait", label: "等待中", text: line });
        continue;
      }
      const bgMatch = raw.match(/waiting\b.*?\bfor\s+(\d+)\s+background task/i);
      if (bgMatch) {
        const line = `等待后台任务完成（${bgMatch[1]} 个后台任务）`;
        const prev = items[items.length - 1];
        if (prev?.type === "status" && prev.text === line) continue;
        items.push({ type: "status", key: `st:${ev.id}`, tone: "wait", label: "等待中", text: line });
      }
    }
  }
  return items;
}

function renderLiveUsageBar(usage) {
  if (!isUsagePayload(usage)) return "";
  const turn = usage.turn || {};
  const section = Object.keys(turn).length ? turn : (usage.total || {});
  const contextWindow = usageNumber(usage.context_window);
  const used = usageNumber(usage.context_used)
    || (contextWindow > 0
      ? (usageNumber(turn.total) || ((usageNumber(turn.input) || 0) + (usageNumber(turn.output) || 0)))
      : NaN);

  const parts = [];
  if (contextWindow > 0 && used > 0) {
    const percent = Math.min(100, Math.round(used / contextWindow * 100));
    const tone = percent >= 90 ? "critical" : percent >= 70 ? "warning" : "healthy";
    parts.push(
      `<span class="lu-ctx" title="当前上下文占用 ${esc(Math.round(used).toLocaleString())} / ${esc(Math.round(contextWindow).toLocaleString())} tokens">` +
      `<span class="lu-k">上下文</span>` +
      `<span class="lu-track ${tone}" role="progressbar" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100">` +
      `<i style="width:${percent}%"></i></span>` +
      `<b>${esc(fmtTokenCount(used))} / ${esc(fmtTokenCount(contextWindow))}</b>` +
      `<span class="lu-pct">${percent}%</span></span>`
    );
  } else if (used > 0) {
    parts.push(
      `<span class="lu-ctx" title="当前请求上下文占用 ${esc(Math.round(used).toLocaleString())} tokens">` +
      `<span class="lu-k">上下文</span><b>${esc(fmtTokenCount(used))}</b></span>`
    );
  }

  for (const [label, text, value] of usageSectionEntries(section)) {
    if (label === "合计" && (Number.isFinite(usageNumber(section.input)) || Number.isFinite(usageNumber(section.output))))
      continue;
    parts.push(`<span class="lu-pill" title="${esc(Number(value).toLocaleString())} tokens"><em>${esc(label)}</em>${esc(text)}</span>`);
  }
  const cost = usageNumber(usage.cost_usd);
  if (cost > 0) {
    parts.push(`<span class="lu-pill lu-cost" title="预估费用"><em>费用</em>${esc(fmtUsageCost(cost))}</span>`);
  }
  return parts.length ? `<div class="lu-bar">${parts.join("")}</div>` : "";
}

function renderLivePlanBox(plan, isOpen) {
  const { total, done, current, failed, percent } = planStats(plan);
  const currentHint = failed ? `失败：${failed.title}` : current ? current.title : (done === total ? "已全部完成" : "");
  const noteHtml = plan.explanation ? `<div class="rp-note">${esc(plan.explanation)}</div>` : "";
  const itemsHtml = plan.steps.map(step => {
    const meta = PLAN_STATUS_META[step.status] || PLAN_STATUS_META.pending;
    return `<li class="rp-step is-${meta.cls}">` +
      `<span class="rp-mark" title="${esc(meta.label)}" aria-hidden="true">${meta.icon}</span>` +
      `<span class="rp-text">${esc(step.title)}</span></li>`;
  }).join("");
  return `<details class="live-block live-plan-box"${isOpen ? " open" : ""}>` +
    `<summary class="lb-sum">` +
      `<span class="lb-caret" aria-hidden="true"></span>` +
      `<span class="rp-title">执行步骤</span>` +
      `<span class="rp-count">${done}/${total}</span>` +
      `<span class="rp-bar" role="progressbar" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><i style="width:${percent}%"></i></span>` +
      (currentHint ? `<span class="lb-hint">${esc(currentHint)}</span>` : "") +
    `</summary>` +
    `<div class="lb-body">${noteHtml}<ol class="rp-list">${itemsHtml}</ol></div>` +
  `</details>`;
}

function renderTraceItemHtml(item, openItems) {
  const isOpen = openItems?.has(item.key) ? " open" : "";
  if (item.type === "tool") {
    const st = item.state || "done";
    const mark = st === "running" ? "●" : st === "error" ? "✕" : "✓";
    const stTag = st === "running" ? `<span class="lt-state running">执行中</span>`
      : st === "error" ? `<span class="lt-state error">失败</span>` : "";
    const showName = item.name && item.title !== item.name && !item.title.startsWith(item.name + " ");
    const namePill = showName ? `<code class="lt-tool-name">${esc(item.name)}</code>` : "";
    const inBlock = item.inputText
      ? `<div class="lt-io is-in"><div class="lt-io-head">输入</div><pre class="lt-code">${esc(clipTraceText(item.inputText, 3000))}</pre></div>`
      : "";
    let outBlock = "";
    if (st === "running" && !item.outputText && !item.errorText) {
      outBlock = `<div class="lt-io is-pending"><div class="lt-io-head">输出</div><div class="lt-waiting">正在执行，等待返回…</div></div>`;
    } else if (item.errorText && item.errorText !== item.outputText) {
      outBlock = (item.outputText
        ? `<div class="lt-io is-out"><div class="lt-io-head">输出</div><pre class="lt-code">${esc(clipTraceText(item.outputText))}</pre></div>` : "")
        + `<div class="lt-io is-err"><div class="lt-io-head">错误</div><pre class="lt-code">${esc(clipTraceText(item.errorText, 3000))}</pre></div>`;
    } else if (item.outputText || item.errorText) {
      const cls = st === "error" ? "is-err" : "is-out";
      const label = st === "error" ? "错误" : "输出";
      outBlock = `<div class="lt-io ${cls}"><div class="lt-io-head">${label}</div><pre class="lt-code">${esc(clipTraceText(item.errorText || item.outputText))}</pre></div>`;
    } else {
      outBlock = `<div class="lt-io is-out"><div class="lt-io-head">输出</div><div class="lt-waiting">(无输出)</div></div>`;
    }
    return `<details class="lt-item lt-tool is-${st}" data-trace-key="${esc(item.key)}"${isOpen}>` +
      `<summary class="lt-sum"><span class="lt-mark" aria-hidden="true">${mark}</span>` +
      `<span class="lt-title">${esc(item.title)}</span>${namePill}${stTag}` +
      `<span class="lt-toggle" aria-hidden="true"></span></summary>` +
      `<div class="lt-body">${inBlock}${outBlock}</div></details>`;
  }
  if (item.type === "thinking") {
    return `<details class="lt-item lt-thinking" data-trace-key="${esc(item.key)}"${isOpen}>` +
      `<summary class="lt-sum"><span class="lt-mark" aria-hidden="true">💭</span>` +
      `<span class="lt-kind">思考</span><span class="lt-title">${esc(item.preview)}</span>` +
      `<span class="lt-toggle" aria-hidden="true"></span></summary>` +
      `<div class="lt-body"><div class="lt-think-text">${esc(clipTraceText(item.text, 5000))}</div></div></details>`;
  }
  if (item.type === "file") {
    return `<details class="lt-item lt-file" data-trace-key="${esc(item.key)}"${isOpen}>` +
      `<summary class="lt-sum"><span class="lt-mark" aria-hidden="true">✎</span>` +
      `<span class="lt-kind">文件</span><span class="lt-title">${esc(item.title)}</span>` +
      `<span class="lt-toggle" aria-hidden="true"></span></summary>` +
      `<div class="lt-body"><pre class="lt-code">${esc(clipTraceText(item.text))}</pre></div></details>`;
  }
  if (item.type === "agent") {
    const status = item.payload.status || "running";
    return `<div class="lt-item lt-agent is-${esc(status)}">${renderBackendAgent(item.payload)}</div>`;
  }
  return `<div class="lt-item lt-status is-${esc(item.tone || "info")}">` +
    `<span class="la-dot ${esc(item.tone || "")}" aria-hidden="true"></span>` +
    `<span class="la-tag">${esc(item.label || "状态")}</span>` +
    `<span class="la-text">${esc(item.text)}</span></div>`;
}

function renderLiveTraceBox(items, isOpen, openItems) {
  const toolItems = items.filter(i => i.type === "tool");
  const runningTool = [...toolItems].reverse().find(i => i.state === "running");
  const activeAgent = [...items].reverse().find(
    i => i.type === "agent" && ["running", "progress", "waiting"].includes(i.payload.status || "running"));
  const last = items[items.length - 1];
  const isActive = Boolean(runningTool || activeAgent || last?.type === "status" || last?.type === "thinking");

  const stats = [];
  if (toolItems.length) stats.push(`${toolItems.length} 次工具调用`);
  const thinkCount = items.filter(i => i.type === "thinking").length;
  if (thinkCount) stats.push(`${thinkCount} 段思考`);
  const errCount = toolItems.filter(i => i.state === "error").length;
  if (errCount) stats.push(`${errCount} 项失败`);

  let liveHint = "";
  if (runningTool) liveHint = `正在执行：${runningTool.title}`;
  else if (activeAgent) liveHint = `后台任务：${activeAgent.payload.description || activeAgent.payload.agent_type || "运行中"}`;
  else if (last?.type === "status") liveHint = last.text;
  else if (last?.type === "thinking") liveHint = `思考中：${last.preview}`;
  else if (last?.type === "tool") liveHint = `最近完成：${last.title}`;

  const bodyHtml = items.map(item => renderTraceItemHtml(item, openItems)).join("");
  return `<details class="live-block live-trace-box${isActive ? " is-active" : ""}"${isOpen ? " open" : ""}>` +
    `<summary class="lb-sum">` +
      `<span class="lb-caret" aria-hidden="true"></span>` +
      `<span class="lt-pulse${isActive ? " active" : ""}" aria-hidden="true"></span>` +
      `<span class="lb-title">执行过程</span>` +
      (stats.length ? `<span class="lb-stats">${esc(stats.join(" · "))}</span>` : "") +
      (liveHint ? `<span class="lb-hint">${esc(liveHint)}</span>` : "") +
    `</summary>` +
    `<div class="lb-body lt-list">${bodyHtml}</div>` +
  `</details>`;
}

/* ---- 用量事件 ----
   Runtime 层已在源头把各工具的字段名归一成 usage/v1:turn(本轮)/total(累计)两个
   区段用固定字段 input/cache_read/cache_write/output/reasoning/total,另有
   context_window、context_used、cost_usd、tool_uses、duration_ms,raw 原样保留上报内容。这里只做
   排版;没有 schema 标记的旧事件或未知结构由调用方原样展示 JSON。 */
const USAGE_SCHEMA = "usage/v1";
const USAGE_FIELD_LABELS = { input: "输入", cache_read: "缓存命中", cache_write: "缓存写入",
  output: "输出", reasoning: "推理", total: "合计" };
const USAGE_SCOPE_LABELS = { turn: "本轮", total: "累计" };
// 这些字段为 0 是常态(没走缓存、模型不推理),为 0 时不占位
const USAGE_HIDE_ZERO = new Set(["cache_read", "cache_write", "reasoning"]);

function fmtTokenCount(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  const abs = Math.abs(n);
  const trim = text => text.replace(/\.?0+$/, "");
  // 999,950 起按 k 取一位小数会四舍五入成 1000k,直接进位到 M
  if (abs >= 1e6 || Math.round(abs / 100) >= 10000) return trim((n / 1e6).toFixed(2)) + "M";
  if (abs >= 1e4) return trim((n / 1e3).toFixed(1)) + "k";
  return n.toLocaleString();
}

function fmtDurationMs(value) {
  const ms = Number(value);
  if (!Number.isFinite(ms) || ms < 0) return String(value);
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const secs = Math.round(ms / 1000);
  if (secs < 60) return `${(ms / 1000).toFixed(1).replace(/\.0$/, "")}s`;
  const mins = Math.floor(secs / 60);
  return mins < 60 ? `${mins}m${secs % 60 ? `${secs % 60}s` : ""}`
    : `${Math.floor(mins / 60)}h${mins % 60 ? `${mins % 60}m` : ""}`;
}

function fmtUsageCost(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  // 1 美元以上到分;小额保留 4 位再去掉尾零(至少到分);再小只标"< $0.0001"
  if (n > 0 && n < 0.0001) return "< $0.0001";
  if (n >= 1) return "$" + n.toFixed(2);
  return "$" + n.toFixed(4).replace(/0+$/, "").replace(/\.(\d)$/, ".$10").replace(/\.$/, ".00");
}

const isUsagePayload = payload =>
  Boolean(payload) && typeof payload === "object" && payload.schema === USAGE_SCHEMA;
const usageNumber = value =>
  (value === null || value === undefined || value === "" ? NaN : Number(value));

// 一个区段(turn/total)里可展示的字段,按固定顺序;每项 [标签, 展示文本, 原值]
function usageSectionEntries(section) {
  if (!section || typeof section !== "object") return [];
  return Object.keys(USAGE_FIELD_LABELS).filter(key => {
    const value = usageNumber(section[key]);
    return Number.isFinite(value) && !(USAGE_HIDE_ZERO.has(key) && value === 0);
  }).map(key => [USAGE_FIELD_LABELS[key], fmtTokenCount(section[key]), section[key]]);
}

// 工具调用 / 耗时 / 费用三个非 token 指标(费用只在有正值时展示)
function usageMetaEntries(payload) {
  const entries = [];
  const toolUses = usageNumber(payload.tool_uses);
  const duration = usageNumber(payload.duration_ms);
  const cost = usageNumber(payload.cost_usd);
  if (Number.isFinite(toolUses)) entries.push(["工具调用", `${toolUses.toLocaleString()} 次`, toolUses]);
  if (Number.isFinite(duration)) entries.push(["耗时", fmtDurationMs(duration), duration]);
  if (cost > 0) entries.push(["费用", fmtUsageCost(cost), cost]);
  return entries;
}

const usageEntriesText = entries =>
  entries.map(([label, text]) => label === "费用" ? text : `${label} ${text}`).join(" · ");
const usageEntriesHtml = entries => entries.map(([label, text, value]) =>
  `<span class="ru-metric" title="${esc(Number(value).toLocaleString())}"><em>${esc(label)}</em>${esc(text)}</span>`).join("");

/* 排版一份 usage/v1 payload。返回 null 表示不是该结构或没有可展示项(调用方原样
   展示 JSON);否则返回 {html, preview}:html 是分区段视图,preview 是折叠时的一句话。 */
function renderUsagePayload(payload) {
  if (!isUsagePayload(payload)) return null;
  const rows = Object.entries(USAGE_SCOPE_LABELS)
    .map(([scope, label]) => ({ scope, label, entries: usageSectionEntries(payload[scope]) }))
    .filter(row => row.entries.length);
  const meta = usageMetaEntries(payload);
  // 上下文占用对比模型上下文窗口:优先用 Runtime 报的当前占用 context_used;
  // 没有时退回本轮合计(缺省用输入+输出),一轮多次模型请求时会偏高
  const turn = payload.turn || {};
  const contextWindow = usageNumber(payload.context_window);
  const used = usageNumber(payload.context_used) || usageNumber(turn.total)
    || (usageNumber(turn.input) || 0) + (usageNumber(turn.output) || 0);
  let contextHtml = "", contextPreview = "";
  if (contextWindow > 0 && used > 0) {
    const percent = Math.min(100, Math.round(used / contextWindow * 100));
    const tone = percent >= 90 ? "critical" : percent >= 70 ? "warning" : "healthy";
    contextPreview = `上下文 ${percent}%`;
    contextHtml = `<div class="ru-row ru-context"><span class="ru-scope">上下文</span>` +
      `<div class="ru-track ${tone}" role="progressbar" aria-valuenow="${percent}" aria-valuemin="0" aria-valuemax="100"><i style="width:${percent}%"></i></div>` +
      `<span class="ru-metric" title="${esc(used.toLocaleString())} / ${esc(contextWindow.toLocaleString())} tokens">` +
      `${esc(fmtTokenCount(used))} / ${esc(fmtTokenCount(contextWindow))} · ${percent}%</span></div>`;
  }
  if (!rows.length && !meta.length && !contextHtml) return null;
  const rowsHtml = rows.map(row =>
    `<div class="ru-row"><span class="ru-scope">${esc(row.label)}</span>${usageEntriesHtml(row.entries)}</div>`).join("");
  const metaHtml = meta.length
    ? `<div class="ru-row">${rows.length ? `<span class="ru-scope"></span>` : ""}${usageEntriesHtml(meta)}</div>` : "";
  const rawHtml = payload.raw === undefined ? ""
    : `<details class="ru-raw"><summary>原始上报</summary><pre>${esc(JSON.stringify(payload.raw, null, 2))}</pre></details>`;
  // 摘要:两个区段都有合计时各报一个数,否则列出唯一区段的字段
  const totals = rows.filter(row => Number.isFinite(usageNumber(payload[row.scope].total)));
  const preview = [
    ...(rows.length > 1 && totals.length > 1
      ? totals.map(row => `${row.label} ${fmtTokenCount(payload[row.scope].total)}`)
      : rows.length ? [usageEntriesText(rows[0].entries)] : []),
    contextPreview,
    usageEntriesText(meta),
  ].filter(Boolean).join(" · ");
  return { html: `<div class="ru">${rowsHtml}${contextHtml}${metaHtml}${rawHtml}</div>`,
           preview: preview || "Token 用量" };
}

// 后台 Agent 卡片详情行里的一句话用量;旧格式原样以 JSON 附上
function usageInlineSummary(usage) {
  if (!usage || typeof usage !== "object" || !Object.keys(usage).length) return "";
  if (!isUsagePayload(usage)) return JSON.stringify(usage);
  return usageEntriesText([...usageSectionEntries(usage.total || usage.turn),
                           ...usageMetaEntries(usage)]);
}

function runEventPreview(event) {
  const text = String(event.content || "").replace(/\s+/g, " ").trim();
  if (event.kind === "input") return `${event.content.length.toLocaleString()} 字符 · 完整原文`;
  if (!text) return "无内容";
  return text.length > 100 ? text.slice(0, 100) + "…" : text;
}

function renderRunEvent(run, event, openEventId) {
  const meta = RUN_EVENT_META[event.kind] || { label: event.kind, cls: "re-status" };
  let content = esc(event.content);
  let preview = runEventPreview(event);
  if (event.kind === "permission_request") {
    const payload = parseStructuredRunEvent(event);
    if (payload) {
      content = renderPermissionRequest(run, event, payload);
      preview = payload.status === "pending" ? "等待用户决定" : `已处理 · ${payload.status}`;
    }
  } else if (event.kind === "user_input_request") {
    const payload = parseStructuredRunEvent(event);
    if (payload) {
      content = renderUserInputRequest(run, event, payload);
      preview = payload.status === "pending" ? "等待用户回答" : `已处理 · ${payload.status}`;
    }
  } else if (event.kind === "usage") {
    const payload = parseStructuredRunEvent(event);
    if (payload) {
      // usage/v1 按区段/字段排版;旧格式或未知结构保持原始 JSON 不丢信息
      const friendly = renderUsagePayload(payload);
      content = friendly ? friendly.html : esc(JSON.stringify(payload, null, 2));
      preview = friendly ? friendly.preview : "Token 用量";
    }
  } else if (event.kind === "backend_agent") {
    const payload = parseStructuredRunEvent(event);
    if (payload) {
      const label = { running: "运行中", waiting: "等待汇总", progress: "执行中",
        completed: "已完成", failed: "失败", stopped: "已停止" }[payload.status] || payload.status;
      content = renderBackendAgent(payload);
      preview = `${payload.description || payload.agent_type || "Claude backend Agent"} · ${label || ""}`;
    }
  } else if (event.kind === "plan") {
    const plan = parsePlanPayload(event.content);
    if (plan) {
      content = renderPlanPayload(plan);
      preview = planPreviewText(plan);
    }
  } else if (event.kind === "tool") {
    const plan = parsePlanPayload(event.content);
    if (plan) {
      content = renderPlanPayload(plan);
      preview = planPreviewText(plan);
    } else {
      const payload = parseStructuredRunEvent(event);
      if (payload?.summary) preview = String(payload.summary);
    }
  }
  const open = String(event.id) === openEventId ? " open" : "";
  return `<details class="re re-fold ${meta.cls}" data-event-id="${event.id}"${open}>` +
    `<summary><span class="re-k">${esc(meta.label)}</span>` +
    `<span class="re-fold-size">${esc(preview)}</span></summary>` +
    `<div class="re-content">${content}</div></details>`;
}

async function sendRuntimeInteraction(runId, requestId, decision, answers = {}) {
  const card = runCards.get(runId)
    || (typeof findConfigChatRunCard === "function" ? findConfigChatRunCard(runId) : null);
  // 同一请求在过程卡片与实时输出框各有一份表单,按钮一起禁用/恢复
  const buttons = () => [
    ...(card?.el.querySelectorAll(".ri-actions button") || []),
    ...document.querySelectorAll(`.run-live-output[data-run-id="${runId}"] .ri-actions button`),
  ];
  buttons().forEach(button => button.disabled = true);
  try {
    await api("POST", `/api/chat/runs/${runId}/interactions/${encodeURIComponent(requestId)}`,
      { decision, answers });
    if (card) card.key = null;
    await pollMessages();
    if (typeof pollConfigChat === "function") await pollConfigChat();
  } catch (error) {
    buttons().forEach(button => button.disabled = false);
  }
}

function submitRuntimeAnswers(runId, requestId, button) {
  const root = button.closest(".re-interaction");
  const answers = {};
  root.querySelectorAll(".ri-question").forEach(question => {
    const values = [...question.querySelectorAll("input[type=radio]:checked,input[type=checkbox]:checked")]
      .map(input => input.value);
    const other = question.querySelector(".ri-other")?.value.trim();
    if (other) values.push(other);
    answers[question.dataset.questionId] = values;
  });
  sendRuntimeInteraction(runId, requestId, "submit", answers);
}

/* 运行卡片与实时输出框头部的已用时长:按运行入队时间(created_at)起算,与运行卡片
   结束后显示的总耗时同一口径;秒位补零避免跳动时宽度抖动 */
function fmtElapsed(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}m`;
}

function runElapsedHtml(run) {
  return `<span class="rc-elapsed" data-since="${esc(run.created_at)}">${fmtElapsed(Date.now() / 1000 - run.created_at)}</span>`;
}

function tickRunElapsed() {
  const now = Date.now() / 1000;
  document.querySelectorAll(".rc-elapsed[data-since]").forEach(el => {
    el.textContent = fmtElapsed(now - Number(el.dataset.since));
  });
}
// 运行结束后卡片切为固定耗时、实时框移除,平时无匹配元素,每秒一次的扫描开销可忽略
setInterval(tickRunElapsed, 1000);

/* 运行期间的实时动态气泡(Harness 风格):把上下文/用量条、可折叠执行步骤清单、
   可折叠执行过程(思考 + 工具输入/输出配对卡片)、实时 Markdown 正文与待处理提问
   聚合成一个跟随更新的气泡;运行结束后移除,由正式发布的 Agent 消息接替展示。 */
function syncRunLiveOutput(run, card, pane, events, liveOutput, livePlan = null, liveUsage = null) {
  const existing = pane.querySelector(`.run-live-output[data-run-id="${run.id}"]`);
  // 以 card 上同步记录的最新状态为准:事件请求在途时运行可能已经结束,
  // 晚到的回调不能按调用时捕获的旧状态把刚移除的实时框重新建回来
  const live = ["queued", "running", "waiting_user"]
    .includes(card.runStatus || run.status);
  // 优先用接口全量拼接的 live_output / live_plan / live_usage:过程事件窗口只保留最近 N 行
  const text = !live ? ""
    : liveOutput != null ? String(liveOutput)
    : events.filter(e => e.kind === "text").map(e => e.content).join("");
  const asks = live ? pendingInteractions(events) : [];
  const plan = live ? extractLivePlan(events, livePlan) : null;
  const usage = live ? extractLiveUsage(events, liveUsage) : null;
  const traceItems = live ? pairRunTraceItems(events) : [];
  if (!text.trim() && !asks.length && !plan && !usage && !traceItems.length) { existing?.remove(); return; }

  card.openTraceItems ||= new Set();
  if (card.livePlanOpen === undefined) card.livePlanOpen = true;
  if (card.liveTraceOpen === undefined) card.liveTraceOpen = !text.trim();

  let bubble = existing;
  if (!bubble) {
    const color = roleColor[run.role_id] || "#888";
    bubble = document.createElement("div");
    bubble.className = "msg agent run-live-output";
    bubble.dataset.runId = run.id;
    bubble.innerHTML = `<span class="avatar" style="background:${esc(color)}">${esc((run.role_id[0] || "?").toUpperCase())}</span>
      <div class="msg-main">
        <div class="head"><span class="author" style="color:${esc(color)}">@${esc(run.role_id)}</span>
          <span class="via"><span class="rc-live-state">运行中</span> · 已用 ${runElapsedHtml(run)}</span></div>
        <div class="body markdown-body"><div class="live-usage" hidden></div><div class="live-plan" hidden></div><div class="live-trace" hidden></div><div class="live-text markdown-body" hidden></div><div class="live-ask"></div></div>
      </div>`;
    // 多个 Agent 并行时各自的输出框以角色色左描边区分归属
    bubble.querySelector(".body").style.borderLeftColor = color;
    card.el.after(bubble);
  }
  // 实时气泡就位后默认收起上方原始事件日志卡(若用户未手动展开),避免上下重复刷屏
  if (live && !card.userToggled) card.el.open = false;

  bubble.querySelector(".rc-live-state").textContent = liveStateLabel(asks, plan);

  // 1. 实时上下文窗口 & Token 用量条
  const usageEl = bubble.querySelector(".live-usage");
  if (usageEl) {
    const usageHtml = usage ? renderLiveUsageBar(usage) : "";
    usageEl.hidden = !usageHtml;
    if (usageEl.dataset.usageKey !== usageHtml) {
      usageEl.dataset.usageKey = usageHtml;
      usageEl.innerHTML = usageHtml;
    }
  }

  // 2. 可折叠执行步骤清单(plan/v1):记住用户折叠状态
  const planEl = bubble.querySelector(".live-plan");
  if (planEl) {
    const planKey = plan ? JSON.stringify(plan) : "";
    planEl.hidden = !plan;
    if (planEl.dataset.planKey !== planKey) {
      planEl.dataset.planKey = planKey;
      planEl.innerHTML = plan ? renderLivePlanBox(plan, card.livePlanOpen) : "";
      const box = planEl.querySelector(".live-plan-box");
      if (box) box.addEventListener("toggle", () => { card.livePlanOpen = box.open; });
    }
  }

  // 3. 可折叠执行过程(思考 + 工具输入/输出配对卡片):保留折叠态与滚动位置
  const traceEl = bubble.querySelector(".live-trace");
  if (traceEl) {
    const traceKey = traceItems.length
      ? JSON.stringify(traceItems.map(i => [
          i.key, i.state || "", i.title || i.preview || "",
          (i.outputText || "").length, (i.errorText || "").length,
          i.payload?.status || "", i.text?.length || 0,
        ]))
      : "";
    traceEl.hidden = !traceItems.length;
    if (traceEl.dataset.traceKey !== traceKey) {
      const prevList = traceEl.querySelector(".lt-list");
      const stickBottom = !prevList
        || prevList.scrollHeight - prevList.scrollTop - prevList.clientHeight < 36;
      const prevScrollTop = prevList ? prevList.scrollTop : 0;
      traceEl.dataset.traceKey = traceKey;
      traceEl.innerHTML = traceItems.length
        ? renderLiveTraceBox(traceItems, card.liveTraceOpen, card.openTraceItems) : "";
      const outer = traceEl.querySelector(".live-trace-box");
      if (outer) {
        outer.addEventListener("toggle", () => {
          card.liveTraceOpen = outer.open;
          if (outer.open) {
            const list = outer.querySelector(".lt-list");
            if (list) list.scrollTop = list.scrollHeight;
          }
        });
      }
      traceEl.querySelectorAll("details.lt-item[data-trace-key]").forEach(el => {
        el.addEventListener("toggle", () => {
          if (el.open) card.openTraceItems.add(el.dataset.traceKey);
          else card.openTraceItems.delete(el.dataset.traceKey);
        });
      });
      const nextList = traceEl.querySelector(".lt-list");
      if (nextList) nextList.scrollTop = stickBottom ? nextList.scrollHeight : prevScrollTop;
    }
  }

  // 4. 实时 Markdown 正文:正文未变化时不重建 DOM,保留用户的划选状态
  const textEl = bubble.querySelector(".live-text");
  const hasText = Boolean(text.trim());
  textEl.hidden = !hasText;
  if (textEl.dataset.textLen !== String(text.length) || textEl.dataset.textTail !== text.slice(-64)) {
    textEl.dataset.textLen = String(text.length);
    textEl.dataset.textTail = text.slice(-64);
    textEl.innerHTML = hasText ? fmtBody(text, true) : "";
  }
  syncMessageCopyButton(bubble, text);

  // 5. 提问表单只在待处理请求集合变化时重建:轮询刷新不能清掉用户已选/已填的回答
  const askEl = bubble.querySelector(".live-ask");
  const askKey = asks.map(a => a.payload.request_id).join(",");
  if (askEl.dataset.askKey !== askKey) {
    askEl.dataset.askKey = askKey;
    askEl.innerHTML = asks.map(a => renderLiveInteraction(run, a)).join("");
  }
}

async function renderRunEvents(run, card, pane = document.getElementById("msgs")) {
  // 静默拉取(不弹 toast,服务重启间隙下轮重试);成功才返回 true,
  // 调用方据此提交 card.key,失败时下轮按 key 未变化重试
  try {
    const r = await fetch(`/api/chat/runs/${run.id}/events`);
    if (!r.ok) return false;
    const d = await r.json();
    const outerNear = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 120;
    const body = card.el.querySelector(".rc-events");
    const innerNear = !body.childElementCount ||
      body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    const events = d.events;
    const latestEventId = events.length ? String(events[events.length - 1].id) : "";
    const newItem = latestEventId && latestEventId !== card.latestEventId;
    const openEventId = newItem ? latestEventId
      : card.openEventId === undefined ? latestEventId : card.openEventId;
    body.innerHTML = events.map(e => renderRunEvent(run, e, openEventId)).join("")
      || `<div class="re re-status">(暂无过程输出)</div>`;
    card.latestEventId = latestEventId;
    card.openEventId = openEventId;
    body.querySelectorAll(".re-fold").forEach(details => {
      details.addEventListener("toggle", () => {
        const eventId = details.dataset.eventId;
        if (details.open) {
          body.querySelectorAll(".re-fold[open]").forEach(other => {
            if (other !== details) other.open = false;
          });
          card.openEventId = eventId;
        } else if (card.openEventId === eventId) {
          card.openEventId = null;
        }
      });
    });
    syncRunLiveOutput(run, card, pane, events, d.live_output, d.live_plan, d.live_usage);
    // 内外滚动都只在原本贴底时跟随,不打断正在回看历史的读者
    if (innerNear) body.scrollTop = body.scrollHeight;
    if (outerNear) pane.scrollTop = pane.scrollHeight;
    return true;
  } catch (_) { return false; }
}

function syncRuns(runs, surface = null) {
  const pane = surface?.pane || document.getElementById("msgs");
  const cards = surface?.runCards || runCards;
  const nearBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 120;
  for (const run of runs) {
    let card = cards.get(run.id);
    if (!card) {
      // 内联定位:触发消息之后、同触发的更早卡片之后。触发消息还没加载
      // (增量未拉到,或更早历史尚未向上翻页)时先不建卡,消息就位后再挂
      let anchor = pane.querySelector(`[data-msg-id="${run.trigger_message_id}"]`);
      if (!anchor) continue;
      const el = document.createElement("details");
      el.className = "run-card";
      el.dataset.trigger = run.trigger_message_id;
      el.dataset.runId = run.id;
      el.innerHTML = `<summary></summary><div class="rc-events"></div>`;
      card = { el, key: null, summaryKey: null, userToggled: false, fetching: false,
               latestEventId: "", openEventId: undefined,
               runStatus: run.status };
      el.querySelector("summary").addEventListener("click", () => { card.userToggled = true; });
      el.addEventListener("toggle", () => {   // 展开时过程流贴底显示最新
        if (el.open) { const b = el.querySelector(".rc-events"); b.scrollTop = b.scrollHeight; }
      });
      // 更早运行的卡片连同其实时输出框一起越过,保持按 run id 排序
      while ((anchor.nextElementSibling?.classList?.contains("run-card")
              || anchor.nextElementSibling?.classList?.contains("run-live-output"))
             && Number(anchor.nextElementSibling.dataset.runId) < run.id)
        anchor = anchor.nextElementSibling;
      anchor.after(el);
      cards.set(run.id, card);
    }
    const live = ["queued", "running", "waiting_user"].includes(run.status);
    card.runStatus = run.status;
    // 运行结束在同步路径立即移除实时输出框:与本轮 appendMessages 挂上的
    // 正式消息同一渲染周期完成交接,不闪重复,也不依赖事件请求成功
    if (!live)
      pane.querySelector(`.run-live-output[data-run-id="${run.id}"]`)?.remove();
    // 卡片头部只在状态/元信息变化时重绘:事件流增量期间保留 DOM(计时与停止按钮不抖动),
    // 运行结束则不等在途请求立即切换为固定耗时并收起
    const summaryKey = `${run.status}:${run.backend_id || ""}:${run.model || ""}:${
      run.effort || ""}:${run.finished_at || ""}:${run.merged_count || 0}:${run.error || ""}`;
    if (card.summaryKey !== summaryKey) {
      card.el.querySelector("summary").innerHTML = runSummary(run);
      if (!card.userToggled) card.el.open = live;   // 运行中自动展开,结束自动收起
      card.summaryKey = summaryKey;
    }
    const key = `${run.status}:${run.events_size}:${run.merged_count || 0}`;
    if (card.key !== key && !card.fetching) {
      if (run.status === "merged") {
        // 并入的运行没有过程事件,不必请求
        card.el.querySelector(".rc-events").innerHTML = `<div class="re re-status">这条消息到达时 @${
          esc(run.role_id)} 还在处理上一轮;轮到它时,排队的几条消息合并成了一轮,过程与回复都在那一轮里。</div>`;
        card.key = key;
      } else if (run.events_size > 0 || !live) {
        card.fetching = true;
        renderRunEvents(run, card, pane).then(ok => {
          card.fetching = false;
          if (ok) card.key = key;
        });
      } else {
        card.key = key;
      }
    }
  }
  if (nearBottom) pane.scrollTop = pane.scrollHeight;
}
