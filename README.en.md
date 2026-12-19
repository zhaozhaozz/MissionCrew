# MissionCrew

[中文](README.md) | English | [Product Overview & Live Demos](https://zhaozhaozz.github.io/agent-tools/missioncrew/)

**Turn the Agent CLIs already installed on your machine into a collaborative engineering team.**

Bring your own local agents and existing subscriptions — **Claude Code, Codex, Antigravity, Grok, Cursor, Kimi** and more, with zero proxy markup. Mention them with `@` in one shared channel so multiple models investigate, code, review, and test together without copy-pasting between windows; back your projects with versioned guidelines, local skills, and docs (**without ever polluting your code repositories**); and hook up GitHub event automation so agents respond to and resolve issues unattended.

```bash
# Install and start as a background service (no git clone needed — opens the browser automatically)
uv tool install git+https://github.com/zhaozhaozz/MissionCrew
mc start --open
```

![One channel per topic: @claude and @codex investigate and fix in the same channel, @kimi adds regression tests, and notes go to project docs](docs/images/chat.jpg)

## Why MissionCrew

### 1. Bring your local agents & subscriptions — just `@` to collaborate, no window-hopping or copy-paste
- **Bring Your Own Subscription (BYOS)**: drives 13 local Agent CLIs already installed and signed in on your machine (Claude Code, Codex, Antigravity, Grok, Copilot, Cursor, Kimi, Kiro, Qoder, Trae, OpenCode, CodeBuddy, plus custom OpenAI/Anthropic-compatible APIs via `pi`), with zero token markup. Built-in quota window tracking across 5 providers can automatically pause roles at 100% and re-enable them on reset.
- **One channel, shared context**: every agent in a channel reads the same conversation history. Ask `@claude` and `@codex` to investigate together, then tell `@kimi` to add regression tests — no more copying prompts and outputs across terminals.
- **Continue on your phone**: open the LAN URL on your phone for a responsive mobile layout to monitor progress, answer permission prompts, or steer work away from your desk.

### 2. End-to-end project development — guidelines, local skills & docs, zero repository pollution
- **Complete project workspace**: each project ships with its own Git-versioned **Guidelines**, **Local Skill packages** (import existing local folders/ZIPs or let agents author them), versioned **Document library**, environment-based **Credentials** (values stay out of prompts and are redacted from messages and logs), and channel registration of multiple repositories and **Git worktrees** with live diff preview.
- **Never pollutes your repos**: all platform data, workspaces, guidelines, skills, documents, and revision histories live cleanly in `~/.missioncrew/` — **nothing is ever written into your business repositories**.
- **Agents maintain the workspace for you**: describe your guidelines, skills, docs, channels, or automation scripts in chat and let agents create and update them through platform actions; use the web UI for review and light tweaks.

### 3. Autonomous multi-agent collaboration — No-Orchestrator or Orchestrator mode, playing to each model's strengths
- **Equal peer collaboration out of the box (No-Orchestrator)**: on first CLI detection, MissionCrew creates equal roles named after each detected agent (`@claude`, `@codex`, `@kimi`, …) with no orchestrator — mention multiple models together to investigate in parallel, cross-review, and hand off freely.
- **Role specialization & automatic orchestration (Orchestrator mode)**: when you want an autonomous pipeline, bind each role to the runtime, model, and persona it excels at (e.g. Claude Opus as lead/architect, Codex for coding, Claude Sonnet for review, Kimi for testing) and appoint an orchestrator; give a one-line request and it breaks down, dispatches, reviews, sends failures back for fixes, and delivers end to end.

### 4. GitHub event-driven & scheduled automation — let agents handle issues and PRs unattended
- **No public IP or webhook setup needed**: just save a GitHub token and MissionCrew polls your chosen repositories read-only for new issues, comments, PR opens/reviews/merges, and `@mention` notifications (dedicated port 8322 also supports signature-verified webhooks if you have a public endpoint).
- **Events wake channel agents directly for end-to-end delivery**: when someone files an issue, mentions you in a comment, or opens a PR, the script wakes agents straight in the channel — reproducing and fixing in an isolated worktree, running your local CI skill, opening a PR or replying on GitHub, and archiving notes to project docs while updating local skills.
- **Cron schedules & one-shot callbacks**: pair event scripts with cron maintenance jobs and role-registered one-shot event callbacks (e.g. resume automatically after a PR merges or CI passes) so you only skim updates and chime in when needed.

---

## Get started

### Install and run

**The easiest way is to let your agent install it**: open your usual Agent CLI (such as Claude Code, Codex, or Antigravity) anywhere and copy-paste this sentence to it:

```text
Please install and start MissionCrew in the background on this machine following the README at https://github.com/zhaozhaozz/MissionCrew (install uv first if it is missing, then install with `uv tool install` and start the service with `mc start --open`). Once verified, give me the web URL and a quick guide on detecting local agents and setting up my first collaboration.
```

To do it yourself, follow the steps below.

Requirements: [uv](https://docs.astral.sh/uv/) (automatically downloads Python 3.10+ if missing, so you don't need to manage Python by hand), and at least one logged-in Agent CLI on this machine (such as `claude` or `codex`); Node.js 18+ is only needed if you use `pi` for custom API models.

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

Open `http://127.0.0.1:8321`, go to **Global settings** and click **Re-detect** in the runtime list. The platform scans your installed Agent CLIs, registers them, and **automatically creates equal roles named after each detected agent** (such as `@claude`, `@codex`, `@antigravity`, `@kimi` — using CLI default model and reasoning effort, with no orchestrator), along with a `default` project and `general` channel. Whenever you want specialized personas or an orchestrator, customize them in **Project settings**. (The screenshots show the Chinese UI.)

---

### Scenario 1: organize work by topic channel — `@` multiple agents freely, or appoint an orchestrator + guideline to run automatically

Create one channel per feature, bug, or issue, and bind one or more local repository directories or Git worktrees (when an agent creates a worktree itself, it registers on the channel too; click **Workspaces** in the header anytime to inspect branches and diffs). Every agent in the channel shares the same conversation history, so nobody ever has to copy-paste context.

- **Equal peer collaboration out of the box (No-Orchestrator)**: type `@` to run a single role directly, or **mention several roles together so they respond in parallel**. Below, the human mentions `@claude` and `@codex` together to investigate a slow order endpoint — finding an N+1 query and a missing index respectively — then hands off to `@claude` to fix, `@codex` to review, and `@kimi` to add tests with zero copy-paste.

  ![No-orchestrator mode: @claude and @codex investigate together, then hand off fixes, review, and regression tests in one channel](docs/images/get-started/multi-agent.jpg)

- **Appoint an orchestrator + write a guideline for hands-off pipelines (Optional Orchestrator mode)**: when you want agents to follow a repeatable flow automatically, appoint one role as orchestrator in **Project settings** (for example, `@claude`) and say in chat: "write our analysis, worktree coding, local CI, review, testing, and PR flow into a guideline named `dev-workflow`". The orchestrator saves it via `guideline.save`; from then on, post a requirement without mentioning anyone and the orchestrator breaks it down, dispatches, bounces review failures back for fixes, verifies, and summarizes back to you.

  ![Orchestrator mode: @claude follows dev-workflow to dispatch @codex for coding, @antigravity for review and bounce-back fix, @kimi for tests, and summarizes the PR and doc](docs/images/get-started/workflow.jpg)

### Scenario 2: GitHub event automation with local skill updates & project docs (zero repo pollution)

Your project's **guidelines, local skills, project docs, and automation scripts** are your own **local conventions** — all stored and Git-versioned cleanly in `~/.missioncrew/`, **never writing any platform files into your business repositories**. You accumulate lessons learned and local checks over time while keeping every code repo spotless. Wire up GitHub event triggers so agents not only fix issues automatically, but also archive write-ups to project docs and refine local skills on wrap-up (see [Automation & event triggers](docs/en/automation.md) for full details).

1. **Keep local skills & versioned project docs**: import existing local skill folders on the **Skills** page, upload a ZIP, drop folders straight into the shown library directory, or ask an agent in chat to author them (`local-ci`, `code-review`); root-cause notes and reports go into the project's Git-versioned document library with diff and rollback (see [Project skills](docs/en/skills.md)).

   ![Local Skills page: local-ci and other local conventions live in ~/.missioncrew/ with directory browsing and Git history, never polluting code repos](docs/images/get-started/skills.jpg)

2. **Add a GitHub polling source & subscribe repositories (no public IP needed)**: under **Global settings → Credentials**, create a `GITHUB` environment with `TOKEN` (delivered only via workspace files; `gh` and `git` reuse it automatically while values stay out of prompts and are redacted from logs), then add a GitHub polling source under **Webhook sources** (external webhooks on port 8322 are also supported if you have a public endpoint). Next, ask `@claude` in chat to write an automation script subscribing to `issues` and `pull_request` events; adding more repositories later is a one-line update.

   <details>
   <summary>Example script: GitHub events waking a channel agent directly</summary>

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   [ "$MISSIONCREW_TRIGGER" = webhook ] || exit 0
   action=$(jq -r '.payload.action // ""' "$MISSIONCREW_WEBHOOK_EVENT_FILE")

   case "$MISSIONCREW_WEBHOOK_EVENT.$action" in
     issues.opened)
       jq -c '{channel: "general", mentions: ["claude"],
               content: ("New Issue #\(.payload.issue.number) \(.payload.issue.title)\n"
                         + "\(.payload.issue.html_url)\nPlease evaluate following dev-workflow, fix in a worktree, open a PR, archive the write-up to docs, and update local skills if relevant")}' \
         "$MISSIONCREW_WEBHOOK_EVENT_FILE" \
         | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call message.publish --arguments-file -
       ;;
     pull_request.merged)
       title=$(gh api "$(jq -r '.payload.pull_request.url' "$MISSIONCREW_WEBHOOK_EVENT_FILE")" --jq .title)
       jq -c --arg title "$title" '{channel: "general", mentions: ["claude"],
               content: ("PR #\(.payload.number) merged: \($title). Please update project docs and clean up its worktree.")}' \
         "$MISSIONCREW_WEBHOOK_EVENT_FILE" \
         | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call message.publish --arguments-file -
       ;;
     *) echo "Ignore $MISSIONCREW_WEBHOOK_EVENT.$action" ;;
   esac
   ```

   </details>

3. **Result: auto-fix issues, publish docs & iterate local skills**: as soon as a new issue lands, the script wakes `@claude`, which dispatches `@codex` to fix in an isolated worktree, run local `local-ci`, and open a PR, has `@kimi` add concurrency tests, publishes the postmortem to project docs via `document.publish`, and appends the pitfall into your local `code-review` skill via `skill.save` so future reviews catch it automatically. When a step must wait for human comments or a PR merge, roles can register a one-shot event callback (`callback.create`) or pair with cron schedules.

   ![GitHub event auto-waking @claude: coordinates @codex fix & PR #233, @kimi verification, then publishes project doc and updates local code-review skill](docs/images/get-started/auto-dispatch.jpg)

### Continue on your phone

The service listens on loopback only by default. To follow progress, approve permissions, or send a quick instruction from your phone, start with `mc start --host 0.0.0.0` (or `mc restart --host 0.0.0.0`), join the same LAN, and open `http://<your computer's LAN IP>:8321` — the UI switches to a mobile layout automatically. There is no authentication, so only enable this on a trusted network — see [SECURITY.md](SECURITY.md).

