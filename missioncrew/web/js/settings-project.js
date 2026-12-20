/* ---------------- 项目设置(当前项目:信息 / 角色 / 频道 / 本地代码仓) ---------------- */

function projObj() { return overview.projects.find(project => project.id === currentProject); }

// 无主控时人类多选的角色各自启动，角色间能否互相点名另由项目开关决定。
function peerModeProject(project = projObj()) {
  return Boolean(project) && !project.orchestrator_role_id;
}

function projectOrchestratorOptions(project, selectedId = project.orchestrator_role_id) {
  return `<option value="" ${selectedId ? "" : "selected"}>无主控 — 所有角色都有管理权限，@ 多个角色时各自启动</option>` +
    activeProjRoles().filter(role => !role.manual_only || role.id === selectedId).map(role =>
    `<option value="${esc(role.id)}" ${role.id === selectedId ? "selected" : ""}>` +
    `@${esc(role.id)} — ${esc(role.name)} · ` +
    `${esc(role.runtime_id)}/${esc(role.model || "CLI 默认")}</option>`
  ).join("");
}

function refreshProjectOrchestratorOptions() {
  const project = projObj();
  const select = document.getElementById("pf-orchestrator");
  if (!project || !select) return;
  const selected = (select.value === "" || activeProjRoles().some(role => role.id === select.value))
    ? select.value : project.orchestrator_role_id;
  select.innerHTML = projectOrchestratorOptions(project, selected);
  const peerOptions = document.getElementById("pf-peer-options");
  if (peerOptions) peerOptions.hidden = Boolean(select.value);
}

async function renderProjSettings() {
  await ensureTraits();
  const label = `— 项目「${esc(currentProject || "无")}」`;
  document.getElementById("proj-label").textContent = label;
  document.getElementById("role-proj-label").textContent = label;
  document.getElementById("res-proj-label").textContent = label;
  const project = projObj();
  const form = document.getElementById("proj-form");
  if (!project) {
    form.innerHTML = `<div class="empty">暂无项目,点击侧栏 ＋ 新建。</div>`;
    return;
  }
  const orchestratorOptions = projectOrchestratorOptions(project);
  // 静态页面可能先于服务进程更新，旧后端会忽略它不认识的字段。
  const supportsPeerMentions = typeof project.allow_peer_mentions === "boolean";
  form.innerHTML = `
    <div class="row">
      <div><label>项目 id</label><input type="text" value="${esc(project.id)}" disabled></div>
      <div><label>名称</label><input type="text" id="pf-name" value="${esc(project.name)}"></div>
    </div>
    <label>一句话描述</label><input type="text" id="pf-desc" value="${esc(project.description)}">
    <label for="pf-orchestrator">项目主控角色（指定后由主控统一分派任务）</label>
    <select id="pf-orchestrator" onchange="document.getElementById('pf-peer-options').hidden = !!this.value">${orchestratorOptions}</select>
    <div id="pf-peer-options" ${peerModeProject(project) ? "" : "hidden"}>
      <label class="role-toggle-field">
        <span><b id="pf-peer-title">允许角色 @ 其他角色</b>
          <span id="pf-peer-hint">关闭（默认）时由你分工，角色不能互相派发任务。<br>
          开启后角色可自由协作，例如开发完成后直接 @ 评审，评审再 @ 测试。</span>
          <small>「仅人工点名」的角色不参与互相派发。回复留在频道里，不会自动唤醒发起人。</small>
          ${supportsPeerMentions ? "" : "<small>当前服务尚未加载此选项，重启服务并刷新页面后即可设置。</small>"}
        </span>
        <input type="checkbox" role="switch" class="switch" id="pf-allow-peer-mentions"
          aria-labelledby="pf-peer-title" aria-describedby="pf-peer-hint"
          ${supportsPeerMentions ? "" : "disabled"} ${project.allow_peer_mentions ? "checked" : ""}>
      </label>
    </div>
    <label>单条协作链最大 Agent 执行次数（仅作失控兜底，不限制调度层级）</label>
    <input type="number" id="pf-max-chain-runs" min="1" step="1" value="${esc(project.max_chain_runs || 100)}">
    <label>项目章程（目标、范围、业务边界；完整规范请在“准则文档”全页管理）</label>
    <textarea id="pf-charter" rows="4">${esc(project.charter)}</textarea>
    <div class="form-actions">
      <button class="action" onclick="saveProject()">保存项目信息</button>
      <button class="ghost" onclick="switchTab('guidelines')">准则文档</button>
      <button class="ghost" onclick="switchTab('skills')">Skills</button>
      <button class="danger" onclick="deleteProject('${esc(project.id)}')">删除项目</button>
    </div>`;
  renderProjectNotifySetting();
  renderRoleTable();
  renderResourceTable();
  renderProjectCredentials();
  loadDocFiles();
}

