# MissionCrew

中文 | [English](README.en.md)

**把本机已安装的 Agent CLI 组成一支真正会协作的研发团队。**

直接使用你本机已登录的 **Claude Code、Codex、Antigravity、Grok、Cursor、Kimi** 等本地 Agent 与现有订阅（零额外 API 加价），在一个频道里 `@` 一下就能让多个模型协同排查、开发、评审与测试；配合独立版本化的项目准则、本地 Skill、文档库（**绝不污染业务代码仓**），以及 GitHub 事件驱动自动化，让 Agent 自主编排、无人值守地响应与解决 Issue。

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

### 2. 全流程项目开发：准则、本地 Skill、文档库齐备，且绝不污染业务代码仓
- **完整的工程工作台**：每个项目内置独立的 **开发/流程准则（Guidelines）**、**本地 Skill 包管理**（支持导入已有本地目录/ZIP 或由 Agent 生成）、**版本化文档库（Docs）**、**环境化凭据管理**（值不进 Prompt，消息与日志自动脱敏），以及频道多代码仓目录与 **Git Worktree** 登记和 Diff 预览。
- **零侵入代码仓**：所有平台数据、工作区、准则、Skill 和项目文档及其独立 Git 版本历史统一存放在 `~/.missioncrew/`，**不会往你的业务代码仓写入任何平台文件**。
- **不用手工填表**：准则、Skill、文档、频道和自动化脚本，都可以直接用自然语言让 Agent 调用平台工具帮你写好并维护，Web 页面只用来审阅和微调。

### 3. Agent 之间自主协作：可选无主控 / 有主控，多 Agent 自动编排，各展所长
- **开箱即平等协作（无主控）**：首次检测本地 CLI 后直接按各 Agent 名称建好地位平等的默认角色（如 `@claude`、`@codex`、`@kimi`），默认无主控，像技术群聊一样同时 `@` 多个模型并行排查、互相 Review、自由接力。
- **按特长组队自动编排（有主控）**：需要全自动流水线时，为角色分别绑定最擅长的 Runtime、模型与人设（如 Claude Opus 做主控与架构、Codex 写实现、Claude Sonnet 做评审、Kimi 跑回归测试）并指定主控；一句话提需求，主控按准则自动拆解、派发、验收、打回返工，一路推进到交付。

### 4. GitHub 事件驱动 + 定时自动化：让 Agent 无人值守响应 Issue 与 PR
只需配置一个 GitHub Token（**无需公网 IP，也不需要仓库管理员权限去配 Webhook**；有公网入口同样支持独立 8322 端口的验签 Webhook），MissionCrew 就能只读监听指定仓库的新 Issue、评论、PR 打开/评审/合并以及账号被 `@` 的通知。事件一到自动触发脚本直接唤醒频道里的 Agent——**有人提了新 Issue、在评论里 `@` 了你、或发起 PR，Agent 几分钟内就能自动在独立 Worktree 里复现分析、写修复、跑本地测试 Skill、把排查结论沉淀到项目文档库，并提交 PR 或回复评论**；配合 Cron 定时巡检与角色自登记的一次性回调（例如等 PR 合并或 CI 通过后再继续下一步），你只需要在频道里看进展、必要时插一句。

---

## 快速上手

### 安装与启动

**最省事的做法是直接让你的 Agent 来装**：打开你常用的 Agent CLI（如 Claude Code、Codex、Antigravity 等），复制下面这句话发给它即可：

```text
请帮我按 https://github.com/zhaozhaozz/MissionCrew 的 README 在本机安装并后台启动 MissionCrew（如果本机没装 uv 就先帮我装好，再用 uv tool install 安装并通过 mc start --open 启动服务），确认运行正常后告诉我访问地址，并简要介绍下一步怎么检测本地 Agent 和配置协作。
```

想自己动手，按下面的步骤即可。

