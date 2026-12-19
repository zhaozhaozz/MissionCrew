# Agent harness workspace and project data boundaries

MissionCrew is a local multi-agent harness: it assembles roles, runtimes/models, project context, shared materials, and channel collaboration. A task is an issue that enters channel collaboration, not a separate execution flow. MissionCrew is not a business repository, and platform runtime files must not be written into business code directories.

## The two kinds of `docs` / `documents` are not the same layer

- The source repository's `docs/` holds MissionCrew's own development and usage documentation and is committed with the source code; the English version lives in `docs/en/`, which is where this file is. Running agents read a read-only copy of the English docs (`docs/en/`) through the workspace's `platform-docs/`; the entry point is the `README.md` index.
- The agent harness's `.missioncrew/documents/` is the versioned document entry point of a MissionCrew project, read and written by running agents. It lives in the platform data directory, not in the business source repository.

Therefore, the fact that the source repository uses `docs/` does not mean the runtime entry point should also be called `docs/`. The stable name of the runtime read/write entry point is `documents/`, and its environment variable is `MISSIONCREW_DOCUMENTS_DIR`; the prefix for project resources exposed to channels or the Web is `MISSIONCREW_PROJECT_URL`, and the document entry point also has the convenience variable `MISSIONCREW_DOCUMENTS_URL`.

## Working directory and harness directory

Each run involves two locations at the same time:

1. `workdir` is the actual working directory. When the channel is bound to a code repository, it is usually that repository, where agents read code and run commands. Several roles and humans may be changing the same repository at the same time, so the prompt requires an agent to create its own git worktree before changing code (following the repository's convention if it has one, otherwise at `<repository>/.worktrees/<name>`, which stays inside the authorized directories), to edit, build, and commit on a new branch there, and to state the worktree path and branch in its final reply; when the working directory is already a worktree created for the task, the agent works in it directly, and reading code or running checks that change no files needs no worktree. Committing, merging back, and cleanup follow the task brief and the project guidelines; details are in section 3 of `manual.md`.
2. `MISSIONCREW_WORKSPACE` points to a separate `.missioncrew/` in the platform data directory. It holds the project materials, task views, history, and run records provided by MissionCrew, and never enters the business source code or business Git commits.

Chat workspaces are isolated and reused per `project × channel × role`. Different roles do not share the same `channel-history.json` or Agent Tool token, but `.missioncrew/documents/` links to the same project document library, so project documents are shared among the roles permitted to run.

## File system access policy

Chat runs default to `full-access` (a local trusted environment, efficiency first): MissionCrew does not block roles from reading or writing their own runtime/agent directories or paths referenced by global user prompts. Under `full-access`, Codex uses `dangerFullAccess`, Antigravity disables `--sandbox`, Claude skips application-layer write-path blocking, Copilot appends `--allow-all-paths`, and OpenCode allows `external_directory` by default. When directory sandboxing is desired, set `MISSIONCREW_FILESYSTEM=workspace-write` (or `read-only`) before starting `mc serve`.

The prompt and environment variables still list the current project's repositories, `.missioncrew` workspace, channel working directory, and each runtime's own directories (`CliSpec.private_dirs`), so agents can locate project materials directly and runtimes that rely on `--add-dir` / `additionalDirectories` recognize both the working directory and their own directories. In `workspace-write` mode, `_prepare` in `runtime/manager.py` additionally adds system temp directories (`/tmp`, etc.) to the sandbox's writable roots so that toolchains that implicitly use `/tmp` do not fail inside the sandbox; `read-only` adds no such directories.

Put task-specific temporary files in a task directory the business repository already uses (for example the project's conventional `.tmp/` or `.e2e/`); when the project has no such convention, use `$MISSIONCREW_WORKSPACE/temp` and clean it up when the task ends.

A typical layout:

```text
.missioncrew/
├── README.md
├── manual.md
├── project.md
├── platform-docs/          # MissionCrew's own docs (read-only copy of the repository's docs/en/)
├── documents/              # Entry point to the project's versioned document library
├── tasks/                  # Project-level shared read-only Markdown view of active tasks
├── guidelines/             # Project-level shared live view of enabled guidelines
├── skills/                 # Project-level shared live view of enabled skills
├── channel-history.json    # Chat workspaces only; isolated per role
├── .agent-tool-token       # 0600 role token
└── runtime/                # Diagnostic files such as recent runtime output
```

Besides the chat workspaces, each channel also has channel-level shared directories, at the same level as each role's `.missioncrew`: `page-context/<kind>/` stores snapshots of the page content when a config-page chat on the Web document or guideline page is sent to the channel; `uploads/` is where earlier versions stored input-box attachments, and only older channels still have it, because attachments now go into the project document library (see `documents/` below). They do not belong to any role; when they exist, they are authorized for every role that runs in that channel, so the same page message can read the paths given in it whether it is handed to the orchestrator, a single role, or multiple roles.

## Read/write semantics of each directory

### `documents/`

`documents/` is a symbolic link to the project's document worktree. Agents can read Markdown or other project materials; when a chat role publishes or replaces a file it should use the `document.publish` Agent Tool action, and to move or rename a file it should use `document.rename`, so that path, conflict, and permission errors come back within the current turn and an audit record carrying the role's identity is produced. The orchestrator can delete files with `document.delete`, and the deletion itself also creates a Git revision. Scanning for direct edits after a run ends exists only for compatibility with old sessions. The Git history of this document library does not belong to the business repository and is not in the workspace either; agents list versions and read old content with `document.history` (`guideline.history` / `skill.history` for guidelines and skills). Text or binary files that humans upload from the Web documents page also go into the same worktree and revision history, and are not copied into the business source directory. Files that humans upload or paste in the chat input box are stored at `upload/<YYYY-MM>/<YYYYMMDD-HHMMSS>-<original file name>`; the attachment list at the end of the message gives them as document links whose link text is the path in the document library, and agents read that path under `documents/`.

Document directories are not standalone resources. A relative path `a/b/c.md` appears on the Web as an `a/b` directory containing `c.md`; publishing or renaming a file creates the target's parent directories automatically. Empty directories do not appear in the file list or the Git history, so there are no separate actions to create, move, rename, or delete a directory.

When guidelines and skills need to reference project documents, use ordinary Markdown links. Agents read the link targets on demand according to the task; the platform does not need to maintain an extra reference list.

Internal paths are only for runtime tool access and are not Web addresses. Chat replies and the API use root-relative resource URLs:

```text
/resources/<project-id>/documents/<path-relative-to-document-library>
```

For example `[Architecture overview](/resources/acme-shop/documents/architecture/current.md)`. This URL can be clicked, refreshed, and copied, and does not contain the platform data directory; the Web resolves it to the corresponding project's document page. Before publishing an agent reply, the platform also normalizes real document library paths that were output by mistake into resource URLs, and the frontend remains compatible with path links already saved in history.

## Unified resource URLs

Channels, tasks, dashboards, guidelines, skills, and documents use the same set of project-level resource URLs. Chat Markdown, platform action receipts, and the API's `resource_url` all use these addresses; clicking, refreshing, copying, and browser back/forward restore the corresponding project and item. For the complete resource lifecycle, API, and agent and Web contracts, see [MissionCrew resources](resources.md).

| Resource | URL |
| --- | --- |
| Channel | `/resources/<project>/channels/<channel-id>` |
| Task | `/resources/<project>/tasks/<task-id>` |
| Custom dashboard | `/resources/<project>/dashboards/<board-id>` |
| Built-in task board | `/resources/<project>/dashboards/tasks` |
| Guideline | `/resources/<project>/guidelines/<name>` |
| Skill / file inside a skill | `/resources/<project>/skills/<skill-id>[/<relative-path>]` |
| Project document | `/resources/<project>/documents/<relative-path>` |
| Project recycle bin | `/resources/<project>/recycle-bin` |
| Project settings (optionally a section, such as the credentials form `settings/credentials`) | `/resources/<project>/settings[/<section>]` |

`channel-id` and `board-id` use short IDs within the project; the URL does not expose the `<project>:<id>` namespace used by the database. `dashboards` is the public resource type for dashboards; when the Web reads an old-style `boards`, `dashboard`, or `panels` address, it normalizes it to `dashboards`. Real directories are only for runtime tool calls and cannot be used in place of these Web URLs.

### `platform-docs/`

`platform-docs/` links to `platform-docs/` in the data directory; its content is a copy of the source repository's English docs, `docs/en/*.md`, shared by all projects and all roles. Each time the platform assembles a workspace, it compares the copy with the source, rewrites only the files whose content differs, and deletes extra files, so any changes an agent makes to it are reverted at the next assembly. `README.md` is the index and describes each document's content and when to use it; `manual.md` only contains the agent's behavior rules, while the complete description of platform mechanisms is here, for agents to look up as needed.

### `credentials/`

Credentials humans save for agents are kept as **environments**: an environment is a group of variables that are used together (address + user name + password, or just one token), each marked as secret or not. `credentials/` links to the project-level credential directory `projects/<project>/runtime-context/credentials/` (directory mode 0700). Each environment is a subdirectory of it (0700) with one file (0600) per variable that has a value, named after the variable, such as `credentials/STAGING_ADMIN/PASSWORD` or `credentials/SENTRY/TOKEN`. The file content is the value itself: a single-line value has no trailing newline, and a multi-line value (such as a PEM private key) keeps its trailing newline. `index.json` lists each environment's name, purpose, scope (`global` / `project`) and variable table (`variables`: each variable's `name`, `secret`, `available`), without secret values.

The environments available to a project are the global environments plus the project's own, and a project environment replaces a global one of the same name **as a whole**: variables are not merged one by one, so a variable that exists in the global one but not in the project one cannot be read in that project. After a human (in Global settings or Project settings) or an agent (for the current project via `credential.save` / `credential.request`) saves, edits or deletes an environment, the platform rewrites the directories of the affected projects immediately (a global environment affects every project), so the next command of a long-lived session already reads the new value.

The two kinds of variable differ only in how they are protected:

| | Secret variable | Plain variable |
| --- | --- | --- |
| Where the value is stored | The value column of the credential table, apart from metadata | In the metadata |
| Page and API | Omitted from list and save responses (last 4 characters shown by default); humans can click View in the Web UI to read on demand via the dedicated `/secrets` endpoint (`no-store` + audit) | Shown as is, editable |
| `index.json` | Only `name`, `secret`, `available` | Also `value` |
| Redaction of stored text | Replaced with `[credential:<environment>.<variable>]` | Not replaced |

When a human saves an environment they submit the complete variable list, and every variable must have a value; turning a saved secret into a plain variable requires entering the value again, since keeping it would reveal the secret on the page. A plain value is at most 4 KB, a secret value at most 64 KB, and an environment holds at most 50 variables.

An agent reads a secret variable only inline in the command that needs it (for example `NPM_TOKEN="$(cat "$MISSIONCREW_CREDENTIALS_DIR/NPM/TOKEN")" npm publish`), never prints it and never copies it into other files or messages. When the agent already knows values (including secret variables — such as a newly generated token or key, a pending variable it can now fill in, or an existing secret to rotate), it can call `credential.save` to write or update them in the project environment while keeping unmentioned variables intact; when a variable is missing and unknown it calls `credential.request` to register an environment or add variables to an existing one so a human can fill them in instead of asking for them in chat (known plain or secret values may also be passed on `credential.request` and appear in the directory immediately). Humans can fill and save credentials either in Project settings or directly in the chat area: `credential.request` (and `credential.save` when pending variables remain) renders an interactive inline credential card in the message stream, and when a project has pending credentials the channel header also shows a Credentials button to fill and save them in place, hiding automatically once all credentials are filled; submitted values go straight to the project credentials endpoint and never enter chat messages. Variables without a value wait for a human and are marked `available: false` in `index.json`, and an environment none of whose variables has a value does not appear in the directory. Secret values never enter the prompt, Agent Tool results, channel receipts, or regular Web list/overview/save responses; they are only returned to humans on demand in the Web UI through the dedicated `/api/credentials/<environment>/secrets` or `/api/projects/<project>/credentials/<environment>/secrets` endpoints (with `Cache-Control: no-store` and a `credential_secrets_viewed` audit entry). Before messages, run logs, automation run output, Agent Tool arguments and text files published with publish-file are stored, the platform replaces any secret value (and its URL-encoded form) found in them with `[credential:<environment>.<variable>]` (and saving a new secret through `credential.save` / `credential.request` also retroactively redacts the current run's recorded events); values shorter than 8 characters are not replaced, to avoid mangling ordinary text. This is only a safety net against accidental leaks: it cannot recognize a value that was split up or re-encoded, and it is not isolation against malicious local processes.

**Upgrading from earlier versions**: a credential used to be a single secret value in the file `credentials/<name>`. When the service starts these are migrated to environments automatically: credential `NAME` becomes an environment of the same name whose value moves into the secret variable `VALUE` (the read path changes from `credentials/NAME` to `credentials/NAME/VALUE`), while its name, scope, purpose and to-be-filled-in state stay the same. `GITHUB_TOKEN` is the exception: it becomes the `TOKEN` of the `GITHUB` environment described below. After the migration, related environments can be regrouped into one on the page. Old paths hard-coded in automation scripts must be changed to the new ones.

### GitHub identity (the `TOKEN` of the `GITHUB` environment)

The secret variable `TOKEN` of the environment `GITHUB` is the project's identity on GitHub: its value is a personal access token (PAT), either classic (`ghp_…`) or fine-grained (`github_pat_…`). Like any environment it has a global and a project layer, and a project's `GITHUB` environment replaces the global one as a whole: when a project has its own `GITHUB` environment without a `TOKEN`, that project has no GitHub identity and does not fall back to the global token. `TOKEN` must be a secret, and saving it as a plain variable is rejected; the `GITHUB` environment may hold other variables, which the platform does not use. Once the token is saved, `gh` and `git` in agents and automation scripts work as this identity without being passed the token, as if `gh auth login` and `gh auth setup-git` had been run on the machine:

- **gh**: the platform generates a gh configuration in `projects/<project>/runtime-context/github-cli/` (`hosts.yml`, directory mode 0700, file 0600) and injects `GH_CONFIG_DIR` pointing at it. `GH_TOKEN` and `GITHUB_TOKEN` environment variables already present in the host environment are blanked, because gh prefers them and they would otherwise override the project identity.
- **git**: through `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>` the platform configures a credential helper for `https://github.com` and `https://gist.github.com` that reads `credentials/GITHUB/TOKEN` whenever git needs a credential; it also clears the helpers the host already has for those two hosts, so git never falls back to the account of the user who started the service. This only affects HTTPS remotes and changes no repository or user git configuration file; SSH remotes (`git@github.com:…`) keep using the machine's own SSH keys.

Both the gh configuration and the helper read the files on every call, so after the token is replaced the next command of a long-lived session already uses the new value. The environment variables are injected when a Runtime process starts: a long-lived session started before the token was first saved does not have them and can read the file inline instead (`GH_TOKEN="$(cat "$MISSIONCREW_CREDENTIALS_DIR/GITHUB/TOKEN")" gh pr list`), while sessions started afterwards get them automatically. Without this variable the platform injects nothing, and `gh` and git keep using the login of the user who started MissionCrew.

The "GitHub identity" (GitHub 身份) row at the top of the credential section of the settings pages shows the result of a check: the platform calls GitHub's `GET /user` with the token and lists the account, the token type, its permissions (the scopes of a classic PAT; the permissions of a fine-grained PAT cannot be read from the API), the expiry time, and whether the notifications API is available. The result is cached in the service process for 10 minutes, and "Check again" (重新核对) checks again immediately. `GET /api/github` (the global one) and `GET /api/projects/<project>/github` (the one in effect for the project) return the same content, without the token.

How the two kinds of PAT differ:

| | classic PAT | fine-grained PAT |
| --- | --- | --- |
| Authorization | By scope, for every repository the account can access | By selected repositories and permissions |
| Reading and writing code, issues and PRs | `repo` (`public_repo` is enough for public repositories only) | Contents, Issues, Pull requests and other permissions set to read and write as needed |
| Notifications API (`/notifications`) | Available, needs `notifications` or `repo` | Not available |
| Repository events API (`/repos/<owner>/<repo>/events`) | Available | Available, needs Metadata read (included once repositories are selected) |

The platform also uses this token to query GitHub's repository events and account notifications on a schedule and hands new events to the subscribed automation scripts; see "GitHub polling sources" in [Scheduled automation and automatic task handling](automation.md).

### `tasks/`

`tasks/` points to a project-level shared read-only view (`projects/<project>/runtime-context/tasks/`) and only holds platform-generated snapshots of active project tasks; it is not a directory for collaboration drafts or reports. Snapshots are read-only; when an agent creates, edits, appends a brief to, or deletes a task, it must call the Agent Tool explicitly, and file changes are not synced back to the task. A task contains `title`, `summary`, a body, `labels` (the status is a `status: <text>` label), and optional `channel_ids`; tasks of a custom data source additionally have `source` in the snapshot, and tasks that have `external_id`, `url` (the link to the original item) or `meta` (synced ones, or ones created with these fields) carry those fields too. Snapshots are incrementally synced each time a workspace is assembled, and modifying a single task through a `task.*` action or the Web API immediately updates that task's snapshot file. Chat roles create a task with `task.create` and modify a task with `task.update` carrying `snapshot_updated_at`; the tool reports version conflicts immediately. Append a status brief with `task.brief`; the project orchestrator deletes a task with `task.delete`, and the task and its briefs go into the project recycle bin. `status_briefs` in the snapshot frontmatter is read-only history. Collaboration drafts and reports should be put in a suitable directory of the document library through `document.publish`.

The status is free text; the built-in board uses `待处理` (to do), `处理中` (in progress), `已阻塞` (blocked), and `已完成` (done) by default, and humans, agents, and scripts can all change it directly. The Agent Tool uses `snapshot_updated_at` to keep an old version from overwriting newer content, and on a conflict the error carries back the current task. Channel binding is optional; "processing a task" simply means sending a dispatch message in one channel: the first bound channel by default, or the project's `general` channel when there is no binding, and a human dispatching it can pick another channel.

### `guidelines/` and `skills/`

`guidelines/` points to a project-level shared live view that holds the complete Markdown of all enabled guidelines (the effective merged set of global guidelines and project overrides), with `name` and `description` in the frontmatter. Global guidelines live in `global/guidelines/` (history in `global/guideline-history.git`) and project guidelines live in `projects/<project>/guidelines/` (history in `projects/<project>/guideline-history.git`); on save, restore, enable/disable, or delete, the platform first updates the source of truth and indexes, then refreshes the live views of all affected projects (every project for global changes) with atomic file replacement, and only then returns success. All channel role workspaces link to the same view, so within the same agent turn, re-reading after `guideline.save` returns gets the new version without waiting for the next assembly; a deleted or disabled guideline also disappears from the view immediately; disabled guidelines are not in the view, and the orchestrator reads them with `guideline.list` (likewise `skill.list` for skills). The shared context only provides guideline summaries, content versions, and file paths; the agent first judges relevance from `description` and reads the full text when needed.

`skills/` likewise points to a project-level shared live view, in which each enabled skill links via a relative path to its complete skill directory (`projects/<project>/skills/<id>/` for project-owned/overridden items, `global/skills/<id>/` for inherited global items); besides `SKILL.md`, a skill can contain relative files such as `scripts/`, `references/`, and `assets/`. Project and global skill sources each have their own separate bare Git history storing the whole package and executable permissions; `skill.save`, `skill.delete`, Web editing, import, and scanning all commit content changes and refresh the shared views of affected projects before completing, so once an action returns success, creation, enabling/disabling, content updates, and deletion are all visible to every existing workspace. Guidelines and skills are not bound to roles or runtimes; the agent judges whether they apply to the current task. A new package copied directly into either the global or project skill drop directory enters the index and revision history at the next scan or run assembly. For the import, inherit-override, direct drop, and history restore rules, see [Project and global skills as complete directories](skills.md).

## Consistency boundaries

| Resource | Source of truth | Agent entry point | Guarantee when the call returns success |
| --- | --- | --- | --- |
| Document | Project document worktree + separate Git history | Link to the worktree directory | Publishing, overwriting, or moving to the recycle bin is reflected directly in all workspaces |
| Guideline | Guideline worktree + Git history + Project index | Project-level live view of enabled guidelines | The index and the atomic mirror have both been refreshed; all workspaces read the same version |
| Skill | Project skill package directory + Git history + Project index | Project-level live view of enabled skills | The package version, content, and list of enabled members have all been refreshed |
| Task | SQLite task + status brief records | Project-level shared read-only Markdown view | Tool changes incrementally refresh the affected snapshot; content edits use `snapshot_updated_at`, and appending a brief does not overwrite history |
| Credentials (environments) | SQLite credential table (secret values stored apart from metadata) | Project-level credential directory | The credential directory and index of every affected project (all projects for a global environment) have been rewritten |

"Returns success" here means the Agent Tool or Web API has completed the entire sync chain. If any step among Git, the index, or the live view fails, the call returns a structured error instead of success; the guideline view is replaced using a temp file in the same directory, so readers only ever see the complete old version or the complete new version, never a half-written body. A prompt already sent to the runtime is not modified retroactively during the turn, but the file paths given in the prompt point to the new version in real time; the next assembly recomputes the shared context version and sends the new summary to the reused session.

Project-level deletions are all written to `projects/<project>/recycle-bin/`, but this internal directory is not authorized to the runtime. Agents use `recycle.list`, `recycle.restore`, and `recycle.purge`, and humans use the project recycle bin page; documents, guidelines, skills, dashboards, channels, roles, tasks, and local code repositories share the same list. A restore returns success only after the content, the project index, and the shared live views have all been refreshed; when the target identifier conflicts, the recycled item is kept so that the user can rename it, remove the conflict, or permanently delete it, and then handle it again.

### `channel-history.json`

The history file in a chat workspace is structured JSON that the agent reads proactively when the recent conversation excerpt is not enough. The orchestrator role can see full role information; executors read a separate redacted view, in which other executors are anonymized and their runtime, model, and effort are not exposed. Only the orchestrator can dispatch other roles; through `message.publish`, executors can mention only the orchestrator, or themselves in another channel.

### `runtime/`

`runtime/` stores diagnostic information such as the runtime's recent output, used for live display, troubleshooting, and recovery. It is platform runtime state and must not be committed to the business repository. Runs without a harness workspace (channels that belong to no project) write diagnostic logs to `runtime/` under the platform data directory root, and likewise do not create `.missioncrew/` in the business repository.

## Injected environment variables

| Variable | Meaning |
| --- | --- |
| `MISSIONCREW_WORKSPACE` | The `.missioncrew/` root directory of the current channel role |
| `MISSIONCREW_PROJECT_URL` | The Web resource URL prefix of the current project, i.e. `/resources/<project>` |
| `MISSIONCREW_DOCUMENTS_DIR` | The current project's document entry point, i.e. `.missioncrew/documents/` |
| `MISSIONCREW_DOCUMENTS_URL` | The Web resource URL root of the current project's documents; the final reply uses it to build links |
| `MISSIONCREW_GUIDELINES_DIR` | Directory of enabled guideline Markdown files |
| `MISSIONCREW_SKILLS_DIR` | Directory of enabled skills |
| `MISSIONCREW_TASKS_DIR` | Directory of project task Markdown files |
| `MISSIONCREW_MANUAL` | The agent manual `manual.md` |
| `MISSIONCREW_PLATFORM_DOCS_DIR` | The copy of MissionCrew's own docs, `platform-docs/` |
| `MISSIONCREW_CREDENTIALS_DIR` | The directory of credentials available to the project, `credentials/`, one subdirectory per environment and one file per variable |
| `GH_CONFIG_DIR` | Only when the project has a GitHub identity (the `TOKEN` of the `GITHUB` environment): the gh configuration directory generated by the platform, which signs `gh` in as the project's GitHub identity |
| `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>`, `GIT_CONFIG_VALUE_<n>` | Only when the project has a GitHub identity: configure the git credential helper that reads that token file for HTTPS remotes on github.com, appended after any such configuration already in the environment |
| `MISSIONCREW_CHANNEL_HISTORY` | The channel history file visible to the current role; chat runs only |
| `MISSIONCREW_CHANNEL_ID` | The current channel id |
| `MISSIONCREW_SESSION_KEY` | The runtime session key of the current channel×role |
| `MISSIONCREW_ALLOWED_DIRS` | All authorized directories after unified policy resolution (JSON array): local code repositories, the project document library, the harness workspace, the task/guideline/skill views, the project and global skill drop directories, the platform docs copy, the legacy channel upload directory when it exists, plus the system temp directory and runtime-owned directories added by the default policy |
| `MISSIONCREW_READABLE_DIRS` / `MISSIONCREW_WRITABLE_DIRS` | JSON arrays of readable / writable directories after unified policy resolution |
| `MISSIONCREW_SKILL_DIRS` | JSON array of the skill directories assembled for this run |
| `MISSIONCREW_RUNTIME_PERMISSIONS` | JSON of the approval / filesystem / network permission intent |
| `MISSIONCREW_AGENT_TOOL_URL` | Root address of the unified Agent Tool API |
| `MISSIONCREW_AGENT_TOKEN_FILE` | Bearer capability file whose path is stable and whose content is atomically rotated per run |
| `MISSIONCREW_AGENT_TOOL_PYTHON` | Python interpreter that can run the Agent Tool CLI module |

The three Agent Tool variables above are injected both in chat runs and in automation scripts; an automation script's token file is at `automations/<project>/<id>/.agent-tool-token`, and the script additionally gets `MISSIONCREW_PROJECT_ID` and `MISSIONCREW_AUTOMATION_ID`; a script's `MISSIONCREW_CREDENTIALS_DIR` points directly at the project-level credential directory.

The runtime's actual `PWD` is still `workdir`. Adapters that support native multi-directory authorization convert the allowed directories into the corresponding command-line arguments; other runtimes can also learn these paths from the environment variables and the prompt context. For the Agent Tool's identity, scope, action, and error contracts, see [MissionCrew Agent Tool API](agent-tool-api.md).

## Platform-internal data boundary

Project databases, webhook secrets, document Git metadata, the raw channel history stored by the platform, and other roles' history views are outside the agent's authorized scope; credentials humans save for agents are provided only through `credentials/`. The agent only gets the business directories the current run needs and its own harness workspace.

## Development constraints

- Do not automatically create `.missioncrew/` in a business repository bound to a channel.
- Do not rename the runtime `.missioncrew/documents/` just because the source docs live in `docs/`.
- When migrating runtime directories, automatically handle only symbolic links that the platform created and whose targets are unambiguous; ordinary files or directories must be kept and the conflict reported.
- When adding a new writable file, make clear whether it belongs to shared project materials or to role-isolated state, and choose its directory accordingly.
- After project settings change, refresh the materialized files and the persistent shared context; reused sessions must not keep using the old configuration.
- Business code and deliverables are written to `workdir` or a local code repository; project documents enter the document library through `document.publish`, and tasks are written to the platform through task actions.
- Agent replies must not publish real `.missioncrew` paths or `file://` links; reference platform resources with `/resources/<project>/<resource-type>/<id-or-path>`.
