/* ---------------- 凭据:以环境为单位,全局共享 + 项目独有(项目同名整份覆盖全局) ----------------
   一个环境是一组配套使用的变量(地址 + 用户名 + 密码,或只有一个 token),每个变量各自
   标记是否 secret。secret 变量在列表与保存响应里默认隐藏(只显示末 4 位指纹),需要核对时
   在网页点击「查看」经专用的 /secrets 端点按需读回,关闭/隐藏/保存后即从内存清除;普通
   变量的值不保密,随列表返回、直接显示可改。Agent 从工作区 credentials/<环境>/<变量>
   文件读取;Agent 缺变量时经 credential.request 登记成"待填写",人可在对话区或设置页填。
   聊天发送前检测疑似密钥,引导存进环境而不是发进聊天。 */

let globalCredentials = [];
let projectCredentials = { credentials: [], inherited: [] };
let projectCredentialsProject = null;
let chatCredentialsFetchSeq = 0;
// 网页按需点开查看的 secret 原文(仅存内存,隐藏/保存/删除/切换项目即清除)
const revealedCredentialSecrets = new Map();
// 当前编辑对话框对应的环境({ scope, projectId, name }),关闭对话框即清空
let editingEnvironmentContext = null;

const credentialApiBase = (scope, projectId = currentProject) => scope === "global"
  ? "/api/credentials"
  : `/api/projects/${encodeURIComponent(projectId)}/credentials`;
const credentialSecretsUrl = (scope, name, projectId = currentProject) =>
  `${credentialApiBase(scope, projectId)}/${encodeURIComponent(name)}/secrets`;
const CREDENTIAL_NAME_PATTERN = /^[A-Z][A-Z0-9_]{0,63}$/;

function revealedSecretKey(scope, projectId, envName, varName) {
  const effectiveProject = scope === "global" ? "" : String(projectId || "");
  return `${scope}:${effectiveProject}:${envName}:${varName}`;
}

function clearRevealedCredentialSecrets(scope = null, projectId = null, envName = null) {
  if (!scope && !envName) {
    revealedCredentialSecrets.clear();
    return;
  }
  const effectiveProject = scope === "global" ? "" : String(projectId || "");
  if (!scope) {
    for (const key of [...revealedCredentialSecrets.keys()]) {
      if (key.split(":")[2] === envName) revealedCredentialSecrets.delete(key);
    }
    return;
  }
  const prefix = envName
    ? `${scope}:${effectiveProject}:${envName}:`
    : `${scope}:${effectiveProject}:`;
  for (const key of [...revealedCredentialSecrets.keys()]) {
    if (key.startsWith(prefix)) revealedCredentialSecrets.delete(key);
  }
}

async function fetchEnvironmentSecrets(scope, envName, projectId = currentProject) {
  const url = credentialSecretsUrl(scope, envName, projectId);
  if (typeof fetch === "function") {
    const resp = await fetch(url, { cache: "no-store" });
    const text = await resp.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (_) {}
    if (!resp.ok) throw new Error(data?.detail || `读取 secret 失败 (${resp.status})`);
    return data?.secrets || {};
  }
  const data = await api("GET", url);
  return data?.secrets || {};
}

function environmentVariableChipHtml(variable, { scope = "", projectId = "", envName = "" } = {}) {
  const effectiveScope = scope || (projectId ? "project" : "global");
  const effectiveProject = effectiveScope === "global" ? "" : (projectId || currentProject || "");
  const canReveal = Boolean(variable.secret && variable.has_value && envName
    && (effectiveScope === "global" || effectiveProject));
  const cacheKey = canReveal
    ? revealedSecretKey(effectiveScope, effectiveProject, envName, variable.name) : "";
  const revealed = canReveal && revealedCredentialSecrets.has(cacheKey);
  const revealedValue = revealed ? String(revealedCredentialSecrets.get(cacheKey) ?? "") : "";
  const multiline = revealed && revealedValue.includes("\n");
  const dataAttrs = canReveal
    ? `data-scope="${esc(effectiveScope)}" data-project-id="${esc(effectiveProject)}" `
      + `data-env-name="${esc(envName)}" data-var-name="${esc(variable.name)}" `
      + `data-fingerprint="${esc(variable.fingerprint || "")}"`
    : "";
  let detail = "";
  if (!variable.has_value) {
    detail = `<span class="pill st-in_progress">待填写</span>`;
  } else if (variable.secret) {
    if (revealed) {
      detail = `${multiline
          ? `<pre class="env-var-secret-value multiline">${esc(revealedValue)}</pre>`
          : `<code class="env-var-secret-value">${esc(revealedValue)}</code>`}
        <button type="button" class="env-var-act" ${dataAttrs}
          onclick="copyRevealedCredentialSecret(this)">复制</button>
        <button type="button" class="env-var-act" ${dataAttrs}
          onclick="toggleCredentialChipSecret(this)">隐藏</button>`;
    } else {
      detail = `<span class="muted">${esc(variable.fingerprint || "已保存")}</span>`
        + (canReveal ? `<button type="button" class="env-var-act" ${dataAttrs}
            onclick="toggleCredentialChipSecret(this)">查看</button>` : "");
    }
  } else {
    detail = `<span class="env-var-value" title="${esc(variable.value)}">${esc(variable.value)}</span>`;
  }
  return `<span class="env-var-chip${variable.secret ? " secret" : ""}${revealed ? " revealed" : ""}${multiline ? " multiline" : ""}"
    title="${variable.secret ? "secret: 默认隐藏，可点击查看；出现在消息和日志里会被脱敏" : "普通变量:值不保密"}">${
    variable.secret ? "🔒 " : ""}<code>${esc(variable.name)}</code> ${detail}</span>`;
}

async function toggleCredentialChipSecret(button) {
  const { scope, projectId, envName, varName, fingerprint } = button.dataset;
  if (!envName || !varName) return;
  const key = revealedSecretKey(scope, projectId, envName, varName);
  const chip = button.closest(".env-var-chip");
  if (revealedCredentialSecrets.has(key)) {
    revealedCredentialSecrets.delete(key);
    if (chip) {
      chip.outerHTML = environmentVariableChipHtml(
        { name: varName, secret: true, has_value: true, fingerprint },
        { scope, projectId, envName });
    }
    return;
  }
  const prev = button.textContent;
  button.disabled = true;
  button.textContent = "…";
  try {
    const secrets = await fetchEnvironmentSecrets(scope, envName, projectId);
    if (!(varName in secrets)) {
      toast(`变量 ${varName} 暂无已保存的值`, "info");
      button.disabled = false;
      button.textContent = prev;
      return;
    }
    revealedCredentialSecrets.set(key, String(secrets[varName]));
    if (chip && chip.isConnected) {
      chip.outerHTML = environmentVariableChipHtml(
        { name: varName, secret: true, has_value: true, fingerprint },
        { scope, projectId, envName });
    }
  } catch (e) {
    toast(e?.message || "读取 secret 失败", "error");
    if (button.isConnected) {
      button.disabled = false;
      button.textContent = prev;
    }
  }
}

async function copyRevealedCredentialSecret(button) {
  const { scope, projectId, envName, varName } = button.dataset;
  const key = revealedSecretKey(scope, projectId, envName, varName);
  const value = revealedCredentialSecrets.get(key);
  if (value === undefined) return;
  const copied = typeof copyTextToClipboard === "function"
    ? await copyTextToClipboard(value) : false;
  toast(copied ? `${envName}.${varName} 已复制` : "复制失败，请手动选择复制",
    copied ? "success" : "error");
}

// 变量列:逐个变量列出;普通变量直接显示值,secret 默认显示末 4 位并支持点击查看/复制,没值的标待填写
function environmentStateHtml(item, { scope = "", projectId = "" } = {}) {
  const resolvedScope = scope || item.scope || (projectId ? "project" : "global");
  const resolvedProject = resolvedScope === "global" ? "" : (projectId || currentProject || "");
  const variables = (item.variables || []).map(variable =>
    environmentVariableChipHtml(variable, {
      scope: resolvedScope, projectId: resolvedProject, envName: item.name || "",
    })).join("");
  const pending = item.has_value ? "" : `<span class="pill st-in_progress" title="${esc(
    item.requested_by ? `${item.requested_by} 请求,填写后 Agent 即可读取` : "还有变量没有值")}">待填写</span> `;
  return `${pending}<span class="env-var-chips">${variables}</span>`;
}

function credentialRowsHtml(items, scope, { inherited = false } = {}) {
  return items.map(item => {
    const note = inherited && item.overridden
      ? `<span class="pill" title="本项目有同名环境,Agent 读到的是项目那个">已被项目覆盖</span>` : "";
    const actions = inherited
      ? (item.overridden ? "" : `<button class="ghost" data-name="${esc(item.name)}"
          onclick="overrideEnvironment(this.dataset.name)">在本项目覆盖</button>`)
      : `<button class="ghost" data-name="${esc(item.name)}"
          onclick="editEnvironment('${scope}', this.dataset.name)">${item.has_value ? "编辑" : "填写"}</button>
         <button class="danger" data-name="${esc(item.name)}"
          onclick="deleteCredential('${scope}', this.dataset.name)">删除</button>`;
    return `<tr><td><code>${esc(item.name)}</code> ${note}</td>
      <td class="muted">${esc(item.description || "—")}</td>
      <td>${environmentStateHtml(item, {
        scope, projectId: scope === "project" ? currentProject : "",
      })}</td><td>${actions}</td></tr>`;
  }).join("");
}

