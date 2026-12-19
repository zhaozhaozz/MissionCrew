# Runtime(后端)接入说明

Runtime 指本机安装的 Agent CLI(代码中的 `Backend`)。它是**全局资源**:注册表存在 SQLite,所有项目共享；全局角色和项目角色都固定绑定某个 runtime 与模型，执行时直接使用,不做运行时路由。首次检测本地 CLI 时，平台按识别到的各个 Agent 名称自动创建地位平等的全局角色（默认模型与推理力度、统一描述），默认项目与新项目默认采用无主控模式并继承全局角色，需要自动编排时可在项目设置里指定主控或自定义角色分工。

本文说明支持哪些工具、用什么技术接入、如何检测/升级、模型清单从哪来,以及如何接入新工具。所有事实以 `missioncrew/runtime/` 下的 provider 与统一管理层为准。

## 支持的工具矩阵

检测表 `KNOWN_CLIS` 定义了支持的 13 个本地 CLI(另有 `mock` 适配器用于测试/演示):

| 二进制 | adapter | 接入方式 | 升级方式 |
|---|---|---|---|
| `claude` | `claude_code` | 原生双向 stream-json | npm(`@anthropic-ai/claude-code`)或 `claude update` |
| `codex` | `codex` | 原生 app-server | npm(`@openai/codex`) |
| `grok` | `grok_build` | ACP stdio | `grok update` |
| `opencode` | `opencode` | 打印模式 CLI | npm(`opencode-ai`)或 `opencode upgrade` |
| `copilot` | `copilot` | ACP stdio | npm(`@github/copilot`) |
| `cursor-agent` | `cursor` | 打印模式 CLI | `cursor-agent update` |
| `codebuddy` | `codebuddy` | 打印模式 CLI | npm(`@tencent-ai/codebuddy-code`) |
| `agy` | `antigravity` | 原生 headless stream-json | `agy update`(不做最新版比对) |
| `pi` | `pi` | 原生 RPC(vendored) | npm(`@mariozechner/pi-coding-agent`,仅写平台 vendor 目录) |
| `kimi` | `kimi` | ACP stdio | `kimi upgrade`(不做最新版比对) |
| `kiro-cli` | `kiro` | ACP stdio | 不支持自动更新 |
| `qodercli` | `qoder` | ACP stdio | 不支持自动更新 |
| `traecli` | `trae` | ACP stdio | `traecli update`(最新版经 `traecli update check` 比对) |

每个工具在检测表中还带默认能力位、档位与单次成本估算，注册时自动填充；这些属性挂在工具级，用于展示与使用量估算，**不按模型细分**——同一工具下换模型不改变档位与配额扣减。项目角色固定绑定 Runtime/模型，Task 不再进行阶段路由。

## 统一 Runtime 抽象边界

业务模块只依赖 `missioncrew.runtime.runtime_manager` 和统一领域对象，不允许导入 `runtime.adapters`、调用 `get_adapter()`，也不允许根据 `ACP_SERVE_COMMANDS` 等原始执行器常量分支。CLI、ACP、Mock 的命令、协议和进程细节由 `RuntimeProvider` 实现封装在 Runtime 包内部。

统一控制面提供以下操作：

- `start(ExecutionConfig) -> RunResult`：启动一次 Runtime 执行，过程事件与最终结果使用统一格式。
- `stop(Backend, session_key="") -> int`：停止指定 Runtime 的活动 CLI 进程、ACP 一次性执行或长驻会话。
- `interrupt(Backend, session_key="") -> int`：原生 provider 中断当前 turn，但保留 session/thread 供下一轮继续；不支持的 Runtime 返回 0。
- `supports_session()` / `capabilities()`：查询实际会话复用和生命周期能力，聊天层不再猜测后端类型。
- Claude/Codex 原生 provider 还声明 `structured_events`、`user_interaction`、`permission_control` 和 `interrupt`；pi 只声明 `structured_events` 与 `interrupt`（pi RPC 没有权限/提问回传通道）。前端只按能力呈现操作，不判断 Claude/Codex 名称。
- `list_models()`、`effort_options()`：统一模型和推理力度管理。
- `account_usage()`：读取本机已登录账户的限额窗口；provider 只返回统一快照，不暴露凭据或上游原始响应。
- `detect_report()`、`detect_backends()`、`update()`、`refresh_installation()`：统一发现、注册、升级和版本探测。
- `register(adapter, provider)`：为新 Runtime 或插件注册实现，不修改聊天、任务、API 或 CLI 调用链。

`start()` 的 provider 若在内部用 session lock 串行化同一会话，必须在取得该锁后、启动新 turn 或子进程前调用 `ExecutionConfig.cancellation_requested()`。频道停止可能发生在调用进入 provider 之后、真正取得会话锁之前；只在 `RuntimeManager.start()` 入口检查会让排队轮次在当前进程终止后继续启动。内置 Claude、Codex、ACP、打印模式和 Mock provider 都遵守这条契约。

`ExecutionConfig.runtime_policy` 是后端无关的执行策略，包含 `readable_paths`、`writable_paths`、`skill_paths` 和 `RuntimePermissions`。权限目前统一表达为审批模式 `auto|prompt|deny`、文件系统模式 `read-only|workspace-write|full-access`、网络模式 `inherit|allow|deny`。聊天执行默认使用 `full-access`（效率优先，不限制 Agent 读写自有目录和全局提示词引用的路径），可通过环境变量 `MISSIONCREW_FILESYSTEM=workspace-write|read-only` 切回受限模式。Runtime manager 会生成 `MISSIONCREW_READABLE_DIRS`、`MISSIONCREW_WRITABLE_DIRS`、`MISSIONCREW_SKILL_DIRS`、`MISSIONCREW_RUNTIME_PERMISSIONS`，provider 再把可支持的策略翻译为命令参数或 ACP 权限响应。`allowed_dirs` 仅作为旧构造入口的兼容字段。

项目 Skill 的摘要和适用性判断仍属于项目上下文；Runtime 层负责把已选 Skill 目录作为统一策略注入所有后端。聊天角色对 MissionCrew 的写操作同样不进入原始执行器：统一注入 Agent Tool URL 和路径稳定的逐 Run capability 文件，Claude、Codex、ACP 与打印模式都调用相同 HTTP/CLI 契约。删除动作进入项目统一回收站，主控通过 `recycle.list`、`recycle.restore` 和 `recycle.purge` 管理回收项，Runtime 不直接读写其内部存储。这样项目语义不会进入原始执行器，后端差异也不会反向泄漏到主程序。具体动作、权限与错误结构见 [MissionCrew Agent Tool API](agent-tool-api.md)。

## 实时运行状态

系统每 10 秒轮询一次 `GET /api/runtime/status`，并缓存同一份全局状态。左下角「运行状态」显示正在执行的实例数；聊天输入区上方的角色按钮按 `project_id + role_id` 标记对应角色是否正在运行；进入全局运行状态页或点击“立即刷新”时会额外即时请求。页面不读取各后端内部结构，而是由 `RuntimeManager.status()` 聚合每个 `RuntimeProvider.instances()` 返回的统一 `RuntimeInstance` 快照，因此新增 provider 只需实现实例枚举，不需要修改页面分支。

快照区分两种生命周期：

- `persistent`：服务进程内长驻并可复用的 Claude stream-json、Codex app-server 或 ACP stdio session。运行中显示 `running`，轮次结束但进程仍在时显示 `idle`，进程异常退出但实例记录尚在时显示 `disconnected`。`RuntimeManager` 的周期回收线程每 60 秒扫描一次，空闲超过 30 分钟的长驻会话被关闭；仍有活动 turn、wake turn、后台命令或未完成后台 Agent 的会话不回收。原生 session/thread id 已持久化，被回收的会话下一轮以新进程按各自的恢复机制继续。
- `one_shot`：打印模式和无 session key 的 ACP 调用。子进程存在时显示 `running`，退出后立即从状态页移除。

每个实例统一提供 backend、adapter、transport、PID、session key、原生 session/thread id、项目、角色、模型、工作目录、启动时间和最近活动时间。打印模式通过活动进程注册表上报；ACP 同时上报长驻池与一次性 client；Claude/Codex 原生 provider 直接上报其会话对象。页面的后端概览始终列出全部已注册 Runtime，即使当前没有进程，也会明确显示未运行或已停用。

### 账户用量与限额

运行状态页顶部的「账户用量」来自 `GET /api/runtime/usage`，目前支持 Codex、Claude、Kimi、Grok 和 Antigravity。这里的“用量”是本机 CLI 当前登录账户的订阅或信用额度窗口，不是 MissionCrew 自己估算的调用成本，也不是下方 SQLite 中的调用历史。所有 provider 都把原始结果转换为 `RuntimeUsageSnapshot`：每个窗口只包含名称、已用百分比、剩余百分比、窗口时长和重置时间，另可附带套餐名与余额、并发上限等非敏感指标。页面用进度条主体显示额度使用比例，用下方三角显示根据窗口时长和重置时间计算出的时间进度；补充指标紧跟 Runtime 标题显示，悬浮窗口可查看完整额度、周期进度与重置时间。

`RuntimeManager.account_usage()` 并行探测支持该能力的 Runtime（每个 backend 一个线程，总耗时等于最慢的一个），并在服务内按 backend 缓存 60 秒；同一 Runtime 的探测进行中时，并发到达的请求（重复进入页面、多端同时打开、任务结束联动）共用这一次结果，不会再拉起第二个进程互相拖慢、再按完成先后覆盖缓存。进入运行状态页只读取服务内缓存（过期才重探），点击“立即刷新”才强制重探全部 Runtime；Runtime 任务结束时，若有已开启用量联动的角色正在使用该 Runtime，只重探这一个 Runtime，不拉起其他 CLI。页面停留期间的 10 秒常规轮询只更新 Runtime 状态和调用历史，不请求账户用量，也没有周期性账户探测线程。任务结束事件只唤醒一次刷新，短时间内连续完成的事件会合并；没有联动角色时直接忽略该事件。探测失败只让对应卡片显示“需要登录”或“暂不可用”，不会影响运行状态、聊天执行或其他 Runtime 的限额。限额快照只保存在内存，不写入 SQLite（唯一例外是下文 Claude 的 `rate_limit_event` 采样，只含窗口比例与重置时间，存成数据目录下的 `claude-rate-limits.json`）；API 不返回 access token、refresh token、用户标识、凭据路径或上游错误正文。

