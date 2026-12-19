# MissionCrew

中文 | [English](README.en.md)

**把本机已安装的 Agent CLI 组成一支真正会协作的研发团队。**

直接使用你本机已登录的 **Claude Code、Codex、Antigravity、Grok、Cursor、Kimi** 等本地 Agent 与现有订阅（零额外 API 加价），在一个频道里 `@` 一下就能让多个模型协同排查、开发、评审与测试；配合独立版本化的项目准则、Skill、文档库（**绝不污染业务代码仓**），以及定时与事件驱动自动化，让 Agent 自主编排、无人值守地解决 Issue。

```bash
# 安装到本机并后台常驻启动（无需克隆仓库，自动打开浏览器）
uv tool install git+https://github.com/zhaozhaozz/MissionCrew
mc start --open
```

![每个 issue / feature 一个频道；人类一句话提需求，主控派发给开发与测试并汇总](docs/images/chat.jpg)

## 为什么用 MissionCrew

### 1. 复用本地 Agent 与现有订阅，`@` 一下多 Agent 协作，告别来回复制粘贴
- **零二次收费（BYOS）**：直接调度本机已安装的 13 款 Agent CLI（Claude Code、Codex、Antigravity、Grok、Copilot、Cursor、Kimi、Kiro、Qoder、Trae、OpenCode、CodeBuddy 等）和已有订阅，也支持通过 `pi` 接入 OpenAI / Anthropic 兼容的自定义 API；内置 5 家账户限额窗口监控，可按角色自动停用并在额度重置后恢复。
- **同频道共享上下文**：一个需求一个频道，所有 Agent 共读同一份频道历史。`@claude` 和 `@codex` 查完原因，下一句直接 `@kimi` 补回归用例，再也不用在多个终端和聊天窗口之间来回切换、复制粘贴上下文。
- **电脑跑着，手机随时跟进**：局域网打开自动切换移动端布局，随时看进度、批权限、补一句指令。

### 2. 全流程项目开发：准则、Skill、文档库齐备，且绝不污染业务代码仓
- **完整的工程工作台**：每个项目内置独立的 **开发/流程准则（Guidelines）**、**完整 Skill 包**、**版本化文档库（Docs）**、**Issue 化 Task 看板**、**环境化凭据管理**（值不进 Prompt，消息与日志自动脱敏），以及频道多代码仓目录与 **Git Worktree** 登记/Diff 预览。
- **零侵入代码仓**：所有平台数据、工作区、文档和独立 Git 版本历史统一存放在 `~/.missioncrew/`，**不会往你的业务代码仓写入任何平台文件**。
- **不用手工填表**：准则、Skill、文档、频道、看板和自动化脚本，都可以直接用自然语言让 Agent 调用平台工具帮你写好并维护，Web 页面只用来审阅和微调。

### 3. Agent 之间自主协作：可选有主控 / 无主控，多 Agent 自动编排，各展所长
- **按特长组队**：每个角色固定绑定最擅长的 Runtime、模型、推理力度与人设——比如 Claude Opus 做主控与方案设计，Codex 写实现，Claude Sonnet 做 Code Review，Kimi 跑回归测试。
- **有主控模式（自动编排）**：你在频道里一句话提需求，主控按项目准则自动拆解并依次派发给不同角色；每个角色的结果自动回传主控，检视不通过自动打回开发返工，直到全流程通过。
- **无主控模式（并行群聊）**：随时切到无主控，像技术群聊一样同时 `@` 多个不同模型的 Agent 并行诊断、互相 Review、自由接力。

### 4. 定时 + 事件驱动自动化：让 Agent 无人值守解决 Issue
- **多种触发方式**：支持 **Cron 定时脚本**、**外部 Webhook 推送**（独立验签端口）、**GitHub 事件轮询**（只读拉取仓库事件与通知），以及角色自登记的 **一次性回调（Callback）**（到点、频道有新消息、Task 有更新或收到匹配事件时自动唤醒继续干活）。
- **端到端自动解 Issue**：外部 Issue（GitHub / GitCode 等）自动同步成看板卡片 → 命中列的自动处理规则后自动唤醒主控 → 按流程分析、在 Worktree 中修复、跑本地 CI Skill、提 PR 并回写看板状态，人只在需要时介入。