<img src="docs/images/get-started/mobile.jpg" width="300" alt="The same channel on a phone, following @claude, @codex, and @kimi">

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
- **Role**: a fixed runtime/model binding plus persona — first detection creates equal roles named after each agent, and you can specialize them anytime.
- **Orchestrator / No-Orchestrator**: defaults to **No-Orchestrator mode** (all roles are equal with management permissions and no peer dispatching; humans `@` one or several roles in parallel), or appoint one role as the orchestrator so unmentioned messages go to it and executor replies flow back to it for further dispatch.
- **Channel**: a collaboration context where all agents share conversation history; supports registering one or more local repository paths and linked Git worktrees.
- **Guidelines & Skills**: project-level (inheriting from global) workflow rules and local skill packages, versioned in dedicated Git repositories outside your codebases with indexes injected into context.
- **Docs**: a versioned document library per project for specs, notes, and reports that do not belong in code repositories.
- **Automation**: scripts triggered by GitHub event polling, external webhooks, cron schedules, or manual runs that call platform actions directly to wake channel agents or maintain project materials.
- **Credentials**: environment-grouped tokens, passwords, and settings (global + project override) delivered through workspace files; secret values never enter prompts and are redacted from messages and logs; when missing, agents request them via a form rather than asking in chat.
- **Callback**: a one-shot callback registered by a role that wakes it back up in the same channel at a scheduled time, on new channel messages, Task updates, or matching GitHub/webhook events — visible and cancellable by humans in the channel.