const CREDENTIAL_TABLE_HEAD = "<tr><th>环境</th><th>用途</th><th>变量</th><th></th></tr>";

async function renderGlobalCredentials() {
  const table = document.getElementById("global-credential-table");
  if (!table) return;
  try {
    globalCredentials = (await api("GET", "/api/credentials")).credentials;
  } catch (e) {
    table.innerHTML = `<tr><td class="empty">凭据读取失败</td></tr>`;
    return;
  }
  table.innerHTML = CREDENTIAL_TABLE_HEAD + (credentialRowsHtml(globalCredentials, "global")
    || `<tr><td colspan="4" class="empty">还没有全局环境</td></tr>`);
  renderGithubIdentity("global");   // 核对要访问 GitHub,不阻塞列表
}

async function renderProjectCredentials() {
  const table = document.getElementById("proj-credential-table");
  const inheritedTable = document.getElementById("proj-inherited-credential-table");
  if (!table || !currentProject) return;
  const project = currentProject;
  try {
    const data = await api("GET", credentialApiBase("project", project));
    if (project !== currentProject) return;
    if (projectCredentialsProject && projectCredentialsProject !== project)
      clearRevealedCredentialSecrets("project", projectCredentialsProject);
    projectCredentials = data;
    projectCredentialsProject = project;
  } catch (e) {
    table.innerHTML = `<tr><td class="empty">凭据读取失败</td></tr>`;
    return;
  }
  // 待填写(Agent 请求的)排在最前,打开页面先看到要处理的
  const own = [...projectCredentials.credentials].sort((a, b) => a.has_value - b.has_value);
  table.innerHTML = CREDENTIAL_TABLE_HEAD + (credentialRowsHtml(own, "project")
    || `<tr><td colspan="4" class="empty">本项目还没有自己的环境</td></tr>`);
  if (inheritedTable)
    inheritedTable.innerHTML = CREDENTIAL_TABLE_HEAD + (
      credentialRowsHtml(projectCredentials.inherited, "global", { inherited: true })
      || `<tr><td colspan="4" class="empty">没有全局环境</td></tr>`);
  renderGithubIdentity("project");
  renderChannelCredentials();
  syncInlineCredentialCards();
}

/* ---- GitHub 身份:环境 GITHUB 的 secret 变量 TOKEN(个人访问令牌)就是项目在 GitHub 上的身份 ----
   保存后平台让 Agent 与自动化脚本里的 gh、git 直接以它登录;这里显示核对结果
   (账号、令牌类型、权限、到期时间),token 本身仍走环境表单(默认隐藏,可按需查看)。 */
const GITHUB_ENVIRONMENT = "GITHUB";
const GITHUB_TOKEN_VARIABLE = "TOKEN";
const GITHUB_TOKEN_KINDS = {
  classic: "classic PAT", fine_grained: "fine-grained PAT", oauth: "OAuth 令牌",
  app_user: "GitHub App 用户令牌", app_installation: "GitHub App 安装令牌", unknown: "未知类型",
};

function githubIdentityHtml(scope, status) {
  const setButton = label => `<button class="ghost compact" type="button"
    onclick="editGithubEnvironment('${scope}')">${label}</button>`;
  if (!status.configured)
    return `<strong>GitHub 身份</strong> <span class="muted">未设置。在名为
      <code>${GITHUB_ENVIRONMENT}</code> 的环境里保存 secret 变量 <code>${GITHUB_TOKEN_VARIABLE}</code>
      (个人访问令牌,classic 或 fine-grained 均可)后,Agent 与自动化脚本里的 <code>gh</code>、<code>git</code>
      直接使用这个身份,GitHub 轮询来源也用它查询事件。</span>
      ${setButton("设置 GitHub token")}`;
  const identity = status.identity || {};
  const inherited = scope === "project" && status.scope === "global";
  const facts = [];
  if (identity.ok) {
    facts.push(`<a href="${esc(identity.url)}" target="_blank" rel="noopener">@${esc(identity.login)}</a>${
      identity.name ? ` (${esc(identity.name)})` : ""}`);
    facts.push(esc(GITHUB_TOKEN_KINDS[identity.kind] || identity.kind));
    if (identity.scopes) facts.push(`权限 ${esc(identity.scopes.join(", ") || "无")}`);
    else if (identity.kind === "fine_grained") facts.push("权限以令牌自身的仓库与权限项为准");
    if (identity.expires_at) facts.push(`到期 ${esc(identity.expires_at)}`);
    if (identity.notifications === true) facts.push("通知接口可用");
    if (identity.notifications === false) facts.push("通知接口不可用(需要带 notifications 或 repo 权限的 classic PAT)");
  }
  const state = identity.ok ? `<span class="pill st-done">已连接</span>`
    : `<span class="pill st-failed" title="${esc(identity.error || "")}">核对失败</span>
       <span class="automation-error">${esc(identity.error || "")}</span>`;
  return `<strong>GitHub 身份</strong> ${state} <span>${facts.join(" · ")}</span>
    ${inherited ? '<span class="pill">沿用全局 token</span>' : ""}
    <button class="ghost compact" type="button" onclick="renderGithubIdentity('${scope}', { refresh: true })">重新核对</button>
    ${setButton(inherited ? "在本项目单独设置" : "替换 token")}`;
}

async function renderGithubIdentity(scope, { refresh = false } = {}) {
  const box = document.getElementById(scope === "global" ? "global-github-identity" : "proj-github-identity");
  if (!box || (scope === "project" && !currentProject)) return;
  const project = currentProject;
  const base = scope === "global" ? "/api/github" : `/api/projects/${encodeURIComponent(project)}/github`;
  if (refresh) box.classList.add("loading");
  try {
    const status = await api("GET", base + (refresh ? "?refresh=true" : ""));
    if (scope === "project" && project !== currentProject) return;   // 期间已切换项目
    box.innerHTML = githubIdentityHtml(scope, status);
  } catch (e) {
    box.innerHTML = `<strong>GitHub 身份</strong> <span class="automation-error">读取失败</span>`;
  } finally {
    box.classList.remove("loading");
  }
}

/* 打开 GITHUB 环境的表单并保证里面有 TOKEN 这一行:这一层已有 GITHUB 环境就编辑它;
   没有时新建,项目里沿用全局 GITHUB 环境的其他变量(项目这个会整份覆盖全局那个)。 */
function editGithubEnvironment(scope) {
  if (credentialByName(scope, GITHUB_ENVIRONMENT)) {
    editEnvironment(scope, GITHUB_ENVIRONMENT, { ensureVariable: GITHUB_TOKEN_VARIABLE });
    return;
  }
  const inherited = scope === "project"
    ? (projectCredentials.inherited || []).find(item => item.name === GITHUB_ENVIRONMENT) : null;
  editEnvironment(scope, null, {
    template: inherited || { name: GITHUB_ENVIRONMENT, description: "GitHub 身份(个人访问令牌)" },
    ensureVariable: GITHUB_TOKEN_VARIABLE,
  });
}

function credentialByName(scope, name) {
  const items = scope === "global" ? globalCredentials : projectCredentials.credentials;
  return items.find(item => item.name === name);
}

async function deleteCredential(scope, name) {
  const inheritedNote = scope === "project"
    && (projectCredentials.inherited || []).some(item => item.name === name)
    ? "删除后本项目改用同名的全局环境。" : "删除后 Agent 读不到这个环境的变量。";
  if (!await uiConfirm(`删除环境 ${name}?${inheritedNote}`, "删除环境")) return;
  await api("DELETE", `${credentialApiBase(scope)}/${encodeURIComponent(name)}`);
  clearRevealedCredentialSecrets(scope, scope === "project" ? currentProject : "", name);
  await refreshCredentialViews();
  toast(`环境 ${name} 已删除`, "success");
}

async function refreshCredentialViews() {
  await renderGlobalCredentials();
  await renderProjectCredentials();
  await refreshChatCredentials();
}

/* ---- 环境表单:一行一个变量 ----
   secret 变量已有值时输入框留空表示保留原值,点击「查看」可按需读回当前值核对或复制;
   普通变量的值直接显示、可改。把已保存的 secret 改成普通变量必须明确带值。 */
function environmentVariableRowHtml(variable = {}) {
  const secret = variable.secret !== false;
  const kept = Boolean(variable.has_value && variable.secret);   // 服务端已有保存值的 secret
  return `<div class="env-var-row" data-kept="${kept ? "1" : ""}" data-orig-name="${esc(variable.name || "")}">
    <input type="text" class="env-var-name" value="${esc(variable.name || "")}"
      placeholder="变量名,如 TOKEN" spellcheck="false" autocomplete="off">
    ${environmentValueInputHtml(secret, false, kept)}
    <label class="env-var-secret" title="secret:默认隐藏可按需查看,出现在消息和日志里会被脱敏"><input
      type="checkbox" ${secret ? "checked" : ""} onchange="toggleEnvironmentSecret(this)"> secret</label>
    <span class="env-var-actions">
      <button class="ghost compact env-var-reveal-btn" type="button" ${secret ? "" : "hidden"}
        title="${kept ? "读回并查看当前保存的 secret" : "显示或隐藏输入内容"}"
        onclick="toggleEnvironmentRowReveal(this)">${kept ? "查看" : "显示"}</button>
      <button class="ghost compact env-var-copy-btn" type="button" hidden
        title="复制当前值" onclick="copyEnvironmentRowValue(this)">复制</button>
      <button class="ghost compact" type="button" title="切换单行 / 多行输入(PEM 私钥等)"
        onclick="toggleEnvironmentMultiline(this)">多行</button>
      <button class="ghost compact" type="button" title="删除这个变量"
        onclick="this.closest('.env-var-row').remove()">✕</button>
    </span>
  </div>`;
}

