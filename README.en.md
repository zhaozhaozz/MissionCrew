# MissionCrew

[中文](README.md) | English

**Turn the Agent CLIs already installed on your machine into a collaborative engineering team.**

Bring your own local agents and existing subscriptions — **Claude Code, Codex, Antigravity, Grok, Cursor, Kimi** and more, with zero proxy markup. Mention them with `@` in one shared channel so multiple models investigate, code, review, and test together without copy-pasting between windows; back your projects with versioned guidelines, skills, and docs (**without ever polluting your code repositories**); and add scheduled or event-driven automation so agents resolve issues autonomously.

```bash
# Install and start as a background service (no git clone needed — opens the browser automatically)
uv tool install git+https://github.com/zhaozhaozz/MissionCrew
mc start --open
```

![One channel per issue or feature; a one-line request from a human, dispatched by the orchestrator to dev and tester and summarised back](docs/images/chat.jpg)

## Why MissionCrew

### 1. Bring your local agents & subscriptions — just `@` to collaborate, no window-hopping or copy-paste
- **Bring Your Own Subscription (BYOS)**: drives 13 local Agent CLIs already installed and signed in on your machine (Claude Code, Codex, Antigravity, Grok, Copilot, Cursor, Kimi, Kiro, Qoder, Trae, OpenCode, CodeBuddy, plus custom OpenAI/Anthropic-compatible APIs via `pi`), with zero token markup. Built-in quota window tracking across 5 providers can automatically pause roles at 100% and re-enable them on reset.
- **One channel, shared context**: every agent in a channel reads the same conversation history. Ask `@claude` and `@codex` to investigate together, then tell `@kimi` to add regression tests — no more copying prompts and outputs across terminals.
- **Continue on your phone**: open the LAN URL on your phone for a responsive mobile layout to monitor progress, answer permission prompts, or steer work away from your desk.

### 2. End-to-end project development — guidelines, skills & docs, zero repository pollution
- **Complete project workspace**: each project ships with its own Git-versioned **Guidelines**, full **Skill packages**, versioned **Document library**, issue-like **Task boards**, environment-based **Credentials** (values stay out of prompts and are redacted from messages and logs), and channel registration of multiple repositories and **Git worktrees** with live diff preview.
- **Never pollutes your repos**: all platform data, workspaces, documents, and revision histories live cleanly in `~/.missioncrew/` — **nothing is ever written into your business repositories**.
- **Agents maintain the workspace for you**: describe your guidelines, skills, docs, boards, or automation scripts in chat and let agents create and update them through platform actions; use the web UI for review and light tweaks.

### 3. Autonomous multi-agent collaboration — Orchestrator or No-Orchestrator mode, playing to each model's strengths
- **Specialized roles**: bind each role to the runtime, model, reasoning effort, and persona it excels at — e.g. Claude Opus as lead/architect, Codex for implementation, Claude Sonnet for code review, Kimi for test coverage.
- **Orchestrator mode (automatic workflow)**: give a one-line request and the orchestrator breaks down the work and dispatches roles stage by stage following your guidelines; results flow back automatically, and failed reviews get sent back to dev until everything passes.
- **No-Orchestrator mode (parallel group chat)**: switch anytime to free-form collaboration — mention several models at once to brainstorm in parallel, cross-review each other, and hand off seamlessly.

### 4. Scheduled & event-driven automation — let agents resolve issues unattended
- **Multiple triggers**: combine **cron schedules**, **external webhooks** (on a dedicated signature-verified port), **GitHub event polling** (read-only repository events & notifications), and role-registered **one-shot callbacks** (wake back up at a time, on new channel messages, Task updates, or matching events).
- **Autonomous issue pipeline**: sync external issues (GitHub, GitCode, etc.) into board cards → matching auto-processing rules wake the orchestrator → analyze, fix in a git worktree, run your local CI skill, open a PR, and write status back to the board while you step in only when needed.

---

## Get started

### Install and run

**The easiest way is to let your agent install it**: open your usual Agent CLI (such as Claude Code, Codex, or Antigravity) anywhere and copy-paste this sentence to it:

```text
Please install and start MissionCrew in the background on this machine following the README at https://github.com/zhaozhaozz/MissionCrew (install uv first if it is missing, then install with `uv tool install` and start the service with `mc start --open`). Once verified, give me the web URL and a quick guide on detecting local agents and setting up my first collaboration.
```

