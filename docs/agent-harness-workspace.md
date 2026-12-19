# Agent harness 工作区与项目资料边界

MissionCrew 是本地多 Agent harness：它负责装配角色、Runtime/模型、项目上下文、共享资料以及 Channel 协作。Task 是进入 Channel 协作的 Issue，而不是另一套执行流程。MissionCrew 不是业务代码仓，也不应把平台运行文件写进业务代码目录。

## 两种 `docs` / `documents` 不属于同一层

- 源码仓库的 `docs/` 是 MissionCrew 本身的开发与使用文档，随源码提交。本文件就位于这个目录。执行中的 Agent 通过工作区的 `platform-docs/` 读到其中英文版（`docs/en/`）的只读副本，入口是 `README.md` 索引。
- Agent harness 的 `.missioncrew/documents/` 是某个 MissionCrew 项目的版本化文档入口，供执行中的 Agent 读写。它位于平台数据根，不在业务源码仓内。

因此，源码仓使用 `docs/` 不代表运行时入口也应叫 `docs/`。运行时读写入口的稳定名称是 `documents/`，环境变量是 `MISSIONCREW_DOCUMENTS_DIR`；向频道或 Web 暴露的项目资源前缀是 `MISSIONCREW_PROJECT_URL`，文档入口另有便捷变量 `MISSIONCREW_DOCUMENTS_URL`。

## 工作目录与 harness 目录

每次执行同时涉及两个位置：

1. `workdir` 是实际工作目录。频道绑定代码仓时，它通常就是代码仓，Agent 在这里读代码、跑命令。同一个仓可能有多个角色和人类同时在改，所以 Prompt 要求改代码前先建自己的 git worktree（仓库有约定时按约定，否则放在 `<仓库>/.worktrees/<名字>`，仍在授权目录内），在新分支上修改、构建和提交，并在最终回复里给出 worktree 路径与分支；工作目录本身已是为该任务建的 worktree 时直接在其中工作，只读代码、不改文件的检查不需要 worktree。提交、合并回主线与清理按任务简报和项目准则执行，细节见 `manual.md` 第 3 节。
2. `MISSIONCREW_WORKSPACE` 指向平台数据根中的独立 `.missioncrew/`。这里保存 MissionCrew 提供的项目资料、任务视图、历史和运行记录，不会进入业务源码或业务 Git 提交。

聊天工作区按 `project × channel × role` 隔离并复用。不同角色不会共享同一个 `channel-history.json` 或 Agent Tool 令牌，但 `.missioncrew/documents/` 链接到同一项目文档库，所以项目文档对获准执行的角色共享。

## 文件系统访问策略

聊天执行默认使用 `full-access`（本机受信环境、效率优先）：MissionCrew 不阻止角色读写自己的 Runtime/Agent 工作目录，也不阻止访问用户全局提示词中引用的路径；Codex 使用 `dangerFullAccess`、Antigravity 关闭 `--sandbox`、Claude 不做写路径应用层拦截、Copilot 附加 `--allow-all-paths`、OpenCode 默认放行 `external_directory`。需要目录沙箱隔离时，可在启动 `mc serve` 前设置环境变量 `MISSIONCREW_FILESYSTEM=workspace-write`（或 `read-only`）。

提示词与环境变量仍会列出当前项目的仓库、`.missioncrew` 工作区、频道工作目录及各 Runtime 自有目录（`CliSpec.private_dirs`），方便 Agent 直接定位项目资料，同时确保使用 `--add-dir` / `additionalDirectories` 的 Runtime 能完整识别工作目录与工具自有目录。在 `workspace-write` 模式下，`runtime/manager.py` 的 `_prepare` 还会把系统临时目录（`/tmp` 等）并入沙箱可写根，以免隐式使用 `/tmp` 的工具链在沙箱内失败；`read-only` 不做这类追加。

任务产生的临时文件建议放在业务仓已有的任务目录（例如项目约定的 `.tmp/`、`.e2e/`）；没有项目约定时使用 `$MISSIONCREW_WORKSPACE/temp`，并在任务结束后清理。

典型目录如下：