function environmentValueInputHtml(secret, multiline, kept) {
  const placeholder = !secret ? (kept ? "改为普通变量要重新填写值" : "值(不保密,直接显示)")
    : kept ? "留空 = 保留原值（点右侧「查看」可读回）" : "值(默认隐藏，可按需查看)";
  return multiline
    ? `<textarea class="env-var-value-input" rows="4" spellcheck="false" autocomplete="off"
         oninput="syncEnvironmentRowButtons(this.closest('.env-var-row'))"
         placeholder="${esc(placeholder)}"></textarea>`
    : `<input type="${secret ? "password" : "text"}" class="env-var-value-input" spellcheck="false"
         autocomplete="${secret ? "new-password" : "off"}"
         oninput="syncEnvironmentRowButtons(this.closest('.env-var-row'))"
         placeholder="${esc(placeholder)}">`;
}

function syncEnvironmentRowButtons(row) {
  if (!row) return;
  const secret = row.querySelector(".env-var-secret input").checked;
  const input = row.querySelector(".env-var-value-input");
  const revealBtn = row.querySelector(".env-var-reveal-btn");
  const copyBtn = row.querySelector(".env-var-copy-btn");
  const kept = row.dataset.kept === "1";
  const loaded = row.dataset.loadedSecret === "1";
  const isTextArea = input.tagName === "TEXTAREA";
  const visible = isTextArea || input.type === "text";
  const canToggleTextArea = !isTextArea
    || (loaded && input.value === row._loadedSecretValue)
    || !input.value.includes("\n");
  if (revealBtn) {
    revealBtn.hidden = !secret || !canToggleTextArea;
    if (secret && canToggleTextArea) {
      revealBtn.textContent = (kept && !input.value && !loaded) ? "查看"
        : visible ? "隐藏" : "显示";
    }
  }
  if (copyBtn) {
    copyBtn.hidden = !(secret && (loaded || (visible && input.value)));
  }
}

// 重画一行的值输入框(切换 secret 或单行/多行时),保留已输入的内容
function redrawEnvironmentValueInput(row, { multiline = null } = {}) {
  const current = row.querySelector(".env-var-value-input");
  const value = current.value;
  const secret = row.querySelector(".env-var-secret input").checked;
  current.outerHTML = environmentValueInputHtml(
    secret, multiline ?? current.tagName === "TEXTAREA", row.dataset.kept === "1");
  row.querySelector(".env-var-value-input").value = value;
  syncEnvironmentRowButtons(row);
}

function toggleEnvironmentSecret(checkbox) {
  redrawEnvironmentValueInput(checkbox.closest(".env-var-row"));
}

function toggleEnvironmentMultiline(button) {
  const row = button.closest(".env-var-row");
  redrawEnvironmentValueInput(
    row, { multiline: row.querySelector(".env-var-value-input").tagName !== "TEXTAREA" });
}

async function toggleEnvironmentRowReveal(button) {
  const row = button.closest(".env-var-row");
  if (!row) return;
  let input = row.querySelector(".env-var-value-input");
  const kept = row.dataset.kept === "1";
  const loaded = row.dataset.loadedSecret === "1";
  // 首次点击「查看」:从 /secrets 按需读回已保存的 secret
  if (kept && !loaded && !input.value && editingEnvironmentContext?.name) {
    const varName = row.dataset.origName || row.querySelector(".env-var-name").value.trim();
    const prev = button.textContent;
    button.disabled = true;
    button.textContent = "…";
    try {
      const secrets = await fetchEnvironmentSecrets(
        editingEnvironmentContext.scope,
        editingEnvironmentContext.name,
        editingEnvironmentContext.projectId);
      if (!(varName in secrets)) {
        toast(`变量 ${varName} 暂无已保存的值`, "info");
        return;
      }
      const val = String(secrets[varName]);
      if (val.includes("\n") && input.tagName !== "TEXTAREA") {
        redrawEnvironmentValueInput(row, { multiline: true });
        input = row.querySelector(".env-var-value-input");
      } else if (input.tagName !== "TEXTAREA") {
        input.type = "text";
      }
      input.value = val;
      row.dataset.loadedSecret = "1";
      row._loadedSecretValue = val;
    } catch (e) {
      toast(e?.message || "读取 secret 失败", "error");
    } finally {
      if (button.isConnected) {
        button.disabled = false;
        button.textContent = prev;
        syncEnvironmentRowButtons(row);
      }
    }
    return;
  }
  if (input.tagName === "TEXTAREA") {
    // 多行 secret 隐藏:若未改动过读回的原值,恢复为空密码框保留原值;无换行时切回单行密码框
    if (loaded && input.value === row._loadedSecretValue) {
      delete row.dataset.loadedSecret;
      delete row._loadedSecretValue;
      redrawEnvironmentValueInput(row, { multiline: false });
      row.querySelector(".env-var-value-input").value = "";
      syncEnvironmentRowButtons(row);
    } else if (!input.value.includes("\n")) {
      redrawEnvironmentValueInput(row, { multiline: false });
      const next = row.querySelector(".env-var-value-input");
      if (next) next.type = "password";
      syncEnvironmentRowButtons(row);
    }
    return;
  }
  const showing = input.type === "text";
  if (showing && loaded && input.value === row._loadedSecretValue) {
    delete row.dataset.loadedSecret;
    delete row._loadedSecretValue;
    input.value = "";
    input.type = "password";
  } else {
    input.type = showing ? "password" : "text";
  }
  syncEnvironmentRowButtons(row);
}

async function copyEnvironmentRowValue(button) {
  const row = button.closest(".env-var-row");
  const value = row?.querySelector(".env-var-value-input")?.value || "";
  if (!value) return;
  const key = row.querySelector(".env-var-name")?.value?.trim() || "secret";
  const copied = typeof copyTextToClipboard === "function"
    ? await copyTextToClipboard(value) : false;
  toast(copied ? `${key} 已复制` : "复制失败，请手动选择复制", copied ? "success" : "error");
}

// value 只用于预填看得见的内容:普通变量的现值,或聊天里检测到的密钥原文
function addEnvironmentVariableRow(variable = {}, value = "") {
  const box = document.getElementById("env-vars");
  box.insertAdjacentHTML("beforeend", environmentVariableRowHtml(variable));
  const row = box.lastElementChild;
  const preset = value || (variable.secret === false ? variable.value || "" : "");
  if (preset.includes("\n")) redrawEnvironmentValueInput(row, { multiline: true });
  if (preset) row.querySelector(".env-var-value-input").value = preset;
  syncEnvironmentRowButtons(row);
  return row;
}

// "在本项目覆盖"一个全局环境:沿用它的变量名和普通变量的值,secret 要重新填
// (项目这个是独立的一份,读不到全局那个的保密值)
function overrideEnvironment(name) {
  const template = (projectCredentials.inherited || []).find(item => item.name === name);
  if (!template) { uiAlert("环境不存在,请刷新后重试"); return; }
  editEnvironment("project", null, { template });
}

let environmentSaveCallback = null;

/* name 为空 = 新建。template 给新建的环境预置名字、用途和变量(覆盖全局环境、设置
   GitHub token);ensureVariable 保证表单里有这个 secret 变量并聚焦到它的值;presetSecret
   是聊天里检测到的密钥({variable, value}),预填成一个 secret 变量;onSaved 收到保存
   后的环境。 */
