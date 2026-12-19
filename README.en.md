# MissionCrew

[中文](README.md) | English

**Turn the Agent CLIs already installed on your machine into a collaborative engineering team.**

Bring your own local agents and existing subscriptions — **Claude Code, Codex, Antigravity, Grok, Cursor, Kimi** and more, with zero proxy markup. Mention them with `@` in one shared channel so multiple models investigate, code, review, and test together without copy-pasting between windows; back your projects with versioned guidelines, local skills, and docs (**without ever polluting your code repositories**); and hook up GitHub event automation so agents respond to and resolve issues unattended.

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

### 2. End-to-end project development — guidelines, local skills & docs, zero repository pollution
- **Complete project workspace**: each project ships with its own Git-versioned **Guidelines**, **Local Skill packages** (import existing local folders/ZIPs or let agents author them), versioned **Document library**, environment-based **Credentials** (values stay out of prompts and are redacted from messages and logs), and channel registration of multiple repositories and **Git worktrees** with live diff preview.
- **Never pollutes your repos**: all platform data, workspaces, guidelines, skills, documents, and revision histories live cleanly in `~/.missioncrew/` — **nothing is ever written into your business repositories**.
- **Agents maintain the workspace for you**: describe your guidelines, skills, docs, channels, or automation scripts in chat and let agents create and update them through platform actions; use the web UI for review and light tweaks.

### 3. Autonomous multi-agent collaboration — No-Orchestrator or Orchestrator mode, playing to each model's strengths
- **Equal peer collaboration out of the box (No-Orchestrator)**: on first CLI detection, MissionCrew creates equal roles named after each detected agent (`@claude`, `@codex`, `@kimi`, …) with no orchestrator — mention multiple models together to investigate in parallel, cross-review, and hand off freely.
- **Role specialization & automatic orchestration (Orchestrator mode)**: when you want an autonomous pipeline, bind each role to the runtime, model, and persona it excels at (e.g. Claude Opus as lead/architect, Codex for coding, Claude Sonnet for review, Kimi for testing) and appoint an orchestrator; give a one-line request and it breaks down, dispatches, reviews, sends failures back for fixes, and delivers end to end.

### 4. GitHub event-driven & scheduled automation — let agents handle issues and PRs unattended
Just save a GitHub token (**no public IP and no repo-admin webhook setup required**; if you do have a public endpoint, dedicated port 8322 supports signature-verified webhooks too), and MissionCrew polls your chosen repositories read-only for new issues, comments, PR opens/reviews/merges, and `@mention` notifications. The moment an event arrives, an automation script wakes agents directly in a channel — **when someone files an issue, mentions you in a comment, or opens a PR, agents can automatically reproduce and analyze it in an isolated git worktree, implement the fix, run your local CI skill, publish the write-up to the project doc library, and open a PR or reply on GitHub**. Combined with cron schedules and role-registered one-shot callbacks (e.g. resume after a PR merges or CI passes), you only watch the channel and step in when needed.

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

### Scenario 1: reuse local subscriptions — `@` multiple agents in one channel & capture docs (out of the box, No-Orchestrator)

Getting several agents to cooperate used to mean asking one tool for a plan, copying the answer into another tool for review, and pasting the feedback back. MissionCrew starts in equal no-orchestrator mode by default: one channel is one topic, every agent reads the same conversation history, and nobody has to relay context by hand.

1. **Bind repositories / worktrees**: add your local code repositories in **Project settings**, create a channel with ＋ next to **Channels**, and bind one or more repository directories or Git worktrees (when an agent creates a worktree itself, it can register it on the channel too; click **Workspaces** in the header anytime to inspect branches and diffs).
2. **Mention multiple agents in parallel**: type `@` in the composer — pick one role to run it directly, or **mention several roles together so each starts independently in parallel**. The channel remembers your selection for the next message; click another role to switch.
3. **Hand off fixes & save to the doc library**: mention another role in the next message and it reads everything above with zero copy-paste. Once solved, say "write up the root cause and fix as a project doc" and the agent publishes it via `document.publish` into the **project's versioned document library** (with Git diff and rollback — **never cluttering your business repository**).