```text
.missioncrew/
├── README.md
├── manual.md
├── project.md
├── platform-docs/          # MissionCrew 自身文档（仓库 docs/en/ 的只读副本）
├── documents/              # 项目版本化文档库入口
├── tasks/                  # 项目活跃任务的项目级共享只读 Markdown 视图
├── guidelines/             # 已启用准则的项目级共享实时视图
├── skills/                 # 已启用 Skill 的项目级共享实时视图
├── channel-history.json    # 仅聊天工作区；按角色隔离
├── .agent-tool-token       # 0600 角色令牌
└── runtime/                # Runtime 最近输出等诊断文件
```

聊天工作区之外，每个频道还有频道级共享目录，与各角色的 `.missioncrew` 同级：`page-context/<kind>/` 保存 Web 文档、准则页对话发到频道时的正文快照；`uploads/` 是早期版本保存输入框附件的目录，现在的附件存进项目文档库（见下文 `documents/`），只有旧频道里还留着它。它们不属于任何角色，目录存在时授权给该频道内所有执行角色，因此同一条页面消息无论交给主控、单个角色还是多个角色都能读取消息里给出的路径。

## 各目录的读写语义

### `documents/`

`documents/` 是指向项目文档工作树的符号链接。Agent 可以读取 Markdown 或其他项目资料；聊天角色发布或替换文件时应使用 `document.publish` Agent Tool 动作，移动或重命名文件时使用 `document.rename`，以便在当前回合得到路径、冲突和权限错误，并产生带角色身份的审计。主控可用 `document.delete` 删除文件，删除本身也会形成 Git 版本。执行结束后扫描直接编辑内容只作为旧会话兼容。该文档库的 Git 历史不属于业务代码仓，也不在工作区里；Agent 用 `document.history` 列出版本、读取旧版本内容（准则与 Skill 对应 `guideline.history` / `skill.history`）。人类从 Web 文档页上传的文本或二进制文件也进入同一工作树和版本历史，不会复制到业务源码目录。人类在聊天输入框上传或粘贴的文件存在 `upload/<YYYY-MM>/<YYYYMMDD-HHMMSS>-<原文件名>`，消息末尾的附件清单以文档链接列出，链接文字就是文档库内路径，Agent 按它在 `documents/` 下读取。

文档目录不是独立资源。`a/b/c.md` 的相对路径会在 Web 中形成 `a/b` 目录和其中的 `c.md`；发布或重命名文件时自动创建目标父目录。空目录不进入文件清单和 Git 历史，因此没有单独的目录创建、移动、重命名或删除动作。

准则和 Skill 中需要引用项目文档时，使用普通 Markdown 链接。Agent 根据任务按需读取链接目标，不需要平台维护额外的引用清单。

内部路径只用于 Runtime 工具访问，不是 Web 地址。聊天回复和 API 使用根相对资源 URL：

```text
/resources/<project-id>/documents/<文档库相对路径>
```

例如 `[架构说明](/resources/acme-shop/documents/architecture/current.md)`。该 URL 可点击、刷新和复制，不包含平台数据目录；Web 会把它解析为对应项目的文档页。平台发布 Agent 回复前还会把误输出的文档库真实路径规范化为资源 URL，前端则兼容已经保存的历史路径链接。

## 统一资源 URL

频道、任务、面板、准则、Skill 和文档使用同一组项目级资源 URL。聊天 Markdown、平台动作回执和 API 的 `resource_url` 都使用这些地址；点击、刷新、复制以及浏览器前进/后退会恢复对应项目和条目。完整的资源生命周期、API、Agent 与 Web 契约见 [MissionCrew 资源说明](resources.md)。

| 资源 | URL |
| --- | --- |
| 频道 | `/resources/<project>/channels/<channel-id>` |
| Task | `/resources/<project>/tasks/<task-id>` |
| 自定义面板 | `/resources/<project>/dashboards/<board-id>` |
| 内置任务看板 | `/resources/<project>/dashboards/tasks` |
| 准则 | `/resources/<project>/guidelines/<name>` |
| Skill / Skill 内文件 | `/resources/<project>/skills/<skill-id>[/<relative-path>]` |
| 项目文档 | `/resources/<project>/documents/<relative-path>` |
| 项目回收站 | `/resources/<project>/recycle-bin` |
| 项目设置（可带分区，如凭据表单 `settings/credentials`） | `/resources/<project>/settings[/<section>]` |