function editEnvironment(scope, name, { template = null, ensureVariable = "",
                                        presetSecret = null, onSaved = null } = {}) {
  const existing = name ? credentialByName(scope, name) : null;
  if (name && !existing) { uiAlert("环境不存在,请刷新后重试"); return; }
  const where = scope === "global" ? "全局环境(所有项目可用)" : `项目「${currentProject}」的环境`;
  const requested = existing && !existing.has_value && existing.requested_by
    ? `<p class="muted">${esc(existing.requested_by)} 请求了这个环境,请把标着“待填写”的变量补上。</p>` : "";
  const fixedName = existing?.name || template?.name || "";
  const githubHint = fixedName === GITHUB_ENVIRONMENT ? `<p class="muted">这个环境的 secret 变量
    <code>${GITHUB_TOKEN_VARIABLE}</code> 是 GitHub 身份:填个人访问令牌。classic(<code>ghp_…</code>)按 scope 授权,
    读写仓库勾 <code>repo</code>,要用通知接口勾 <code>notifications</code> 或 <code>repo</code>;
    fine-grained(<code>github_pat_…</code>)按仓库与权限项授权,不能用通知接口。</p>` : "";
  openFormDialog(existing ? `${existing.has_value ? "编辑" : "填写"}环境 ${existing.name}` : `新建${where}`, `
    ${requested}
    <label>名称(大写字母、数字、下划线;Agent 读取的目录名)</label>
    <input type="text" id="env-name" value="${esc(fixedName)}" ${existing ? "disabled" : ""}
      placeholder="例如 STAGING_ADMIN、SENTRY">
    <label>用途(写给 Agent 看:这组变量对应哪个系统、能做什么、权限范围)</label>
    <textarea id="env-desc" rows="2" placeholder="例如:预发环境管理后台,只读账号">${
      esc(existing?.description || template?.description || "")}</textarea>
    ${githubHint}
    <label class="label-with-action">变量 <button class="ghost compact" type="button"
      onclick="addEnvironmentVariableRow().querySelector('.env-var-name').focus()">+ 添加变量</button></label>
    <div id="env-vars" class="env-vars"></div>
    <p class="muted">勾上 secret 的变量默认隐藏(可按需点击「查看」读回核对或复制)，平台会把消息、运行日志里出现的值替换成
      <code>[credential:环境.变量]</code>;不勾的是普通变量,值不保密、直接显示,不要放密码或 token。
      Agent 经工作区 <code>credentials/${esc(fixedName || "<名称>")}/&lt;变量名&gt;</code> 文件读取。${
      scope === "project" ? "与全局环境同名时,本项目整份使用这一个。" : "项目里有同名环境时,该项目整份使用项目那个。"}</p>`,
    `<button class="action" data-scope="${scope}" data-name="${esc(existing?.name || "")}"
       onclick="saveEnvironment(this.dataset.scope, this.dataset.name || null)">保存</button>
     <button class="ghost" onclick="fdlg.close()">取消</button>`, { size: "wide" });
  editingEnvironmentContext = existing
    ? { scope, projectId: scope === "project" ? currentProject : "", name: existing.name }
    : null;
  if (typeof fdlg !== "undefined" && fdlg?.addEventListener) {
    fdlg.addEventListener("close", () => {
      editingEnvironmentContext = null;
      document.querySelectorAll("#env-vars .env-var-row").forEach(row => {
        delete row.dataset.loadedSecret;
        delete row._loadedSecretValue;
        if (row.querySelector(".env-var-secret input")?.checked) {
          const input = row.querySelector(".env-var-value-input");
          if (input) input.value = "";
        }
      });
    }, { once: true });
  }
  const variables = existing?.variables
    || (template?.variables || []).map(item => ({ ...item, has_value: false }));
  variables.forEach(variable => addEnvironmentVariableRow(variable));
  let focusRow = null;
  if (ensureVariable)
    focusRow = [...document.querySelectorAll("#env-vars .env-var-row")].find(
      row => row.querySelector(".env-var-name").value === ensureVariable)
      || addEnvironmentVariableRow({ name: ensureVariable, secret: true });
  if (presetSecret)
    focusRow = addEnvironmentVariableRow(
      { name: presetSecret.variable, secret: true }, presetSecret.value);
  if (!document.querySelector("#env-vars .env-var-row")) addEnvironmentVariableRow();
  // openFormDialog 默认聚焦第一个输入框;要人填的是这一行的值时改聚焦到它
  if (focusRow && !presetSecret)
    setTimeout(() => focusRow.querySelector(".env-var-value-input").focus(), 80);
  environmentSaveCallback = onSaved;
}

async function saveEnvironment(scope, existingName) {
  const name = existingName || document.getElementById("env-name").value.trim();
  if (!CREDENTIAL_NAME_PATTERN.test(name)) {
    uiAlert("名称只能使用大写字母、数字和下划线,以字母开头,例如 STAGING_ADMIN");
    return;
  }
  const variables = [];
  for (const row of document.querySelectorAll("#env-vars .env-var-row")) {
    const key = row.querySelector(".env-var-name").value.trim();
    const value = row.querySelector(".env-var-value-input").value;
    const secret = row.querySelector(".env-var-secret input").checked;
    if (!key && !value.trim()) continue;                // 没填的空行直接忽略
    if (!CREDENTIAL_NAME_PATTERN.test(key)) {
      uiAlert(`变量名「${key}」不合法:只能使用大写字母、数字和下划线,以字母开头,例如 USERNAME`);
      return;
    }
    if (variables.some(item => item.name === key)) { uiAlert(`变量 ${key} 重复`); return; }
    if (name === GITHUB_ENVIRONMENT && key === GITHUB_TOKEN_VARIABLE && !secret) {
      uiAlert(`${GITHUB_ENVIRONMENT} 环境的 ${GITHUB_TOKEN_VARIABLE} 是 GitHub 身份,必须是 secret`);
      return;
    }
    if (!value.trim() && row.dataset.kept !== "1") { uiAlert(`请填写变量 ${key} 的值`); return; }
    if (!value.trim() && !secret) { uiAlert(`变量 ${key} 从 secret 改为普通变量,要重新填写值`); return; }
    const unchangedLoadedSecret = secret && row.dataset.loadedSecret === "1"
      && value === row._loadedSecretValue && key === (row.dataset.origName || "");
    variables.push({
      name: key, secret,
      ...(value.trim() && !unchangedLoadedSecret ? { value } : {}),
    });
  }
  if (!variables.length) { uiAlert("环境至少要有一个变量"); return; }
  // create:新建时名字已被占用就报错,而不是把已有环境的变量整份换掉
  const saved = await api("POST", credentialApiBase(scope), {
    name, description: document.getElementById("env-desc").value.trim(), variables,
    create: !existingName,
  });
  clearRevealedCredentialSecrets(scope, scope === "project" ? currentProject : "", saved.name);
  fdlg.close();
  const callback = environmentSaveCallback;
  environmentSaveCallback = null;
  await refreshCredentialViews();
  toast(`环境 ${saved.name} 已保存,Agent 下一条命令即可读取`, "success");
  if (callback) callback(saved);
}

/* ---- 聊天发送前的密钥检测:只认格式特征明显的常见密钥,避免误拦普通文本 ---- */
// 第三项是存成环境时预填的变量名
const SECRET_PATTERNS = [
  ["GitHub token", /\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b/, "TOKEN"],
  ["GitLab token", /\bglpat-[A-Za-z0-9_-]{20,}\b/, "TOKEN"],
  ["API key", /\bsk-[A-Za-z0-9_-]{20,}/, "API_KEY"],
  ["AWS access key", /\bAKIA[0-9A-Z]{16}\b/, "ACCESS_KEY_ID"],
  ["Google API key", /\bAIza[0-9A-Za-z_-]{35}\b/, "API_KEY"],
  ["Slack token", /\bxox[abprs]-[A-Za-z0-9-]{10,}/, "TOKEN"],
  ["私钥", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/, "PRIVATE_KEY"],
];

function detectSecret(text) {
  for (const [label, pattern, variable] of SECRET_PATTERNS) {
    const match = String(text || "").match(pattern);
    if (match) return { label, value: match[0], variable };
  }
  return null;
}

// 把输入框里的密钥原文换成占位符;原文被拆进多个节点时返回 false,让人手动删
function replaceSecretInComposer(box, secret, replacement) {
  const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  let replaced = false;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeValue.includes(secret)) {
      node.nodeValue = node.nodeValue.split(secret).join(replacement);
      replaced = true;
    }
  }
  return replaced;
}

/* 消息含疑似密钥时询问:返回 true = 照常发送;false = 不发(改为存进环境或返回修改)。 */
function confirmSecretInMessage(content, box) {
  const hit = detectSecret(content);
  if (!hit) return Promise.resolve(true);
  return new Promise(resolve => {
    _udlgResolve = resolve;
    _udlgOpen("消息里像是有密钥", `<div style="white-space:pre-wrap">${esc(
      `检测到疑似 ${hit.label}。发进聊天的内容会进入消息记录和 Agent 上下文。\n` +
      "建议存进项目的环境(一组变量,这个值作为其中的 secret):Agent 从凭据文件读取,消息里只留引用。")}</div>`,
      `<button class="action" onclick="_udlgClose('store')">存为凭据</button>
       <button class="ghost" onclick="_udlgClose(true)">仍然发送</button>
       <button class="ghost" onclick="_udlgClose(false)">返回修改</button>`);
  }).then(choice => {
    if (choice !== "store") return choice === true;
    editEnvironment("project", null, {
      presetSecret: { variable: hit.variable, value: hit.value },
      onSaved: saved => {
        // 人可能在表单里改了变量名:优先找预填的那个,否则取第一个 secret 变量
        const variable = saved.variables.find(item => item.name === hit.variable)
          || saved.variables.find(item => item.secret);
        const placeholder = `[credential:${saved.name}.${variable.name}]`;
        if (!replaceSecretInComposer(box, hit.value, placeholder))
          uiAlert(`已保存到环境 ${saved.name},请手动删除输入框里的原文后再发送。`);
        else toast(`已替换为 ${placeholder},确认后再发送`, "success");
        box.focus();
      },
    });
    return false;
  });
}

/* ---- 对话区凭据:消息流原地填写卡片 + 频道顶栏凭据弹层 ----
   Agent 调 credential.request(或留有待填变量的 credential.save)时,直接在聊天消息流里
   渲染可填写卡片;同时频道顶栏提供「🔐 凭据」入口,无需离开对话即可查看、填写、修改或
   新建项目凭据并保存。所有 secret 仅走 POST /api/projects/{id}/credentials,绝不进入消息。 */
let channelCredPopChannel = null;   // 打开中的凭据弹层所属频道;null 表示关闭
let channelCredExpandedName = "";   // 弹层中当前展开内联表单的环境名
let channelCredCreateTemplate = null; // 弹层中正在新建/覆盖的环境模板(对象表示开启新建表单)
let channelCredSignature = "";

function projectCredentialsFor(projectId = currentProject) {
  if (!projectId || projectCredentialsProject !== projectId) return null;
  return projectCredentials;
}