---

## 快速上手

### 安装与启动

**最省事的做法是直接让你的 Agent 来装**：打开你常用的 Agent CLI（如 Claude Code、Codex、Antigravity 等），复制下面这句话发给它即可：

```text
请帮我按 https://github.com/zhaozhaozz/MissionCrew 的 README 在本机安装并后台启动 MissionCrew（如果本机没装 uv 就先帮我装好，再用 uv tool install 安装并通过 mc start --open 启动服务），确认运行正常后告诉我访问地址，并简要介绍下一步怎么检测本地 Agent 和配置协作。
```

想自己动手，按下面的步骤即可。

环境要求：[uv](https://docs.astral.sh/uv/)（会自动准备 Python 3.10+，无需手动折腾 Python 环境），以及本机至少一个已登录可用的 Agent CLI（如 `claude`、`codex`）；使用 pm2 托管或接入 pi 自定义 API 模型时需要 Node.js 18+。

**第一步：安装 `uv`（已安装可跳过）**

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
# macOS 也可以用 Homebrew：brew install uv

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# 如果本机已有 pip，也可以直接装
pip install uv
```

安装完成后重开一个终端窗口（确认 `uv --version` 可用）。

**第二步：安装并长期运行 MissionCrew（推荐，无需克隆仓库）**

```bash
# 安装到本机 PATH（同时提供 mc 与 missioncrew 命令）
uv tool install git+https://github.com/zhaozhaozz/MissionCrew
mc start --open    # 后台常驻启动并打开页面；后续用 mc status / mc logs / mc restart / mc stop 管理

# 后续升级到最新版本
uv tool upgrade missioncrew && mc restart

# 若只想临时试用（不安装，关闭终端即停）
uvx --from git+https://github.com/zhaozhaozz/MissionCrew missioncrew serve --open
```

> 提示：如果安装后提示找不到 `mc` 命令，运行一次 `uv tool update-shell` 并重开终端，即可把 `uv` 工具目录加入 `PATH`。

**从源码仓库开发运行**：

```bash
uv sync            # 创建 .venv 并安装依赖
uv run mc serve    # 启动 Web 服务，默认监听 127.0.0.1:8321（加 --open 自动打开浏览器）
```

打开 `http://127.0.0.1:8321`，进入「全局设置」，在运行时列表点击「重新检测」。平台扫描本机已安装的 Agent CLI 并注册，同时**直接按识别到的各个 Agent 名称创建地位平等的默认角色**（例如 `@claude`、`@codex`、`@antigravity`、`@kimi`，模型与推理力度均用 CLI 默认、不设主控），并自动创建 `default` 项目和 `general` 频道。需要按分工定制角色或指定主控时，随时在「项目设置」里调整。之后的所有操作都在 Web 里完成，下面三个场景由浅入深。

---

### 场景一：复用本地订阅，一个频道里 `@` 多个 Agent 同场协作（开箱即用，无主控）

以前让几个 Agent 协作，要在一个工具里问方案，把回答复制给另一个工具检视，再把意见粘回去。在 MissionCrew 里一个频道就是一个话题，默认就是无主控平等模式，所有 Agent 读的是同一份频道历史，谁接话都不需要你再转述上下文。

1. 侧栏「频道」旁的 ＋ 为这个任务新建一个频道，可以绑定一个或多个本地代码仓目录（以及各仓的 Git Worktree）。
2. 在输入框键入 `@` 选择角色：选单个角色时直接执行；**同时 `@` 多个角色会各自启动、并行回答**（如果项目开启了主控，多选则交给主控统筹）。发送后该频道会记住所点的角色，自动带到下一条消息开头；想换人时直接点另一个角色。
3. 下一句话再 `@` 另一个角色，它能直接读到前面所有回答。「结合 codex 的补充一起改掉」这种话不用再贴原文。

![无主控项目：同时 @claude、@codex 排查同一个问题，再让 Claude 结合 Codex 的补充修复，Codex 检视、Kimi 补用例](docs/images/get-started/multi-agent.jpg)

图中人类同时 `@claude` 和 `@codex` 排查订单接口变慢，两边分别找到 N+1 查询和缺失索引两个原因；接着 `@claude` 结合 Codex 的补充一起修复，再让 `@codex` 检视、`@kimi` 补回归用例，全程没有复制粘贴。

**在手机上继续**：服务默认只监听本机。需要在手机上看进展或补一句指令时，用 `uv run mc serve --host 0.0.0.0`（pm2 托管时用 `MISSIONCREW_HOST=0.0.0.0 scripts/serve.sh start`）启动，手机连到同一局域网后打开 `http://<电脑的局域网 IP>:8321`，页面会自动切换到手机布局。平台没有身份验证，只在可信网络中这样做，详见 [SECURITY.md](SECURITY.md)。

<img src="docs/images/get-started/mobile.jpg" width="300" alt="手机上打开同一个频道">

### 场景二：定制准则与 Skill，让主控自动编排全流程（有主控）

**流程准则、Skill 和文档库都不用自己动手写，也不污染业务代码仓**：在聊天里把你的流程和要求讲给主控，它会调用平台动作直接写好准则和 Skill（全部存在 `~/.missioncrew/` 并独立 Git 版本管理），把链接贴回频道，你在页面上审阅、微调即可（无主控项目里任何角色都能做这些配置）。配好之后只需一句话提需求，主控就按流程把任务依次交给不同角色，分析 → 开发 → 检视 → 测试 → 上库一路推进，人只在开头提需求、在结尾验收。

1. **按特长配角色，并指定一个主控**。默认项目是无主控平等模式；需要多角色自动流水线编排时，在「项目设置」按分工创建或调整角色（比如 `@lead` 主控和分析用 Claude Opus、`@dev` 开发用 Codex、`@reviewer` 评审用 Claude Sonnet、`@tester` 测试用 Kimi），并在「项目设置 → 项目信息」将项目主控角色选为 `@lead`。

   ![项目设置：项目主控角色选为 @lead](docs/images/get-started/orchestrator.jpg)

2. **让主控写流程准则**。在频道里说「把分析、开发、检视、测试、上库五个阶段写成准则 dev-workflow，写清每个阶段谁负责、做到什么算完成」，主控会用 `guideline.save` 写好并贴回链接。之后想调整，在准则页右下角的「页面对话」里说一句就行；也可以在侧栏「准则」的 ＋ 自己写。准则列表会进入每个角色的上下文，主控据此决定派发顺序。

   ![准则 dev-workflow：分析、开发、检视、测试、上库五个阶段分别由哪个角色负责、要做到什么](docs/images/get-started/guideline.jpg)

3. **让主控写 Skill**。同样一句话：「把本地 CI 写成 Skill local-ci，依次跑 ruff、mypy、pytest，三步都通过才算成功」，主控会用 `skill.save` 生成 `SKILL.md`。手上已有现成的 Skill 包时，在 Skill 页上传 ZIP、导入本地目录，或者直接把目录复制到页面显示的投放目录，平台会自动发现并用 Git 管理版本，详见 [项目 Skill 目录](docs/skills.md)。图中的 `local-ci`、`code-review`、`git-commit` 分别对应流程里的本地自测、检视清单和提交规范。

   ![Skill 页：local-ci 的完整目录与 SKILL.md 预览](docs/images/get-started/skills.jpg)

4. **一句话启动全自动编排**。在频道里不 `@` 任何角色，直接描述需求，消息默认交给主控。主控按准则逐个派发，每个角色完成后结果自动交回主控；检视发现问题时主控把它退回开发，直到所有阶段通过。

   ![主控按 dev-workflow 依次派发：分析、开发、检视（退回修复一次）、测试、上库，最后汇总](docs/images/get-started/workflow.jpg)

### 场景三：定时与事件触发自动化，让 Agent 无人值守解决 Issue

**同步脚本和看板同样可以让主控来写**，你只需要说清要同步什么、怎么处理，再在看板上点一下开启自动处理规则。自动化同时支持 **Cron 定时**、**外部 Webhook 推送**（独立验签端口 8322）和 **GitHub 事件轮询**；配合看板的自动处理规则与角色一次性回调（Callback），就能搭出一条无人值守的 Issue 自动修复流水线，原理见 [定时自动化、事件触发与任务自动处理](docs/automation.md)。

1. **让主控写同步或事件处理脚本**。例如在频道里说「写一个自动化脚本，每 30 分钟用 gh 把 acme/webshop 的 Issue 同步成数据源 github，已关闭的标为已完成」，主控会用 `automation.save` 保存脚本并设好 cron（也可以订阅全局设置的 Webhook 来源或 GitHub 轮询来源，收到 Issue/PR 事件即时触发）。脚本用 `gh issue list` 拉取 Issue，整理成卡片后调用平台动作 `board_source.save`。平台每次运行都签发一次性令牌，脚本只能调用白名单里的动作；运行记录里能看到每次的退出码和输出。

   ![自动化脚本：每 30 分钟同步一次 GitHub Issue，下方是运行记录](docs/images/get-started/automation.jpg)

   同步是按 Issue 编号合并的：卡片带了的字段才更新，没带的保留本地值。所以脚本只给已关闭的 Issue 带 `status: 已完成`，打开的 Issue 不带状态——新 Issue 落进第一列「待处理」，之后主控、Agent 推进的「处理中 / 待验证」不会被下一次同步冲掉。完整合并规则见 [docs/automation.md](docs/automation.md)。

   <details>
   <summary>同步脚本示例</summary>

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   LIMIT=1000
   gh issue list --repo acme/webshop --state all --limit "$LIMIT" \
     --json number,title,body,state,labels,url > issues.json
   # 本次没出现的任务会被删除，条数到了上限可能没拉全，宁可失败也不拿半份列表同步
   [ "$(jq length issues.json)" -lt "$LIMIT" ] || { echo "Issue 超过 $LIMIT 条，请调大 LIMIT" >&2; exit 1; }

   # 只给已关闭的 Issue 带 status；打开的不带，保留本地状态（新任务默认落在第一列）
   jq '[.[] | {
         id: ("#" + (.number | tostring)),
         title: ("#" + (.number | tostring) + " " + .title),
         summary: (.body // "" | .[0:300]),
         labels: [.labels[].name],
         url: .url
       } + (if .state == "CLOSED" then {status: "已完成"} else {} end)]' issues.json > cards.json

   jq -c '{id: "github", name: "GitHub Issues",
     columns: [{value: "待处理"}, {value: "处理中"}, {value: "待验证"}, {value: "已完成"}],
     cards: .}' cards.json \
     | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call board_source.save --arguments-file -
   ```

   </details>

2. **建看板、设自动处理规则**。看板同样可以让主控用 `dashboard.save` 建好并绑定 `github` 数据源，也可以在侧栏「面板」自己新建；同步进来的 Issue 就是普通 Task，按状态分列显示。自动处理规则由你在看板上设置：点「待处理」列头的 ⚡，写下处理要求并 `@` 负责的角色，之后新同步进来的任务只要命中这一列的标签表达式，就会自动派发。规则只对新建的 Task 生效，建议先手动运行一次脚本、把存量 Issue 同步进来，再开启规则，避免存量 Issue 一次性全部派发。

   ![GitHub Issues 看板：按 待处理 / 处理中 / 待验证 / 已完成 分列](docs/images/get-started/issue-board.jpg)

   <img src="docs/images/get-started/task-rule.jpg" width="640" alt="「待处理」列的自动处理规则：交给 @lead 判断类型，缺陷按 dev-workflow 修复并上库">

3. **无人值守自动完成**。新 Issue 命中规则后，平台以「Task 自动规则」的身份把任务详情发到频道。主控按 `dev-workflow` 调度分析和修复，完成后在 Issue 下回复，并用 `task.brief` 回写状态，看板上的卡片随之流转到「待验证」。人只需要在频道里看进展，必要时插一句话。

   ![#231 被自动派发给主控：分析、修复、创建 PR，最后回写任务状态为待验证](docs/images/get-started/auto-dispatch.jpg)

---

## 支持的本地 Agent

「重新检测」按下表逐个探测本机 PATH（pi 例外，见下文），一个工具一条注册记录；角色固定绑定某个 runtime 与模型，直接复用本机已有订阅与登录态。接入方式分三类：

- **原生协议**：claude、codex、pi、Antigravity 各有专用 provider，对接结构化事件、会话恢复与推理力度；工具提供双向协议时支持交互审批；
- **ACP stdio**：CLI 作为长驻 JSON-RPC 服务挂在 stdio 上，平台自动应答其权限请求；
- **打印模式**：通过内置命令模板传递 prompt，用各工具的 session/resume 参数恢复会话。

| CLI | adapter | 接入方式 |
|---|---|---|
| `claude` (Claude Code) | `claude_code` | 原生双向 stream-json；自带 haiku / sonnet / opus / fable 别名清单 |
| `codex` (OpenAI Codex) | `codex` | 原生 app-server；模型清单从当前账号动态读取 |
| `agy` (Google Antigravity CLI) | `antigravity` | 原生 headless stream-json；会话续接、模型发现与 low / medium / high 推理力度 |
| `pi` | `pi` | 原生 RPC（平台 vendored 安装）；承接自定义 API 模型 |
| `grok` (Grok Build) | `grok_build` | ACP stdio |
| `copilot` (GitHub Copilot CLI) | `copilot` | ACP stdio |
| `kimi` (Kimi CLI) | `kimi` | ACP stdio |
| `kiro-cli` (Kiro) | `kiro` | ACP stdio |
| `qodercli` (Qoder) | `qoder` | ACP stdio |
| `traecli` (Trae) | `trae` | ACP stdio |
| `opencode` | `opencode` | 打印模式 |
| `cursor-agent` (Cursor) | `cursor` | 打印模式 |
| `codebuddy` | `codebuddy` | 打印模式 |

Antigravity 需先安装[官方 CLI](https://antigravity.google/docs/cli/getting-started/)，运行一次 `agy` 完成登录，再点「重新检测」并为角色选择 `antigravity`。无头执行支持自动批准，不支持交互审批、强制只读或禁止网络；这些策略会在启动前明确报错。

协议流程、检测与升级机制、模型清单来源、新工具接入步骤见 [docs/runtimes.md](docs/runtimes.md)。

### 接入 API 模型（通过 pi 实现）

除本机 CLI 外，MissionCrew 也支持直接接入 **OpenAI / Anthropic 兼容的 API**——自建推理服务、网关代理、第三方托管都可以，接口协议支持 OpenAI Chat Completions、OpenAI Responses、Anthropic Messages 和 Google Generative AI。这类模型由 [pi](https://www.npmjs.com/package/@mariozechner/pi-coding-agent) 执行：平台不重写 agent 循环，复用 pi 的工具执行与会话管理，通过它的 RPC 模式对接。接入步骤：

1. **安装 pi**。pi 由平台以 vendored 方式装在数据目录内，检测只认这份安装、不探测系统级 pi。首次使用需要 Node.js/npm，手动装一次（数据目录不是默认值时替换路径前缀）：

   ```bash
   npm install --prefix ~/.missioncrew/pi/vendor --no-fund --no-audit @mariozechner/pi-coding-agent@latest
   ```

   然后在「全局设置」点「重新检测」注册并启用 `pi`；之后的升级由该页的「更新」按钮完成，只写 vendor 目录，不会 `-g` 污染全局。
2. **添加接入**。在「全局设置 → 自定义模型接入」新增一条：接入名、接口协议、Base URL、API Key（字面量或 `$ENV_VAR` 引用，密钥不会回传浏览器）和模型 id 列表。
3. **绑定角色**。保存后模型以 `接入名/模型id` 的形态出现在角色编辑器的模型清单中，给角色选择 runtime `pi` 和该模型即可使用。

接入配置落在数据目录的 `pi/agent/models.json`（权限 0600），会话文件在 `pi/sessions`，不读写 `~/.pi`。对接细节见 [docs/runtimes.md](docs/runtimes.md) 的「pi RPC 与裸 API 接入」与「自定义模型接入」两节。

---

## 核心概念

MissionCrew 为 Agent 提供统一的 Agent Tool 命令接口，Agent 可以直接操作平台资源：

- **Project(项目)**：项目之间配置、代码仓、准则、Skill 与文档隔离，方便同时推进多项工作
- **Runtime(运行时)**：本机安装的 Agent CLI（Claude Code、Codex、Antigravity 等），自动发现，所有项目共享
- **Role(角色)**：固定绑定的 Runtime/模型 + 人设定位，比如架构、开发、评审、测试各自用最擅长的模型
- **Orchestrator(主控 / 无主控)**：可指定一个角色作为主控，未 `@` 任何角色的消息默认交给它，其他角色的回复也会自动交回它继续编排；也可切换为「无主控」，所有角色都拥有管理权限但互不派发，由人类 `@` 单个或多个角色并行协作
- **Channel(频道)**：协作上下文单元，所有 Agent 共享频道历史；可登记一个或多个本地代码仓目录及关联 Git Worktree
- **Guidelines(准则)** & **Skills**：项目级（可继承全局）的流程约束与可复用能力包，独立 Git 版本管理、不进业务仓，索引自动注入上下文
- **Docs(文档库)**：每个项目独立的版本化文档库，用于存放设计稿、调研记录、验收报告等不适合进代码仓的资料
- **Automation(自动化)**：支持 Cron 定时、外部 Webhook 推送、GitHub 事件轮询或手动触发脚本，调用平台接口驱动看板与协作流水线
- **Credentials(凭据)**：按环境保存给 Agent 用的 token、密码与配置（全局共享 + 项目覆盖）；通过工作区凭据文件注入，值不进 Prompt，消息与日志自动脱敏；缺凭据时 Agent 发起表单请人填写，不在聊天里索要
- **Callback(回调)**：角色登记的一次性回调，到点、频道有新消息、Task 有更新或收到匹配的 Webhook/GitHub 事件时自动在原频道唤醒角色继续执行；比 Runtime 自带定时器可靠，人在频道里看得见、能取消

**这些资源不需要人类手动管理。** 频道、Task、文档、准则、Skill、面板、自动化脚本，主控（或无主控项目里的任意角色）都能通过 Agent Tool 自己创建和维护：在聊天里说「把登录改造拆成几个 Task，建个频道跟进」「把刚才的结论整理成文档」「把这次的测试要求写进准则」，Agent 就会调用对应动作完成，并把链接贴回频道。Web 页面主要用来查看、审阅和偶尔手工调整。

详细文档的目录与简介见 [docs/README.md](docs/README.md)，每篇都有中英两个版本。英文版会自动复制进每个 Agent 的工作区，角色遇到平台机制问题时会自行查阅。

## 页面导览

- **聊天协作**：顶部的项目切换器是所有页面的第一入口。在频道聊天框里直接提需求默认交给主控；键入 `@` 弹出角色选择器（选单个直接执行；选多个时有主控项目交给主控统筹，无主控项目各自并行启动；手动打出的 `@xxx` 只是普通文字）。
- **频道与工作区**：侧栏可创建、归档、删除频道，频道可登记多个本地代码仓目录与关联 Git Worktree（AI 自建 worktree 后也可通过 `channel.update` 自动登记）；频道标题行提供「工作区 N」弹层按需查看各目录分支与未提交变更并一键打开右侧代码/Diff 预览，「⏰ N」查看并取消等待中的回调，输入区提供「停止 Agent / 停止全部」。
- **Task 看板**：Task 类似 Issue，支持状态与 `属性: 值` 高级标签、频道绑定和追加式状态简报，看板列支持标签表达式与按属性分列。外部列表（如 GitHub / GitCode Issue）经数据源同步成同一种 Task，同步只更新卡片带了的字段，不覆盖本地推进的状态。点击「交给 Lead 处理」即在绑定频道向主控发消息，复用于常规聊天协作。
- **项目设置**：维护角色（含「仅人工点名」隔离开关）、多篇准则 Markdown、完整 Skill 包、版本化文档库、凭据环境与自定义面板。文档、准则和完整 Skill 包均由独立 Git 管理版本，支持历史对比与恢复；删除的内容统一进入项目回收站。
- **全局设置**：维护新项目角色模板、Runtime 列表（安装状态、版本、启停、在线升级、模型清单）、自定义模型接入、全局凭据与 Webhook / GitHub 轮询来源。
- **运行状态**：查看全局 Runtime 实例、调用历史，以及本机已登录 Codex、Claude、Antigravity、Kimi、Grok 账户的限额窗口与重置时间；角色可逐个开启用量联动，额度耗尽时自动停用、重置到点自动恢复。
- **任务结束通知**：侧栏项目名后的铃铛开关当前项目的浏览器通知，一条协作链全部结束后页内提示或弹系统通知并支持点击直达频道（系统通知要求 HTTPS 或 localhost，局域网 http 地址下以页内提示和标签标题计数提醒）。

## 安全与数据目录

**平台没有任何身份验证**，Web/API 能浏览本机目录、调度 Agent 执行命令，因此 `mc serve` 默认只监听本机 `127.0.0.1`。需要从局域网其他设备访问时显式传 `--host 0.0.0.0`（或设置环境变量 `MISSIONCREW_HOST`），并且只在可信网络中这样做，绝不要暴露到公网；详见 [SECURITY.md](SECURITY.md)。聊天执行并发上限默认 16，可用 `--chat-workers <N>` 或环境变量 `MISSIONCREW_CHAT_MAX_WORKERS` 调整。自动化脚本的 webhook 走单独的端口（默认 8322），上面只有验签后触发脚本这一个入口；需要让 GitHub 等外部系统推送事件时只转发这个端口，见 [docs/automation.md](docs/automation.md)。

平台数据（SQLite、文档库、Agent 工作区、pm2 日志）默认放在用户主目录的 `~/.missioncrew/`，可用环境变量 `MISSIONCREW_HOME` 覆盖，pm2 部署配置跟随同一变量；**业务代码仓内不会被写入任何平台文件**。

## 后台常驻运行

### 内置后台管理（推荐，无需克隆仓库或安装 pm2）

通过 `uv tool install` 安装后，可以直接用 `mc` 管理本机后台服务（服务状态与日志均落在数据目录 `~/.missioncrew/`，不依赖源码目录）：

```bash
mc start --open                          # 后台启动并打开浏览器（局域网访问加 --host 0.0.0.0）
mc status                                # 查看进程状态、健康检查与活动中的 Agent 数量
mc logs -n 100                           # 查看最近 100 行日志（加 -f 实时跟踪）
mc restart                               # 重启（保留上次监听参数并继承当前终端最新 PATH）
mc stop                                  # 优雅停止（存在活动 Agent 时默认拒绝，加 -f 强制停止）
```

### 用 pm2 常驻运行（源码仓库部署）

在源码仓库中也可以交给 [pm2](https://pm2.keymetrics.io/) 托管（支持崩溃自动拉起）。仓库提供统一入口 `scripts/serve.sh`（配置在 `ecosystem.config.cjs`，服务名 `missioncrew`，用 `.venv/bin/python -m missioncrew.cli serve` 启动），不要再用 `nohup`/`setsid` 手工拉起：

```bash
npm install -g pm2          # 一次性安装 pm2