**None of these resources need to be managed by hand.** Channels, documents, guidelines, skills, automation scripts, tasks, and dashboards can all be created and maintained by the orchestrator (or any role in a no-orchestrator project) through the Agent Tool: say "write up our investigation as a document", "put these testing requirements into a guideline", or "create a GitHub automation that watches for new issues", and the agent calls the matching actions and posts links back to the channel. The web UI is mainly for viewing, reviewing, and occasional manual tweaks.

Detailed docs are indexed in [docs/en/README.md](docs/en/README.md) (Chinese versions in [docs/README.md](docs/README.md)). The English docs are copied into every agent's workspace so roles look up platform mechanics on their own.

## Page guide

- **Chat**: the project switcher at the top is the entry point for every page. Type `@` to open the role picker: in no-orchestrator projects, picking one or several roles starts them independently in parallel; in orchestrator projects, messages without `@` or with multiple roles go to the orchestrator (hand-typed `@name` is plain text).
- **Channels & Workspaces**: create, archive, and delete channels from the sidebar, and register multiple local repository directories or linked Git worktrees (agents can also register their own worktrees via `channel.update`). The channel header includes a **Workspaces N** popover to inspect branches/dirty changes on demand and open the right-side repo/diff preview drawer, plus **⏰ N** for pending callbacks and *Stop agent / Stop all* in the composer.
- **Docs, Guidelines & Local Skills**: stored in `~/.missioncrew/` under dedicated Git histories with diff, restore, and project recycle bin; the Skills page supports importing local folders, uploading ZIPs, or scanning drop directories automatically.
- **Automation & Delivery History**: subscribe to GitHub polling sources, external webhook sources, and cron schedules; inspect 7-day delivery history and full event payloads on the source page, and check exit codes and output per run on the automation detail page.
- **Task board**: optional issue-like task board with status and `property: value` labels, channel bindings, append-only status briefs, and custom data-source sync.
- **Project & Global settings**: manage roles, orchestrator toggle, local repositories, credential environments, global role/guideline/skill inheritance, runtime updates, custom API providers, and webhook / GitHub polling sources.
- **Runtime status & Notifications**: monitor live runtime instances, call history, and quota windows for Codex, Claude, Antigravity, Kimi, and Grok accounts (with per-role auto-pause linkage); toggle per-project browser notifications from the bell next to the project name.