function liveProjectCredential(projectId, name) {
  const data = projectCredentialsFor(projectId);
  return data?.credentials?.find(item => item.name === name) || null;
}

function mergeSavedProjectCredential(projectId, saved) {
  if (!projectId || !saved?.name) return;
  if (projectCredentialsProject !== projectId) {
    projectCredentials = { credentials: [saved], inherited: [] };
    projectCredentialsProject = projectId;
    return;
  }
  const list = [...(projectCredentials.credentials || [])];
  const idx = list.findIndex(item => item.name === saved.name);
  if (idx >= 0) list[idx] = saved;
  else list.push(saved);
  const inherited = (projectCredentials.inherited || []).map(item =>
    item.name === saved.name ? { ...item, overridden: true } : item);
  projectCredentials = { credentials: list, inherited };
}

async function refreshChatCredentials() {
  const project = currentProject;
  if (!project) {
    renderChannelCredentials();
    syncInlineCredentialCards();
    return;
  }
  const seq = ++chatCredentialsFetchSeq;
  try {
    const r = await fetch(credentialApiBase("project", project));
    if (!r.ok || project !== currentProject || seq !== chatCredentialsFetchSeq) return;
    const data = await r.json();
    if (!data || !Array.isArray(data.credentials)) return;
    if (projectCredentialsProject && projectCredentialsProject !== project)
      clearRevealedCredentialSecrets("project", projectCredentialsProject);
    projectCredentials = data;
    projectCredentialsProject = project;
  } catch (_) {
    return;
  }
  renderChannelCredentials();
  syncInlineCredentialCards();
}

function credentialMetadataFromReceipt(message) {
  const meta = typeof agentToolReceiptMeta === "function"
    ? agentToolReceiptMeta(message)
    : {
      roleId: String(message.context?.agent_tool?.role_id || "Agent"),
      action: String(message.context?.agent_tool?.action || ""),
    };
  const raw = message.context?.agent_tool?.credential;
  const content = String(message.content || "");
  const fallbackName = content.match(/环境 `([A-Z][A-Z0-9_]*)`/)?.[1] || "";
  const name = String(raw?.name || fallbackName || "").trim();
  const projectId = String(raw?.project_id || currentProject || "").trim();
  const variables = Array.isArray(raw?.variables)
    ? raw.variables.map(item => ({
      name: String(item.name || ""),
      secret: item.secret !== false,
      has_value: item.has_value !== undefined ? Boolean(item.has_value) : item.status === "available",
      value: item.value || "",
      fingerprint: item.fingerprint || "",
    })).filter(item => item.name)
    : [];
  const description = String(raw?.description || "").trim();
  const status = String(raw?.status || (variables.some(v => !v.has_value) ? "pending" : ""));
  return {
    projectId,
    name,
    description,
    status,
    variables,
    roleId: meta.roleId,
    action: meta.action,
    msgId: message.id,
    createdAt: message.created_at,
  };
}

function isInlineCredentialReceipt(message) {
  const meta = credentialMetadataFromReceipt(message);
  if (!meta.name) return false;
  if (meta.action === "credential.request") return true;
  if (meta.action === "credential.save") {
    if (meta.status === "pending") return true;
    const live = liveProjectCredential(meta.projectId, meta.name);
    if (live && !live.has_value) return true;
  }
  return false;
}

function inlineCredValueInputHtml(secret, multiline, kept, value = "") {
  const placeholder = !secret
    ? (kept ? "改为普通变量需重新填写值" : "输入值（普通变量，直接显示）")
    : kept ? "留空 = 保留原值（点「查看」可读回）" : "输入值（默认隐藏，可按需查看）";
  if (multiline) {
    return `<textarea class="chat-cred-val" rows="3" spellcheck="false" autocomplete="off"
      oninput="syncInlineCredRowButtons(this.closest('.chat-cred-row'))"
      placeholder="${esc(placeholder)}">${esc(secret ? "" : value)}</textarea>`;
  }
  return `<input type="${secret ? "password" : "text"}" class="chat-cred-val"
    value="${esc(secret ? "" : value)}" spellcheck="false"
    autocomplete="${secret ? "new-password" : "off"}"
    oninput="syncInlineCredRowButtons(this.closest('.chat-cred-row'))"
    placeholder="${esc(placeholder)}">`;
}

function syncInlineCredRowButtons(row) {
  if (!row) return;
  const secret = row.querySelector(".chat-cred-var-secret")?.checked;
  const input = row.querySelector(".chat-cred-val");
  const eyeBtn = row.querySelector(".chat-cred-eye");
  const copyBtn = row.querySelector(".chat-cred-copy");
  if (!input) return;
  const kept = row.dataset.kept === "1";
  const loaded = row.dataset.loadedSecret === "1";
  const isTextArea = input.tagName === "TEXTAREA";
  const visible = isTextArea || input.type === "text";
  const canToggleTextArea = !isTextArea
    || (loaded && input.value === row._loadedSecretValue)
    || !input.value.includes("\n");
  if (eyeBtn) {
    eyeBtn.hidden = !secret || !canToggleTextArea;
    if (secret && canToggleTextArea) {
      eyeBtn.textContent = (kept && !input.value && !loaded) ? "查看"
        : visible ? "隐藏" : "显示";
    }
  }
  if (copyBtn) {
    copyBtn.hidden = !(secret && (loaded || (visible && input.value)));
  }
}

function inlineCredVarRowHtml(variable = {}, { lockName = false, removable = false } = {}) {
  const secret = variable.secret !== false;
  const kept = Boolean(variable.has_value && variable.secret);
  const plainValue = !secret && variable.value ? String(variable.value) : "";
  const multiline = plainValue.includes("\n");
  const statusBadge = !variable.has_value
    ? `<span class="pill st-in_progress">待填写</span>`
    : variable.secret
      ? `<span class="muted chat-cred-fp">${esc(variable.fingerprint || "已保存")}</span>`
      : `<span class="muted chat-cred-fp">已有值</span>`;
  return `<div class="chat-cred-row" data-kept="${kept ? "1" : ""}" data-fixed-name="${lockName ? "1" : ""}" data-orig-name="${esc(variable.name || "")}">
    <div class="chat-cred-row-head">
      ${lockName
        ? `<code class="chat-cred-var-label">${esc(variable.name || "")}</code>
           <input type="hidden" class="chat-cred-var-name" value="${esc(variable.name || "")}">`
        : `<input type="text" class="chat-cred-var-name" value="${esc(variable.name || "")}"
             placeholder="变量名，如 TOKEN" spellcheck="false" autocomplete="off">`}
      ${statusBadge}
      <label class="chat-cred-secret-toggle" title="secret: 默认隐藏可按需查看，出现在消息和日志里会被脱敏">
        <input type="checkbox" class="chat-cred-var-secret" ${secret ? "checked" : ""}
          onchange="toggleInlineCredSecret(this)"> secret</label>
      ${removable ? `<button type="button" class="ghost compact chat-cred-del" title="删除这个变量"
        onclick="removeInlineCredRow(this)">✕</button>` : ""}
    </div>
    <div class="chat-cred-input-wrap">
      ${inlineCredValueInputHtml(secret, multiline, kept, plainValue)}
      ${secret ? `<button type="button" class="ghost compact chat-cred-eye" title="${kept ? "读回并查看当前保存的 secret" : "显示或隐藏输入内容"}"
        aria-label="${kept ? "读回并查看当前保存的 secret" : "显示或隐藏输入内容"}" onclick="toggleInlineCredReveal(this)">${kept ? "查看" : "显示"}</button>
        <button type="button" class="ghost compact chat-cred-copy" hidden
          title="复制当前值" onclick="copyInlineCredValue(this)">复制</button>` : ""}
      <button type="button" class="ghost compact" title="切换单行 / 多行输入（PEM 私钥等）"
        onclick="toggleInlineCredMultiline(this)">${multiline ? "单行" : "多行"}</button>
    </div>
  </div>`;
}

function markInlineCredDirty(element) {
  const host = element?.closest(".chat-cred-card, #channel-credentials-pop");
  if (host) host.dataset.dirty = "1";
}

function renderInlineCredInputWrap(row, { secret, multiline, value = "", visible = false } = {}) {
  const wrap = row.querySelector(".chat-cred-input-wrap");
  const kept = row.dataset.kept === "1";
  const loaded = row.dataset.loadedSecret === "1";
  const eyeLabel = (kept && !value && !loaded) ? "查看" : (visible || multiline ? "隐藏" : "显示");
  wrap.innerHTML = `${inlineCredValueInputHtml(secret, multiline, kept, secret ? "" : value)}
    ${secret ? `<button type="button" class="ghost compact chat-cred-eye" title="查看或隐藏 secret"
      aria-label="查看或隐藏 secret" onclick="toggleInlineCredReveal(this)">${eyeLabel}</button>
      <button type="button" class="ghost compact chat-cred-copy" ${loaded || (visible && value) ? "" : "hidden"}
        title="复制当前值" onclick="copyInlineCredValue(this)">复制</button>` : ""}
    <button type="button" class="ghost compact" title="切换单行 / 多行输入（PEM 私钥等）"
      onclick="toggleInlineCredMultiline(this)">${multiline ? "单行" : "多行"}</button>`;
  const input = wrap.querySelector(".chat-cred-val");
  input.value = value;
  if (secret && !multiline && visible) input.type = "text";
  syncInlineCredRowButtons(row);
  return input;
}