`channel-id` 和 `board-id` 使用项目内短 ID，URL 不暴露数据库使用的 `<project>:<id>` 命名空间。`dashboards` 是面板的公开资源类型；Web 读取旧式 `boards`、`dashboard` 或 `panels` 地址时会规范化为它。真实目录只用于 Runtime 工具调用，不能用来替代这些 Web URL。

### `platform-docs/`

`platform-docs/` 链接到数据目录里的 `platform-docs/`，内容是源码仓英文文档 `docs/en/*.md` 的副本，所有项目、所有角色共用。平台每次装配工作区时与源码比对，内容不同才重写，多出的文件删除，所以 Agent 对它的修改会在下一次装配时被还原。`README.md` 是索引，逐篇说明文档内容和适用场景；`manual.md` 只写 Agent 的行为规则，平台机制的完整说明都在这里，Agent 按需检索。

### `credentials/`

人保存给 Agent 的凭据以**环境**为单位：一个环境是一组配套使用的变量（地址 + 用户名 + 密码，或只有一个 token），每个变量单独标记是否 secret。`credentials/` 链接到项目级凭据目录 `projects/<project>/runtime-context/credentials/`（目录权限 0700），每个环境是其中一个子目录（0700），每个有值的变量一个文件（0600），文件名就是变量名，如 `credentials/STAGING_ADMIN/PASSWORD`、`credentials/SENTRY/TOKEN`。文件内容是值本身：单行值不带结尾换行，多行值（如 PEM 私钥）保留结尾换行。`index.json` 列出每个环境的名字、用途、作用域（`global` / `project`）和变量表（`variables`：每个变量的 `name`、`secret`、`available`），不含保密值。

项目可用的环境是全局环境加本项目环境，同名时项目的**整份**覆盖全局的：不逐变量合并，全局那个里有而项目这个里没有的变量在该项目读不到。人（在全局设置或项目设置里）或 Agent（经 `credential.save` / `credential.request` 在本项目里）保存、修改、删除环境后，平台立即重写受影响项目的目录（全局环境影响所有项目），长驻会话的下一条命令就能读到新值。

两种变量的区别只在保密方式：

| | secret 变量 | 普通变量 |
| --- | --- | --- |
| 值存在哪 | 凭据表的值列，与元数据分开 | 元数据里 |
| 页面与接口 | 列表与保存接口不返回原文，默认只显示末 4 位；网页可按需点击「查看」经专用 `/secrets` 端点读回（`no-store` + 审计） | 直接显示、可修改 |
| `index.json` | 只有 `name`、`secret`、`available` | 另带 `value` |
| 落库文本脱敏 | 替换成 `[credential:<环境>.<变量>]` | 不替换 |

人保存环境时提交的是完整的变量列表，每个变量都要有值；把已保存的 secret 改成普通变量必须重新填值，否则等于把保密值显示出来。普通变量的值最长 4 KB，secret 的值最长 64 KB，一个环境最多 50 个变量。

Agent 只在需要的那条命令里内联读取 secret 变量（如 `NPM_TOKEN="$(cat "$MISSIONCREW_CREDENTIALS_DIR/NPM/TOKEN")" npm publish`），不打印，也不复制进其他文件或消息。Agent 自己已知的值（包括 secret 变量，如刚生成的 token/密钥、需要补填的待填变量或需轮换的已有 secret）可以直接调用 `credential.save` 写入或更新到本项目环境，未提及的原有变量保持不动；缺少且未知的变量则调用 `credential.request` 登记一个环境或给已有环境补变量，请人填写，不在聊天里索要（登记时已知的普通变量或 secret 也可以直接带上 `value` 立即生效）。人既可以在项目设置页填写，也可以直接在对话区域填写并保存：`credential.request`（以及留有待填变量的 `credential.save`）会在聊天消息流里直接展示可填写的凭据卡片，项目存在待填凭据时频道标题行右上角也会显示「凭据」提示入口供原地填写并保存，全部填写完成后自动隐藏；提交的值仍直接写入项目凭据接口而不进入聊天消息。还没有值的变量在 `index.json` 里以 `available: false` 标出，所有变量都没有值的环境不出现在目录里。secret 的值从不进入 Prompt、Agent Tool 结果、频道回执或常规 Web 列表/总览/保存接口，仅在网页按需点击「查看」时经专用的 `/api/credentials/<环境>/secrets` 或 `/api/projects/<项目>/credentials/<环境>/secrets` 端点返回给人类（带 `Cache-Control: no-store` 与 `credential_secrets_viewed` 审计）。消息、运行过程日志、自动化运行输出、Agent Tool 参数和 publish-file 发布的文本文件在落库前，平台会把其中出现的 secret 原文（以及它的 URL 编码形式）替换成 `[credential:<环境>.<变量>]`（通过 `credential.save` / `credential.request` 写入的新 secret 还会对当前运行已记录的过程事件补做一次脱敏）；短于 8 个字符的值不做替换，以免误伤正文。这只是防止无意泄漏的兜底：被拆开或重新编码过的值认不出来，它也不是针对恶意本地进程的隔离。

