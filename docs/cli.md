# 命令行工具 `mc`

MissionCrew 的日常操作在 Web 页面完成，频道、Task、文档、准则等资源通常直接交给主控在对话中创建和维护；`mc`（与 `missioncrew` 等价）是同一套业务逻辑的终端形态，与 API 走同一套校验口径，适合脚本化、无头环境和排查问题。通过 `uv tool install` 安装后可直接执行 `mc` 或 `missioncrew`，在源码目录则用 `uv run mc <子命令>` 调用。

所有子命令读写同一个数据目录：默认为用户主目录下的 `~/.missioncrew/`，可用环境变量 `MISSIONCREW_HOME` 覆盖。数据目录不存在时会静默新建；若服务实例通过 `MISSIONCREW_HOME` 用了别的目录，执行 CLI 前要设置同一个值，否则操作的是一份空数据库。`mc --help` 与各子命令的 `--help` 列出完整参数，本文按用途归纳。

## 服务与审计

| 命令 | 说明 |
|---|---|
| `mc serve [--host H] [--port P] [--chat-workers N] [--webhook-host H] [--webhook-port P] [--open]` | 前台启动 Web 服务（REST API + 页面），默认只监听本机 `127.0.0.1:8321`（端口也可用 `MISSIONCREW_PORT` 覆盖）；加 `--open` 在就绪后自动打开浏览器。`--host 0.0.0.0` 或环境变量 `MISSIONCREW_HOST` 可开放局域网访问（平台无身份验证，只在可信网络中使用）。`--chat-workers` 设定全局同时执行的轮数上限（默认 16，亦可用环境变量 `MISSIONCREW_CHAT_MAX_WORKERS`）：只有正在执行的一轮占用，排队的不占；同频道同角色仍按会话串行，单个角色的跨频道上限在角色的「并发上限」里设，见 [resources.md](resources.md)。同时另起一个只接收自动化脚本 webhook 投递的端口（默认 `8322`，`--webhook-port` 或 `MISSIONCREW_WEBHOOK_PORT` 修改，`0` 关闭；地址默认同 `--host`，`--webhook-host` 或 `MISSIONCREW_WEBHOOK_HOST` 单独指定），见 [automation.md](automation.md)。 |
| `mc start [--host H] [--port P] [--chat-workers N] [--webhook-host H] [--webhook-port P] [--open]` | 脱离当前终端在后台常驻启动服务（内置轻量守护进程，主进程意外崩溃自动退避拉起，连续短命崩溃达 5 次自动熔断停止），并等待 `/api/overview` 通过健康检查；状态记在数据目录的 `server.json`，日志写入 `server.log`。 |
| `mc stop [-f/--force] [--timeout S]` | 优雅停止由 `mc start` 托管的后台服务（默认最多等待 30 秒）。检测到数据库仍有未结束运行、活跃 Runtime 实例或后台命令任务时默认拒绝停止，避免中断执行；需要强制终止时传 `-f`。 |
| `mc restart [--host H] [--port P] ... [--open] [-f/--force]` | 先按与 `mc stop` 相同的安全门控停止旧进程，再用上次保存的监听参数（命令行参数与环境变量优先）和当前终端的最新环境（如新安装的 CLI 所在 `PATH`）重新拉起。 |
| `mc status [--port P]` | 查看后台守护/主进程 PID、`/api/overview` 健康状态、累计重启数、活动任务数、数据目录与日志路径；若服务由前台 `mc serve` 或外部方式启动，也会一并探测并提示。 |
| `mc logs [-n/--lines N] [-f/--follow]` | 输出数据目录 `server.log` 的最近 N 行（默认 50），加 `-f` 持续跟踪新日志。 |
| `mc audit [TASK_ID] [--limit N]` | 查看审计日志，平台每个决策都可追溯。可按 Task 过滤，默认最近 50 条。 |
| `mc demo [--no-run]` | 向当前数据目录写入 mock 后端与示例项目 `webshop`，并演示一次 Task 经频道交给主控的流程。只用于开发调试：它会把演示数据写进真实数据目录，建议配合 `MISSIONCREW_HOME` 指向临时目录。 |

## Runtime（后端）

| 命令 | 说明 |
|---|---|
| `mc backend detect [--no-register]` | 扫描本机已安装的 Agent CLI 并注册，与 Web 的「重新检测」相同。已注册的工具只刷新路径、版本与自带模型清单，保留用户的启停与配额调整；同时保证全局角色模板存在，并在平台还没有任何项目时自动创建 `default` 项目。没检测到任何工具时以非零退出。 |
| `mc backend list` | 列出注册表中的 runtime 及其 adapter、档位、成本、配额与能力。 |
| `mc backend add --file <yaml>` | 从 YAML 导入/更新 runtime 记录（单个或列表），用于手工定制；示例见 `examples/backends.real.yaml`。 |