function toggleInlineCredSecret(checkbox) {
  const row = checkbox.closest(".chat-cred-row");
  if (!row) return;
  markInlineCredDirty(row);
  const current = row.querySelector(".chat-cred-val");
  renderInlineCredInputWrap(row, {
    secret: checkbox.checked,
    multiline: current.tagName === "TEXTAREA",
    value: current.value,
    visible: current.tagName === "TEXTAREA" || current.type === "text",
  });
}

async function toggleInlineCredReveal(button) {
  const row = button.closest(".chat-cred-row");
  const form = button.closest("form.chat-cred-form");
  const wrap = button.closest(".chat-cred-input-wrap");
  let input = wrap?.querySelector(".chat-cred-val");
  if (!row || !input) return;
  const kept = row.dataset.kept === "1";
  const loaded = row.dataset.loadedSecret === "1";
  if (kept && !loaded && !input.value && form?.dataset.envName) {
    const varName = row.dataset.origName || row.querySelector(".chat-cred-var-name")?.value?.trim();
    const prev = button.textContent;
    button.disabled = true;
    button.textContent = "…";
    try {
      const secrets = await fetchEnvironmentSecrets(
        "project", form.dataset.envName, form.dataset.projectId || currentProject);
      if (!(varName in secrets)) {
        toast(`变量 ${varName} 暂无已保存的值`, "info");
        if (button.isConnected) { button.disabled = false; button.textContent = prev; }
        return;
      }
      const val = String(secrets[varName]);
      row.dataset.loadedSecret = "1";
      row._loadedSecretValue = val;
      markInlineCredDirty(row);
      renderInlineCredInputWrap(row, {
        secret: true, multiline: val.includes("\n"), value: val, visible: true,
      });
    } catch (e) {
      toast(e?.message || "读取 secret 失败", "error");
      if (button.isConnected) { button.disabled = false; button.textContent = prev; }
    }
    return;
  }
  if (input.tagName === "TEXTAREA") {
    if (loaded && input.value === row._loadedSecretValue) {
      delete row.dataset.loadedSecret;
      delete row._loadedSecretValue;
      renderInlineCredInputWrap(row, { secret: true, multiline: false, value: "", visible: false });
    } else if (!input.value.includes("\n")) {
      renderInlineCredInputWrap(row, { secret: true, multiline: false, value: input.value, visible: false });
    }
    return;
  }
  const showing = input.type === "text";
  if (showing && loaded && input.value === row._loadedSecretValue) {
    delete row.dataset.loadedSecret;
    delete row._loadedSecretValue;
    renderInlineCredInputWrap(row, { secret: true, multiline: false, value: "", visible: false });
    return;
  }
  input.type = showing ? "password" : "text";
  button.textContent = showing ? "显示" : "隐藏";
  const copyBtn = wrap?.querySelector(".chat-cred-copy");
  if (copyBtn) copyBtn.hidden = showing || !input.value;
}

async function copyInlineCredValue(button) {
  const row = button.closest(".chat-cred-row");
  const value = row?.querySelector(".chat-cred-val")?.value || "";
  if (!value) return;
  const key = row.querySelector(".chat-cred-var-name")?.value?.trim() || "secret";
  const copied = typeof copyTextToClipboard === "function"
    ? await copyTextToClipboard(value) : false;
  toast(copied ? `${key} 已复制` : "复制失败，请手动选择复制", copied ? "success" : "error");
}

function toggleInlineCredMultiline(button) {
  const row = button.closest(".chat-cred-row");
  if (!row) return;
  markInlineCredDirty(row);
  const current = row.querySelector(".chat-cred-val");
  const toMultiline = current.tagName !== "TEXTAREA";
  const next = renderInlineCredInputWrap(row, {
    secret: row.querySelector(".chat-cred-var-secret").checked,
    multiline: toMultiline,
    value: current.value,
    visible: toMultiline || current.type === "text",
  });
  next.focus();
}

function addInlineCredVarRow(button) {
  const form = button.closest("form.chat-cred-form");
  const box = form?.querySelector(".chat-cred-rows");
  if (!box) return;
  markInlineCredDirty(form);
  box.insertAdjacentHTML("beforeend", inlineCredVarRowHtml({ secret: true }, { lockName: false, removable: true }));
  box.lastElementChild?.querySelector(".chat-cred-var-name")?.focus();
}

function removeInlineCredRow(button) {
  const row = button.closest(".chat-cred-row");
  const form = row?.closest("form.chat-cred-form");
  if (!row) return;
  markInlineCredDirty(form);
  row.remove();
}

function inlineCredentialFormHtml({
  projectId, name = "", description = "", variables = [],
  isNew = false, showDescription = false, surface = "message",
  cancelHandler = "", submitLabel = "保存凭据",
} = {}) {
  const rows = (variables.length ? variables : [{ name: "", secret: true, has_value: false }])
    .map(v => inlineCredVarRowHtml(v, {
      lockName: !isNew && Boolean(v.name),
      removable: isNew || variables.length > 1,
    })).join("");
  const githubHint = name === GITHUB_ENVIRONMENT
    ? `<p class="chat-cred-hint muted"><code>${GITHUB_ENVIRONMENT}/${GITHUB_TOKEN_VARIABLE}</code> 同时作为项目的 GitHub 身份，必须是 secret（classic 或 fine-grained PAT 均可）。</p>`
    : "";
  return `<form class="chat-cred-form" data-project-id="${esc(projectId)}" data-env-name="${esc(name)}"
      data-is-new="${isNew ? "1" : ""}" data-surface="${esc(surface)}"
      oninput="markInlineCredDirty(this)" onsubmit="return submitInlineCredentialForm(this, event)">
    ${isNew ? `<div class="chat-cred-meta-fields">
      <input type="text" class="chat-cred-env-name" value="${esc(name)}"
        placeholder="环境名（大写字母/数字/下划线，如 SENTRY）" spellcheck="false" autocomplete="off">
      <input type="text" class="chat-cred-env-desc" value="${esc(description)}"
        placeholder="用途说明（可选，写给 Agent 看）">
    </div>` : showDescription ? `<div class="chat-cred-meta-fields">
      <input type="text" class="chat-cred-env-desc" value="${esc(description)}"
        placeholder="用途说明（可选，写给 Agent 看）">
    </div>` : `<input type="hidden" class="chat-cred-env-desc" value="${esc(description)}">`}
    ${githubHint}
    <div class="chat-cred-rows">${rows}</div>
    <div class="chat-cred-error" role="alert" hidden></div>
    <div class="chat-cred-actions">
      <button type="submit" class="action compact chat-cred-submit">${esc(submitLabel)}</button>
      <button type="button" class="ghost compact" onclick="addInlineCredVarRow(this)">+ 添加变量</button>
      ${cancelHandler ? `<button type="button" class="ghost compact" onclick="${cancelHandler}">取消</button>` : ""}
      <span class="chat-cred-safe-note muted">仅写入项目凭据目录，不进入聊天记录</span>
    </div>
  </form>`;
}

function setInlineCredError(form, message = "") {
  const box = form?.querySelector(".chat-cred-error");
  if (!box) return;
  box.textContent = message;
  box.hidden = !message;
}

async function submitInlineCredentialForm(form, event) {
  if (event) event.preventDefault();
  setInlineCredError(form, "");
  const projectId = form.dataset.projectId || currentProject;
  const isNew = form.dataset.isNew === "1";
  const nameInput = form.querySelector(".chat-cred-env-name");
  const name = (isNew && nameInput ? nameInput.value : form.dataset.envName || "").trim();
  if (!CREDENTIAL_NAME_PATTERN.test(name)) {
    setInlineCredError(form, "环境名只能使用大写字母、数字和下划线，且以字母开头（如 SENTRY）");
    nameInput?.focus();
    return false;
  }
  const descInput = form.querySelector(".chat-cred-env-desc");
  const description = descInput ? descInput.value.trim() : "";
  const variables = [];
  for (const row of form.querySelectorAll(".chat-cred-row")) {
    const keyInput = row.querySelector(".chat-cred-var-name");
    const valInput = row.querySelector(".chat-cred-val");
    const secret = row.querySelector(".chat-cred-var-secret").checked;
    const key = (keyInput?.value || "").trim();
    const value = valInput?.value || "";
    const kept = row.dataset.kept === "1";
    if (!key && !value.trim()) continue;
    if (!CREDENTIAL_NAME_PATTERN.test(key)) {
      setInlineCredError(form, `变量名「${key}」不合法：需大写字母开头，仅含字母、数字和下划线`);
      keyInput?.focus();
      return false;
    }
    if (variables.some(item => item.name === key)) {
      setInlineCredError(form, `变量 ${key} 重复`);
      return false;
    }
    if (name === GITHUB_ENVIRONMENT && key === GITHUB_TOKEN_VARIABLE && !secret) {
      setInlineCredError(form, `${GITHUB_ENVIRONMENT} 环境的 ${GITHUB_TOKEN_VARIABLE} 是 GitHub 身份，必须是 secret`);
      return false;
    }
    if (!value.trim() && !kept) {
      setInlineCredError(form, `请填写变量 ${key} 的值`);
      valInput?.focus();
      return false;
    }
    if (!value.trim() && !secret) {
      setInlineCredError(form, `变量 ${key} 改为普通变量时需要重新填写值`);
      valInput?.focus();
      return false;
    }
    const unchangedLoadedSecret = secret && row.dataset.loadedSecret === "1"
      && value === row._loadedSecretValue && key === (row.dataset.origName || "");
    variables.push({
      name: key, secret,
      ...(value.trim() && !unchangedLoadedSecret ? { value } : {}),
    });
  }
  if (!variables.length) {
    setInlineCredError(form, "环境至少需要一个变量");
    return false;
  }
  const submitBtn = form.querySelector(".chat-cred-submit");
  const prevLabel = submitBtn?.textContent || "保存凭据";
  if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = "保存中…"; }
  try {
    const resp = await fetch(credentialApiBase("project", projectId), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, description, variables, create: isNew }),
    });
    const text = await resp.text();
    let saved = null;
    try { saved = text ? JSON.parse(text) : null; } catch (_) {}
    if (!resp.ok) {
      setInlineCredError(form, saved?.detail || `保存失败 (${resp.status})`);
      return false;
    }
    // 立刻清空表单里的 secret 原文，避免残留在 DOM
    form.querySelectorAll(".chat-cred-row").forEach(row => {
      if (row.querySelector(".chat-cred-var-secret")?.checked) {
        const input = row.querySelector(".chat-cred-val");
        if (input) input.value = "";
        delete row.dataset.loadedSecret;
        delete row._loadedSecretValue;
      }
    });
    clearRevealedCredentialSecrets("project", projectId, saved.name);
    mergeSavedProjectCredential(projectId, saved);
    const card = form.closest(".chat-cred-card");
    if (card) {
      delete card.dataset.dirty;
      delete card.dataset.editing;
      card.dataset.justSaved = "1";
    }
    if (form.dataset.surface === "popover") {
      channelCredCreateTemplate = null;
      channelCredExpandedName = "";
      const pop = document.getElementById("channel-credentials-pop");
      if (pop) delete pop.dataset.dirty;
      channelCredSignature = "";
    }
    toast(`环境 ${saved.name} 已保存，Agent 下一条命令即可读取`, "success");
    renderChannelCredentials({ force: true });
    syncInlineCredentialCards({ force: true });
    if (document.getElementById("proj-credential-table")) void renderProjectCredentials();
    void refreshChatCredentials();
  } catch (e) {
    setInlineCredError(form, `保存失败：${e?.message || "网络异常"}`);
  } finally {
    if (submitBtn && submitBtn.isConnected) {
      submitBtn.disabled = false;
      submitBtn.textContent = prevLabel;
    }
  }
  return false;
}