scripts/serve.sh start      # 启动(默认只监听本机;局域网访问用 MISSIONCREW_HOST=0.0.0.0 scripts/serve.sh start)
scripts/serve.sh status     # 查看 pm2 状态(等价 pm2 status missioncrew)
scripts/serve.sh logs 100   # 查看最近 100 行日志
scripts/serve.sh restart    # 重启
scripts/serve.sh stop       # 停止
```

几条约定：

- 服务按常规继承调用方的环境变量，尤其是完整的 PATH——Runtime 检测靠它探测本机装了哪些 Agent CLI；新安装了 CLI 后执行 `scripts/serve.sh restart`（带 `--update-env`），新工具才会被检测到。宿主终端注入的变量（`VSCODE_*`、`CLAUDE_*`、`GIT_ASKPASS`、`SSH_AUTH_SOCK` 等）由派发层在启动 Agent 子进程前统一剥离，与启动方式无关。
- 日志由 pm2 接管 stdout/stderr，写到数据目录的 `server.log`（默认 `~/.missioncrew/server.log`）。
- 健康检查请访问 `/api/overview` 这类会读取数据库的接口；首页是静态 HTML，返回 200 不代表服务正常。
- 重启或停止前先确认没有正在执行的 Agent：「运行状态」页没有运行中的实例，频道里没有排队或运行中的任务。pm2 停服时会给服务最多 30 秒优雅退出，逐个结束常驻的 CLI 会话。

## 许可证

本项目以 [MIT License](LICENSE) 发布。

## 致谢

本项目受 [multica](https://github.com/multica-ai/multica)、[hapi](https://github.com/tiann/hapi) 及其他 happy 系应用的启发。

感谢 [linux.do](https://linux.do/) 社区。
