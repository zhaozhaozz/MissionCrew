# MissionCrew 资源说明

MissionCrew 资源分为两个互相关联但用途不同的层级：

1. **公开资源 URL** 用于聊天 Markdown、Web 导航和 API 返回值，格式为 `/resources/<project>/<resource-type>/<id-or-path>`。
2. **Agent harness 文件入口** 位于 Runtime 获得的 `.missioncrew/` 工作区中，用于 Agent 读取文档、任务、准则和 Skill；聊天角色通过 Agent Tool 显式修改平台资源。

公开 URL 不是文件路径，也不会授予 Runtime 新的文件权限；harness 中的真实路径则只用于工具访问，不应发布到聊天消息中。

下文各类资源都有对应的 Agent Tool 动作（见 [Agent Tool API](agent-tool-api.md)）。日常使用中不需要人类在页面上逐个录入：主控可以在对话里按需创建频道、Task、文档、准则、Skill、面板和自动化脚本，并把规范 URL 贴回频道；Web 页面用于查看、审阅和人工干预。

## 公开资源 URL

### 规范

```text
/resources/<project-id>/<resource-type>/<resource-id-or-relative-path>
```

- `project-id` 只能包含字母、数字、下划线和连字符。
- URL 的每个路径段分别进行百分号编码，不能把完整文件系统路径作为一个资源标识。
- 频道和自定义面板在数据库中的 ID 是 `<project-id>:<item-id>`；公开 URL 只使用项目内短 ID。
- 面板的规范公开类型是 `dashboards`。前端可以读取旧式 `boards`、`dashboard` 和 `panels`，随后会规范化为 `dashboards`。
- 资源地址使用站点根相对 URL，因此同一条 Markdown 消息可以在 localhost、局域网地址或反向代理域名下打开。

### 资源类型

| 资源 | 规范 URL | 稳定标识 | Web 打开结果 |
| --- | --- | --- | --- |
| 频道 | `/resources/<project>/channels/<channel-id>` | 项目内频道短 ID | 对应聊天频道 |
| Task | `/resources/<project>/tasks/<task-id>` | 全局 Task ID | 直接打开时进入内置 Task 看板并展开详情；页面内点击本项目的 Task 链接在当前页弹出详情 |
| 自定义面板 | `/resources/<project>/dashboards/<board-id>` | 项目内面板短 ID | 对应自定义面板 |
| 内置任务看板 | `/resources/<project>/dashboards/tasks` | 保留标识 `tasks`（由前端路由约定；后端目前不阻止创建同名自定义面板，应避免使用该 ID） | 项目任务看板 |
| 准则 | `/resources/<project>/guidelines/<name>` | Markdown frontmatter 的 `name` | 对应准则编辑/预览页 |
| Skill | `/resources/<project>/skills/<skill-id>` | 项目 Skill ID | Skill 的 `SKILL.md` 页面 |
| Skill 内文件 | `/resources/<project>/skills/<skill-id>/<relative-path>` | Skill 目录内相对路径 | 文件树中的对应文件 |
| 项目文档 | `/resources/<project>/documents/<relative-path>` | 文档库内相对路径 | 对应版本化文档页 |
| 本地代码仓 / 文件 / 目录 | `/resources/<project>/repos/<repo-id>[/<relative-path>][?wt=<worktree>][&rev=<分支或提交>][#L<起行>[-L<止行>]]` | 项目内代码仓 ID 与仓内相对路径 | 直接打开时进入本地代码仓阅览页；在消息或页面内点击时从右侧弹出文件/目录预览侧栏，可一键跳转到正式阅览页；带 `rev` 时按指定 Git 分支/标签/提交只读预览（无需切换本地工作区）；支持通过阅览页与预览侧栏的 Remotes 弹层查看全部远程仓库，并按单个远端或全部执行 `git fetch` 拉取远程分支和提交（自动复用项目 `GITHUB` 凭据，不改动本地工作区） |
| 项目回收站 | `/resources/<project>/recycle-bin` | 项目 ID | 全部可恢复项目资源的统一列表 |
| 项目设置 | `/resources/<project>/settings[/<section>]` | 项目 ID；可选分区 `info`、`notify`、`res`、`roles`、`credentials` | 项目设置页，带分区时滚到该分区（`settings/credentials` 是凭据表单，`credential.save` / `credential.request` 的回执用它） |
| 自动化 | `/resources/<project>/automations/<automation-id>` | 项目内自动化短 ID | 对应自动化详情页 |