**从旧版升级**：旧版的一份凭据是单个保密值，文件是 `credentials/<名称>`。服务启动时自动迁成环境：凭据 `NAME` 变成同名环境，原来的值放进 secret 变量 `VALUE`（读取路径从 `credentials/NAME` 变成 `credentials/NAME/VALUE`），名字、作用域、用途和待填写状态都不变；`GITHUB_TOKEN` 例外，它变成下面说的 `GITHUB` 环境的 `TOKEN`。迁移后可以在页面上把相关的几个环境重新整理成一个。自动化脚本里写死的旧路径需要按新路径修改。

### GitHub 身份（`GITHUB` 环境的 `TOKEN`）

环境 `GITHUB` 的 secret 变量 `TOKEN` 是项目在 GitHub 上的身份：值是个人访问令牌（PAT），classic（`ghp_…`）与 fine-grained（`github_pat_…`）都可以。它与其他环境一样分全局与项目两层，项目的 `GITHUB` 环境整份覆盖全局的——项目自己有 `GITHUB` 环境而里面没有 `TOKEN` 时，这个项目就没有 GitHub 身份，不会回落到全局的 token。`TOKEN` 必须是 secret，保存成普通变量会被拒绝；`GITHUB` 环境里可以另放其他变量，平台不使用它们。保存后 Agent 和自动化脚本里的 `gh`、`git` 直接以这个身份工作，不用传 token，效果等同在本机执行过 `gh auth login` 和 `gh auth setup-git`：

- **gh**：平台在 `projects/<project>/runtime-context/github-cli/` 生成 gh 配置（`hosts.yml`，目录权限 0700、文件 0600），并注入 `GH_CONFIG_DIR` 指向它。宿主环境里已有的 `GH_TOKEN`、`GITHUB_TOKEN` 环境变量会被置空，因为 gh 优先使用它们，不置空就会盖过项目身份。
- **git**：平台经 `GIT_CONFIG_COUNT`、`GIT_CONFIG_KEY_<n>`、`GIT_CONFIG_VALUE_<n>` 给 `https://github.com` 与 `https://gist.github.com` 配一个 credential helper，git 需要凭据时由它读取 `credentials/GITHUB/TOKEN`；同时清掉这两个主机上宿主已有的 helper，所以不会落回启动服务的用户的账号。这只影响 HTTPS 远端，不改任何仓库或用户的 git 配置文件；SSH 远端（`git@github.com:…`）仍然使用本机的 SSH 密钥。

gh 配置和 helper 都在每次调用时读文件，替换 token 后长驻会话的下一条命令就用新值。这几个环境变量在 Runtime 进程启动时注入：第一次保存 token 之前已经启动的长驻会话里没有它们，这类会话可以内联读取文件（`GH_TOKEN="$(cat "$MISSIONCREW_CREDENTIALS_DIR/GITHUB/TOKEN")" gh pr list`），之后启动的会话自动生效。没有这个变量时平台什么都不注入，`gh` 与 git 沿用启动 MissionCrew 的用户自己的登录状态。

设置页凭据区顶部的「GitHub 身份」一行显示核对结果：平台用 token 调用 GitHub 的 `GET /user`，列出账号、令牌类型、权限（classic PAT 的 scope；fine-grained PAT 的权限项无法从接口查到）、到期时间，以及通知接口是否可用。结果在服务进程内缓存 10 分钟，点「重新核对」立即重查。`GET /api/github`（全局那份）与 `GET /api/projects/<project>/github`（项目生效的那份）返回同样的内容，不含 token。