function buildInlineCredentialCardBody(card) {
  const meta = card._receiptMeta;
  if (!meta) return;
  const live = liveProjectCredential(meta.projectId, meta.name);
  const loaded = projectCredentialsFor(meta.projectId) !== null;
  const deleted = loaded && !live;
  const variables = live?.variables?.length ? live.variables : meta.variables;
  const description = live?.description ?? meta.description;
  const pending = live ? !live.has_value : (meta.status === "pending" || variables.some(v => !v.has_value));
  const editing = card.dataset.editing === "1";
  const showForm = editing || (!deleted && pending);
  const time = meta.createdAt ? fmtMessageTime(new Date(Number(meta.createdAt) * 1000)) : "";
  const settingsHref = meta.projectId
    ? `/resources/${encodeURIComponent(meta.projectId)}/settings/credentials` : "";
  const stateClass = deleted ? "is-deleted" : pending ? "is-pending" : "is-saved";
  card.classList.remove("is-pending", "is-saved", "is-deleted");
  card.classList.add(stateClass);

  const statusPill = deleted
    ? `<span class="pill">已删除</span>`
    : pending
      ? `<span class="pill st-in_progress">待填写</span>`
      : `<span class="pill st-done">已保存</span>`;

  const actionLabel = meta.action === "credential.save" ? "补充凭据" : "凭据请求";
  const headActions = [];
  if (!showForm) {
    headActions.push(`<button type="button" class="ghost compact"
      onclick="editInlineCredentialCard(this)">${deleted ? "重新填写" : "修改"}</button>`);
  }
  if (!pending && !deleted && meta.roleId && meta.roleId !== "Agent") {
    headActions.push(`<button type="button" class="ghost compact"
      data-role="${esc(meta.roleId)}" data-env="${esc(meta.name)}"
      onclick="fillCredentialSavedReply(this.dataset.role, this.dataset.env)">通知 @${esc(meta.roleId)} 继续</button>`);
  }
  if (settingsHref) {
    headActions.push(`<a class="chat-cred-settings-link" href="${esc(settingsHref)}"
      onclick="return openMissionCrewResourceLink(event, this.getAttribute('href'))">凭据设置</a>`);
  }

  let bodyHtml = "";
  if (showForm) {
    bodyHtml = inlineCredentialFormHtml({
      projectId: meta.projectId,
      name: meta.name,
      description,
      variables,
      isNew: deleted,
      showDescription: editing || deleted,
      surface: "message",
      cancelHandler: editing ? "cancelInlineCredentialCardEdit(this)" : "",
      submitLabel: "保存凭据",
    });
  } else if (deleted) {
    bodyHtml = `<div class="chat-cred-summary muted">环境 <code>${esc(meta.name)}</code> 已从项目删除，可点击「重新填写」再次保存。</div>`;
  } else {
    const chips = environmentStateHtml(live || {
      name: meta.name, has_value: true, variables,
    }, { scope: "project", projectId: meta.projectId });
    const savedHint = card.dataset.justSaved === "1"
      ? `<div class="chat-cred-saved-note">已保存，Agent 下一条命令即可读取。</div>` : "";
    bodyHtml = `<div class="chat-cred-summary">${chips}${savedHint}</div>`;
  }

  card.innerHTML = `
    <div class="chat-cred-head">
      <span class="chat-cred-title">${esc(actionLabel)}</span>
      <code class="chat-cred-env">${esc(meta.name)}</code>
      ${statusPill}
      <span class="via">@${esc(meta.roleId)}</span>
      ${time ? `<span class="time">${esc(time)}</span>` : ""}
      <span class="chat-cred-head-actions">${headActions.join("")}</span>
    </div>
    ${description ? `<div class="chat-cred-desc muted">${esc(description)}</div>` : ""}
    ${bodyHtml}`;
}

function appendInlineCredentialCard(message, pane, date) {
  const meta = credentialMetadataFromReceipt(message);
  if (!meta.createdAt && date) meta.createdAt = date.getTime() / 1000;
  const div = document.createElement("div");
  div.className = "msg platform chat-cred-msg";
  div.dataset.msgId = message.id;
  const avatarColor = (typeof roleColor !== "undefined" && roleColor[meta.roleId]) || "var(--accent)";
  div.innerHTML = `<span class="avatar chat-cred-avatar" style="background:${esc(avatarColor)}">🔐</span>
    <div class="msg-main"><div class="chat-cred-card"
      data-cred-project="${esc(meta.projectId)}" data-cred-name="${esc(meta.name)}"></div></div>`;
  const card = div.querySelector(".chat-cred-card");
  card._receiptMeta = meta;
  buildInlineCredentialCardBody(card);
  pane.appendChild(div);
}

function syncInlineCredentialCards({ force = false } = {}) {
  document.querySelectorAll(".chat-cred-card").forEach(card => {
    if (!card._receiptMeta) return;
    if (!force && (card.dataset.dirty === "1" || card.dataset.editing === "1"
        || (typeof document !== "undefined" && card.contains(document.activeElement)))) {
      return;
    }
    buildInlineCredentialCardBody(card);
  });
}

function editInlineCredentialCard(button) {
  const card = button.closest(".chat-cred-card");
  if (!card) return;
  card.dataset.editing = "1";
  delete card.dataset.justSaved;
  buildInlineCredentialCardBody(card);
  const firstInput = card.querySelector(".chat-cred-val:not([value]), .chat-cred-val");
  firstInput?.focus();
}

function cancelInlineCredentialCardEdit(button) {
  const card = button.closest(".chat-cred-card");
  if (!card) return;
  delete card.dataset.editing;
  delete card.dataset.dirty;
  buildInlineCredentialCardBody(card);
}

function fillCredentialSavedReply(roleId, envName) {
  const box = document.getElementById("input");
  if (!box || box.contentEditable === "false" || typeof restoreComposerPayload !== "function") return;
  const validRole = roleId && typeof createComposerMention === "function" && createComposerMention(roleId);
  const text = validRole
    ? `@${roleId} 已填写凭据环境 ${envName}，请继续。`
    : `已填写凭据环境 ${envName}，请继续。`;
  const spans = validRole ? [{ role_id: roleId, start: 0, end: Array.from(`@${roleId}`).length }] : [];
  restoreComposerPayload(text, spans, box, { focus: true });
  if (typeof saveCurrentChannelDraft === "function") saveCurrentChannelDraft();
}

/* ---- 频道顶栏「🔐 凭据」按钮与原地填写/新建弹层 ---- */
function isChannelCredentialsPopoverOpen() {
  return Boolean(channelCredPopChannel);
}

function toggleChannelCredentialsPopover(event) {
  event?.stopPropagation();
  if (!channelCredPopChannel && typeof closeChannelTasksPopover === "function")
    closeChannelTasksPopover();
  if (!channelCredPopChannel && typeof closeChannelWorkdirsPopover === "function")
    closeChannelWorkdirsPopover();
  if (channelCredPopChannel) {
    closeChannelCredentialsPopover();
    return;
  }
  channelCredPopChannel = currentChan;
  channelCredCreateTemplate = null;
  channelCredSignature = "";
  const own = projectCredentialsFor(currentProject)?.credentials || [];
  const firstPending = own.find(item => !item.has_value);
  channelCredExpandedName = firstPending ? firstPending.name : "";
  renderChannelCredentials({ force: true });
  void refreshChatCredentials();
}