例如：

```markdown
[架构文档](/resources/acme-shop/documents/architecture/current.md)
[核心入口文件](/resources/acme-shop/repos/backend/src/main.py#L10-L40)
[端到端测试准则](/resources/acme-shop/guidelines/web-e2e-testing)
[任务看板](/resources/acme-shop/dashboards/tasks)
[架构讨论频道](/resources/acme-shop/channels/architecture-doc)
[项目回收站](/resources/acme-shop/recycle-bin)
[项目设置 → 凭据](/resources/acme-shop/settings/credentials)
```

## 各类资源的存储与行为

### 频道

频道及消息的事实源是平台数据库。频道保存用途、已登记的工作目录清单（`workdirs`，首项即主执行目录 `workdir`）和归档状态，最近活动时间由平台按消息表实时计算；频道 URL 打开项目聊天页并选择对应频道。名称、用途和工作目录可以在侧栏频道条目的「•••」菜单里「编辑频道」修改，角色自建 git worktree 后可通过 `channel.update`（`add_workdirs` / `workdirs` / `remove_workdirs`）登记或注销多个仓的目录；新目录从该频道下一轮执行起生效并进入上下文清单与授权目录。频道标题行的「工作区 N」弹层经 `GET /api/chat/channels/<channel-id>/workdirs` 按需只读探测各目录的分支、未提交变更与所属代码仓，可直接打开代码阅览与 Diff 侧栏；归档或删除频道前也会按需探测仍在磁盘上的 linked worktree 并给出清理提醒（平台不代删磁盘目录）。已归档频道和页面对话频道不能修改。

频道名可以用 `/` 分组：`backend/api` 在侧栏显示为可折叠的 `backend` 分组下的 `api`。只按第一个 `/` 分一层，展开/收起状态记在浏览器里；页面对话频道不参与分组。分组只影响侧栏展示，频道 id 仍只能包含字母、数字、下划线和连字符：Web 端和 CLI 新建频道时名称里的 `/` 换成连字符（`backend/api` 的 id 是 `backend-api`），主控用 `channel.create` 时自行给出 id，之后改名也不会改变 id。

归档频道默认不进入 Agent 可见范围。人类打开归档频道时仍可查看历史；Agent 向归档频道发布新消息前，平台会重新激活该频道。项目内部的 `general` 频道是保留默认频道，其资源 URL 使用短 ID `general`。

同一频道里一个角色同一时间只执行一轮。它忙碌期间又收到的触发消息（人类点名、主控派发、执行角色回报、回调触发等）各自排队；轮到它时，平台把此刻排队的全部消息合并成一轮：角色在同一轮输入里按时间顺序看到每条消息及各自的触发类型，只执行一次、只回复一次。合并后的一轮由其中一条消息的运行承接，回复挂在这条消息下并沿用它的协作链：执行角色的排队消息里有主控派发的任务时取其中最新一条，结果照常交回主控；其余情况取最新一条。其余消息的运行以 `merged` 状态结束，仍计入各自协作链的执行数；聊天页在这些消息下显示「排队时已合并」，可以跳到实际执行的那一轮，承接的运行卡片标出合并处理了几条消息。合并只发生在轮到角色执行的那一刻：之后才到达的消息继续排队，等下一轮；合并前已被停止的排队运行不会并入。停止承接的那次运行，就是停止这一轮对全部合并消息的处理。「任务结束」通知以承接运行所在的协作链为准，以 `merged` 收尾的协作链不单独通知。