两类 PAT 的差别：

| | classic PAT | fine-grained PAT |
| --- | --- | --- |
| 授权方式 | 按 scope，对账号能访问的所有仓库生效 | 按选定的仓库和权限项 |
| 读写代码、Issue、PR | `repo`（只操作公开仓时可用 `public_repo`） | Contents、Issues、Pull requests 等权限项按需设为读写 |
| 通知接口（`/notifications`） | 可用，需要 `notifications` 或 `repo` | 不可用 |
| 仓库事件接口（`/repos/<owner>/<repo>/events`） | 可用 | 可用，需要 Metadata 读权限（选了仓库就自带） |

平台还用这个 token 定时查询 GitHub 的仓库事件与账号通知，把新事件交给订阅的自动化脚本，见 [定时自动化与任务自动处理](automation.md) 的「GitHub 轮询来源」。

### `tasks/`

`tasks/` 指向项目级共享只读视图（`projects/<project>/runtime-context/tasks/`），只存放平台生成的活跃 Task 快照，不是协作草稿或报告目录。快照只读；Agent 创建、编辑、追加简报或删除 Task 时必须显式调用 Agent Tool，文件修改不会同步回 Task。Task 包含 `title`、`summary`、正文、`labels`（状态是 `status: 文本` 标签）和可选 `channel_ids`；属于自定义数据源的任务在快照里另有 `source`；带了 `external_id`、`url`（原始条目链接）或 `meta` 的任务（同步来的，或创建时写了这些字段的）快照里也有对应字段。快照在每次装配工作区时增量同步，调用 `task.*` 动作或 Web API 修改单个 Task 成功后也会立即增量刷新对应文件。聊天角色新建 Task 使用 `task.create`，修改 Task 使用带 `snapshot_updated_at` 的 `task.update`；工具会立即报告版本冲突。追加状态简报使用 `task.brief`；项目主控删除 Task 使用 `task.delete`，Task 与简报会进入项目回收站。快照 frontmatter 中的 `status_briefs` 是只读历史。协作草稿和报告应通过 `document.publish` 放到文档库下合适的目录。

状态是自由文本，内置看板默认用 `待处理`、`处理中`、`已阻塞`、`已完成`，人类、Agent 和脚本都可以直接修改。Agent Tool 使用 `snapshot_updated_at` 避免旧版本覆盖较新的内容，冲突时错误里带回当前任务。Channel 绑定可选；“处理 Task”就是在一个 Channel 中发一条派发消息：默认是首个绑定的 Channel，没有绑定时用项目的 `general` 频道，人类派发时可以改选其他频道。

### `guidelines/` 与 `skills/`

`guidelines/` 指向项目级共享实时视图，保存所有已启用准则（合并全局准则与项目覆盖后的生效集合）的完整 Markdown，frontmatter 使用 `name` 和 `description`。全局准则位于 `global/guidelines/`（历史仓 `global/guideline-history.git`），项目准则位于 `projects/<project>/guidelines/`（历史仓 `projects/<project>/guideline-history.git`）；保存、恢复、启停或删除时，平台先更新事实源和索引，再以原子文件替换刷新受影响项目的实时视图（全局改动刷新全部项目），最后才返回成功。所有 Channel 角色工作区都链接到同一视图，所以同一 Agent 回合在 `guideline.save` 返回后重新读取即可得到新版，不需要等待下一次装配；删除或停用也会立即从视图消失；停用的准则不在视图里，主控用 `guideline.list` 读取（Skill 同理用 `skill.list`）。公共上下文只提供准则摘要、内容版本和文件路径，Agent 先根据 `description` 判断相关性，需要时再读取全文。

`skills/` 同样指向项目级共享实时视图，其中每个已启用 Skill 按相对路径链接到对应的完整 Skill 目录（项目覆盖/独有项链接到 `projects/<project>/skills/<id>/`，继承的全局项链接到 `global/skills/<id>/`），除 `SKILL.md` 外还可包含 `scripts/`、`references/`、`assets/` 等相对文件。项目与全局 Skill 事实源各有独立 bare Git 历史，保存整个包及文件可执行权限；`skill.save`、`skill.delete`、Web 编辑、导入和扫描完成前都会提交内容变化并刷新受影响项目的共享视图，因此动作成功返回后，新建、启停、内容更新和删除都已对所有既有工作区可见。准则和 Skill 不绑定角色或 Runtime，由 Agent 结合当前任务判断是否适用。直接复制到全局或项目 Skill 投放目录的新包会在下一次扫描或执行装配时进入索引和版本历史。导入、继承覆盖、直接投放和历史恢复规则见 [项目与全局 Skill 完整目录](skills.md)。