## Security and data directory

**There is no authentication of any kind.** The web UI and API can browse local directories and dispatch agents that run commands, so `mc serve` listens on `127.0.0.1` only by default. To reach it from other devices on your LAN, pass `--host 0.0.0.0` explicitly (or set `MISSIONCREW_HOST`), do so only on a trusted network, and never expose it to the internet — see [SECURITY.md](SECURITY.md). The chat concurrency limit defaults to 16 and can be changed with `--chat-workers <N>` or `MISSIONCREW_CHAT_MAX_WORKERS`. Webhooks for automation scripts use a separate port (default 8322) whose only entry point is "verify the signature, then trigger the script"; when GitHub or another external system needs to push events, forward only that port — see [docs/en/automation.md](docs/en/automation.md).

Platform data (SQLite, document libraries, agent workspaces, service state & logs) defaults to `~/.missioncrew/` in your home directory; override it with `MISSIONCREW_HOME`. **Nothing is ever written into your code repositories.**

## Running in the background

MissionCrew ships with built-in native background service management — no Node.js or external process manager required (run `mc` directly after `uv tool install`, or `uv run mc` in a source checkout):

```bash
mc start --open                          # start in background and open the UI (add --host 0.0.0.0 for LAN)
mc status                                # check daemon/worker PIDs, /api/overview health, restart count, and active runs
mc logs -n 100                           # show the last 100 log lines (add -f to follow)
mc restart                               # restart, keeping previous options and picking up updated PATH
mc stop                                  # graceful stop (refuses while agents are active unless -f is passed)
```

Key behaviors:

- **Thin crash-restarting daemon with circuit breaker**: `mc start` launches an ultra-lightweight Python stdlib supervisor daemon alongside the web server. If the server crashes unexpectedly, it automatically restarts with backoff (2s / 4s / 8s / 15s); if it crashes 5 times consecutively without staying up for 60 seconds, the circuit breaker stops retrying so a broken instance never spins CPU or memory. Clean exits and `mc stop` never trigger a restart.
- **Full `PATH` inheritance & automatic host-env isolation**: the service inherits the caller's environment (especially `PATH`, used to detect installed Agent CLIs; after installing a new CLI, run `mc restart`). Variables injected by host terminals (`VSCODE_*`, `CLAUDE_*`, `GIT_ASKPASS`, `SSH_AUTH_SOCK`, …) are stripped by the dispatch layer before agent subprocesses start, regardless of how the service was launched.
- **Active-work gate & logs**: `mc stop` and `mc restart` check for active chat runs, running runtime instances, and background tasks, refusing to interrupt live agents by default and shutting resident CLI sessions down gracefully; logs go to `~/.missioncrew/server.log`.
- **Health checks**: hit an endpoint that reads the database, such as `/api/overview`; the home page is static HTML and a 200 there proves nothing.

## License

Released under the [MIT License](LICENSE).

## Acknowledgements

Inspired by [multica](https://github.com/multica-ai/multica), [hapi](https://github.com/tiann/hapi) and other happy-family apps.

Thanks to the [linux.do](https://linux.do/) community.