排队的运行不占执行位，执行位只分给正在执行的一轮。执行位有两层上限：全局上限由 `mc serve --chat-workers`（或环境变量 `MISSIONCREW_CHAT_MAX_WORKERS`，默认 16）设定；每个角色还可以在角色编辑器里设「并发上限」（字段 `max_concurrency`），限制它同时在几个频道执行，按项目内同一角色跨频道计数，留空或 0 表示不限。角色达到上限后，其他频道点名它的消息排队等待，即使全局还有空闲执行位；其他角色不受影响。有执行位空出时，按各频道最早一条排队消息的先后派发。排队运行的过程卡片里有一条状态，说明它在等什么：本频道上一轮还没结束、角色达到并发上限，或全局执行位已满。Runtime 自行唤醒的汇报（后台命令结束、自带定时器等）由 CLI 自己发起，不受这两层上限约束。

频道级停止操作会同时结束该频道中 `queued`、`running` 和 `waiting_user` 的聊天运行，释放待处理交互，终止对应 Runtime 进程，并留下可见平台消息和审计记录。平台保留已持久化的原生 session/thread ID，后续运行可重新启动进程并尝试恢复上下文；已完成的文件写入不会回滚。即使数据库已无活动 run，重复调用停止 API 也会根据频道保存的 Runtime session 清理孤儿进程。

主要 API：

- `GET /api/chat/channels`
- `POST /api/chat/channels`
- `GET /api/chat/channels/<channel-id>/workdirs`
- `GET /api/chat/<channel-id>/messages`
- `POST /api/chat/<channel-id>/messages`
- `POST /api/chat/<channel-id>/stop`

### Task

Task 是类似 Issue 的协作入口，事实源是平台数据库。它包含标题、简介、正文、状态、标签、一个或多个 Channel 绑定，以及多条追加式状态简报。直接访问 Task URL 会打开内置任务看板并展开详情；在聊天、文档等页面里点击本项目的 Task 链接只在当前页弹出详情窗口，不切换页面（按住 Ctrl/⌘ 点击仍在新标签页打开完整看板），其他项目的 Task 链接照常跳转。聊天页频道标题行右侧的「Task N」按钮显示绑定当前频道的未完成 Task 数，点击弹出悬浮的竖条列表，列出这些未归档 Task 的状态和标题（默认只显示未完成的，可切到全部），点条目同样弹出详情；频道没有关联 Task 时不显示按钮。

Agent harness 同时提供 `.missioncrew/tasks/` Markdown 快照。Agent 使用 `task.create`、`task.update` 和 `task.brief` 修改事实源，项目主控使用 `task.delete` 删除；人类使用同一组 Web/API 字段。删除时 Task 与状态简报一起进入项目回收站，恢复后仍使用原 Task id。处理 Task 时，平台不启动独立执行引擎，而是只在一个 Channel 中发送普通消息：默认发给项目主控，带结构化提及或命中自动处理规则时发给指定角色，由既有 Channel 协作流程接管。接收频道默认是 Task 的首个绑定 Channel（没有绑定时用 `general`）；Task 详情里的「交给角色处理」可以改选项目内任一活跃 Channel，API 对应 `process` 请求的 `channel_id` 字段，选中未绑定的 Channel 时会同时把它加入 Task 的绑定。

主要 API：

- `POST /api/tasks`
- `GET /api/projects/<project-id>/tasks?scope=active|archived|all[&channel=<channel-id>]`（列表不含正文；`channel` 只取绑定该频道的 Task）
- `GET /api/tasks/<task-id>`
- `PATCH /api/tasks/<task-id>`
- `DELETE /api/tasks/<task-id>`（移入项目回收站）
- `POST /api/tasks/<task-id>/briefs`
- `POST /api/tasks/<task-id>/process`