## 一致性边界

| 资源 | 事实源 | Agent 入口 | 成功返回时的保证 |
| --- | --- | --- | --- |
| 文档 | 项目文档工作树 + 独立 Git 历史 | 工作树目录链接 | 发布、覆盖或移入回收站已直接反映到所有工作区 |
| 准则 | 准则工作树 + Git 历史 + Project 索引 | 项目级已启用准则实时视图 | 索引和原子镜像均已刷新；所有工作区读取同一版 |
| Skill | 项目 Skill 包目录 + Git 历史 + Project 索引 | 项目级已启用 Skill 实时视图 | 包版本、内容和启用成员列表均已刷新 |
| Task | SQLite Task + 状态简报记录 | 项目级共享只读 Markdown 视图 | 工具修改会增量刷新对应快照；内容编辑使用 `snapshot_updated_at`，简报追加不覆盖历史 |
| 凭据（环境） | SQLite 凭据表（保密值与元数据分列存放） | 项目级凭据目录 | 受影响项目（全局环境为所有项目）的凭据目录与索引均已重写 |

这里的“成功返回”指 Agent Tool 或 Web API 已完成整个同步链。若 Git、索引或实时视图任一步失败，调用会返回结构化错误而不是成功；准则视图使用同目录临时文件替换，读取者只会看到完整旧版或完整新版，不会读到半写入正文。已经发送给 Runtime 的 Prompt 不会在回合中被反向修改，但 Prompt 给出的文件路径会实时指向新版；下一轮装配会重新计算公共上下文版本并把新摘要发给复用 session。

项目级删除统一写入 `projects/<project>/recycle-bin/`，但该内部目录不授权给 Runtime。Agent 使用 `recycle.list`、`recycle.restore` 和 `recycle.purge`，人类使用项目回收站页面；文档、准则、Skill、面板、频道、角色、Task 和本地代码仓共用同一列表。恢复只有在内容、项目索引和共享实时视图全部刷新后才返回成功；目标标识冲突时保留回收项，供用户改名、移除冲突或永久删除后再处理。

### `channel-history.json`

聊天工作区中的历史文件是结构化 JSON，供 Agent 在最近对话片段不足时主动读取。主控角色可以看到完整角色信息；执行角色读取独立脱敏视图，其他执行角色会被匿名，且不暴露其 runtime、model 或 effort。只有主控可以调度其他角色；执行角色经 `message.publish` 只能提及主控，或在其他频道提及自己。

### `runtime/`

`runtime/` 保存 Runtime 的最近输出等诊断信息，用于实时显示、排错和恢复。它属于平台运行状态，不应提交到业务代码仓。没有 harness 工作区的执行（无项目归属的频道）把诊断日志写到平台数据目录根下的 `runtime/`，同样不会在业务仓里创建 `.missioncrew/`。

## 注入的环境变量