用量联动是 Role 自身默认关闭的 `usage_linkage_enabled` 开关，不是 Runtime 或系统级开关。只有显式开启的角色才会在适用窗口达到 100% 时自动停用；同一 Runtime 下使用第三方 LLM API 或不希望跟随当前账户额度的角色保持关闭，不受其他角色影响。全局角色模板也保存该字段，复制到新项目后成为各项目角色的初始值，之后仍可逐个修改。

自动停用归因与重置时间单独保存在 SQLite，人工已经停用的角色不会被联动接管。已知 `resets_at` 到达时，后台只执行本地计时恢复，不探测账户；没有重置时间的窗口则在下次任务结束或页面刷新检测到额度可用时恢复。关闭某个角色的联动会立即恢复仍由该机制停用的该角色；改绑 Runtime 或模型同样清除旧执行组合的自动停用归因。人工启停会清除旧的自动归因，因此计时器不会误启用后来被人工停用的角色。

五种 Runtime 的读取机制如下：

| Runtime | 限额来源 | 本机登录态与刷新 | 统一字段映射 |
|---|---|---|---|
| Codex | 启动已安装的 `codex app-server`，以 `capabilities.experimentalApi=true` 完成 `initialize/initialized`，再调用官方 `account/rateLimits/read` | app-server 自己读取 Codex CLI 当前账户；MissionCrew 不直接读取 Codex 凭据 | `rateLimitsByLimitId` 下每个 limit id 的 `primary` / `secondary` 桶映射为独立窗口；读取 `usedPercent`、`windowDurationMins`、`resetsAt`，并显示 `planType` 与非敏感 credits 余额。协议字段见 [Codex App Server 文档](https://developers.openai.com/codex/app-server/) |
| Claude | 执行 `claude -p "/usage" --output-format json --strict-mcp-config --mcp-config '{"mcpServers":{}}'`（空 MCP 配置避免按 `$HOME` 全局配置拉起 MCP 服务，探测时间减半；`--bare` 会让 `/usage` 失效，不能用），只解析 JSON `result` 中形如 `Current week …: 53% used · resets …` 的 `/usage` 文本。`/usage` 给不出窗口时（token 认证 `CLAUDE_CODE_OAUTH_TOKEN` 缺少账户资料权限，`/usage` 只报本次会话花费），退回角色运行中 stream-json 的 `rate_limit_event`：CLI 每次 API 响应后把服务端 `anthropic-ratelimit-unified-*` 响应头转成该事件，原生 provider 记下每个 Backend 最近一次的 `unifiedWindows`，并原子写入数据目录的 `claude-rate-limits.json`（窗口取值变化时立即写，不变时最多每分钟刷新一次采样时刻），服务重启后直接读回 | Claude Code 命令自己使用当前登录态；该命令不启动模型推理。MissionCrew 不读取 Claude 凭据；`rate_limit_event` 只在角色运行时更新，不额外发起推理；重启后读回的是上一次采样，页面在采样超过 2 分钟时标出采样距今多久。`/usage` 只返回花费统计时首行随 CLI 版本为 `Total cost:` 或 `Estimated cost:`，两者都按 token 认证如实提示 | `Current session` 映射为 5 小时窗口，`Current week (all models)` 与模型专项周限额映射为周窗口。角色联动中，会话窗口约束全部 Claude 角色；普通周窗口只约束非 Fable 角色，`Current week (Fable)` 只约束模型名含 Fable（兼容 Fabel 拼写）的角色。重置时间可能省略年份或分钟，解析时补当前年份并处理跨年。`rate_limit_event` 的 `unifiedWindows.five_hour` / `seven_day` 用同一 key 映射为会话窗口与「本周 · 全部模型」窗口，`utilization`（已用比例，通常 0～1，超出上限时可大于 1）换成百分比并封顶 100；采样后已过重置点的窗口按 0 显示、不给重置时间。这条来源没有 Fable 专项窗口，Fable 角色此时只受会话窗口约束 |
| Antigravity | 执行 `agy -p "/usage" --output-format json`，解析 `command.data.groups[].buckets[]`，不启动推理或创建 conversation。CLI 每次都先启动语言服务器、静默登录并拉取实验配置，正常也要 4～9 秒才执行到 `/usage`，因此超时或非登录类失败会换新进程自动重试一次 | CLI 自己读取和刷新当前登录态；MissionCrew 不读取凭据 | `remaining_fraction` 换算为已用百分比，`reset_time` 映射重置时间；`window=5h` 映射 5 小时窗口，`window=weekly` 映射 7 天窗口。Gemini 与 Claude/GPT 分池显示，每组内「5 小时」排在「本周」上方。角色联动仅对明确绑定 Gemini / Claude / GPT 型号的角色应用对应的 `gemini-5h` / `gemini-weekly` 或 `3p-5h` / `3p-weekly` 桶；默认或未知模型不猜所属池。仍有正余额时不会因舍入显示为 100% 而误停角色。协议入口见 [Antigravity /usage 文档](https://antigravity.google/docs/cli/commands/usage/) |
| Kimi | 对 Kimi managed provider 的 `${base_url}/usages` 发起只读 GET；默认 `base_url=https://api.kimi.com/coding/v1`，支持 `KIMI_CODE_BASE_URL` 与 `~/.kimi-code/config.toml` 的 `providers."managed:kimi-code".base_url` | 默认从 `$KIMI_CODE_HOME/credentials/kimi-code.json`（未设置时 `$KIMI_CODE_HOME=~/.kimi-code`）读取 OAuth token；只接受无 group/other 权限的凭据文件。access token 过期时，按 Kimi CLI 相同的 `~/.kimi-code/oauth/kimi-code.lock` 跨进程锁约定，通过 `$KIMI_CODE_OAUTH_HOST/api/oauth/token` 刷新并以 `0600` 原子替换凭据，避免 refresh token 轮换竞争 | 顶层 `usage` 映射为周限额，`limits[].detail` 映射为短窗口；用 `limit`、`used` 或 `remaining` 计算百分比，用 `window.duration/timeUnit` 识别 5 小时等窗口，读取 `resetTime`。可显示 membership level、并发上限和 Booster 余额 |
| Grok | 启动一次性 `grok --cwd <空目录> agent --no-leader stdio`，完成 `initialize` 后调用 Grok CLI 内部 ACP 扩展 `_x.ai/billing`（不建会话）；若客户端返回 JSON-RPC `-32601`（Method not found，如 unified/daemon 路由移除该扩展），自动回退到 `grok usage --json` | Grok CLI 自己选择当前有效的 xAI 凭据并按自身 OIDC / 外部鉴权流程静默刷新（不受 `~/.grok/auth.json` 中其他条目如 `cursor::session` 干扰）；MissionCrew 不直接读取 Grok 凭据 | `config.creditUsagePercent` 和 `config.currentPeriod` 映射为当前额度窗口（兼容 `grok usage --json` 的 `planUsage.usedPercent` / `period` / `resetsAtMs`）；Grok 的 protobuf JSON 在新周期用量为 0 时可能省略 `creditUsagePercent`，此时只有在周期起止时间均有效时才按 0% 处理。套餐兼容读取 `subscription_tier` / `subscriptionTier` / `planName`；另显示 prepaid balance、on-demand used/cap（含 `payAsYouGo`）与 `productUsage` 分布 |

Codex 使用公开的 app-server 账户接口；Antigravity 的 CLI /usage 提供结构化额度数据，不能把顶层 `usage` 的会话 token 统计当成账户限额。Claude 官方提供 `/usage`，但当前 CLI 只通过人类可读文本返回，因此解析器对文案变化采用“无法识别即暂不可用”，不会猜测百分比。Kimi 的 `/usages` 与 OAuth 协议来自 CLI 自带 managed-provider 实现。Grok 的 `_x.ai/billing` 是 Grok CLI 内部 ACP 扩展方法，并不是 ACP v1 的公开方法；上游若移除该扩展或变更响应结构，会自动尝试 `grok usage --json` 或安全降级，聊天 Runtime 仍可继续工作。

凭据读取遵循最小权限：目前只有 Kimi 需要直接读当前服务用户的 CLI 登录文件，并只把 token 放进目标域名的 `Authorization` 请求头；不会写日志、进入异常消息、返回前端或持久化到数据库。Kimi OAuth 刷新是唯一会直接更新凭据文件的路径，更新采用同目录临时文件、`fsync`、原子替换和 `0600` 权限；Codex、Claude、Antigravity 与 Grok 均由各自 CLI 自行管理登录态与刷新。若凭据不存在、JSON 损坏或权限比 `0600` 更宽，MissionCrew 不使用它，并提示需要登录。

页面下方的「使用历史」来自独立的 `GET /api/runtime/history`，记录的是每次 `RuntimeManager.start()` 调用，而不是进程实例生命周期。`RuntimeProvider.execution_info()` 声明该次调用的 `persistent` / `one_shot` 形态与 transport；统一管理器在调用 provider 前写入 `running`，返回后更新为 `succeeded`、`failed`，或在本轮已被用户停止时记为 `interrupted`。记录包含 Runtime、项目、角色、session key、模型、effort、工作目录、起止时间和耗时，保存在平台 SQLite 中，因此服务重启后仍保留。

`ExecutionConfig`、`RuntimeInstance` 与 `runtime_usage` 同时携带 `project_id` 和 `role_id`。因此全局后端概览会聚合当前实例所属的项目和角色，实例表与历史表也直接显示这两个字段；非项目调用两者可以为空。

## 接入技术

### 逐 Runtime 会话复用矩阵

聊天会话在一个上下文周期内以 `channel::role` 为键，但每个 Runtime 的原生接口不同。聊天区的频道停止按钮会原子地把该频道全部 `queued`、`running` 和 `waiting_user` 运行改为 `stopped`，先取消待处理交互，再对活动 run 与频道已保存 session 对应的 Runtime 统一调用 `stop`，终止原生进程及其后台子进程。停止不删除 `chat_sessions` 中已持久化的原生 session/thread ID，所以下一轮会新建 Runtime 进程并尝试恢复原生上下文。原生 ID 在 prompt 交给 Runtime 的那一刻就已落库（Claude 在 `system/init`、Codex 在 `thread/start`、ACP 在 `session/prompt` 发出前、pi 在发送 `prompt` 后），而不是等 turn 结束：因此首轮会话在 turn 中途被人工停止时，下一轮仍以同一原生 ID 续接已发生的工作（增量回合），不会因为轮末才持久化而退化成新建会话。即使数据库已无活动 run，停止 API 仍会清理频道保存 session 对应的孤儿进程。运行线程在启动前、输出事件、失败发布、主控动作和最终回复边界都会检查终态，停止后的迟到结果不能重新打开运行或触发后续 Agent。已经落盘的部分修改保留，不做隐式回滚。

用户点击「清除上下文」后，平台先确认频道没有运行中的 Agent，再停止该频道各角色的持久实例、删除 `chat_sessions`，写入可见的 `context_boundary` 分隔消息，并把后续 key 切换为 `channel::role::context-<marker-id>`；因此固定 session id 或稳定目录型 CLI 也不会重新连接清除前的上下文。最近对话只选择分隔消息之后的记录，旧消息和完整历史文件仍保留供人类查看或 Agent 按需读取。下表中的“后续轮次”都只发送最新 MissionCrew 公共上下文和当前触发消息，不再重复回放最近对话；只有新建会话、原会话无法恢复或没有可靠原生接口时，才发送包含最近对话 JSON 的恢复输入。

| Runtime / adapter | 首轮如何创建 | 后续轮次如何复用 | 会话 ID 来源与进程生命周期 |
|---|---|---|---|
| Claude / `claude_code` | 启动双向 stream-json 进程，从 `system/init` 保存原生 session id | 服务存活时把下一条 user message 写入同一进程；进程或服务重启后以 `--resume <id>` 恢复 | Runtime 返回 ID；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收(有后台命令或后台 Agent 时不回收)。模型、effort、目录或环境变化时重启进程，但恢复同一 session |
| Codex / `codex` | 启动 `codex app-server`，调用 `initialize → thread/start` | 同一进程、同一 thread 调用 `turn/start`；进程或服务重启后先 `thread/resume` | app-server 返回 thread id；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收。恢复失败会明确结束本轮，不会静默创建新 thread |
| Grok / `grok_build` | `session/new` 创建会话，并在服务进程内保留 `grok agent stdio` | 同一服务进程直接续轮；重启后通过带 `_meta.noReplay=true` 的 `session/load` 恢复 | ACP session id；按 channel × role 长驻复用，空闲 30 分钟回收，恢复历史不进入当前 Run |
| OpenCode / `opencode` | 使用 `--format json` 启动，并从 JSON 事件捕获 session id | 新进程使用 `--session <id>`，继续保持 JSON 输出 | Runtime 返回 ID；每轮一个 CLI 进程。未捕获 ID 时下一轮回退恢复输入 |
| GitHub Copilot / `copilot` | 启动 `copilot --acp` serve 进程并调用 `session/new` | 服务存活时长驻复用；重启后 `session/load` 恢复(会回放历史,协议层在 load 后才 begin_turn,回放不进本轮回复) | ACP 返回 ID；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收 |
| Cursor / `cursor` | 使用 `--output-format json` 启动，并从 JSON 结果捕获 session/chat id | 新进程使用 `--resume <id>` | Runtime 返回 ID；每轮一个 CLI 进程。未捕获 ID 时下一轮回退恢复输入 |
| CodeBuddy / `codebuddy` | MissionCrew 生成 UUID，通过 `--session-id <id>` 启动 | 新进程使用 `--resume <id>` | 固定 ID；每轮一个 CLI 进程 |
| Antigravity / `antigravity` | `agy -p` 输出 `init.conversation_id` 时保存原生 ID | 每轮新进程用 `--conversation <id>` 续接；恢复后沿用公共上下文增量注入 | 一轮一个进程；缺失会话或返回 ID 不匹配时本轮失败并清除旧 ID，下一次重试才新建 |
| Pi / `pi` | 启动 `pi --mode rpc` 长驻进程，首轮回合后从 `get_state` 保存会话文件路径 | 服务存活时同一进程直接发下一条 `prompt`；进程或服务重启后以 `--session <file>` 恢复 | SQLite 保存会话 JSONL 绝对路径(位于 `MC_HOME/pi/sessions/`);一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收 |
| Kimi / `kimi` | 启动 ACP serve 进程并调用 `session/new` | 服务存活时直接在同一进程、同一 `sessionId` 调用 `session/prompt`(模型与 effort 每轮经 `session/set_model`/`session/set_config_option` 在会话内对齐,改档位不重启进程)；MissionCrew 重启后仅在 Runtime 声明 `loadSession` 时调用 `session/load` | ACP 返回 ID；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收 |
| Kiro / `kiro` | 同 Kimi：ACP `session/new` | 同 Kimi：长驻复用；重启后能力门控 `session/load` | ACP 返回 ID；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收 |
| Qoder / `qoder` | 同 Kimi：ACP `session/new` | 同 Kimi：长驻复用；重启后能力门控 `session/load` | ACP 返回 ID；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收 |
| Trae / `trae` | 同 Kimi：ACP `session/new` | 同 Kimi：长驻复用；重启后能力门控 `session/load` | ACP 返回 ID；一个 `channel::role` 对应一个长驻进程，空闲 30 分钟回收 |
| Mock / `mock` | 使用 `mock:<channel::role>` 作为确定性会话 ID | 在同一会话锁内复用该 ID | 无外部进程，仅用于测试和演示 |

会话元数据保存在 SQLite `chat_sessions`：除原生 ID 外，还记录 backend id、adapter、解析后的 workdir 和最后成功接收的公共上下文版本。只有 backend、adapter、workdir 均兼容时才恢复；角色、频道或 backend 删除时同步清理。项目设置变化在下一轮把完整新版公共上下文注入原会话；Claude 的模型、effort、目录或进程环境变化会重启 OS 进程，但仍以原生 id 恢复同一会话。若 Claude/Codex 明确报告 session/thread 不存在或无效，本轮会失败并删除旧记录，绝不在同一轮静默新建；用户下一次明确重试时才使用恢复输入建立新会话。

Runtime 启动命令由 provider 固定维护，不允许通过 Backend 数据覆盖。若新增或调整打印 Runtime，在 `runtime/clis/<tool>.py` 的 `CliSpec` 中声明 `command` 模板、`session_id`（`fixed`/`captured`）与 `session_args` 钩子并追加进 `clis.SPECS`，`DEFAULT_COMMANDS` 与会话策略集合由声明自动汇总；同时补首轮、续接和缺失 ID 的测试。ACP serve 命令同样在 `CliSpec.acp_serve` 中声明，汇总为 `ACP_SERVE_COMMANDS`。

### Claude 双向 stream-json

默认 Claude provider 启动官方 `claude`，同时使用 `--input-format stream-json`、`--output-format stream-json`、`--include-partial-messages` 和 `--permission-prompt-tool stdio`。stdin 在进程整个生命周期保持打开，每轮发送结构化 user message；stdout 的 system、assistant、user、stream event 和 result 被转换为状态、思考、工具、工具结果、文本与最终结果事件。

Claude 原生后台 Agent 不会被禁用。provider 直接消费 stream-json 的 `task_started`、`task_progress`、`task_updated` 与 `task_notification`，以 `task_type=local_agent|remote_agent` 和 `task_id` 跟踪同一轮里的后台 subagent；其中 `task_updated` 只更新任务记录，`task_notification` 才是父 Agent 可消费结果的终止边界。顶层 `result` 若仍有 Agent 运行，只作为阶段性结果写入过程流；MissionCrew 保持该 chat run、stdout reader、权限回调和 session 锁继续有效，直到后台 Agent 全部终止且 Claude 随后发出新的顶层 `result`，才发布最终频道回复。`Agent|Task` 工具返回的异步启动文本仅用于兼容缺少 `task_started` 的旧 CLI，不能作为主要完成判断。后台 Agent 的启动、进度、等待和完成状态作为结构化 `backend_agent` 事件显示在聊天运行卡中。

后台命令(Bash `run_in_background`,即 `task_type=local_bash` 等非 `_agent` 任务)的语义与后台 Agent 相反:它们不阻塞顶层 `result`,chat run 正常结束,后续消息照常处理;任务清单跨 turn 存活并计入实例快照,状态页在实例行显示「N 个后台命令」,提示回收、停止或重启该实例会连带终止这些命令。任务结束时 Claude CLI 会在会话空闲处自发开启一个无用户输入的汇报 turn;唤醒经 `RuntimeManager.set_wake_handler(handler, begin=…)` 注册的两段回调交给 ChatEngine:provider 在 turn 起点(空闲时收到 `init`/`assistant`/`stream_event`)**同步**调用 `begin`(session_key、角色、触发任务),ChatEngine 立刻以一条平台消息(「后台命令已结束」)为触发锚点落成运行、签发绑定该运行的 Agent Tool 令牌并返回实时事件接收器,turn 内的过程事件直达运行(begin 期间已缓冲的先按序补发);turn 的 `result` 到达后再把最终输出连同 `run_id` 交给 `handler` 收尾(发布汇报或记失败、撤销令牌)。必须在 turn 起点签发令牌:常规运行结束时 `deactivate_run_token` 已撤销并删除稳定路径上的令牌文件,而唤醒 turn 在平台知晓之前就在 CLI 进程里执行,若等 turn 结束再落成运行,turn 内的平台写操作(发布文档、更新 Task)会全部因缺少令牌失败。`begin` 缺席、返回 None(会话不存在、频道停止中、令牌签发失败)或抛异常时 provider 退回旧路径:事件缓冲,turn 结束后整体交给 `handler` 新建运行并回放。已落成运行的唤醒 turn 无论有无输出都会收尾;进程中途被关(停止、重启)时 `close()` 以失败 payload 通知平台,运行不会悬在 running。显式频道 run 在发送用户输入前会等待正在进行的 wake turn 完成，并以同一条件锁登记活动 sink，防止 wake sink 吞掉新 run 的事件或最终 `result`。派发语义继承自**启动后台任务的那轮**:任务注册时记下该轮的触发消息(`ExecutionConfig.trigger_message_id`),唤醒时如果那条消息是人类直接点名该角色,汇报挂回原人类消息且不交回主控(与直接点名的常规回复一致);否则非主控角色的结果自动交回主控验收。会话记录不存在、频道已归档或角色停用时唤醒被静默丢弃。CLI 把每条 `task_notification` 排成队列,turn 之间按先后**各起一个**自唤醒 turn(两条通知同时到达也是两个 turn,2.1.261 实测);turn 进行中到达且该 turn 随后还有模型调用的通知则随那次调用就地喂给模型,不再单独唤醒。provider 按同样规则维护待唤醒队列:通知到达即入队并记下所在 turn,该 turn 再收到 `user` 消息(又要调模型)就剔除本 turn 内入队的条目,唤醒 turn 开始时只取队首一条作为它的任务——这样同批的第二个唤醒仍带着自己的 `origin_trigger`,不会因为第一个唤醒把原因整体取走而退化成"来源不明、交回主控"。自唤醒 turn 没有对应运行,工具审批沿用该会话最近一轮的策略:`auto` 放行(审批事件写进唤醒缓冲随汇报回放),`prompt` 因无可交互的运行而明确拒绝,提问工具同样拒绝;否则唤醒里的 Agent 连后台输出都读不到,只能发一条空汇报。迟到的裸 `result`(无 init/assistant 前导)不会被包装成唤醒汇报。进程带着未结束的后台命令被杀(停止、重启服务)后,下次 `--resume` 启动时 CLI 会在首个 `init` 之前自行补一条该任务的 `task_notification`(status=stopped,"No completion record was found…"),并紧跟一对不调模型的空 `init`/`result`(`num_turns=0`),之后才处理 stdin 里的用户消息(2.1.258 实测,与消息何时写入无关);provider 把首个 init 前到达的通知计为回放,随后 `num_turns=0` 的成功 result 不作为本轮结束(本轮尚无模型活动时同样跳过;中断后的 result 一律认),两者都以 status 事件写进过程流。否则本轮会被判成"正常退出无输出",而模型随后的真实工作会落在运行之外:工具权限被拒、最终文本被当成自唤醒汇报开成新根帖。远程长任务(如 ssh 部署)可用后台 ssh 保持跟踪,ssh 退出即触发自动汇报。

`can_use_tool` control request 不由 Claude 终端自行决定，而是交给 MissionCrew。`AskUserQuestion`、`ask_user_question` 和 `request_user_input` 会生成聊天交互卡，用户回答后 provider 把 answers 写回原 control request，同一个 turn 继续执行。文件写入和联网工具会先经过统一策略硬检查，再进入 `auto|prompt|deny` 审批。Claude 的 OS 级 Bash sandbox 默认关闭：它把 Bash 放进隔离网络命名空间，宿主回环与私网段一律不可达（sandbox 注入的 `NO_PROXY` 也排除它们）、域名默认全部拒绝，对纯本地协作限制过强；平台其余 ACP yolo 系 Runtime 本就无 OS 沙箱，codex 也有审批升级逃生门，文件写入边界仍由统一策略的应用层硬检查约束。需要强隔离时在启动 `mc serve` 前设 `MISSIONCREW_CLAUDE_SANDBOX=on`：非 `full-access` 模式会通过临时 `--settings` 启用 sandbox 并强制关闭 unsandboxed escape hatch，sandbox 不可用时执行失败、不降级。启用时 `sandbox.network.allowedDomains` 对回环/私网地址无效（实测放行 `127.0.0.1` 后连接仍被拒），因此 `--settings` 用 `sandbox.excludedCommands` 把 Agent Tool CLI（`missioncrew-tool` 与 `python -m missioncrew.agent_tool` 两种调用形式）排除出沙箱：命令仍先经平台 `can_use_tool` 审批，批准后在宿主侧执行，从而能访问 `127.0.0.1:8321` 的控制面；代价是正文含该片段的复合命令也会整体脱离沙箱，由审批层与角色令牌的最小权限兜底。用户停止执行时直接关闭对应 Claude Runtime 进程组及其后台命令；已保存的原生 session ID 仍可供下一轮新进程恢复。

### Codex app-server

默认 Codex provider 不再执行 `codex exec`，而是为每个 `channel::role` 启动官方 `codex app-server`，使用省略 `jsonrpc` 字段的 JSONL 双向协议。连接先完成 `initialize/initialized`，再调用 `thread/start|thread/resume` 和 `turn/start`；agent message delta、reasoning delta、command、file change、plan、usage 和 turn completion 通知分别映射到聊天过程事件。

每轮结构化传入 `cwd`、`model`、`effort`、`runtimeWorkspaceRoots`、`approvalPolicy` 和 `sandboxPolicy`。默认 `full-access` 下使用 `dangerFullAccess`；切到 `workspace-write` 时，`workspaceWrite` 的 `writableRoots` 来自统一 `RuntimePolicy.writable_paths`，网络默认放行（Agent Tool 的回环 API 与 git 操作都依赖网络，禁网只会把每次访问变成沙箱失败加审批升级重试），仅 `RuntimePermissions.network=deny` 时关闭。统一策略在 manager `_prepare` 阶段对非 `read-only` 模式追加 Runtime 工具自有目录（`CliSpec.private_dirs` 声明的配置/Skill/记忆位置，如 `~/.codex`、`~/.claude`、`~/.gemini` 等），对 `workspace-write` 模式额外追加系统临时目录（`/tmp` 等，救隐式使用它们的工具链）；`read-only` 不改写。工具自有目录同时经 `runtime_manager.private_dirs` 进入聊天上下文的目录清单。模型目录直接调用 app-server `model/list`，失败时才退回旧的 CLI 发现路径。

### Antigravity headless stream-json

使用官方 `agy` CLI，先交互登录一次。`runtime/antigravity.py` 负责每轮启动、解析 `init` / `step_update` / `result` 与进程组清理；声明模块只负责检测、`agy models` 与 `agy update`。模型、effort 与额外授权目录分别使用 `--model`、`--effort`、重复的 `--add-dir` 传入。工具事件与回复直接进入统一事件流；`result.usage` 是会话累计量，映射到 `usage/v1.total`，本轮 `turn` 从各完成步骤的 usage 汇总。`result.status` / `result.error` 同样取自会话存储状态而非本轮：续接的会话会原样带回上一轮失败留下的 `ERROR` 与错误文案，本轮成功也不清除（agy 1.2.4 实测，曾把一次限额报错重复贴到之后每一轮并吞掉正常回复）。因此本轮成败只看 CLI 的本轮信号——stderr 的 `error:` 行、非零退出码、缺少 `result` 或空 `response`，判定失败时才采用 `result.error` 作为原因。

`approval=auto` 使用 `--dangerously-skip-permissions`，`workspace-write` 同时启用 CLI 原生 `--sandbox`，额外目录加入 workspace；`full-access` 显式关闭 sandbox。实际边界仍取决于 Antigravity 的本机权限配置。CLI 无逐工具审批响应协议，`--mode plan` 仅添加规划指令，不保证只读，因此 `prompt` / `deny` 审批、`read-only` 文件系统和 `network=deny` 在启动前报错，不降级执行；能力声明不提供交互审批或用户输入。

成功必须同时满足进程退出码为 0、`result.status=SUCCESS`、回复非空且无拒绝操作。缺失终态、错误状态、`denied_actions` 或 stderr 的 print timeout 提示都会失败，即使 CLI 把部分输出标记为成功。`--print-timeout 0s` 会立即返回而非禁用超时；平台无截止时间时传接近 Go duration 上限的值，并由停止操作管理进程，显式超时则传本轮截止时长。停止会清理整个进程组，保留已在 init 保存的 conversation ID；不保留轮后后台进程。

协议说明见 [Antigravity headless 文档](https://antigravity.google/docs/cli/headless/)；本地已验证 CLI 1.2.4。

### pi RPC 与裸 API 接入

pi 用于把**裸 OpenAI / Anthropic 兼容 API** 接成可协作的 Agent:平台不重写 agent 循环,直接复用 pi 的工具执行与会话管理。接入走 pi 官方为跨语言宿主设计的 RPC 模式(`pi --mode rpc`),行式 JSON:客户端发 `{"type": <command>, "id": ...}`,进程回 `{"type": "response"}`,回合过程以 `message_update`(text/thinking delta)、`tool_execution_start/end`、`message_end`、`compaction_start/end`、`auto_retry_start`、`agent_end` 等事件流出,分别映射到聊天过程事件(`agent_start` 不产生过程事件)。注意 `agent_end` 不是可靠的回合终点:pi 遇瞬态错误会在 `agent_end` 后立刻发 `auto_retry_start` 并重开一轮,因此 provider 以短静默期(1s 内无重试事件)判终。

隔离约定:

- **二进制 vendored**:pi 安装在 `MC_HOME/pi/vendor`(`npm install --prefix`),检测只认这份安装,不探测系统 PATH,升级也只写 vendor 目录,绝不 `-g`;
- **配置自包含**:启动时注入 `PI_CODING_AGENT_DIR=MC_HOME/pi/agent`,models.json、皮肤化配置全部落在平台数据目录,不读写 `~/.pi`;会话 JSONL 固定落在 `MC_HOME/pi/sessions`(`--session-dir`),扩展发现被禁用(`--no-extensions`);
- **裸 API 配置**:`MC_HOME/pi/agent/models.json` 按 pi 原生格式声明 provider(`baseUrl` + `api`(openai-completions/openai-responses/anthropic-messages/google-generative-ai)+ `apiKey`(字面量或 `$ENV_VAR`)+ 模型清单);执行单元即 `provider/model`,模型目录与该文件同源。这份文件是下方「自定义模型接入」能力的存储实现,不直接暴露给用户。

每轮回合:进程存活时直接发 `prompt`(模型与思考档位差异经 `set_model`/`set_thinking_level` 在存活进程内对齐,不重启进程);effort 映射为 pi 的 thinking level(off~xhigh)。中断发 `abort`。回合结束后从 `get_state` 读会话文件路径持久化,重启后以 `--session <file>` 恢复。pi 无后台任务/自唤醒协议,长任务语义与 codex 相同(turn 内等待)。

### 聊天交互与 MissionCrew 权限接管

原生 user-input/permission request 会以独立 JSON 事件持久化，聊天运行状态切换为 `waiting_user`。用户回答通过运行 id 与随机 request id 回传；原始回答只存在于内存中的待处理请求，不写入 run event，避免 secret input 或凭据进入日志。回答完成后原生请求收到 response，运行恢复为 `running`。

统一审批模式的含义：

- `auto`：MissionCrew YOLO。后端仍保持 request-approval 模式，平台逐次自动批准并保存不含敏感回答的审计事件；不使用 Claude `bypassPermissions` 或 Codex `danger-full-access + never` 绕开平台。
- `prompt`：显示权限卡，支持批准一次、拒绝或取消；后端提供可持久化权限建议时额外显示“本会话批准”，Claude 会把原生 `permission_suggestions` 原样回传为 session 范围的 `updatedPermissions`。
- `deny`：平台拒绝请求；Codex 同时使用 `approvalPolicy=never` 与配置的 sandbox，使不可批准的越权操作直接失败。

自动批准和 sandbox 是两层：批准请求不等于忽略文件系统边界。Codex 对额外目录或网络的 `item/permissions/requestApproval` 会回传请求的精确 permission profile；Claude 使用 `updatedInput` 继续获准的工具调用。所有交互都设有与本轮相同的截止时间，超时按取消处理。

Codex 的 workspace-write 沙箱还会把每个可写根下的 `.git`、`.agents`、`.codex` 以及 worktree 解析出的主仓 `.git/worktrees/<名字>` 挂成只读，git 写操作与仓内 Skill 编辑在沙箱内会报 `Read-only file system`。平台不改写这些根：把 `.git` 的子目录列为额外可写根会让沙箱因建占位挂载点失败而起不来，整个 `.git` 放开则暴露 hooks/config。取而代之的是公共上下文「必须遵守」与 manual 第 3 节引导 Agent 对清单内路径的这类失败申请升级重跑，而不是判定环境只读后放弃。

聊天中的每条 Runtime 过程事件都渲染为可折叠项，包括输入、思考、命令、工具结果、日志、用量和交互请求。每个运行卡采用单项展开：首次载入时只展开最新事件；收到新的事件 id 时自动收起上一项并展开新项；用户手动展开任一旧项时会收起同卡片中的其他项。相同事件的流式内容追加不会被误判为新项。普通文本事件在 SQLite 中按 8000 字符物理分段，读取 API 会重组相邻同类分段后再展示，避免长 diff、路径或日志行从任意字符中间形成新的折叠项；权限、提问、用量和后端 Agent 等结构化 JSON 事件始终逐条保留。运行中的流式事件先进 Store 的写缓冲:同一运行连续的同类文本在内存里合并,后台线程约每 0.25 秒一次事务批量落库;读事件、运行转入终态之前先排空缓冲,所以接口与收尾逻辑读到的总是完整内容,运行结束后才到的迟到事件在落库时丢弃。

用量事件在 Runtime 层就统一成 `usage/v1` 结构：provider 用各自的字段表把上报映射为 `turn`（本轮）与 `total`（累计）两个区段，区段内固定字段 `input`/`cache_read`/`cache_write`/`output`/`reasoning`/`total`，另可带 `context_window`、`context_used`（当前上下文占用；一轮多次模型请求时本轮合计会远大于实际占用，前端上下文条优先用它）、`cost_usd`、`tool_uses`、`duration_ms`，`raw` 原样保留上报内容。Codex 取自 `thread/tokenUsage/updated`（last→turn、total→total、modelContextWindow→context_window），pi 取自 `message_end` 的 assistant usage（含 cost.total），Claude 主回合取自 `result`（Anthropic 字段加 total_cost_usd/duration_ms，raw 只留用量相关键），Claude 后台 Agent 的 total_tokens/tool_uses/duration_ms 随 `backend_agent` 事件携带；ACP 工具由协议层在回合结束时发一条，标准字段取自 `session/prompt` 响应的 `usage`（本轮，同一轮的续接 prompt 逐项相加）与最近一次 `usage_update`（used→context_used、size→context_window、USD 的会话累计 cost→cost_usd），厂商私有扩展经 `parse_prompt_usage` 钩子只补缺：grok 的 `_meta.usage`（本轮用量、`costUsdTicks` 按每美元 10¹⁰ ticks 换算、`apiDurationMs`，`_meta.totalTokens` 为上下文占用），trae 的 `_meta._trae/tokenUsage.sessionTotal`（累计）；kimi 不上报用量，不发事件。前端只按这一种结构排版（区段分行、k/M 压缩、上下文占用条、原始上报折叠），没有 `schema` 标记的历史事件原样显示 JSON；新增 Runtime 只需在其 provider 内给出字段表。

### 打印模式 CLI(`CliAdapter`)

未实现原生双向 provider 的工具仍使用打印模式：一次执行 = 一个子进程，按内置命令模板渲染参数，在频道工作目录内启动，收集 stdout/stderr，以退出码判定成败。聊天执行按“频道 × 角色”持久化原生会话 id，每轮用对应 CLI 的 create/resume 参数继续；不同频道或不同角色不会共用会话。同一会话的执行串行化，避免并行轮次交叉。模板统一经 `DEFAULT_COMMANDS` 使用，不接受 Backend 数据覆盖。

每个工具的静态声明（检测可执行名、命令模板、能力、模型清单、effort 兜底档位、升级渠道、ACP 特例）按工具拆在 `runtime/clis/` 子包里，一个工具一个模块（`clis/grok.py`、`clis/kimi.py`…）；`adapters.py` 把声明汇总成 `DEFAULT_COMMANDS`、`ACP_SERVE_COMMANDS`、`KNOWN_CLIS`、`KNOWN_MODELS`、`EFFORT_SUPPORT`、`UPDATE_SPECS` 这些注册表。新增工具时加一个声明模块并追加进 `clis.SPECS` 即可，不需要动执行器；执行行为仍由统一的 `CliAdapter`/`AcpAdapter` 承担，有原生 provider 的工具（claude/codex/pi）执行与 effort 档位在各自 provider 类里。

工具特有行为通过 `CliSpec` 的可选钩子随声明走，`adapters.py` 只做分发：`session_args`（各 CLI 的 create/resume 参数语法）、`apply_permissions`（统一文件系统权限到原生参数的翻译，如 codex 的 `--sandbox` 档位、claude/codebuddy 的只读→plan 模式）、`prepare_env`（opencode 的 `OPENCODE_CONFIG_CONTENT` 目录授权注入）、`parse_model_efforts`（grok 的 `_meta.reasoningEfforts` 厂商扩展解析，ACP 协议层只透传 models 块）、`parse_prompt_usage`（`session/prompt` 响应里的厂商私有用量，如 grok 的 `_meta.usage`、trae 的会话累计）、`locate_binary`/`configured_models`/`update_plan`（pi 的 vendored 安装三件套；声明了 `locate_binary` 的工具视为平台托管安装，服务启动时按当前数据目录重新定位 `binary_path`，数据目录搬迁后不必手工改库）、`account_usage_probe`（grok/kimi 的账户限额探测入口，实现仍在 `usage.py`）、`latest_version`（npm 之外的最新版来源，如 trae 解析 `traecli update check`）。仍留在执行器层的工具相关代码只剩流式输出解析（claude stream-json、codex stderr 进度、opencode/cursor 结构化输出提取）——它们与 `CliAdapter` 的读循环耦合，需要设计独立的解析器接口后再拆。

模板占位符(`render_command`):

- `{prompt}` — 装配好的完整提示词(角色定位、项目上下文、JSON 格式的最近对话与触发消息、按需读取的频道历史文件路径);
- `{model}` — 角色固定的模型;为空时该 token 连同紧邻的 `--model`/`-m` 标志一起移除,即显式使用 CLI 默认模型;
- `{effort}` — 角色固定的推理力度(见下方 Effort 一节);为空时连同紧邻的 `--effort`/`--reasoning-effort`/`-c`/`--config` 标志一起移除;
- `{documents_dir}` — 项目文档库路径的兼容占位符；新模板应使用 `{allowed_dirs}`；
- `{allowed_dirs}` — 当前项目全部本地资源目录与文档库；会展开为重复的 `--add-dir <path>`；
- `{workdir}` — 本次主工作目录，用于需要显式工作根参数的 CLI。

打印模板统一带各 CLI 的非交互参数，保证无头执行不阻塞在终端确认提示上。Copilot、CodeBuddy 会逐个传入额外目录；OpenCode 通过 `OPENCODE_CONFIG_CONTENT.permission.external_directory` 注入精确目录规则，并为 MissionCrew 已授权的项目资源显式设置 `read` / `edit` 为 `allow`，避免其内置的 `.env` 读取询问在无头模式下被自动拒绝。公共上下文同时说明硬路径拒绝后的恢复方式：只能回到已授权根目录使用精确路径，文档资源 URL 直接映射到 `MISSIONCREW_DOCUMENTS_DIR`，不得改为递归搜索共同父目录。若 OpenCode 仍因权限请求停在 `tool-calls`，失败摘要会列出本轮授权根目录与同样的恢复建议，供主控修正材料位置或重派；平台不自动重试，以免重复已经完成的外部写操作。OpenCode 同时显式接收主工作目录，并使用 `--format json --thinking`，把已完成的 reasoning block、工具调用/结果和步骤边界映射为运行过程事件。OpenCode CLI 不提供这些内容的逐 token delta，因此这里显示的是阶段级进度。Cursor print 模式带 `--force`。Claude/Codex 始终使用各自的原生双向 provider。诊断输出尾部落盘到独立 harness 工作区 `.missioncrew/runtime/last-output-<adapter>.log` 便于回查，不在业务代码仓生成日志；频道消息保存 Runtime 返回的完整最终回复，超长内容只在 Web 端视觉折叠。

### ACP stdio(`AcpAdapter`,Grok / kimi / kiro / qoder / trae)

这类 CLI 不接受"命令行传 prompt"的调用方式,而是作为 JSON-RPC 2.0 服务挂在 stdio 上(换行分隔)。固定 serve 命令在 `ACP_SERVE_COMMANDS` 中定义；Grok 以 `grok agent stdio` 启动，并用 `--cwd` 固定项目工作目录；Kimi、Qoder 会在启动 ACP 服务前逐个传入项目额外目录；Trae 在 `initialize` 声明了 `sessionCapabilities.additionalDirectories`，额外目录改随 `session/new`/`session/load` 的 `additionalDirectories` 传入（traecli 0.209 起顶层 `--add-dir` 对 `acp serve` 不生效），清单只在建会话时生效，变化时长驻进程按新签名重启并重新 load；Kiro 使用其 trust-all-tools 模式并由 ACP 权限请求应答完成外部访问。协议流程(`acp.py`):

```text
initialize → session/new|session/load → [session/set_model] → session/prompt
```

- 回复文本来自 `session/update` 通知中的 `agent_message_chunk`,拼接为最终输出;
- 用量:`usage_update` 通知只记录最新的上下文状态(回合外到达也不进自唤醒缓冲),回合结束时与 `session/prompt` 响应的 `usage` 一起归一成一条 `usage/v1` 事件(见「用量事件」);
- `session/load` 应答前的通知属于历史回放（Kimi 不一定带 `isReplay` 标记），只用于 Runtime 恢复上下文，不写进当前运行的正文、思考、工具或后台唤醒事件；收到 load 成功/失败应答后按协议消息顺序恢复实时通知，写入失败/超时也解除隔离。显式 `isReplay` 通知始终过滤；
- Agent 反向发来的 `session/request_permission` 必须应答,否则 Agent 阻塞到内部超时、任务假死。平台无头运行,自动从 Agent 提供的选项里挑安全项:单次允许 > 会话允许 > 单次拒绝;都没有时返回协议错误(不能回 cancelled,那会取消整轮);
- 其余未知的 agent→client 请求返回空结果,避免阻塞;
- 整轮共享一个截止时间,进程 EOF 时让所有等待方立刻失败,不悬挂。

ACP v1 把 `session/prompt` 响应定义为完整 prompt turn 的终止边界：Agent 只能在没有待处理工具调用时返回，取消后的残余 update 也必须先于响应发出；协议没有“响应已经返回、detached task 仍在后台运行并于稍后自动开启新 turn”的统一生命周期。Kimi 当前会在标准工具事件的开放字段中附带 `rawInput.run_in_background=true`，并在 `rawOutput` 返回 `task_id`、`status: running` 与 `automatic_notification`。MissionCrew 识别这一扩展形态后会登记后台任务；若阶段性 `session/prompt` 响应到达时任务仍在运行，平台保持原 chat run、ACP session 锁和事件接收器有效，并在同一原生 session 中发起内部续接 turn，要求 Runtime 使用自身的阻塞等待工具消费任务终态和最终结果。其他 ACP Runtime 若暴露相同开放字段也能复用该兼容路径；未暴露时不能从 ACP v1 推断 detached 生命周期，仍以标准 `session/prompt` 响应为完成边界。

上面的续接机制服务"短后台任务在 turn 内收尾";长后台任务走客户端终端 + 自唤醒。MissionCrew 在 `initialize` 声明 `clientCapabilities.terminal=true` 并实现 `terminal/create|output|wait_for_exit|kill|release`(`_ClientTerminal`):agent 把命令交给客户端执行,**进程归 MissionCrew 持有**,退出时间因此对平台可见;输出超限时按 ACP 约定从头部截断。实测 Grok 会据此把 `background=true` 的命令放进客户端终端并立即结束 turn(阻塞式 `wait_for_exit` 由客户端在进程退出后异步应答,不占协议读取线程),终端退出后 Grok 通过自有扩展(`_x.ai/task_completed` + 注入合成 user message)在 turn 之外自发跑一轮汇报。Runtime 自带的定时器(如 Grok 的 `scheduler_create`)到点时同样在 turn 之外自发跑一轮。turn 之外到达的 `session/update` 进入唤醒管线,与 Claude 后台命令的唤醒共用 `RuntimeManager.set_wake_handler(handler, begin=…)` 的两段回调。ACP 没有自发 turn 的起止标记,平台以**主代理的首个模型输出**(正文、思考或新的 `tool_call`)或 turn 之外的 `terminal/create` 请求为起点,在协议读取线程里**同步**调用 `begin`:ChatEngine 以一条平台消息为锚点落成运行(有已结束的客户端终端时写「后台命令已结束」,没有时写「由 Runtime 自行唤醒」)、签发绑定该运行的 Agent Tool 令牌并返回实时事件接收器。之后的终端请求排在它后面处理,命令执行时令牌文件已就位;子代理残留(带 `parentToolCallId`)和旧工具调用的 `tool_call_update` 不算起点。该轮起的客户端终端归属这个运行:在本轮内结束只记过程事件,本轮结束后才退出的按后台任务登记,`origin_trigger` 指向该轮的平台锚点。收尾仍按静默判定:最后是正文且没有进行中的工具调用时静默 3s 即收尾;工具刚结束、模型还在酝酿下一步时最多等 60s;工具仍在运行(长测试、构建)时最多等 30 分钟。过早收尾会撤销令牌,工具跑完后的平台写操作随之失败。收尾时把输出连同 `run_id` 交给 `handler`(发布汇报或记失败、撤销令牌);进程关闭或退出时以失败 payload 收尾,运行不会悬在 running。`begin` 缺席、返回 None 或抛异常时退回旧路径:事件缓冲,按 3s 静默判定结束后整体交给 `handler` 新建运行并回放。同一 `channel × role` 的常规运行持有执行锁(正在装配或执行)时 ChatEngine 拒绝落成唤醒运行,以免撤销常规运行刚签发的令牌。新运行 turn 开始时会先收尾已落成的唤醒运行并交付未派发的缓冲,自发汇报不会混入其他运行。kimi 同样把后台命令放进客户端终端,终端退出后也会自发跑一轮,但实测(Kimi Code,2026-11)这一轮**只向客户端发 `terminal/*` 与 `session/request_permission` 请求,不推送任何 `session/update`**,正文只留在它自己的会话记录里;平台靠 turn 之外的 `terminal/create` 落成运行,却收不到一个字。因此已落成运行的自发 turn 静默后若没有任何正文,平台在同一会话补发一轮 `session/prompt`,请 Runtime 把这一轮的汇报说出来(不重做已完成的工作):这一轮的 `session/update` 仍按自发 turn 归属,正文与过程事件直接进该运行,应答到达即收尾,不再靠静默判定;补发期间持有该会话的执行锁,常规运行排在它之后。Runtime 还在自发 turn 里时这条 prompt 拿不到正文——kimi 会立刻应答空的 `end_turn`,把它排到自发 turn 之后静默执行,回复同样不推送——所以空应答后隔更久再试(第 n 次后静默 n×90s),最多 3 次,仍无正文才按「未产生可回传输出」记失败。该路径按行为触发,不区分工具:自己推送了正文的自发 turn(Grok)不受影响。trae 二进制同样包含 terminal/* 实现,行为尚未验证。带存活客户端终端的长驻会话不参与空闲回收(关闭客户端会连带杀掉终端进程);自发的一轮不经常规 `session/prompt`,不会刷新会话的最近使用时间,所以已落成运行的自发 turn 同样不回收,空闲时长也从最近一次自发活动(turn 之外的 `session/update`,或 Runtime 向客户端发起的审批、终端请求,不含 `terminal/output` 轮询)算起,否则最后一个后台终端一退出,正在汇报的会话就会被当成闲置关掉。实例快照以 `background_tasks` 上报终端数;服务退出仍会终止全部终端,与 Claude 后台命令口径一致。

聊天场景中，同一“频道 × 角色”的 ACP serve 进程和 `sessionId` 会在 MissionCrew 服务进程内长驻复用；空闲 30 分钟后回收。MissionCrew 重启或进程退出后，平台读取 SQLite 中的会话 id，并且仅当 `initialize.agentCapabilities.loadSession=true` 时调用 `session/load`。Grok 的 load 请求额外传入 `_meta.noReplay=true`，因为 MissionCrew 已持有频道历史，不应把 Grok 保存的旧 `session/update` 重放进当前 Run；接收端还会丢弃 `_meta.isReplay=true` 的历史通知作为防御。Runtime 不支持或无法恢复时，平台明确降级为 `session/new`，并把格式化最近对话随新会话首轮输入补回。

### Agent Tool、公共上下文与压缩

聊天 Prompt 分为两部分：MissionCrew 公共上下文和本轮任务输入。给角色的提示词（公共上下文、本轮输入、注入横幅、`manual.md`、工作区 README、Agent Tool 动作说明与页面对话指令）一律用英文书写；人类可见内容（最终回复、消息、文档、Task 简报）的语言由身份段的 `Language` 一行约定为简体中文，平台发到频道的通知、错误信息与工具回执的 summary 仍是中文。公共上下文按“先读的先给”排列：身份行（角色、频道及其 id、项目与描述、工作目录绝对路径、代码仓、语言约定）→「How to Work」（执行角色与主控各一套五步流程，规则挂在步骤上）→ Agent Tool 调用方式与可用动作 →「Must Follow」（可读写目录、边界、路径失败处理、代码改动走自己的 git worktree、引用规则、Task 快照只读、工作区不进业务仓、Skill 来源）→「Project Materials」（章程、开发准则、准则与 Skill 索引）→「Workspace Overview」（根目录一次、子项相对名与环境变量、手册指引）→ 主控专属的「Orchestrator Duties」（纪律、按需查询、协作链预算）与「Project Inventory」。本轮任务输入以「This Turn's Trigger」标明触发者类型（人类消息、执行角色回报、主控派发、自动化），再给触发消息 JSON；能调用 `message.publish` 的角色每轮还在前面带一段「How Your Reply Is Delivered」，提醒最终回复会自动发布、不要再单独发布一遍。公共上下文明确 MissionCrew 是 Agent harness 而不是业务代码仓，并说明 harness 文件不会进入业务源码。公共区块带内容哈希版本及压缩提示，要求 Runtime 只压缩普通对话、工具过程和任务细节，完整保留最新公共区块。项目或角色设置变更会改变版本；准则与 Skill 的正文不进入 Prompt，也不参与公共上下文哈希，正文修改只在下一轮的本轮输入里附一段「Resource Updates」提示（列出被修改的准则/Skill，要求重新读取），不触发完整重发；name/description 等索引信息变化仍会改变版本。后收到的版本整体替换旧版本。公共上下文按渐进式披露组织：Prompt 只保留必须时刻遵守的规则，平台各动作的用法、面板/数据源/准则/Skill/自动化的格式约定和文件系统边界细节都写在工作区的 `manual.md`（环境变量 `MISSIONCREW_MANUAL`，每轮重新渲染），由 Agent 按需读取。主控看到的角色名册、代码仓、面板、数据源、自动化清单作为「Project Inventory」附在公共区块末尾但不参与哈希，频道只列活跃 id、详情与归档频道走 `channel.list` 动作按需查询；会话保存上次看到的条目版本，条目新增、更新、归档或停用时只在下一轮的本轮输入里列出差异，不触发完整重发。

公共区块并非每轮重发。完整注入只发生在：新会话或恢复降级（附最近对话）、版本变化（附替换旧版本提示）、重注入触发（附刷新提示）。其余复用轮次为增量回合，只发送版本引用头和本轮任务输入。重注入触发有两类：Claude 的 `compact_boundary`/`microcompact_boundary` 事件与 Codex app-server 的 `thread/compacted` 通知会立即持久化压缩标记；对没有压缩信号的 Runtime（ACP、其余打印模式），按增量回合的累计输入/输出字节数与轮数计数兜底，默认约 500k 字节或 20 轮后强制完整重注入，`MISSIONCREW_CONTEXT_REINJECT_BYTES` / `MISSIONCREW_CONTEXT_REINJECT_TURNS` 可覆盖（<=0 关闭对应触发）。每轮的注入模式（完整/增量及原因）作为状态事件上报，便于核对实际发送内容。

Agent Tool 公共区块列出当前角色的动作 scope，并注入 `MISSIONCREW_AGENT_TOOL_URL`、`MISSIONCREW_AGENT_TOKEN_FILE` 和 `MISSIONCREW_AGENT_TOOL_PYTHON`。同一 `channel × role` 的 Run 串行获得执行位；平台随后在稳定令牌路径原子写入绑定该 Run 的 capability，CLI 不提交 `run_id`，API 从已认证 token 确定归属。Run 结束即撤销令牌并删除该文件；Runtime 自发的一轮(Claude 后台命令汇报、ACP 客户端终端汇报或 Runtime 自带定时器触发)在起点经 `begin` 回调落成运行并重新签发令牌，turn 内的写操作与常规 Run 同等鉴权。工具的结构化错误可以在当前 Agent 回合内处理，而最终回复文本块只能在回合结束后解析，因此历史文本块只保留兼容读取。

最近对话 JSON 只进入新建/恢复降级的首轮，正常 resume 不重复回放；完整频道历史、文档、准则、Skills 和 Task 分别位于 `MISSIONCREW_WORKSPACE` 下，并提供对应环境变量。聊天角色新建、修改、移动或删除文档、Task 时使用 `document.publish`、`document.rename`、`document.delete`、`task.create`、`task.update`、`task.brief` 或 `task.delete`；文档执行后扫描只作为迁移兼容，Task 快照不会反向同步。

### Mock(`MockAdapter`)

确定性模拟后端，零成本走通 Channel 协作：触发消息里写「请 @某角色」时，模拟主控会像真实 Runtime 一样执行显式命令 `message.publish`（`mentions` 参数）派发协作，回复正文里的 `@角色ID` 只是普通文字。平台只接受这条显式派发通道，非主控只能提及主控，提及其他角色会被权限拒绝；人类单选角色时直接执行且结果只留在频道，多选角色时只启动主控并保留原始名单供其协调，主控派发的执行结果自动返回主控。测试与演示种子数据使用它。

## 检测与注册

- **检测**(`detect_report`):对检测表逐个 `which` 探测 PATH,已安装的再跑 `--version` 提取语义版本号(输出中匹配不到语义版本就留空——有些安装 shim 会输出无关提示文本);pi 例外,只认平台 vendored 安装(`MC_HOME/pi/vendor`),不探测系统 PATH;
- **注册**(`detect_backends`):一个工具一条注册记录,写入二进制路径、版本、默认能力/档位/成本,并刷新工具自带模型清单:按 `KNOWN_MODELS` 预置(目前只有 claude:`""`(CLI 默认)/haiku/sonnet/opus/fable),声明了 `configured_models` 钩子的工具(pi)则从平台 `models.json` 动态读取;
- Runtime 管理页只呈现工具、版本与安装状态;每条记录有启用开关,停用的 runtime 不能被角色绑定(保存时 400),已绑定角色的执行会明确报"不可用"。

## 角色临时启停

项目角色的 `enabled` 开关只控制新执行入口：停用后，聊天角色栏和提及选择器不再提供该角色，Web 结构化提及、CLI `@[role]`、主控 `message.publish` 和 Task 主控派发都会在后端拒绝或跳过。停用不会删除角色配置、历史消息、Agent Tool 身份或持久 Runtime 会话，也不会中断已经接受的 turn；重新启用后仍可复用原上下文。为保证项目始终有调度入口，当前 `orchestrator_role_id` 不能直接停用，必须先切换到另一个已启用角色。

启停状态只属于人类控制面。主控提示词中的项目角色名册不会列出停用角色；Agent Tool 对停用角色与未知角色统一返回 `role_not_found`，不会向 Agent 暴露“角色已停用”这一状态。

角色编辑器和全局角色模板编辑器都提供「账户用量联动」开关，并明确提示第三方 LLM API 应保持关闭。账户用量联动可以绕过“当前主控不能人工停用”的控制面限制，因为额度耗尽时该主控也无法继续执行。自动停用仍只阻止新 turn，不中断已经接受的执行；页面用「用量联动」「用量停用」和预计恢复时间区分配置与当前状态。

## 模型清单

角色编辑器的模型下拉合并两个来源:

1. **工具自带清单**(`Backend.models`):只有模型名的有序列表,`""` 表示 CLI 默认、排在最前。检测时按 `KNOWN_MODELS` 刷新,pi 改从平台 `models.json` 读取并在 `PUT /api/model-providers` 后同步刷新;两者都**不可编辑**——`POST /api/backends` 不接受 `models` 字段。平台不跟踪单个模型的档位与成本,配额一律按工具级 `cost_per_run` 扣减。
2. **runtime 动态发现**(`list_runtime_models`,服务端缓存 10 分钟,页面内同样只复用 10 分钟;角色编辑器模型下拉旁的 ↻ 经 `GET /api/backends/{id}/models?refresh=true` 强制重探,工具更新或重新检测到二进制/版本变化时服务端缓存作废——工具自己的模型目录也可能在 CLI 没升级时变化,例如 grok 会在联网续期时从 xAI 刷新 `~/.grok/models_cache.json`,新模型只有重探后才进下拉):
   - codex:默认通过 `codex app-server` 的 `model/list` 分页读取当前账号可用目录；协议启动失败时退回 `codex debug models --bundled`；
   - antigravity:`agy models` 返回制表符分隔的模型 slug 与显示名，平台只保留 slug；执行使用 `--model`，空值沿用 CLI 默认；
   - opencode:`opencode models`(行式 `provider/model` 目录,过滤日志噪声行);
   - ACP 工具:一次性会话,从 `session/new` 响应解析模型目录——kimi/trae 形态是 `configOptions` 中 `category=model` 的 select 选项;只给 `models.availableModels` 的形态(`{modelId,...}` 列表,含 `currentModelId`,与 Multica 的解析对齐,如旧版 traecli)同时兼容 `available_models`/`available` 与裸数组;两者都有时以 `configOptions` 为准——traecli 0.209 的 models 块是 `glm-5.3/high` 这类「模型/档位」组合 id,不是可单独选择的模型。Grok 不读取本地凭据的过期时间；首次探测为空或只返回已知的单模型兜底 `grok-4.5` 时,独立重启 CLI 再探测一次,第二次结果无论是否仍为 4.5 都直接采用,不会无限重试;
   - claude:CLI 无枚举命令(`claude` 无 `models` 子命令,`--model` 传错值也不枚举),返回静态目录 `CLAUDE_MODEL_CATALOG`——只列 `--model` 接受的具体型号,按系列与新旧排列;稳定别名在工具自带清单里,不重复出现在这一组;
   - mock:返回工具自带清单。

保存角色时模型必须属于两份清单之一;空模型 = 显式使用 CLI 默认,总是合法。执行时把模型套用到本次执行配置上,**不写回注册表**——注册表始终保持工具级条目。

### 自定义模型接入

除上述两类由工具决定的清单外,用户还可以接入**任意 OpenAI / Anthropic 兼容的 API 端点**(自建推理服务、网关代理、第三方托管),这是平台对外承诺的能力,与"由谁执行"无关。全局设置页的「自定义模型接入」区域负责增删改,一个接入项包含接入名、接口协议、Base URL、API Key 和模型 id 列表;接入后模型以 `接入名/模型 id` 的形态进入角色的模型清单。

对外契约是 `GET/PUT /api/model-providers`:

- **密钥不回传浏览器**:GET 对字面量 apiKey 返回空串并置 `apiKeySaved=true`,只有 `$ENV_VAR` 引用原样返回(它是引用不是密钥);PUT 中某个 provider 的 apiKey 为空即沿用已保存的值,因此编辑界面无需读出明文再写回。
- **保留未展示的字段**:PUT 按 provider 整体覆盖,页面在提交前会合并回原有的额外配置(provider 级 `compat`、模型级 `contextWindow`/`cost` 等),界面没有暴露的字段不会被清掉。
- **写入即刷新**:校验结构、把配置文件收紧到 `0600`,并刷新执行 Runtime 的执行单元清单;响应里的 `executor` 说明该 Runtime 是否已安装启用,页面据此提示先装或先启用。

当前由 pi 执行这些模型,配置落在它的 `models.json`(见上文 pi 小节)。执行后端只由 `missioncrew/api/backends.py` 的 `CUSTOM_MODEL_RUNTIME` 决定,更换时对外接口与页面都不需要改动。

## Effort(推理力度)

部分工具支持按次指定推理力度。档位有两个来源:工具自报的**按模型**档位优先,拿不到时回退到各 provider 声明的静态兜底档位。静态声明随 provider 走(`RuntimeProvider.effort_catalog()`):claude/codex/pi/antigravity 在各自 provider 类里声明,内置 CLI/ACP 执行器负责的 adapter(grok、copilot、kimi、mock)集中在 `adapters.EFFORT_SUPPORT`;`RuntimeManager.effort_catalog()` 把所有声明合并成 `/api/traits` 用的全量目录,注册自定义 provider 即接管对应 adapter 的档位:

- claude:原生 `--effort` 标志,档位 low/medium/high/xhigh/max;
- codex:原生 `turn/start.effort`,档位 minimal/low/medium/high/xhigh/max/ultra(具体模型未必支持全部档位,越界时 app-server 自行报错并照常回流到频道);
- grok:ACP serve 命令上的 `grok agent --reasoning-effort`,静态兜底档位 low/medium/high/xhigh,实际档位按模型动态发现(见下);
- copilot:ACP serve 命令上的 `--effort`,档位 none/minimal/low/medium/high/xhigh/max(模型目录不自报按模型档位,不支持的模型由 copilot 自行忽略);
- kimi:没有命令行档位,走 ACP 标准的会话配置项——`session/new`/`session/load` 应答的 `configOptions` 里 category=`thought_level` 的 `thinking` 选项,每轮 prompt 前经 `session/set_config_option` 在存活会话内切换,改档位不重启长驻进程;静态兜底档位 low/high/max(K3),实际档位按模型动态发现(K2.7 系列只有 on/high,见下);越界档位 kimi 报错(`-32602 Unknown thinking value`)并作为本轮失败回流到频道;
- trae:同 kimi 走会话配置项,选项 id 为 `reasoning_effort`;不声明静态兜底档位,档位全部按模型发现(多数模型 low/high/xhigh,GLM-5.2 只有 high/xhigh;Doubao-Seed-Code、MiniMax、MiMo 等模型没有该选项,下拉禁用),模型留空(CLI 默认)时不提供 effort;越界档位 trae 报 `-32602 Unsupported reasoning effort for selected model`,作为本轮失败回流到频道;
- antigravity:原生 `--effort`，档位 low/medium/high/xhigh/max；`agy models` 返回的多数模型 slug 已内嵌力度后缀（如 `gemini-4-neon-xhigh`），模型目录将其按模型档位收敛为该后缀本身，且启动时不再重复传 `--effort`，避免与 `--model` 冲突；
- pi:映射为 thinking level(`--thinking`/`set_thinking_level`),档位 off/minimal/low/medium/high/xhigh;
- mock:low/medium/high,仅供测试/演示走通链路;
- 其余工具不支持:角色编辑器的 effort 下拉禁用,API 对非空 effort 直接 400。

effort 与模型一样属于角色定义时固定的执行组合：空值 = CLI 默认，总是合法；打印模式执行时经内置命令模板的 `{effort}` 占位符注入，为空时连同紧邻标志一起移除。ACP 工具二选一:serve 命令模板带 `{effort}` 的(grok/copilot)随命令注入,协议层不再重复设置;模板不带的(kimi/trae)由 `AcpAdapter.run` 交给 `acp.run_prompt(effort=…)`,协议层在会话自报了 thought_level 配置项时切换档位,没自报则上报「effort 未生效」状态而不是静默吞掉。

### 按模型动态发现档位

同一个工具的不同模型支持的档位并不一样：grok-4.6 有 low/medium/high/xhigh，grok-4.5 只有 low/medium/high。因此档位不能只按 adapter 记死。

ACP 工具自报按模型档位有两条路,`acp.list_model_catalog()` 都把它和模型目录**在同一次探测里**一起取回——档位表是模型目录的副产品，不额外起进程:grok 在 `session/new` 响应的 `models.availableModels[]._meta` 里自报 `supportsReasoningEffort` 与 `reasoningEfforts`(厂商私有扩展,由 `clis/grok.py` 的 `parse_model_efforts` 钩子解析);kimi 用 ACP 标准的 `configOptions`,但 `session/new` 只给**当前模型**的 `thinking` 取值,而取值随模型变化(K3/K3-256k 为 low/high/max,K2.7 系列为 on/high),所以协议层在同一探测会话里逐模型 `session/set_config_option(model)` 并从应答的 `configOptions` 读回该模型的档位,不需要工具钩子;trae 的 `reasoning_effort` 同理,没有该选项的模型不入表。往上依次是 `adapters.list_runtime_model_catalog()`（按 `EFFORT_ORDER` 规范成低到高，grok 自己按高到低返回）、`RuntimeManager.list_model_catalog()`，最后由 `ApiContext.discovered_catalog()` 连同模型目录一起缓存 10 分钟。

`RuntimeManager.effort_options(backend, model, model_efforts)` 决定最终清单：给定模型在自报表里有档位就用它，否则经 `provider_for()` 回退到该 Backend 的 provider 声明的静态档位。模型留空（CLI 默认模型）也走回退，因为此时并不知道 CLI 最终选哪个模型。自报表由调用方传入（API 用缓存，CLI 现查），这个函数本身不探测 runtime。

角色编辑器的 effort 下拉从 `/api/backends/<id>/models` 的 `efforts` 字段取按模型档位，换模型时重算；角色已存的档位若不在新模型的清单里，保留并标注「该模型不支持」，不静默改写用户配过的值。

这一层校验是必需的，因为 **`grok agent` 不校验档位**：与 codex（app-server 报错并回流到频道）不同，grok 对越界档位不报错，而是静默回落到该模型默认档位（xhigh + grok-4.5 实测落到 high）。放过去用户在频道里看不到任何提示，只能在保存角色时按所选模型拦住。

grok/copilot 的 effort 进的是 ACP serve 命令，改档位会改变 `acp.py` 的 client signature，长驻会话按新命令重启进程，不会沿用旧档位。kimi/trae 的档位不在命令里,每轮 prompt 前 `set_config_option` 覆盖,存活会话直接切换;与模型一样,effort 改回空值(CLI 默认)时不再下发,会话沿用上次设置的档位直到进程回收。

## 升级

`UPDATE_SPECS` 为每个工具声明升级渠道,`update_plan` 按安装方式选择:

- **npm 托管优先**:二进制 realpath 落在 `node_modules/` 下才认定为 npm 托管,此时检查(查询 npm registry `latest`)与更新(`npm install -g <pkg>@latest`)走同一渠道,避免自更新器把新版本装到别处、npm 里的旧副本继续占着 PATH;
- **非 npm 安装**用工具自带的更新子命令(`claude update`、`opencode upgrade` 等),自更新器了解自己的安装方式;
- kimi 的当前 Kimi Code 原生版与 npm 版均从 `@moonshot-ai/kimi-code` 查询最新版,不使用旧 Python `kimi-cli` 的 PyPI 版本;原生安装执行 `kimi upgrade --yes`,跳过服务端无交互 stdin 时的确认提示,npm 安装仍按上面的 npm 托管规则更新。
- copilot 常由 VS Code 扩展托管,非 npm 安装时不提供更新;trae 是原生安装器安装:最新版经 `CliSpec.latest_version` 钩子解析 `traecli update check` 的文本输出,更新执行 `traecli update`(无确认提示)。

约束:更新命令是固定白名单,不拼接用户输入;同一 runtime 的更新持锁互斥(并发请求 409);更新期间该 runtime 不派发聊天执行,避免 Agent 跑在半更新的二进制上;版本比较只认语义版本数字段。

## 执行环境

每次执行的进程环境中，工作目录仍是 Channel workdir（绑定代码仓时就是该仓），平台不会在其中创建 `.missioncrew`。频道绑定目录已不存在时（例如任务 worktree 已清理），装配不会重建它，而是回退到平台数据根内的默认目录 `channels/<频道 id>`，并在公共上下文与主控的频道名册中提示；要继续原目录的工作需先重建目录或新建频道。`MISSIONCREW_WORKSPACE` 指向平台数据根内当前 channel×role 的 harness，集中放置项目资料、Task 快照、角色隔离历史、令牌和 Runtime 诊断。Agent 通过 Agent Tool 发布文档、编辑 Task 和追加状态简报；Task 快照只读，不参与执行后反向同步。Runtime 只能访问 Prompt 明确列出的目录，不应使用 `/tmp`、`/var/tmp` 或其他未授权路径；临时文件使用业务仓约定目录或 `$MISSIONCREW_WORKSPACE/temp`。Channel 中的 Agent 执行不设置时间上限，直到 Runtime 返回、失败或用户主动停止。

环境变量方面，子进程环境是 `host_isolated_environ()` 的结果叠加本次执行的 `cfg.env`（平台注入的 `MISSIONCREW_*`）。服务进程的环境本来会整份铺给 Agent CLI，宿主注入的变量会让子进程以为自己跑在那个宿主里：CLI 去连宿主的 IPC，`git` 去调宿主的 askpass 而在无头执行中挂住。因此 `runtime/base.py` 按“变量来自宿主”剥掉一批——`VSCODE_*`、`CLAUDE_*`、`CURSOR_*`、`TERM_PROGRAM*` 等前缀，以及 `CLAUDECODE`（没有下划线，前缀匹配不到）、`GIT_ASKPASS`、`SSH_ASKPASS`、`GIT_EDITOR`、`PYTHONSTARTUP`、`SSH_AUTH_SOCK`、`SSH_CLIENT`、`SSH_CONNECTION` 这些名字上看不出来源的具体项。

**PATH 和代理设置（`HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`）不在剥离范围内**：PATH 不是污染源，服务同样要靠它探测本机装了哪些 CLI，在启动脚本里重建最小 PATH 会让装在非标准目录的工具被误判为未安装；代理设置剥掉则会让 Agent 的下载退回直连。剥离发生在派发这一层而不是启动脚本，因此无论服务由 `mc start`、前台 `mc serve` 还是测试拉起，Agent 拿到的环境都一致；新增需要屏蔽的变量改 `base.py` 里那份清单即可。

完整的目录职责、历史隔离和内部数据边界见 [Agent harness 工作区与项目资料边界](agent-harness-workspace.md)。

## 接入新工具

1. 实现 `RuntimeProvider` 的 `start`、`stop`、`capabilities` 和 `list_models`，通过 `runtime_manager.register(adapter, provider)` 注册。长驻 provider 还应实现 `shutdown`。若支持账户限额，令 `capabilities().account_usage=true` 并实现 `account_usage()`；provider 必须返回统一快照，不得把凭据、用户身份或上游错误正文放进 `message`。业务层不增加 adapter 条件分支。
2. 如果复用内置打印模式或 ACP executor，只在 Runtime 包内部补充命令模板、会话参数和权限翻译；原始 executor 不对主程序导出。
3. 在 Runtime manager 内补充二进制发现、模型目录和升级策略；模型、effort 与 capability 均通过统一查询接口暴露。
4. 双向协议统一通过 `ExecutionConfig.emit` 输出过程事件，通过 `ExecutionConfig.interact` 请求权限或用户输入；provider 不得直接依赖 Store、FastAPI 或 Web 数据结构。`emit` 只做内存追加，可以在管道读线程里逐个增量直接调用。一轮一进程的 provider 在进程退出后要等管道读线程读到 EOF 再判定结果(`adapters._await_pipe_readers`：仍有新行就继续等，只在长时间无新行或握管道的进程不停写时放弃),最终回复和结果事件往往就在最后几行。
5. 为 provider 增加契约测试，并保留“`missioncrew/runtime` 之外不得导入原始执行器”的架构边界测试。账户限额测试使用脱敏 fixture 和确定性协议进程，不能依赖真实账号或实时额度。
6. Runtime 启动命令属于 provider 实现，不进入 Backend 数据模型；新增工具时同时实现固定命令、权限翻译、会话复用和对应测试。