### 面板

自定义面板的事实源是平台数据库中的 `Board`。面板包含 12 列布局及 `markdown`、`table`、`card`、`chart`、`list`、`log`、`code`、`taskboard` 等组件；组件也可以从任务、文档、审计或频道消息读取实时数据。读任务的两种组件与任务看板同一口径，只取一个数据源，用 `source` 指定（缺省内置源 `built-in`）：表格绑定 `{"from":"tasks","source":"pr-dev",...}` 列出任务行，`taskboard` 组件用 `content.source` 加 `content.label`（标签表达式）列出活跃任务卡片。任务状态药丸的颜色取任务所属数据源声明的状态颜色，内置四态与自定义状态同一规则。

内置任务看板不是可删除的 `Board` 记录，而是平台根据项目任务实时生成的特殊面板，因此使用保留地址 `/dashboards/tasks`。代码内部仍使用 `boards` 命名模型和 API，但公开 URL 统一使用面向用户的 `dashboards`。

独立任务看板页面支持搜索、多选筛选、属性分列、列内排序及列折叠；个人视图按项目、看板和数据源保存在当前浏览器，不回写共享配置。自定义表达式列和自动处理规则仍是共享配置。交互、标签匹配与只读查询参数见[任务看板筛选与分列](automation.md#任务看板筛选与分列)。

主要 API：

- `GET /api/projects/<project>/boards`
- `GET /api/projects/<project>/builtin_board/data`
- `GET /api/projects/<project>/boards/<board-id>/data`
- `GET /api/projects/<project>/task_rules/preview?query=<条件>&rule=<原条件>`
- `POST /api/projects/<project>/boards`
- `DELETE /api/projects/<project>/boards/<board-id>`
- `POST /api/projects/<project>/widget_data`

### 准则

准则分**全局准则**与**项目准则**两层，采用继承-覆盖模式，与项目文档使用同一套版本文件库：全局准则存放在 `global/guidelines/`（历史仓 `global/guideline-history.git`），项目准则存放在 `projects/<project>/guidelines/`（历史仓 `projects/<project>/guideline-history.git`）。Markdown 工作树是内容事实源；数据库与项目配置中的准则数据是为兼容现有模型和快速组装保留的索引缓存，启动和读取时会从 Markdown 重新解析刷新；启用状态不属于 Markdown 内容版本。文件头只使用与后端一致的 `name` 和 `description`：

```markdown
---
name: code-review
description: 修改业务代码或接口后进行独立审查
---

# 代码审查准则
```

所有项目默认继承全局准则：在全局编辑、新增或启停准则会实时反映到所有未覆盖的项目。项目可以在不解除继承的前提下单独停用某条全局准则（通过 `/enabled` 端点）；如果项目保存了同名准则，该条即变为项目覆盖并停止跟随全局变化，之后可随时通过 `/reset`（「恢复继承全局」）把项目覆盖版移入项目回收站并恢复跟随全局。全局准则本身不能在项目范围内直接删除。

修改和重命名都会生成 Git 版本；恢复旧版本会再写入一个新版本，不改写旧历史。已启用准则（合并全局与项目覆盖后的生效集合）会物化到 Agent harness 的 `.missioncrew/guidelines/<name>.md`。公共上下文只提供 `description`、内容版本、内部按需读取路径和 Web URL；Agent 判断相关时再读取全文。准则 URL 使用 `name`，不使用文件系统绝对路径。

主要 API：

- 项目级：`GET /api/projects/<project>/guidelines`、`GET /api/projects/<project>/guidelines/<name>`、`POST /api/projects/<project>/guidelines`、`POST /api/projects/<project>/guidelines/<name>/enabled`、`POST /api/projects/<project>/guidelines/<name>/reset`、`GET /api/projects/<project>/guidelines/<name>/history[/<revision>]`、`POST /api/projects/<project>/guidelines/<name>/compare`、`POST /api/projects/<project>/guidelines/<name>/restore`、`DELETE /api/projects/<project>/guidelines/<name>`
- 全局级：`GET /api/global/guidelines`、`GET /api/global/guidelines/<name>`、`POST /api/global/guidelines`、`POST /api/global/guidelines/<name>/enabled`、`GET /api/global/guidelines/<name>/history[/<revision>]`、`POST /api/global/guidelines/<name>/compare`、`POST /api/global/guidelines/<name>/restore`、`DELETE /api/global/guidelines/<name>`

### Skill

Skill 同样分**全局 Skill**（`global/skills/` + `global/skill-history.git`）与**项目 Skill**（`projects/<project>/skills/` + `projects/<project>/skill-history.git`）两层，采用继承-覆盖模式。每个 Skill 至少包含 `SKILL.md`，并可包含 `scripts/`、`references/`、`assets/` 等文件；同级 bare Git 仓库保存完整目录历史，包括文件的可执行权限；启用状态不属于内容版本。全局与项目层均支持 ZIP 上传、本地目录导入以及直接复制到投放目录；完整格式、继承覆盖规则、历史行为和导入边界见 [项目与全局 Skill 完整目录](skills.md)。

已启用 Skill（合并全局与项目覆盖后的生效集合）会映射到 Agent harness 的 `.missioncrew/skills/<skill-id>/`。Skill 根 URL 打开 `SKILL.md`，追加相对路径可以直接打开 Skill 内文件。该 URL 仅用于 Web 阅读；Agent 执行脚本或读取引用资料时仍使用 harness 中经过授权的真实目录。

主要 API：

- 项目级：`GET /api/projects/<project>/skills`、`GET /api/projects/<project>/skills/library`、`POST /api/projects/<project>/skills`、`POST /api/projects/<project>/skills/<skill-id>/enabled`、`POST /api/projects/<project>/skills/<skill-id>/reset`、`GET /api/projects/<project>/skills/<skill-id>/history[/<revision>]`、`GET /api/projects/<project>/skills/<skill-id>/file?path=<relative-path>&revision=<revision>`、`POST /api/projects/<project>/skills/<skill-id>/compare`、`POST /api/projects/<project>/skills/<skill-id>/restore`
- 全局级：`GET /api/global/skills`、`GET /api/global/skills/library`、`POST /api/global/skills`、`POST /api/global/skills/<skill-id>/enabled`、`GET /api/global/skills/<skill-id>/history[/<revision>]`、`GET /api/global/skills/<skill-id>/file?path=<relative-path>&revision=<revision>`、`POST /api/global/skills/<skill-id>/compare`、`POST /api/global/skills/<skill-id>/restore`、`POST /api/global/skills/import-zip`、`POST /api/global/skills/import-folder`、`POST /api/global/skills/rescan`、`DELETE /api/global/skills/<skill-id>`

### 全局设置的继承-覆盖模式

全局角色、全局准则、全局 Skill 与全局凭据环境统一采用**继承-覆盖**模式：

- **全局角色**（`/api/role-templates`）：首次检测本地 Agent CLI 时，平台按识别到的工具名自动创建地位平等的默认角色（默认模型、默认推理力度、统一描述），所有项目默认继承全局角色列表且新项目默认无主控（可在项目设置里按需指定主控）。在全局编辑、新增或删除角色会实时反映到所有仍在继承它的项目（若某项目把继承的全局角色设为主控，则不允许在全局删除或勾选「仅人工点名」）。项目内调整角色启停或拖动排序只记在本项目继承状态里，不解除配置继承；在项目里编辑并保存该角色后，它成为项目覆盖并停止跟随全局更新，可随时调用 `POST /api/roles/<role-id>/reset`（界面「恢复继承全局」）放弃项目修改、重新随全局变动。
- **全局准则与全局 Skill**：同上，全局修改实时同步到所有继承项目的工作区与上下文；项目可本地停用而不解除继承，也可按同名/同 id 覆盖后随时恢复继承全局。
- **全局凭据环境**：项目里建立同名环境时整份覆盖全局环境，删除项目环境即恢复使用全局环境。

### 项目文档

文档的事实源是项目文档工作树，独立 bare Git 仓库保存版本历史。聊天角色通过 `document.publish` Agent Tool 动作发布文件，通过 `document.rename` 移动或重命名文件；直接编辑后的执行结束快照只作为旧会话兼容。人类也可以在 Web 文档页一次选择多个文件上传：未选中文档时保存到文档库根目录，选中文档时保存到该文档所在目录；同名文件必须确认后才能覆盖，且每个文件分别形成版本。查看某个文档的最新版本时，文件预览右上角的「上传」按钮用所选本地文件替换该文档：路径保持不变，确认后作为新版本写入，旧版本仍可在版本历史中查看和恢复；所选文件与当前文档的扩展名不同时会额外提示，内容完全相同则不产生新版本；查看历史版本时不提供该按钮。单文件上限为 50 MB。

聊天输入框上传的文件和转成附件的长粘贴内容也存进文档库：路径是 `upload/<YYYY-MM>/<YYYYMMDD-HHMMSS>-<原文件名>`（服务器本地时间，同一秒同名时在扩展名前补 `-1`、`-2`），每个附件形成一个版本。消息末尾的附件清单以文档链接列出，链接文字就是文档库内路径：人点开即在文档页预览，Agent 按该路径在 `MISSIONCREW_DOCUMENTS_DIR` 下读取。附件属于项目文档，删除频道不会删除它们，需要清理时在文档页处理；早期版本存在频道目录里的附件不迁移，历史消息里的路径和图片预览照常可用。

Web 目录树由文件清单中的相对路径即时构造，不存在独立的空目录资源。比如 `a/b/c.md` 显示为 `a/b` 下的 `c.md`；空目录不会显示，也没有单独的目录创建、移动或重命名 API。侧栏文件夹菜单支持将整个目录打包为 ZIP 下载，以及将整个目录内的全部文档（连同关联的页面对话频道）移入项目回收站并形成单次 Git 删除提交。

文本文件上传后可以继续在线编辑和预览。版本历史表位于当前文档内容之前，首行明确标记最新版本；用户可按 A → B 的顺序选择任意两个纯文本版本查看 unified diff。二进制、非 UTF-8 或包含二进制控制字符的文件按原始字节保存，不会被文本转换，也不允许版本比较；文档页仍提供当前版本和历史版本下载。用户从文档页悬浮对话栏询问主控时，纯文本内容只通过角色工作区中的临时快照路径按需读取；`.xlsx` 等非文本文件不生成文本快照、行号或选区，而是把文件名、文档库相对路径和资源 URL 交给主控，由 Runtime 以 `MISSIONCREW_DOCUMENTS_DIR` 为根使用适合该格式的工具读取。

文档 URL 使用文档库内相对路径。平台发布 Agent 回复前会把已知的文档库真实路径转换成资源 URL，前端也兼容历史消息中保存的 MissionCrew 文档路径。普通业务源码绝对路径不会被自动转换成资源链接。

主要 API：

- `GET /api/projects/<project>/documents`
- `POST /api/projects/<project>/documents/upload?path=<relative-path>&overwrite=<bool>`（请求体为单个文件的原始字节）
- `GET /api/projects/<project>/documents/download/<relative-path>?revision=<revision>`
- `GET /api/projects/<project>/documents/directory/download/<relative-dir>`（打包整个目录为 ZIP 下载）
- `DELETE /api/projects/<project>/documents/directory/<relative-dir>`（将目录下全部文档与关联页面对话频道移入回收站）
- `GET /api/projects/<project>/documents/file/<relative-path>`
- `PUT /api/projects/<project>/documents/file/<relative-path>`
- `GET /api/projects/<project>/documents/history?path=<relative-path>`
- `POST /api/projects/<project>/documents/compare`（比较同一纯文本文件的两个历史 revision）

### 项目统一回收站

文档、准则、完整 Skill 包、自定义面板、Task、所有频道（包括绑定文档/准则/Skill/面板页面的对话频道，删除对应内容页时也会将其一并移入回收站）、非主控角色和项目资源引用删除后，都进入项目自己的统一回收站。物理条目保存在 `projects/<project>/recycle-bin/<item-id>/`，其中包含平台私有 manifest 和内容、会话或频道专属目录快照；这个内部目录不会加入 Runtime 的允许目录，也不会通过 API 暴露。旧版 `.skill-trash/` 中的完整 Skill 包会在服务启动时迁入统一回收站。

回收站页面是项目级单页视图，可以按资源类型筛选。每项显示原名称、稳定标识、删除时间、操作者和大小。恢复会重建资源事实源，并同步 Project 索引及准则/Skill 实时视图（频道恢复会同时还原其消息记录、运行记录与专属文件）；只有整条链完成才移除回收项。若原路径或 ID 已被新资源占用，恢复返回 `409`，现有资源和回收项都保持不变。永久删除单项和清空回收站不可撤销，Web 会先要求确认。

回收站中频道的永久删除会彻底移除该频道的消息记录、运行与事件记录、旧版存在频道目录里的上传附件、页面快照、角色工作区以及平台为该频道创建的独占内置工作目录，并回收 SQLite 空间；频道手动绑定的外部工作目录（如项目代码仓）与项目共享目录不会被删除。文档、准则与 Skill 由独立 bare Git 仓库管理版本历史，永久删除回收项只清理回收站副本，Git 历史仍保留。内置 Task 看板、项目本身、全局 Runtime 以及全局角色、全局准则、全局 Skill 本身不进入项目回收站（项目里对全局准则/Skill 的覆盖版在删除或恢复继承全局时会进入项目回收站）。

主要 API：

- `GET /api/projects/<project>/recycle-bin`
- `POST /api/projects/<project>/recycle-bin/<item-id>/restore`
- `DELETE /api/projects/<project>/recycle-bin/<item-id>`（永久删除单项）
- `DELETE /api/projects/<project>/recycle-bin`（清空）

## Runtime 可见的文件资源

每个 Channel×角色组合拥有独立的 `MISSIONCREW_WORKSPACE`，每次执行前由平台刷新。典型结构如下：

```text
.missioncrew/
├── README.md
├── project.md
├── documents/
├── tasks/
├── guidelines/
├── skills/
├── channel-history.json
├── .agent-tool-token
└── runtime/
```

| 变量 | 用途 |
| --- | --- |
| `MISSIONCREW_PROJECT_URL` | 当前项目公开资源 URL 前缀 `/resources/<project>` |
| `MISSIONCREW_DOCUMENTS_URL` | 当前项目文档 URL 前缀 |
| `MISSIONCREW_WORKSPACE` | 当前 Channel 角色的 harness 根目录 |
| `MISSIONCREW_DOCUMENTS_DIR` | 项目文档读取入口；聊天写入使用 Agent Tool |
| `MISSIONCREW_TASKS_DIR` | 项目任务 Markdown 快照；聊天写入使用 Agent Tool |
| `MISSIONCREW_GUIDELINES_DIR` | 已启用准则的 Markdown 目录 |
| `MISSIONCREW_SKILLS_DIR` | 已启用 Skill 的完整目录视图 |
| `MISSIONCREW_CHANNEL_HISTORY` | 当前角色可见的频道历史 JSON；仅聊天执行 |
| `MISSIONCREW_AGENT_TOOL_URL` | 聊天角色调用统一平台动作的 API 根地址 |
| `MISSIONCREW_AGENT_TOKEN_FILE` | 路径稳定、内容按 Run 原子轮换的 Agent Tool capability 文件 |

完整目录权限、同步和隔离边界见 [Agent harness 工作区与项目资料边界](agent-harness-workspace.md)。

## 不属于公开项目资源 URL 的内容

下列内容可能位于 MissionCrew 工作区或设置中，但没有项目资源 URL：

- `channel-history.json` 是供当前 Agent 按需读取的角色隔离历史，不是频道事实源的公开下载地址。
- `runtime/` 是诊断和最近输出目录，不应出现在最终回复或业务提交中。
- 未绑定到项目代码仓的任意本机路径属于 Runtime 本地环境，不由 `/resources/...` 暴露；已绑定的本地代码仓（及其合法 Git Worktree）可通过 `/resources/<project>/repos/<repo-id>[/<relative-path>]` 提供只读 Web 阅览与侧栏预览。
- Runtime、模型、全局设置和项目设置是系统页面，不是项目内容资源。

这一区分可以避免“允许 Agent 读取某个目录”被误解为“该目录可以通过 Web 公开访问”。

## API、聊天与 Web 的统一契约

### API

资源列表和写入结果返回 `resource_url`。该字段只用于导航，是只读派生值，不进入项目、准则或 Skill 的持久化模型。客户端把包含 `resource_url` 的项目对象回传时，后端会忽略该只读字段。

### Agent 与主控动作

项目公共上下文提供 `MISSIONCREW_PROJECT_URL`、项目内容与回收站资源格式，以及当前准则和 Skill 的 Web URL。聊天角色通过带角色令牌的 Agent Tool API 显式创建频道、保存或删除面板、准则、Skill、任务或文档、管理回收项以及发布消息；平台在同一回合返回结构化结果或错误，成功回执使用可点击 Markdown 链接。完整调用与权限契约见 [MissionCrew Agent Tool API](agent-tool-api.md)。

Agent 最终回复应使用：

```markdown
[可读标题](/resources/<project>/<resource-type>/<id-or-path>)
```

不要输出 `.missioncrew` 绝对路径、平台数据根路径或 `file://` 链接。

### Web

统一 Markdown 组件识别同源资源 URL，并交给应用路由处理。路由会恢复项目、资源类型和具体条目；文档与 Skill 内文件按路径逐段解码。用户在应用内切换频道、任务、面板、准则、Skill、文档、回收站或项目设置时，地址栏同步更新为规范资源 URL。

没有资源 URL 的页面（全局设置 `/<project>/settings`、运行状态 `/<project>/runtime-status`）只有页面地址。Markdown 里写这种地址，或写旧的项目设置地址 `/<project>/proj`，点击时同样按页面打开；第一段不是现有项目时才按文档库路径处理。

服务端对资源地址返回单页应用入口，资源是否存在由前端结合总览/API 数据验证。资源已经删除或标识无效时，前端不会尝试读取同名本地路径，而是回到对应资源类型的有效页面或显示找不到资源。

## 新增资源类型

增加新的项目内容资源时，应同时完成以下工作：

1. 在 `missioncrew/collab/resource_urls.py` 登记规范类型并提供 URL 构造函数。
2. 在资源 API 与 `/api/overview` 中返回派生的 `resource_url`，但不要把它写入持久化模型。
3. 在 Agent 公共上下文和相关平台动作回执中给出规范 Markdown 链接。
4. 在 `missioncrew/web/js/markdown.js` 中登记类型或兼容别名。
5. 在 `missioncrew/web/js/router.js` 中实现 URL 到页面状态、页面状态到规范 URL 的双向映射。
6. 验证资源链接可以点击、刷新、跨项目打开并支持浏览器前进/后退。
7. 补充 URL 编码、API `resource_url`、历史兼容和真实数据冒烟测试。

资源 URL 是公开导航契约。内部数据库表名、文件布局或 UI tab 可以重构，但已经发布到聊天历史中的规范 URL 应保持可解析。