环境要求：[uv](https://docs.astral.sh/uv/)（会自动准备 Python 3.10+，无需手动折腾 Python 环境），以及本机至少一个已登录可用的 Agent CLI（如 `claude`、`codex`）；仅在通过 `pi` 接入自定义 API 模型时需要 Node.js 18+。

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

打开 `http://127.0.0.1:8321`，进入「全局设置」，在运行时列表点击「重新检测」。平台扫描本机已安装的 Agent CLI 并注册，同时**直接按识别到的各个 Agent 名称创建地位平等的默认角色**（例如 `@claude`、`@codex`、`@antigravity`、`@kimi`，模型与推理力度均用 CLI 默认、不设主控），并自动创建 `default` 项目和 `general` 频道。需要按分工定制角色或指定主控时，随时在「项目设置」里调整。

---

### 场景一：复用本地订阅，一个频道里 `@` 多个 Agent 协同排查与沉淀文档（开箱即用，无主控）

以前让几个 Agent 协作，要在一个工具里问方案，把回答复制给另一个工具检视，再把意见粘回去。MissionCrew 默认就是无主控平等模式，一个频道就是一个话题，所有 Agent 读的是同一份频道历史，谁接话都不需要你再转述上下文。

1. **绑定工作目录**：在「项目设置」添加本地代码仓，侧栏「频道」旁点 ＋ 新建频道并绑定目录（支持一次登记多个代码仓目录或各仓的 Git Worktree；Agent 自建 worktree 后也会自动登记到频道，点标题行「工作区」即可按需看分支和 Diff）。
2. **并行 `@` 多个 Agent 协同**：在输入框键入 `@` 选择角色——选单个直接执行；**同时 `@` 多个角色会各自启动、并行回答**。发送后频道会记住本次选择，换人时直接点另一个角色。
3. **接力修复并沉淀进文档库**：下一句直接 `@` 另一个角色，它能直接读到前面所有回答，不用复制原文；排查完顺手说一句「把刚才的根因分析与方案整理成文档发布」，Agent 会调用 `document.publish` 写入**项目独立版本化文档库**（支持历史 Diff 与回滚，**绝不往业务代码仓写杂文件**）。

![无主控项目：同时 @claude、@codex 排查同一个问题，再让 Claude 结合 Codex 的补充修复，Codex 检视、Kimi 补用例](docs/images/get-started/multi-agent.jpg)

图中人类同时 `@claude` 和 `@codex` 排查订单接口变慢，两边分别找到 N+1 查询和缺失索引两个原因；接着 `@claude` 结合 Codex 的补充一起修复，再让 `@codex` 检视、`@kimi` 补回归用例，全程没有复制粘贴。

**在手机上继续**：服务默认只监听本机。需要在手机上看进展或补一句指令时，用 `mc start --host 0.0.0.0`（或 `mc restart --host 0.0.0.0`）启动，手机连到同一局域网后打开 `http://<电脑的局域网 IP>:8321`，页面会自动切换到手机布局。平台没有身份验证，只在可信网络中这样做，详见 [SECURITY.md](SECURITY.md)。

<img src="docs/images/get-started/mobile.jpg" width="300" alt="手机上打开同一个频道">

### 场景二：融合项目准则、本地 Skill 与文档库，让主控全流程自动编排（有主控）

当项目需要稳定的研发流水线时，可以把**角色分工、流程准则、本地 Skill 和项目文档库**组合起来。这些资产全部存放在 `~/.missioncrew/` 并用独立 Git 管理版本，**零污染业务代码仓**，而且几乎都能在聊天里用自然语言让 Agent 帮你建好。

1. **按特长配角色，并指定主控**。在「项目设置」按分工创建或调整角色（比如 `@lead` 主控和分析用 Claude Opus、`@dev` 开发用 Codex、`@reviewer` 评审用 Claude Sonnet、`@tester` 测试用 Kimi），并在「项目设置 → 项目信息」将主控选为 `@lead`。

   ![项目设置：项目主控角色选为 @lead](docs/images/get-started/orchestrator.jpg)

2. **一句话写好流程准则（Guidelines）**。在频道里说「把分析、方案写进文档库、Worktree 开发、检视、测试、上库写成准则 `dev-workflow`，写清每个阶段谁负责、做到什么算完成」，主控会调用 `guideline.save` 落盘并贴回链接。准则索引会自动注入每个角色的上下文，主控按它推进各阶段；后续在准则页右下角「页面对话」说一句即可迭代。

   ![准则 dev-workflow：分析、开发、检视、测试、上库五个阶段分别由哪个角色负责、要做到什么](docs/images/get-started/guideline.jpg)

3. **复用本地 Skill 或生成新 Skill**。你手上已有的本地 Skill 目录，可以在「Skills」页直接**导入本地目录**、上传 ZIP，或直接复制到页面显示的投放目录，平台自动发现并纳入 Git 版本管理（也可设成全局 Skill 跨项目继承，详见 [项目 Skill 目录](docs/skills.md)）。没有现成的也可以一句话让主控写：「把本地 CI 写成 Skill `local-ci`，依次跑 ruff、mypy、pytest，三步都通过才算成功」。图中的 `local-ci`、`code-review`、`git-commit` 分别对应自测、检视清单和提交规范。

   ![Skill 页：local-ci 的完整目录与 SKILL.md 预览](docs/images/get-started/skills.jpg)

4. **一句话触发全流程自动协作与文档沉淀**。在频道里直接提需求（不 `@` 任何人，默认交给主控）。主控按准则依次派发：调研和设计文档直接由 Agent 发布到项目文档库留档，代码改动在独立 Git Worktree 里完成，检视发现问题自动退回开发返工，测试通过后汇总验收结果。

   ![主控按 dev-workflow 依次派发：分析、开发、检视（退回修复一次）、测试、上库，最后汇总](docs/images/get-started/workflow.jpg)

### 场景三：GitHub 事件驱动自动化，让 Agent 无人值守响应 Issue 与 PR

配好本地准则、Skill 和文档库之后，接上 **GitHub 事件触发**就能让整个 Agent 团队自己“听着仓库动静干活”——无需手工把 Issue 同步来同步去，事件一到直接进频道启动对应角色（完整机制与外部 Webhook 接入见 [自动化与事件触发](docs/automation.md)）。

1. **保存 GitHub Token 并新建 GitHub 轮询来源（无需公网地址）**。在「全局设置 → 凭据」新建 `GITHUB` 环境并填入 `TOKEN`（只经工作区凭据文件注入，脚本和 Agent 里的 `gh` / `git` 自动复用该身份，值不进 Prompt、日志自动脱敏）。接着在「全局设置 → Webhook 来源」点击「＋ 新建 GitHub 轮询来源」，选定该身份、设置轮询间隔（默认 60 秒）并按需勾选账号通知（被 `@`、被指派、被请求 Review）。
   > 如果机器有公网入口或隧道，也可以改用外部 Webhook 来源，只对外暴露专用 `8322` 验签端口实现秒级触发，两者脚本写法完全一致。

2. **一句话让主控写事件触发脚本并订阅仓库**。不用手写脚本，也不必在来源里写死仓库——直接在频道里说：「写一个自动化脚本订阅 `github` 来源，监听 `acme/webshop` 的 `issues` 和 `pull_request` 事件；收到新 Issue 时在频道里唤醒 `@lead` 按 `dev-workflow` 处理，PR 合并时通知频道」。主控调用 `automation.save` 写好脚本并声明 `github_repos` / `github_events` 即刻生效；以后要监听新仓库，让主控往 `github_repos` 里加一行即可。

   <details>
   <summary>GitHub 事件直接唤醒频道 Agent 的脚本示例</summary>

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   [ "$MISSIONCREW_TRIGGER" = webhook ] || exit 0
   action=$(jq -r '.payload.action // ""' "$MISSIONCREW_WEBHOOK_EVENT_FILE")

   case "$MISSIONCREW_WEBHOOK_EVENT.$action" in
     issues.opened)
       jq -c '{channel: "general", mentions: ["lead"],
               content: ("收到新 Issue #\(.payload.issue.number) \(.payload.issue.title)\n"
                         + "\(.payload.issue.html_url)\n请按 dev-workflow 评估、在独立 worktree 中修复并提交 PR")}' \
         "$MISSIONCREW_WEBHOOK_EVENT_FILE" \
         | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call message.publish --arguments-file -
       ;;
     pull_request.merged)
       title=$(gh api "$(jq -r '.payload.pull_request.url' "$MISSIONCREW_WEBHOOK_EVENT_FILE")" --jq .title)
       jq -c --arg title "$title" '{channel: "general", mentions: ["lead"],
               content: ("PR #\(.payload.number) 已合并：\($title)，请同步更新项目文档并清理对应 worktree")}' \
         "$MISSIONCREW_WEBHOOK_EVENT_FILE" \
         | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call message.publish --arguments-file -
       ;;
     *) echo "忽略 $MISSIONCREW_WEBHOOK_EVENT.$action" ;;
   esac
   ```

   </details>

3. **效果：事件自动拉起协作、闭环交付与回调续接**。当 `acme/webshop` 收到新 Issue 或有人在评论里 `@` 了你，脚本自动向频道发消息并唤醒角色：主控按准则调度分析、在独立 Worktree 里修复代码、跑本地 `local-ci` Skill、把根因与验证记录发布到项目文档库、创建 PR 并在 GitHub Issue 下回复进展。若某一步需要等人工评论或 PR 合并后再继续，角色还可以用 `callback.create` 登记一个绑定 GitHub 事件的**一次性回调**，等到事件发生自动回到原频道接着做完；周期性巡检类需求则可直接在脚本上加一段 `cron` 定时触发。

   ![#231 被自动派发给主控：分析、修复、创建 PR，并汇总结果回频道](docs/images/get-started/auto-dispatch.jpg)

   > 如需把外部 Issue 汇总到可视化看板上按状态分列查看，也可在脚本里配合 `board_source.save` 同步数据源，详见 [docs/automation.md](docs/automation.md)。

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
- **Role(角色)**：固定绑定的 Runtime/模型 + 人设定位；首次检测默认按各 Agent 名称建平等角色，也可按分工定制
- **Orchestrator(无主控 / 有主控)**：默认无主控（所有角色地位平等、拥有管理权限、互不派发，人类 `@` 单个或多个角色并行协作）；也可指定一个角色作为主控，未 `@` 任何角色的消息默认交给它，其他角色的回复自动交回它继续编排
- **Channel(频道)**：协作上下文单元，所有 Agent 共享频道历史；可登记一个或多个本地代码仓目录及关联 Git Worktree
- **Guidelines(准则)** & **Skills**：项目级（可继承全局）的流程约束与本地 Skill 包，独立 Git 版本管理、不进业务仓，索引自动注入上下文
- **Docs(文档库)**：每个项目独立的版本化文档库，用于存放设计稿、调研记录、验收报告等不适合进代码仓的资料
- **Automation(自动化)**：支持 GitHub 事件轮询、外部 Webhook 推送、Cron 定时或手动触发脚本，调用平台接口直接唤醒频道 Agent 或维护项目资料
- **Credentials(凭据)**：按环境保存给 Agent 用的 token、密码与配置（全局共享 + 项目覆盖）；通过工作区凭据文件注入，值不进 Prompt，消息与日志自动脱敏；缺凭据时 Agent 发起表单请人填写，不在聊天里索要
- **Callback(回调)**：角色登记的一次性回调，到点、频道有新消息、Task 有更新或收到匹配的 GitHub/Webhook 事件时自动在原频道唤醒角色继续执行；比 Runtime 自带定时器可靠，人在频道里看得见、能取消

**这些资源不需要人类手动管理。** 频道、文档、准则、Skill、自动化脚本、Task 与面板，主控（或无主控项目里的任意角色）都能通过 Agent Tool 自己创建和维护：在聊天里说「把刚才的排查结论整理成文档」「把这次的测试要求写进准则」「写一个 GitHub 自动化监听新 Issue」，Agent 就会调用对应动作完成，并把链接贴回频道。Web 页面主要用来查看、审阅和偶尔手工调整。

详细文档的目录与简介见 [docs/README.md](docs/README.md)，每篇都有中英两个版本。英文版会自动复制进每个 Agent 的工作区，角色遇到平台机制问题时会自行查阅。

## 页面导览

- **聊天协作**：顶部的项目切换器是所有页面的第一入口。键入 `@` 弹出角色选择器：无主控项目里选单个或多个角色各自并行启动；有主控项目里不 `@` 默认交给主控，选多个也交给主控统筹（手动打出的 `@xxx` 只是普通文字）。
- **频道与工作区**：侧栏可创建、归档、删除频道，频道可登记多个本地代码仓目录与关联 Git Worktree（AI 自建 worktree 后也可通过 `channel.update` 自动登记）；频道标题行提供「工作区 N」弹层按需查看各目录分支与未提交变更并一键打开右侧代码/Diff 预览，「⏰ N」查看并取消等待中的回调，输入区提供「停止 Agent / 停止全部」。
- **文档、准则与本地 Skills**：三者均存在 `~/.missioncrew/` 并由独立 Git 管理版本，支持历史对比、恢复与项目回收站；Skills 页支持直接导入本地目录、上传 ZIP 或投放目录自动扫描。
- **自动化与事件记录**：支持订阅 GitHub 轮询来源、外部 Webhook 来源与 Cron 定时；可在来源页查看 7 天投递历史与原始事件正文，在自动化详情页查看每次运行的退出码与输出。
- **Task 看板**：可选的 Issue 化任务看板，支持状态与 `属性: 值` 标签、频道绑定、追加式状态简报与自定义数据源同步。
- **项目设置 & 全局设置**：管理项目角色、主控开关、本地代码仓、凭据环境、全局角色/准则/Skill 继承，以及 Runtime 在线升级、自定义模型接入与 Webhook / GitHub 轮询来源。
- **运行状态 & 任务结束通知**：查看全局 Runtime 实例、调用历史，以及 Codex、Claude、Antigravity、Kimi、Grok 账户限额窗口（支持按角色自动启停联动）；侧栏铃铛可按项目开启协作结束浏览器通知。

## 安全与数据目录

**平台没有任何身份验证**，Web/API 能浏览本机目录、调度 Agent 执行命令，因此 `mc serve` 默认只监听本机 `127.0.0.1`。需要从局域网其他设备访问时显式传 `--host 0.0.0.0`（或设置环境变量 `MISSIONCREW_HOST`），并且只在可信网络中这样做，绝不要暴露到公网；详见 [SECURITY.md](SECURITY.md)。聊天执行并发上限默认 16，可用 `--chat-workers <N>` 或环境变量 `MISSIONCREW_CHAT_MAX_WORKERS` 调整。自动化脚本的 webhook 走单独的端口（默认 8322），上面只有验签后触发脚本这一个入口；需要让 GitHub 等外部系统推送事件时只转发这个端口，见 [docs/automation.md](docs/automation.md)。

平台数据（SQLite、文档库、Agent 工作区、服务状态与日志）默认放在用户主目录的 `~/.missioncrew/`，可用环境变量 `MISSIONCREW_HOME` 覆盖；**业务代码仓内不会被写入任何平台文件**。

## 后台常驻运行

MissionCrew 内置原生后台服务管理，无需额外安装 Node.js 或 pm2（通过 `uv tool install` 安装后直接运行 `mc`，在源码仓库内用 `uv run mc`）：

```bash
mc start --open                          # 后台启动并打开浏览器（局域网访问加 --host 0.0.0.0）
mc status                                # 查看守护/主进程 PID、健康检查、累计重启与活动 Agent 数量
mc logs -n 100                           # 查看最近 100 行日志（加 -f 实时跟踪）
mc restart                               # 重启（保留上次监听参数并继承当前终端最新 PATH）
mc stop                                  # 优雅停止（存在活动 Agent 时默认拒绝，加 -f 强制停止）
```

几条机制约定：

- **轻量崩溃自动拉起与熔断**：`mc start` 会在后台拉起极薄的守护进程（只用 Python 标准库，几乎不占资源）看管主服务进程。主服务意外崩溃后按退避间隔（2s / 4s / 8s / 15s）自动拉起；若短时间内（每次存活不足 60 秒）连续崩溃达到 5 次，则自动熔断停止拉起，避免异常循环占满机器资源。正常退出或 `mc stop` 不会重新拉起。
- **完整继承 `PATH` 与自动剥离宿主变量**：服务按常规继承调用方环境，尤其是完整的 `PATH`——Runtime 检测靠它探测本机装了哪些 Agent CLI；新安装了 CLI 后执行 `mc restart` 即可刷新生效。宿主终端注入的变量（`VSCODE_*`、`CLAUDE_*`、`GIT_ASKPASS`、`SSH_AUTH_SOCK` 等）由派发层在启动 Agent 子进程前统一剥离，与启动方式无关。
- **活动任务门控与日志**：`mc stop` / `mc restart` 停服前会自动检查数据库未结束运行、活动 Runtime 实例与后台命令，有活时默认拒绝中断，并给足优雅退出时间逐个结束常驻 CLI 会话；日志统一写入 `~/.missioncrew/server.log`。
- **健康检查**：请访问 `/api/overview` 这类会读取数据库的接口；首页是静态 HTML，返回 200 不代表服务正常。

## 许可证

本项目以 [MIT License](LICENSE) 发布。

## 致谢

本项目受 [multica](https://github.com/multica-ai/multica)、[hapi](https://github.com/tiann/hapi) 及其他 happy 系应用的启发。

感谢 [linux.do](https://linux.do/) 社区。