![No-orchestrator project: @claude and @codex investigate the same problem, Claude fixes it using Codex's finding, Codex reviews and Kimi adds tests](docs/images/get-started/multi-agent.jpg)

Here the human mentions `@claude` and `@codex` together to investigate a slow order endpoint; they find an N+1 query and a missing index respectively. Then `@claude` fixes both using Codex's finding, `@codex` reviews the change and `@kimi` adds regression tests — all without copying anything between tools.

**Continue on your phone**: the service only listens on loopback by default. To follow progress or send a quick instruction from your phone, start it with `mc start --host 0.0.0.0` (or `mc restart --host 0.0.0.0`), join the same LAN and open `http://<your computer's LAN IP>:8321`; the page switches to a mobile layout. There is no authentication, so only do this on a trusted network — see [SECURITY.md](SECURITY.md).

<img src="docs/images/get-started/mobile.jpg" width="300" alt="The same channel on a phone">

### Scenario 2: combine guidelines, local skills & docs for end-to-end orchestration (Orchestrator mode)

When a project needs a repeatable engineering pipeline, combine **specialized roles, workflow guidelines, local skills, and the versioned document library**. All of them live in `~/.missioncrew/` under dedicated Git history (**zero repository pollution**), and agents can create and maintain them directly from chat.

1. **Assign roles by strength and appoint an orchestrator.** Create or tune roles in **Project settings** (e.g. `@lead` with Claude Opus, `@dev` with Codex, `@reviewer` with Claude Sonnet, `@tester` with Kimi) and select `@lead` as the orchestrator under **Project settings → Project info**.

   ![Project settings: @lead selected as the orchestrator](docs/images/get-started/orchestrator.jpg)

2. **Have the orchestrator write workflow guidelines.** Say in chat "write the stages — analysis, design doc in the doc library, worktree implementation, review, testing, merge — as a guideline named `dev-workflow`, stating who owns each stage and what done means", and the orchestrator saves it with `guideline.save` and posts the link. Guideline indexes enter every role's context automatically, and you can refine any guideline later via its bottom-right page chat.

   ![Guideline dev-workflow: which role owns analysis, development, review, testing and merge, and what each stage must deliver](docs/images/get-started/guideline.jpg)

3. **Reuse your local skills or create new ones.** Already have skill folders on disk? On the **Skills** page, **import a local folder**, upload a ZIP, or drop the folder straight into the shown library directory — MissionCrew discovers it automatically and versions it with Git (you can also share skills globally across projects; see [Project skills](docs/en/skills.md)). Or describe one in chat: "turn our local CI into a skill named `local-ci` that runs ruff, mypy, and pytest in order". In the screenshot, `local-ci`, `code-review`, and `git-commit` back self-testing, review checklists, and commit rules.

   ![Skills page: the full local-ci directory and its SKILL.md preview](docs/images/get-started/skills.jpg)

4. **One sentence to run the full pipeline & archive docs.** State the requirement without mentioning anyone (it goes to `@lead` by default). The orchestrator dispatches stage by stage: research notes and design specs are published into the project's versioned doc library, code edits happen in isolated Git worktrees, failed reviews loop back to `@dev` for fixes, and verified results are summarized back to you.

   ![The orchestrator follows dev-workflow: analysis, development, review (one round of fixes), testing, merge, then a summary](docs/images/get-started/workflow.jpg)

### Scenario 3: GitHub event-driven automation — respond to issues and PRs unattended

Once your guidelines, local skills, and doc library are in place, connect **GitHub event triggers** so your agent team reacts directly to repository activity — no heavy task-board syncing required, events wake channel agents immediately (see [Automation & event triggers](docs/en/automation.md) for full details and external webhooks).

1. **Save a GitHub token and create a GitHub polling source (no public IP needed).** Under **Global settings → Credentials**, create a `GITHUB` environment with a `TOKEN` variable (injected only as workspace credential files; `gh` and `git` inside scripts and agent runs reuse it automatically, while secret values stay out of prompts and are redacted from logs). Then under **Global settings → Webhook sources**, click **+ New GitHub polling source**, pick that credential, set the poll interval (default 60s), and optionally enable account notifications (`@mentions`, assignments, review requests).
   > If your host has a public URL or tunnel, you can also use an external webhook source on the dedicated signature-verified port `8322` for sub-second delivery — the script format is identical.

2. **Ask the orchestrator to write the event script and subscribe repositories.** No need to hand-write scripts or hardcode repos in the source — just say in chat: "write an automation script subscribed to the `github` source for `issues` and `pull_request` events on `acme/webshop`; when a new issue opens, wake `@lead` in the channel to handle it following `dev-workflow`, and notify the channel when a PR merges". The orchestrator saves it via `automation.save` with `github_repos` / `github_events` and it takes effect within seconds; adding more repositories later is just a one-line update by the agent.

   <details>
   <summary>Example script: GitHub events waking a channel agent directly</summary>

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   [ "$MISSIONCREW_TRIGGER" = webhook ] || exit 0
   action=$(jq -r '.payload.action // ""' "$MISSIONCREW_WEBHOOK_EVENT_FILE")

   case "$MISSIONCREW_WEBHOOK_EVENT.$action" in
     issues.opened)
       jq -c '{channel: "general", mentions: ["lead"],
               content: ("New Issue #\(.payload.issue.number) \(.payload.issue.title)\n"
                         + "\(.payload.issue.html_url)\nPlease evaluate following dev-workflow, fix in a worktree, and open a PR")}' \
         "$MISSIONCREW_WEBHOOK_EVENT_FILE" \
         | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call message.publish --arguments-file -
       ;;
     pull_request.merged)
       title=$(gh api "$(jq -r '.payload.pull_request.url' "$MISSIONCREW_WEBHOOK_EVENT_FILE")" --jq .title)
       jq -c --arg title "$title" '{channel: "general", mentions: ["lead"],
               content: ("PR #\(.payload.number) merged: \($title). Please update project docs and clean up its worktree.")}' \
         "$MISSIONCREW_WEBHOOK_EVENT_FILE" \
         | "$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call message.publish --arguments-file -
       ;;
     *) echo "Ignore $MISSIONCREW_WEBHOOK_EVENT.$action" ;;
   esac
   ```

   </details>

3. **Result: autonomous end-to-end delivery & event callbacks.** As soon as a new issue lands or someone `@mentions` you on `acme/webshop`, the script posts into the channel and wakes the agent: it analyzes the issue, fixes it in an isolated worktree, runs your local `local-ci` skill, records the root cause and verification report in the project doc library, opens a PR, and replies on GitHub. When an agent needs to wait for a human reply or a PR merge before taking the next step, it registers a **one-shot GitHub event callback (`callback.create`)** to wake back up automatically; periodic maintenance checks can also run on a `cron` schedule in the same automation system.

   ![Issue #231 auto-dispatched to the orchestrator: analysis, fix, PR, and summary posted back to the channel](docs/images/get-started/auto-dispatch.jpg)

   > If you also want a visual Kanban overview of external issues, scripts can optionally sync data sources with `board_source.save` — see [docs/en/automation.md](docs/en/automation.md).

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