| 变量 | 含义 |
| --- | --- |
| `MISSIONCREW_WORKSPACE` | 当前 Channel 角色的 `.missioncrew/` 根目录 |
| `MISSIONCREW_PROJECT_URL` | 当前项目的 Web 资源 URL 前缀，即 `/resources/<project>` |
| `MISSIONCREW_DOCUMENTS_DIR` | 当前项目文档入口，即 `.missioncrew/documents/` |
| `MISSIONCREW_DOCUMENTS_URL` | 当前项目文档的 Web 资源 URL 根；最终回复用它构造链接 |
| `MISSIONCREW_GUIDELINES_DIR` | 已启用准则 Markdown 目录 |
| `MISSIONCREW_SKILLS_DIR` | 已启用 Skill 目录 |
| `MISSIONCREW_TASKS_DIR` | 项目任务 Markdown 目录 |
| `MISSIONCREW_MANUAL` | Agent 手册 `manual.md` |
| `MISSIONCREW_PLATFORM_DOCS_DIR` | MissionCrew 自身文档副本 `platform-docs/` |
| `MISSIONCREW_CREDENTIALS_DIR` | 项目可用凭据的目录 `credentials/`，每个环境一个子目录，每个变量一个文件 |
| `GH_CONFIG_DIR` | 仅项目有 GitHub 身份（`GITHUB` 环境的 `TOKEN`）时：平台生成的 gh 配置目录，`gh` 据此以项目的 GitHub 身份登录 |
| `GIT_CONFIG_COUNT`、`GIT_CONFIG_KEY_<n>`、`GIT_CONFIG_VALUE_<n>` | 仅项目有 GitHub 身份时：给 github.com 的 HTTPS 远端配置读取该 token 文件的 git credential helper，接在环境里已有的同类配置之后 |
| `MISSIONCREW_CHANNEL_HISTORY` | 当前角色可见的频道历史文件；仅聊天执行 |
| `MISSIONCREW_CHANNEL_ID` | 当前频道 id |
| `MISSIONCREW_SESSION_KEY` | 当前 channel×role 的 Runtime 会话键 |
| `MISSIONCREW_ALLOWED_DIRS` | 统一策略解析后的全部授权目录（JSON 数组）：本地代码仓、项目文档库、harness 工作区、任务/准则/Skill 视图、项目与全局 Skill 投放目录、平台文档副本、存在时的旧版频道上传目录，以及默认策略追加的系统临时目录和 Runtime 自有目录 |
| `MISSIONCREW_READABLE_DIRS` / `MISSIONCREW_WRITABLE_DIRS` | 统一策略解析后的只读 / 可写目录 JSON 数组 |
| `MISSIONCREW_SKILL_DIRS` | 本次装配的 Skill 目录 JSON 数组 |
| `MISSIONCREW_RUNTIME_PERMISSIONS` | approval / filesystem / network 权限意图 JSON |
| `MISSIONCREW_AGENT_TOOL_URL` | 统一 Agent Tool API 根地址 |
| `MISSIONCREW_AGENT_TOKEN_FILE` | 路径稳定、内容按 Run 原子轮换的 Bearer capability 文件 |
| `MISSIONCREW_AGENT_TOOL_PYTHON` | 可执行 Agent Tool CLI 模块的 Python 解释器 |

以上三个 Agent Tool 变量在聊天执行与自动化脚本中都会注入；自动化脚本的令牌文件位于 `automations/<project>/<id>/.agent-tool-token`，并额外获得 `MISSIONCREW_PROJECT_ID` 与 `MISSIONCREW_AUTOMATION_ID`；脚本的 `MISSIONCREW_CREDENTIALS_DIR` 直接指向项目级凭据目录。

Runtime 的实际 `PWD` 仍是 `workdir`。支持原生多目录授权的适配器会把允许目录转换为相应命令行参数；其他 Runtime 也能从环境变量和提示上下文获知这些路径。Agent Tool 的身份、scope、动作和错误契约见 [MissionCrew Agent Tool API](agent-tool-api.md)。

## 平台内部数据边界

项目数据库、webhook 密钥、文档 Git 元数据、平台保存的原始频道历史和其他角色的历史视图不在 Agent 授权范围内；人保存给 Agent 的凭据只经 `credentials/` 提供。Agent 只获得当前执行需要的业务目录和自己的 harness 工作区。

## 开发约束

- 不要在频道绑定的业务代码仓中自动创建 `.missioncrew/`。
- 不要因为源码文档位于 `docs/` 就重命名运行时的 `.missioncrew/documents/`。
- 迁移运行时目录时，只自动处理平台创建且目标明确的符号链接；普通文件或目录必须保留并报告冲突。
- 新增可写文件时，应明确它属于共享项目资料还是角色隔离状态，并据此选择目录。
- 修改项目设置后，刷新物化文件和持久公共上下文，不能让复用会话继续使用旧配置。
- 业务代码和交付物写入 `workdir` 或本地代码仓；项目文档通过 `document.publish` 进入文档库，Task 通过 Task 动作写入平台。
- Agent 回复不得发布 `.missioncrew` 真实路径或 `file://` 链接；引用平台资源时使用 `/resources/<project>/<resource-type>/<id-or-path>`。