function closeChannelCredentialsPopover() {
  if (!channelCredPopChannel) return;
  channelCredPopChannel = null;
  channelCredExpandedName = "";
  channelCredCreateTemplate = null;
  channelCredSignature = "";
  const pop = document.getElementById("channel-credentials-pop");
  if (pop) delete pop.dataset.dirty;
  renderChannelCredentials({ force: true });
}

function repositionChannelCredentialsPopover() {
  if (!channelCredPopChannel) return;
  const pop = document.getElementById("channel-credentials-pop");
  const button = document.getElementById("channel-credentials-btn");
  if (pop && button && !pop.hidden && typeof placeChannelTasksPopover === "function")
    placeChannelTasksPopover(pop, button);
}

function startChannelCredentialCreate(template = null) {
  channelCredCreateTemplate = template || { name: "", description: "", variables: [] };
  channelCredExpandedName = "";
  channelCredSignature = "";
  renderChannelCredentials({ force: true });
  const pop = document.getElementById("channel-credentials-pop");
  const focusEl = template?.name
    ? pop?.querySelector(".chat-cred-val")
    : pop?.querySelector(".chat-cred-env-name");
  focusEl?.focus();
}

function startChannelCredentialOverride(name) {
  const inherited = (projectCredentialsFor(currentProject)?.inherited || [])
    .find(item => item.name === name);
  if (!inherited) return;
  startChannelCredentialCreate({
    name: inherited.name,
    description: inherited.description || "",
    variables: (inherited.variables || []).map(v => ({ ...v, has_value: false })),
  });
}

function cancelChannelCredentialCreate() {
  channelCredCreateTemplate = null;
  const pop = document.getElementById("channel-credentials-pop");
  if (pop) delete pop.dataset.dirty;
  channelCredSignature = "";
  renderChannelCredentials({ force: true });
}

function toggleChannelCredentialItem(name) {
  channelCredCreateTemplate = null;
  channelCredExpandedName = channelCredExpandedName === name ? "" : name;
  const pop = document.getElementById("channel-credentials-pop");
  if (pop) delete pop.dataset.dirty;
  channelCredSignature = "";
  renderChannelCredentials({ force: true });
  if (channelCredExpandedName) {
    const targetItem = [...(pop?.querySelectorAll(".chat-cred-pop-item") || [])]
      .find(el => el.dataset.envName === name);
    targetItem?.querySelector(".chat-cred-val")?.focus();
  }
}

function openProjectCredentialsSettings(event) {
  closeChannelCredentialsPopover();
  if (!currentProject) return;
  const url = `/resources/${encodeURIComponent(currentProject)}/settings/credentials`;
  if (event && typeof openMissionCrewResourceLink === "function") {
    openMissionCrewResourceLink(event, url);
  } else if (typeof gotoProjSection === "function") {
    gotoProjSection("sec-proj-credentials");
  }
}

function renderChannelCredentials({ force = false } = {}) {
  const button = document.getElementById("channel-credentials-btn");
  const pop = document.getElementById("channel-credentials-pop");
  const hasChannel = Boolean(currentProject && currentChan && currentTab === "chat");
  const data = projectCredentialsFor(currentProject);
  const own = [...(data?.credentials || [])].sort((a, b) => Number(a.has_value) - Number(b.has_value));
  const inherited = (data?.inherited || []).filter(item => !item.overridden);
  const pendingCount = own.filter(item => !item.has_value).length;
  // 仅在存在待填写凭据时显示频道右上角按钮;全部填完后自动收起并隐藏
  if (channelCredPopChannel && (channelCredPopChannel !== currentChan
      || !hasChannel || !pendingCount || !button)) {
    channelCredPopChannel = null;
    channelCredExpandedName = "";
    channelCredCreateTemplate = null;
    if (pop) delete pop.dataset.dirty;
  }
  const opened = Boolean(channelCredPopChannel);

  if (button) {
    const hidden = !hasChannel || !pendingCount;
    if (button.hidden !== hidden) button.hidden = hidden;
    const html = `🔐 凭据 <b class="cred-pending-count">${pendingCount} 待填</b>`;
    if (button.innerHTML !== html) button.innerHTML = html;
    const title = `${pendingCount} 个待填写凭据 · 点击在对话区直接填写并保存`;
    if (button.title !== title) button.title = title;
    button.classList.toggle("active", opened);
    button.classList.toggle("has-pending", pendingCount > 0);
    if (button.getAttribute?.("aria-expanded") !== String(opened))
      button.setAttribute("aria-expanded", String(opened));
  }
  if (!pop) return;
  pop.hidden = !opened;
  if (!opened) { pop.innerHTML = ""; channelCredSignature = ""; return; }
  if (button && typeof placeChannelTasksPopover === "function")
    placeChannelTasksPopover(pop, button);
  // 正在弹层表单里输入时,后台轮询不得覆盖 DOM
  if (!force && (pop.dataset.dirty === "1"
      || (typeof document !== "undefined" && pop.contains(document.activeElement)))) {
    return;
  }
  const sig = JSON.stringify([
    currentProject, currentChan, channelCredExpandedName,
    Boolean(channelCredCreateTemplate), channelCredCreateTemplate?.name || "",
    own.map(c => [c.name, c.has_value, c.description, (c.variables || []).map(v => [v.name, v.has_value, v.fingerprint, v.value])]),
    inherited.map(c => [c.name, c.has_value]),
  ]);
  if (!force && sig === channelCredSignature) return;
  channelCredSignature = sig;

  const countText = pendingCount ? `${pendingCount} 待填 · 共 ${own.length}` : `共 ${own.length} 个`;
  const createHtml = channelCredCreateTemplate ? `<div class="chat-cred-pop-create">
      <div class="chat-cred-pop-subhead"><b>${channelCredCreateTemplate.name ? `在本项目覆盖 ${esc(channelCredCreateTemplate.name)}` : "新建项目凭据"}</b></div>
      ${inlineCredentialFormHtml({
        projectId: currentProject,
        name: channelCredCreateTemplate.name || "",
        description: channelCredCreateTemplate.description || "",
        variables: channelCredCreateTemplate.variables || [],
        isNew: true,
        showDescription: true,
        surface: "popover",
        cancelHandler: "cancelChannelCredentialCreate()",
        submitLabel: "保存凭据",
      })}
    </div>` : "";

  const ownItemsHtml = own.map(item => {
    const expanded = channelCredExpandedName === item.name;
    return `<li class="chat-cred-pop-item${!item.has_value ? " is-pending" : ""}" data-env-name="${esc(item.name)}">
      <div class="chat-cred-pop-item-head">
        <code>${esc(item.name)}</code>
        ${item.has_value ? `<span class="pill st-done">已保存</span>` : `<span class="pill st-in_progress">待填写</span>`}
        <button type="button" class="ghost compact" data-name="${esc(item.name)}"
          onclick="toggleChannelCredentialItem(this.dataset.name)">${expanded ? "收起" : (item.has_value ? "编辑" : "填写")}</button>
      </div>
      ${item.description ? `<div class="chat-cred-desc muted">${esc(item.description)}</div>` : ""}
      ${expanded ? inlineCredentialFormHtml({
        projectId: currentProject,
        name: item.name,
        description: item.description || "",
        variables: item.variables || [],
        isNew: false,
        showDescription: true,
        surface: "popover",
        cancelHandler: `toggleChannelCredentialItem('${esc(item.name)}')`,
        submitLabel: "保存凭据",
      }) : `<div class="chat-cred-pop-chips">${environmentStateHtml(item, { scope: "project", projectId: currentProject })}</div>`}
    </li>`;
  }).join("");

  const inheritedHtml = inherited.length ? `<div class="chat-cred-pop-inherited">
      <div class="chat-cred-pop-subhead muted">继承自全局（${inherited.length}）</div>
      <ul class="chat-cred-pop-list">${inherited.map(item => `<li class="chat-cred-pop-item">
        <div class="chat-cred-pop-item-head">
          <code>${esc(item.name)}</code>
          <span class="pill">全局</span>
          <button type="button" class="ghost compact" data-name="${esc(item.name)}"
            onclick="startChannelCredentialOverride(this.dataset.name)">项目覆盖</button>
        </div>
        <div class="chat-cred-pop-chips">${environmentStateHtml(item, { scope: "global", projectId: "" })}</div>
      </li>`).join("")}</ul>
    </div>` : "";

  pop.innerHTML = `
    <div class="channel-tasks-pop-head">
      <b>项目凭据</b><span class="channel-tasks-count">${esc(countText)}</span>
      <button class="ghost compact" type="button" onclick="startChannelCredentialCreate()">+ 新建</button>
      <button class="ghost compact" type="button" onclick="openProjectCredentialsSettings(event)">设置页</button>
      <button class="channel-tasks-close" type="button" aria-label="关闭"
        onclick="closeChannelCredentialsPopover()">×</button>
    </div>
    <div class="chat-cred-pop-body">
      ${createHtml}
      ${own.length
        ? `<ul class="chat-cred-pop-list">${ownItemsHtml}</ul>`
        : (!createHtml ? `<div class="empty chat-cred-empty">本项目还没有凭据，点击右上角「+ 新建」即可原地添加并保存。</div>` : "")}
      ${inheritedHtml}
    </div>`;
}