To do it yourself, follow the steps below.

Requirements: [uv](https://docs.astral.sh/uv/) (automatically downloads Python 3.10+ if missing, so you don't need to manage Python by hand), and at least one logged-in Agent CLI on this machine (such as `claude` or `codex`); Node.js 18+ is only needed if you manage the process with pm2 or use pi for custom API models.

**Step 1: install `uv` (skip if already installed)**

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
# Or on macOS via Homebrew: brew install uv

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# Or via pip if you already have Python
pip install uv
```

Open a new terminal afterwards and verify `uv --version` works.

**Step 2: install and run MissionCrew (recommended, no git clone required)**

```bash
# Install on PATH for long-term use (provides both `mc` and `missioncrew`)
uv tool install git+https://github.com/zhaozhaozz/MissionCrew
mc start --open    # start in background and open the UI; manage with mc status / logs / restart / stop

# Upgrade to the latest version later
uv tool upgrade missioncrew && mc restart

# Or try it ephemerally without installing (stops when the terminal closes)
uvx --from git+https://github.com/zhaozhaozz/MissionCrew missioncrew serve --open
```

> Tip: if `mc` is not found on `PATH` after installing, run `uv tool update-shell` once and reopen your terminal.

**Run from a source checkout**:

```bash
uv sync            # create .venv and install dependencies
uv run mc serve    # start the web service on 127.0.0.1:8321 (add --open to launch the browser)
```

Open `http://127.0.0.1:8321`, go to **Global settings** and click **Re-detect** in the runtime list. The platform scans the installed Agent CLIs, registers them, and creates a `default` project with a set of default roles (`@lead` orchestrator, `@dev`, `@reviewer`, …) and a `general` channel. Each role's runtime/model and persona can be adjusted in **Project settings**. Everything else happens in the browser; the three scenarios below go from simple to fully automated. (The screenshots show the Chinese UI.)

---

### Scenario 1: reuse your local subscriptions — `@` several agents in one channel (No-Orchestrator)

Getting several agents to cooperate used to mean asking one tool for a plan, copying the answer into another tool for review, and pasting the feedback back. In MissionCrew a channel is one topic and every agent reads the same channel history, so whoever replies next already has the context — no relaying prompts by hand.

1. Create a channel for the task with the ＋ next to **Channels** in the sidebar; bind one or more local repositories (or git worktrees) to it.
2. Type `@` in the composer to pick a role. Pick a single role and it executes directly, with the result staying in the channel.
3. To have several agents answer the same question at once, set the project's orchestrator to **No orchestrator** in **Project settings**: mentioning several roles then starts each of them independently (in a project with an orchestrator, mentioning several roles hands the list to the orchestrator). After you send, the channel remembers the roles you mentioned and puts them at the start of your next message; click another role to switch.
4. Mention another role in the next message and it can read every answer above. "Fix both, taking codex's finding into account" needs no copy-paste.

![No-orchestrator project: @claude and @codex investigate the same problem, Claude fixes it using Codex's finding, Codex reviews and Kimi adds tests](docs/images/get-started/multi-agent.jpg)

Here the human mentions `@claude` and `@codex` together to investigate a slow order endpoint; they find an N+1 query and a missing index respectively. Then `@claude` fixes both using Codex's finding, `@codex` reviews the change and `@kimi` adds regression tests — all without copying anything between tools.

**Continue on your phone**: the service only listens on loopback by default. To follow progress or send a quick instruction from your phone, start it with `uv run mc serve --host 0.0.0.0` (or `MISSIONCREW_HOST=0.0.0.0 scripts/serve.sh start` under pm2), join the same LAN and open `http://<your computer's LAN IP>:8321`; the page switches to a mobile layout. There is no authentication, so only do this on a trusted network — see [SECURITY.md](SECURITY.md).

<img src="docs/images/get-started/mobile.jpg" width="300" alt="The same channel on a phone">

### Scenario 2: custom guidelines & skills, orchestrated end to end (Orchestrator mode)

**You don't have to write the workflow guideline, skills, or docs yourself — and nothing touches your code repositories**: describe your process and requirements to the orchestrator in chat, and it writes the guideline and skills through platform actions (stored and Git-versioned inside `~/.missioncrew/`), posting the links back to the channel for you to review and fine-tune (in a no-orchestrator project, any role can do this). After that a one-line request is enough: the orchestrator hands the work to different roles in turn — analysis → development → review → testing → merge — while you state the goal at the start and accept the result at the end.

1. **Pick an orchestrator and assign roles by strength.** The default project already uses `@lead` as its orchestrator; to change it, choose the orchestrator role in **Project settings → Project info**. Give each role the runtime and model that suits it — for example Claude Opus for the orchestrator and analyst, Codex for the developer, Claude Sonnet for the reviewer and Kimi for the tester.

   ![Project settings: @lead selected as the orchestrator](docs/images/get-started/orchestrator.jpg)

2. **Have the orchestrator write the workflow guideline.** Say in a channel "write the five stages — analysis, development, review, testing, merge — as a guideline named dev-workflow, stating who owns each stage and what done means", and the orchestrator writes it with `guideline.save` and posts the link. To adjust it later, just say so in the page chat at the bottom right of the guideline page, or write it yourself with the ＋ next to **Guidelines**. The guideline list is injected into every role's context, and the orchestrator dispatches accordingly.

   ![Guideline dev-workflow: which role owns analysis, development, review, testing and merge, and what each stage must deliver](docs/images/get-started/guideline.jpg)

3. **Have the orchestrator write skills.** Again one sentence: "turn our local CI into a skill named local-ci that runs ruff, mypy and pytest in order and only succeeds when all three pass", and the orchestrator generates the `SKILL.md` with `skill.save`. If you already have skill packages, upload a ZIP or import a local directory on the Skills page, or simply copy the directory into the drop directory shown on the page; the platform discovers it and versions it with Git (see [Project skills](docs/en/skills.md)). The `local-ci`, `code-review` and `git-commit` skills in the screenshot back the self-test, review checklist and commit conventions of the workflow.

   ![Skills page: the full local-ci directory and its SKILL.md preview](docs/images/get-started/skills.jpg)

4. **Start autonomous orchestration with one sentence.** Describe the request in a channel without mentioning anyone; it goes to the orchestrator by default. The orchestrator dispatches stage by stage following the guideline, every role's result flows back to it automatically, and when review finds a problem the orchestrator sends the work back to the developer until every stage passes.

   ![The orchestrator follows dev-workflow: analysis, development, review (one round of fixes), testing, merge, then a summary](docs/images/get-started/workflow.jpg)

### Scenario 3: scheduled & event-driven automation — resolve GitHub issues unattended

**The orchestrator can write the sync or event script and the board too**: you only say what to sync and how to handle it, then switch on the auto-processing rule on the board with one click. Automation supports **cron schedules**, **external webhooks** (on dedicated port 8322 with signature verification), and **GitHub event polling**; paired with board auto-processing rules and one-shot callbacks, they form an unattended issue-resolution pipeline. See [Automation and task auto-processing](docs/en/automation.md) for details.

1. **Have the orchestrator write the sync or event script.** Say in a channel "write an automation script that syncs the issues of acme/webshop into a data source named github with gh every 30 minutes, marking closed ones as done", and the orchestrator saves it with `automation.save` and sets the cron (or subscribes it to a webhook / GitHub polling source to react to issue/PR events immediately). The script fetches issues with `gh issue list`, turns them into cards and calls the platform action `board_source.save`. Every run gets a one-time token limited to the script's allow-list; the run history shows each run's exit code and output.

   ![Automation script syncing GitHub issues every 30 minutes, with the run history below](docs/images/get-started/automation.jpg)

   Syncing merges by issue number: an existing task only changes what its card carries and keeps everything else. So the script sends `status: 已完成` (done) only for closed issues and no status for open ones — new issues land in the first column, and the "in progress / to verify" progress made by the orchestrator and agents is not wiped out by the next sync. See [docs/en/automation.md](docs/en/automation.md) for the full merge rules.

   <details>
   <summary>Example sync script</summary>

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   LIMIT=1000
   gh issue list --repo acme/webshop --state all --limit "$LIMIT" \
     --json number,title,body,state,labels,url > issues.json
   # Tasks missing from a sync are deleted: if the list hits the limit it may be incomplete, so fail instead
   [ "$(jq length issues.json)" -lt "$LIMIT" ] || { echo "more than $LIMIT issues, raise LIMIT" >&2; exit 1; }

   # Only closed issues carry a status; open ones keep their local status (new tasks start in the first column)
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

2. **Create a board and an auto-processing rule.** The orchestrator can also create the task board with `dashboard.save` and bind it to the `github` data source, or you create it under **Dashboards** in the sidebar. Synced issues are ordinary tasks, shown in columns by status. Click the ⚡ on the to-do column header, write the handling instructions and mention the responsible role: from then on every newly synced task matching the column's label expression is dispatched automatically. Rules only apply to newly created tasks, so run the script once by hand to import existing issues before enabling the rule.

   ![GitHub Issues board with to do / in progress / to verify / done columns](docs/images/get-started/issue-board.jpg)

   <img src="docs/images/get-started/task-rule.jpg" width="640" alt="Auto-processing rule on the to-do column: @lead decides the issue type and fixes bugs following dev-workflow">

3. **Resolved automatically.** When a new issue matches the rule, the platform posts the task details to the channel as *Task auto rule*. The orchestrator runs analysis and the fix following `dev-workflow`, replies on the issue and writes the status back with `task.brief`; the card on the board moves to "to verify". You just follow the channel and step in when needed.

   ![Issue #231 auto-dispatched to the orchestrator: analysis, fix, PR, and the task status written back as to verify](docs/images/get-started/auto-dispatch.jpg)

---

## Supported local agents

*Re-detect* probes `PATH` for each tool in the table below (except pi, see below) and keeps one registry record per tool; roles are bound to a fixed runtime and model, directly reusing your local login and subscription. Three integration styles:

- **Native protocol**: claude, codex, pi and Antigravity each have a dedicated provider for structured events, session resume and reasoning effort. Interactive permissions are available when the tool supports a bidirectional protocol.
- **ACP over stdio**: the CLI runs as a long-lived JSON-RPC server on stdio and the platform answers its permission requests automatically.
- **Print mode**: the prompt is passed through a built-in command template and sessions are resumed with each tool's session/resume flags.

| CLI | adapter | Integration |
|---|---|---|
| `claude` (Claude Code) | `claude_code` | Native bidirectional stream-json; built-in haiku / sonnet / opus / fable aliases |
| `codex` (OpenAI Codex) | `codex` | Native app-server; model list read from the current account |
| `agy` (Google Antigravity CLI) | `antigravity` | Native headless stream-json; conversation resume, model discovery and low / medium / high effort |
| `pi` | `pi` | Native RPC (vendored install); executes custom API models |
| `grok` (Grok Build) | `grok_build` | ACP stdio |
| `copilot` (GitHub Copilot CLI) | `copilot` | ACP stdio |
| `kimi` (Kimi CLI) | `kimi` | ACP stdio |
| `kiro-cli` (Kiro) | `kiro` | ACP stdio |
| `qodercli` (Qoder) | `qoder` | ACP stdio |
| `traecli` (Trae) | `trae` | ACP stdio |
| `opencode` | `opencode` | Print mode |
| `cursor-agent` (Cursor) | `cursor` | Print mode |
| `codebuddy` | `codebuddy` | Print mode |

For Antigravity, install the [official CLI](https://antigravity.google/docs/cli/getting-started/), sign in by running `agy` once, then click **Re-detect** and bind a role to `antigravity`. Headless execution supports automatic approval; interactive approval, enforced read-only access and network denial are unavailable.

Protocol flows, detection and upgrade mechanics, where model lists come from, and how to add a new tool are described in [docs/en/runtimes.md](docs/en/runtimes.md).

### Using API models (via pi)

Besides local CLIs, MissionCrew can talk directly to **OpenAI / Anthropic compatible APIs** — self-hosted inference servers, gateways, third-party hosting — over the OpenAI Chat Completions, OpenAI Responses, Anthropic Messages and Google Generative AI protocols. These models are executed by [pi](https://www.npmjs.com/package/@mariozechner/pi-coding-agent): the platform does not reimplement an agent loop; it reuses pi's tool execution and session management through pi's RPC mode. Setup:

1. **Install pi.** pi is vendored inside the platform data directory; detection only recognises that copy and never a system-wide pi. Node.js/npm is required. Install it once by hand (adjust the prefix if you changed `MISSIONCREW_HOME`):

   ```bash
   npm install --prefix ~/.missioncrew/pi/vendor --no-fund --no-audit @mariozechner/pi-coding-agent@latest
   ```

   Then click **Re-detect** in *Global settings* to register and enable `pi`. Later upgrades use the *Update* button on that page and only touch the vendor directory — never a global `-g` install.
2. **Add a provider.** Under *Global settings → Custom model providers* add an entry: name, protocol, base URL, API key (a literal or a `$ENV_VAR` reference; keys are never sent back to the browser) and the list of model ids.
3. **Bind a role.** After saving, the models appear in the role editor's model list as `provider/model-id`; give the role runtime `pi` and that model.

Provider configuration is stored in `~/.missioncrew/pi/agent/models.json` (mode 0600) and sessions in `~/.missioncrew/pi/sessions`; `~/.pi` is never read or written. See the "pi RPC" and "Custom model providers" sections of [docs/en/runtimes.md](docs/en/runtimes.md) for details.

---

## Core concepts

MissionCrew exposes a unified Agent Tool command interface so agents operate platform resources directly:

- **Project**: isolates settings, repositories, guidelines, skills, and documents per project so several efforts run side by side.
- **Runtime**: an Agent CLI installed on this machine (Claude Code, Codex, Antigravity, …). Auto-detected and shared across projects.
- **Role**: a fixed runtime/model binding plus persona — let architecture, coding, review, and testing each use the tool that fits best.
- **Orchestrator / No-Orchestrator**: choose one role as the orchestrator (unmentioned messages go to it by default and executor replies return to it for further dispatch), or leave it empty for **No-Orchestrator mode**, where every role holds management permissions without dispatching peers and humans trigger single or multiple roles directly with `@`.
- **Channel**: a collaboration context where all agents share conversation history; supports registering one or more local repository paths and linked Git worktrees.
- **Guidelines & Skills**: project-level (inheriting from global) workflow rules and reusable skill packages, versioned in dedicated Git repositories outside your codebases with indexes injected into context.
- **Docs**: a versioned document library per project for specs, notes, and reports that do not belong in code repositories.
- **Automation**: scripts triggered by cron schedules, external webhooks, GitHub event polling, or manual runs that call the MissionCrew API to drive boards and collaboration pipelines.
- **Credentials**: environment-grouped tokens, passwords, and settings (global + project override) delivered through workspace files; secret values never enter prompts and are redacted from messages and logs; when missing, agents request them via a form rather than asking in chat.
- **Callback**: a one-shot callback registered by a role that wakes it back up in the same channel at a scheduled time, on new channel messages, Task updates, or matching webhook/GitHub events — visible and cancellable by humans in the channel.

**None of these resources need to be managed by hand.** Channels, tasks, documents, guidelines, skills, dashboards and automation scripts can all be created and maintained by the orchestrator (or any role in a no-orchestrator project) through the Agent Tool: say "split the login rework into tasks and open a channel to track it", "write up what we just concluded as a document", or "put these testing requirements into a guideline", and the agent calls the matching actions and posts the links back to the channel. The web UI is mainly for viewing, reviewing, and occasional manual tweaks.

Detailed docs are indexed in [docs/en/README.md](docs/en/README.md) (Chinese versions in [docs/README.md](docs/README.md)). The English docs are copied into every agent's workspace so roles look up platform mechanics on their own.

## Page guide

- **Chat**: the project switcher at the top is the entry point for every page. Messages without `@` go to the orchestrator by default; typing `@` opens the role picker (one role executes directly; multiple roles go to the orchestrator when present, or start in parallel in no-orchestrator mode; hand-typed `@name` is plain text).
- **Channels & Workspaces**: create, archive, and delete channels from the sidebar, and register multiple local repository directories or linked Git worktrees (agents can also register their own worktrees via `channel.update`). The channel header includes a **Workspaces N** popover to inspect branches/dirty changes on demand and open the right-side repo/diff preview drawer, plus **⏰ N** for pending callbacks and *Stop agent / Stop all* in the composer.
- **Task board**: issue-like tasks with status and `property: value` labels, channel bindings, and append-only status briefs; board columns support label queries and property grouping. External lists (such as GitHub / GitCode issues) sync into the same tasks without overwriting locally updated statuses. *Hand to Lead* simply posts to the orchestrator in the bound channel.
- **Project settings**: roles (including *manual mention only* isolation), Markdown guidelines, full skill packages, versioned document library, credentials, and custom dashboards. Docs, guidelines, and skill packages each keep independent Git history with diff and restore; deleted items go to the project recycle bin.
- **Global settings**: new-project role templates, runtime list (install state, versions, enable/disable, updates, model catalogs), custom API model providers, global credentials, and webhook / GitHub polling sources.
- **Runtime status**: global runtime instances, call history, and quota windows / reset times for logged-in Codex, Claude, Antigravity, Kimi, and Grok accounts. Roles can opt into usage linkage individually to auto-pause when a quota hits 100% and resume upon reset.
- **Task-finished notifications**: toggle per-project browser notifications from the bell next to the project name; when an entire collaboration chain finishes, you get an in-page notice or system notification that jumps straight to the channel (system notifications require HTTPS or localhost; plain-http LAN addresses use in-page notices and tab-title counts).

## Security and data directory

**There is no authentication of any kind.** The web UI and API can browse local directories and dispatch agents that run commands, so `mc serve` listens on `127.0.0.1` only by default. To reach it from other devices on your LAN, pass `--host 0.0.0.0` explicitly (or set `MISSIONCREW_HOST`), do so only on a trusted network, and never expose it to the internet — see [SECURITY.md](SECURITY.md). The chat concurrency limit defaults to 16 and can be changed with `--chat-workers <N>` or `MISSIONCREW_CHAT_MAX_WORKERS`. Webhooks for automation scripts use a separate port (default 8322) whose only entry point is "verify the signature, then trigger the script"; when GitHub or another external system needs to push events, forward only that port — see [docs/en/automation.md](docs/en/automation.md).

Platform data (SQLite, document libraries, agent workspaces, logs) defaults to `~/.missioncrew/` in your home directory; override it with `MISSIONCREW_HOME`. **Nothing is ever written into your code repositories.**

## Running in the background

### Built-in background management (recommended; no repo checkout or pm2 needed)

When installed with `uv tool install`, `mc` can manage the local background service directly (state and logs live in `~/.missioncrew/`, independent of any source checkout):

```bash
mc start --open                          # start in background and open the UI (add --host 0.0.0.0 for LAN)
mc status                                # check PID, /api/overview health, and active agent runs
mc logs -n 100                           # show the last 100 log lines (add -f to follow)
mc restart                               # restart, keeping previous options and picking up updated PATH
mc stop                                  # graceful stop (refuses while agents are active unless -f is passed)
```

### Running under pm2 (from a source checkout)

In a source checkout you can also let [pm2](https://pm2.keymetrics.io/) manage the service (with crash autorestart). The repository ships a single entry point, `scripts/serve.sh` (configured in `ecosystem.config.cjs`, process name `missioncrew`, started as `.venv/bin/python -m missioncrew.cli serve`). Do not start the service by hand with `nohup`/`setsid`:

```bash
npm install -g pm2          # once

scripts/serve.sh start      # start (loopback only; for LAN access: MISSIONCREW_HOST=0.0.0.0 scripts/serve.sh start)
scripts/serve.sh status     # pm2 status missioncrew
scripts/serve.sh logs 100   # last 100 log lines
scripts/serve.sh restart    # restart
scripts/serve.sh stop       # stop
```

Conventions:

- The service inherits the caller's environment as usual — in particular the full `PATH`, which runtime detection relies on to find the installed Agent CLIs. After installing a new CLI run `scripts/serve.sh restart` (it passes `--update-env`) so the new tool is detected. Variables injected by host terminals (`VSCODE_*`, `CLAUDE_*`, `GIT_ASKPASS`, `SSH_AUTH_SOCK`, …) are stripped by the dispatch layer before agent subprocesses start, regardless of how the service was launched.
- pm2 captures stdout/stderr into `~/.missioncrew/server.log`.
- Health-check an endpoint that reads the database, such as `/api/overview`; the home page is static HTML and a 200 there proves nothing.
- Before restarting or stopping, make sure no agent is running: no active instance on the *Runtime status* page and no queued or running task in any channel. pm2 gives the service up to 30 seconds to shut down gracefully and end the resident CLI sessions one by one.

## License

Released under the [MIT License](LICENSE).

## Acknowledgements

Inspired by [multica](https://github.com/multica-ai/multica), [hapi](https://github.com/tiann/hapi) and other happy-family apps.

Thanks to the [linux.do](https://linux.do/) community.