/* ---- 本地代码仓管理 ---- */
function renderResourceTable() {
  const resources = projObj()?.repos || [];
  const rows = resources.map(resource => `<tr>
    <td class="repo-kind">${repoIcon(resource)} ${repoKindLabel(resource)}</td>
    <td><b>${esc(resource.name || resource.id)}</b></td>
    <td class="muted">${esc(resource.path || "—")}</td>
    <td class="muted">${esc(resource.remote || "—")}</td>
    <td>${resource.path ? `<button class="ghost" data-id="${esc(resource.id)}" title="阅览本地文件与 Git 状态/记录"
        onclick="openRepoBrowser(this.dataset.id)">阅览</button>
      <button class="ghost" data-id="${esc(resource.id)}" title="重新探测 git 绑定与远程"
        onclick="refreshResource(this.dataset.id)">刷新</button>` : ""}
      <button class="danger" data-id="${esc(resource.id)}"
      onclick="deleteResource(this.dataset.id)">移除</button></td></tr>`).join("");
  document.getElementById("res-table").innerHTML =
    `<tr><th>类型</th><th>名称</th><th>本地路径</th><th>git 远程</th><th></th></tr>` +
    (rows || `<tr><td colspan="5" class="empty">暂无本地代码仓</td></tr>`);
}

async function addResourceFromForm() {
  const target = document.getElementById("res-target").value.trim();
  if (!target) { uiAlert("请输入本地路径或 git 地址"); return; }
  await api("POST", `/api/projects/${encodeURIComponent(currentProject)}/resources`, {
    target, name: document.getElementById("res-name").value.trim(),
  });
  fdlg.close();
  await loadOverview();
  renderResourceTable(); renderSidebar();
  toast("本地代码仓已添加", "success");
}

async function refreshResource(id) {
  const resource = await api("POST",
    `/api/projects/${encodeURIComponent(currentProject)}/resources/${encodeURIComponent(id)}/refresh`);
  await loadOverview();
  renderResourceTable(); renderSidebar();
  toast(resource.kind === "git"
    ? `已刷新:git 仓,远程 ${resource.remote || "(未配置)"}`
    : "已刷新:普通本地目录(未检测到 git 仓)", "success");
}

async function deleteResource(id) {
  if (!await uiConfirm(`将本地代码仓「${id}」移出项目？只解除关联,不会删除磁盘内容。`)) return;
  await api("DELETE",
    `/api/projects/${encodeURIComponent(currentProject)}/resources/${encodeURIComponent(id)}`);
  await loadOverview();
  renderResourceTable(); renderSidebar();
  toast("代码仓关联已移入回收站", "success");
}

async function saveProject() {
  const orchestrator = document.getElementById("pf-orchestrator").value;
  const peerMentions = document.getElementById("pf-allow-peer-mentions");
  const body = {
    id: currentProject,
    name: document.getElementById("pf-name").value.trim(),
    description: document.getElementById("pf-desc").value.trim(),
    orchestrator_role_id: orchestrator,
    allow_peer_mentions: (orchestrator || !peerMentions || peerMentions.disabled)
      ? undefined : peerMentions.checked,
    max_chain_runs: Number(document.getElementById("pf-max-chain-runs").value),
    charter: document.getElementById("pf-charter").value,
  };
  await api("POST", "/api/projects", body);
  await loadOverview(); renderProjSettings();
  toast("项目信息已保存", "success");
}

async function deleteProject(id) {
  if (!await uiConfirm(`删除项目「${id}」及其全部角色、频道与面板?消息、任务记录和归档后的文档历史会保留。`)) return;
  await api("DELETE", `/api/projects/${id}`);
  await loadOverview();
  renderProjSettings();
}