## 项目

| 命令 | 说明 |
|---|---|
| `mc project add --file <yaml>` | 从 YAML 导入/更新项目（含 Skill、受控资源）。准则只在新建项目时随 YAML 一并导入；更新已有项目时准则以项目准则文件库为准，请在 Web 准则页修改。新项目默认继承全局角色并初始化 `general` 频道和文档库；未指定 `orchestrator_role_id` 时默认为无主控模式（所有角色同权），显式填写角色 id 则设为该项目的主控。无主控时默认由人类分工，设置 `allow_peer_mentions: true` 可允许角色互相点名。示例见 `examples/project.template.yaml`。 |
| `mc project list` | 列出项目与准则数量。 |
| `mc project show <project_id>` | 以 JSON 输出项目完整定义。 |

## 角色

| 命令 | 说明 |
|---|---|
| `mc role list [-p 项目]` | 列出角色及其启停状态、runtime/模型/effort、偏好与能力。 |
| `mc role add --file <yaml> [-p 项目]` | 从 YAML 导入/更新角色（单个或列表），`-p` 会覆盖 YAML 中的 `project_id`。校验口径与 Web 基本一致：项目必须存在，runtime 必须已注册，effort 必须是该模型支持的档位，不能停用当前主控，也不能把当前主控设为仅人工点名（`manual_only`）。模型校验比 Web 更严格：runtime 注册了自带模型清单时模型必须在清单内（清单不含 CLI 默认项时留空也会被拒绝），不接受 Web 里实时探测到的型号；另外 CLI 不检查 runtime 是否已停用。示例见 `examples/roles.yaml`。 |

## 频道与聊天

| 命令 | 说明 |
|---|---|
| `mc chat channels [-p 项目]` | 列出频道，含所属项目和工作目录。 |
| `mc chat channels --create <名称> -p <项目> [--workdir 目录]...` | 创建频道，id 为 `<项目>:<名称>`；名称里用于侧栏分组的 `/` 在 id 中换成连字符（`backend/api` → `backend-api`），`--workdir` 可重复传入以登记多个目录或 git worktree。 |
| `mc chat send "<内容>" [-c 频道] [-p 项目] [--author 名字] [--no-wait]` | 向频道发消息，默认频道 `general`。内容中的 `@[角色]`（方括号）显式触发该角色执行，普通 `@角色` 只是正文；不 @ 任何角色则交给主控。默认等待本条消息触发的所有执行（含级联）结束，并打印期间产生的新消息。 |
| `mc chat log [频道] [-p 项目] [--limit N]` | 查看频道最近的聊天记录。 |

频道参数既可以是完整 id（如 `default:general`），也可以只写名称；名称在多个项目里重复时需要加 `-p` 限定。

## Task

| 命令 | 说明 |
|---|---|
| `mc task create -p 项目 --title 标题 [-s 简介] [-b 正文] [-l 标签]... [-c 频道id]... [--status S] [--source 数据源] [--url 链接] [--meta 附注]... [--external-id 外部id] [--process]` | 创建 Task，状态是自由文本（内置取值 `待处理`、`处理中`、`已阻塞`、`已完成`），落库为 `status: 文本` 标签；`--source` 指定自定义数据源短 id，缺省为内置源，没给状态时落到该源第一个状态取值；`--url`、`--meta`、`--external-id` 记录外部条目的链接、看板附注与 id（`external_id` 同源唯一，自定义源的整体同步按它匹配）；`--process` 表示创建后立即发送给首个绑定频道的主控。 |
| `mc task process <task_id> [-m 附言] [-c 频道id]` | 在一个频道里通知主控处理该 Task：`-c` 指定接收频道（未绑定的会同时绑定），缺省为首个绑定频道。 |
| `mc task brief <task_id> -m <内容> [--status S]` | 追加状态简报，可同时更新 Task 状态。 |
| `mc task list` / `mc task show <task_id>` | 列出 Task；查看单个 Task 及其状态简报。 |
| `mc task delete <task_id> [-y]` | 把 Task 及其简报移入项目回收站，可在 Web 的项目回收站中恢复。 |

## Agent 侧命令

Agent 在执行回合内操作平台资源用的是另一支随包安装的命令 `missioncrew-tool`：它凭角色令牌调用服务端的 Agent Tool API，权限校验在服务端完成。契约与动作清单见 [Agent Tool API](agent-tool-api.md)。
