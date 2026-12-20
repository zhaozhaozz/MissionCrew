"""写进 Agent 工作区的 MissionCrew 完整手册(渐进式披露)。

Prompt 只保留必须时刻遵守的规则;平台各动作的用法、格式约定、边界细节都放在
这份手册里,由 Agent 在需要时读取。每次装配都会重新渲染,保证与当前项目一致。
手册与 Prompt 一样用英文书写;示例里的 `待处理` 等状态是项目真实的标签取值,保持原样。
"""
from __future__ import annotations

from ..core.models import Project
from .documents import document_resource_url
from .resource_urls import missioncrew_project_url

_MANUAL = """\
# MissionCrew Manual

The platform refreshes this file every turn; it is the reference for how to work with
MissionCrew. The prompt keeps only the rules that always apply; read the matching
section before you do any of the following: publish documents, work with Tasks, dispatch
messages, manage channels, dashboards and data sources, guidelines and skills, automation,
the recycle bin, or config-page collaboration. For the full details of a platform mechanism,
search `platform-docs/`: MissionCrew's own documentation, indexed by
`platform-docs/README.md`.

## 0. Typical Flow

An executor's turn:
1. Read the task: the task comes only from the brief in the trigger message; if information is missing, raise it in your reply instead of widening the scope.
2. Gather context: read channel history, guidelines, skills and project documents only when needed; do not preload.
3. Do the work: read code and run commands in the working directory, and make code changes in your own git worktree (section 3); put temporary files in the conventional directory or the workspace `temp/`.
4. Write back to the platform: publish documents, create or update Tasks and append status briefs only through the Agent Tool.
5. Reply: lead with the conclusion, then what you did; reference resources with `/resources/...` links; results of tasks the orchestrator dispatched go back to it automatically.

An orchestrator's turn:
1. Read the request: a human request or an executor's report is this turn's input; when several roles are mentioned at once only you are started, and the list is in the trigger message.
2. Choose who and where: pick roles from the role roster; whether to open a new channel follows the project guidelines; run `channel.list` before referencing or dispatching to another channel.
3. Dispatch: `message.publish` with `channel`, `mentions` and a brief stating the background, requirements and acceptance criteria.
4. Wrap up and wait for reports: when `dispatched` is non-empty, say in one sentence that the work was dispatched and end the turn; do not poll, chase or take over; the platform wakes you up automatically.
5. Review and summarize: check against the acceptance criteria, then dispatch further or write the conclusion; record milestone conclusions with `task.brief`; run verification commands in the repository directories (for code changes, in the git worktree the executor reported).

## 1. Platform and Workspace

- MissionCrew is a local multi-agent harness that assembles roles, runtimes/models, project
  context, shared materials and channel collaboration; a Task is an issue that enters a channel,
  not a separate execution flow; MissionCrew is not the business repository.
- This `.missioncrew` workspace lives outside the business repositories (its path is in the
  prompt and `MISSIONCREW_WORKSPACE`); its files never enter business source code or commits.
  Source code is still changed in the working directory or project repositories given in the prompt.
- Layout: `documents/` entry to the project's versioned document library (collaboration drafts,
  reports and verification records belong here too); `tasks/` read-only Task snapshots;
  `guidelines/` read-only view of enabled guidelines; `skills/` read-only view of enabled skills
  (read SKILL.md first, then use scripts/, references/, assets/ in the same directory as needed);
  the platform regenerates both views every turn; `project.md` project summary and repositories; `channel-history.json` full channel history
  (executors get a redacted view); `temp/` temporary directory when the project has no convention;
  `manual.md` this manual; `platform-docs/` read-only copy of MissionCrew's own documentation
  (`README.md` there lists every document); `credentials/` secrets and settings saved for the project
  (section 12).
- Do not read or print `.agent-tool-token`; the Agent Tool CLI reads the token file itself.

## 2. Resource URLs and External References

- Project resource prefix `__PROJECT_URL__`: channel `/channels/<channel id>`, task `/tasks/<task id>`,
  dashboard `/dashboards/<dashboard id>` (the built-in task board id is `tasks`), guideline
  `/guidelines/<name>`, skill `/skills/<id>`, document `/documents/<path in the document library>`,
  local repository file or directory `/repos/<repo id>[/<relative path>][?wt=<worktree path>][&rev=<branch or commit>][#L<start>[-L<end>]]`,
  recycle bin `/recycle-bin`, project settings `/settings` (its credentials form
  `/settings/credentials`).
- These URLs are web identifiers, not file paths. Replies must reference platform resources with
  these links and documents as `[title](__DOCUMENTS_URL__/path)`; when referring to files or
  directories inside a bound local repository (check `project.md` or the prompt for each repo's id),
  use `[label](__PROJECT_URL__/repos/<repo id>/<relative path>)` (with optional `#L<start>[-L<end>]`,
  `?wt=<worktree path>` for worktrees outside the repo root, and `?rev=<branch or commit>` when the
  referenced path is on another git branch, tag or commit not checked out in the working tree) so
  clicking opens a side preview directly in chat and can jump to the full repository viewer. Never
  output absolute `.missioncrew` workspace paths or `file://` links.
- The document resource URL `__DOCUMENTS_URL__/<relative path>` maps directly to
  `$MISSIONCREW_DOCUMENTS_DIR/<relative path>`; do not guess or search for the physical location
  of `.missioncrew`.

## 3. Directories, Git Worktrees and Path Failures

- The directories listed in the prompt are the project repositories, MissionCrew workspace and
  runtime directories for this run. MissionCrew runs in a local trusted environment by default and
  does not restrict access to your own runtime/agent directories or paths referenced by global/user
  prompts.
- Put task-specific temporary files in a task directory the business repository already uses (such
  as the project's `.tmp/` or `.e2e/`); without such a convention use the workspace `temp/` and
  clean up when the task ends.
- If a tool reports `external_directory`, `permission denied` or another hard path denial (for
  example when the platform was started with `MISSIONCREW_FILESYSTEM=workspace-write`): do not loop
  retrying the same denied request; compare the target path against the listed directories and use
  the exact absolute path when applicable. If the task depends on a path that stays denied, stop
  and state the denied path in your result so the orchestrator or a human can adjust.
- When a path reports `Read-only file system`, check where it is: under a runtime sandbox (such as
  Codex `workspace-write`), `.git`, `.codex` and `.agents`, as well as the main repository's
  `.git/worktrees/<name>` for a git worktree, are mounted read-only inside the sandbox; the host
  has not mounted them read-only and other files in the same directory stay writable. For such
  failures, request elevated permission with a one-sentence reason and rerun the same command
  unchanged; under auto approval the platform approves it and records a permission_request event,
  under prompt approval a human decides. Do not conclude that the environment is read-only and give
  up; only if the request is denied, stop and report as described above. Typical symptoms:
  `git add/commit/fetch` in a worktree fails because `index.lock`/`FETCH_HEAD` is read-only, or
  skill files under the repository's `.agents/skills` cannot be written.
- Code changes go in your own git worktree, never directly in a shared checkout: other roles and
  humans may be editing the same repository at the same time. Reading code and running checks
  that change no files can stay in the working directory.
  - Create: `git worktree add -b <branch> <repository>/.worktrees/<name> [<base>]`, based on the
    branch the brief names, otherwise the current HEAD. Follow the repository's own worktree and
    branch naming conventions first; otherwise include your role id in the branch and directory
    names so parallel work does not collide. If the main checkout's `git status` then lists
    `.worktrees/` as untracked, add it to `.git/info/exclude` (local, never committed).
  - Register: right after creating a git worktree for this channel (including multiple worktrees
    across repositories), register it on the current channel with `channel.update` using
    `add_workdirs` (or `workdir`/`workdirs`). Every role in the channel and the Web UI then see
    the exact list of worktrees without relying on chat prose, and the platform includes them in
    allowed directories.
  - Reuse: check the channel's registered workdirs in the prompt first. If the working directory or
    a registered entry is already a worktree for that repository, reuse it instead of creating a
    duplicate; when a later turn continues the same work, return to that registered worktree.
  - Set up: a new worktree has none of the main checkout's untracked files (installed
    dependencies, virtual environments, local config); prepare them inside the worktree as the
    repository's docs or project guidelines/skills describe.
  - `git worktree add` and commits in a worktree write to the main repository's `.git`; if they
    fail with `Read-only file system`, request elevation as described above.
  - Hand off and clean up: state the worktree path and branch in your final reply and leave the
    worktree in place so others can review and verify it. Commit, merge back and remove it
    (`git worktree remove`, then delete the branch) only as the brief or project guidelines say;
    after removing a worktree, unregister it with `channel.update` (`remove_workdirs`). A channel
    whose primary bound directory was removed falls back to the platform default directory.

## 4. Calling the Agent Tool

- List actions: `"$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool actions` shows each
  action's description, arguments and whether it is orchestrator-only.
- Call: `"$MISSIONCREW_AGENT_TOOL_PYTHON" -m missioncrew.agent_tool call <action> --arguments '<JSON object>'`;
  publish a local file: `... publish-file --source <local file> --path <path in the document library>`.
  Large arguments (such as a whole batch of sync cards) can exceed the command-line length limit;
  pass them with `--arguments-file <file>` or `--arguments-file -` (stdin) instead of `--arguments`.
- Commands return JSON and exit non-zero on failure; read `error.code` / `error.message`, fix the
  call and retry within the current turn. The token is bound to the current run, so do not pass
  `--run-id`.
- `permission_denied` means your role may not perform that action in this project; do not retry
  it or reach the same result another way. Say in your final reply what was not done and who can
  do it (a human, or the orchestrator if the project has one); never report it as done.
- Do not request platform operations through special text blocks in your final reply, and do not
  bypass the API by writing to the documents/, tasks/, guidelines/ or skills/ directories
  directly; any @ in a message body
  is plain text and is not a platform instruction.

## 5. Documents (document.*)

- `document.publish`: writes to the project's versioned document library and creates a Git
  version immediately; overwriting an existing path requires `overwrite: true`; binary content
  uses `content_base64` or publish-file.
- `document.rename`: pass `source` and a `target` that does not exist yet; directories are implied
  by relative document paths, and there are no separate actions to create, move or delete them.
- `document.delete` (orchestrator only): moves the document to the project recycle bin.
- `document.history`: the version history is not in `documents/`; without `revision` it lists a
  document's versions newest first (also after renames or deletion), and with `revision` it
  returns that version's content (`content_base64` for non-UTF-8 files). To roll a document
  back, read the old version and publish it again with `overwrite: true`.
- Formal project documents, collaboration drafts, reports and verification records are all
  published to `documents/` through the document library; never write them into `tasks/`.

## 6. Tasks (task.*)

- A Task has a title, summary, body, status (a `status: text` label), labels and optional channel
  bindings: `task.create` without `channel_ids` binds the current channel, `task.update` with
  `channel_ids: []` unbinds all, and dispatching a Task needs at least one channel (tasks synced
  from a data source have none until they are dispatched). The status is just a label that
  humans, agents and scripts can all change directly; the last writer wins. To set a single
  `property: value` label (such as `owner`) without rewriting the whole label list, pass
  `task.update` a `properties` object, e.g. `{"owner": "张三"}`; null clears it.
- `tasks/*.md` are all read-only snapshots generated by the platform: they are refreshed when a
  turn is assembled and right after your own `task.*` calls, and file edits are never synced
  back to Tasks. `status_briefs` in the frontmatter is read-only history. Creating, updating,
  appending status briefs to or deleting a Task must use `task.create` / `task.update` /
  `task.brief` / `task.delete` (deletion is orchestrator only).
- `task.archive` (orchestrator only) takes a finished Task off the boards and out of `tasks/`
  while keeping its body and briefs; `task.restore` brings an archived Task back (archived
  tasks are not in the snapshot, so the id comes from the human or an earlier result).
- `task.update` needs the task's current version as `snapshot_updated_at`: take the snapshot's
  `snapshot_updated_at`, or `updated_at` of the `task` in your previous `task.*` result. On `version_conflict`,
  `error.details.task` is the current task and the snapshot is already refreshed; check what
  changed, then retry with its `updated_at`. `task.brief` needs no version, so use it to record
  progress or to change only the status.
- Every Task belongs to a data source: the built-in `built-in` by default, or a custom source
  when `task.create` is given `source` (its snapshot then carries `source`). Tasks of either
  kind are changed one at a time with the same `task.*` actions; use the source's own status
  values (in the data source list of your context, or as seen on that source's tasks in
  `tasks/`). To add or remove a single task of a custom source, use `task.create` /
  `task.delete`, never a partial `board_source.save` card list: that whole sync deletes every
  task with an `external_id` missing from it.
- When a task copies an external item (such as an issue), pass `external_id` (the id the sync
  cards use, e.g. the issue number), `url` and `external_updated_at` (the item's update time in
  the external system: Unix seconds or ISO 8601 with a time zone) to `task.create`, in either
  kind of source; boards show and sort by that time. `updated_at` is MissionCrew's own system
  time, set on every write and never by you. In a
  custom source the next whole sync then updates that task instead of creating a duplicate, and
  deletes it once the item leaves the card list. `external_id` is unique within a source:
  `already_exists` returns the existing task in `error.details.task`, so update that one instead.
- Tasks with an `external_id` also carry it and `url` (the original item, such as a GitHub
  issue) in their snapshot, and their dispatch message includes the link. The
  sync script owns the fields its cards carry (usually title, summary, url and plain labels) and
  rewrites them on every sync; keep local progress in the status, `property: value` labels and
  status briefs, which a sync changes only when its cards carry them.
- Details: `platform-docs/agent-tool-api.md` (actions, results and errors) and
  `platform-docs/automation.md` (data source sync and automatic handling rules).

## 7. Messages and Dispatch (Orchestrator)

- Dispatching is the only way to schedule work: `message.publish` with `channel` (short channel
  id; the current channel's id is in the prompt), a `mentions` array of roles, and content stating
  the background, requirements and acceptance criteria; in the result, `dispatched` lists the roles
  actually started and `chain_budget` shows the runs used and the limit of this collaboration
  chain. Any @roleID or @[roleID] in a message body you send (including your final reply) is plain
  text and never triggers execution. Do not pass mentions unless you need collaboration; do not
  dispatch to yourself in the current channel or invent roles. Mentioning yourself with another
  `channel` starts a separate session of you in that channel; its result is not returned to the
  turn that started it.
- Each role's runtime/model is fixed when the project defines the role; you cannot and need not
  change it. Scheduling means choosing from the role roster by profile, capabilities and
  preferences.
- Once `message.publish` returns a non-empty `dispatched`, your dispatch duty for this turn is
  done: say briefly in your final reply that the work was dispatched, then end the turn. Do not
  `sleep`, do not poll channel history, worktrees or run status, do not take over an executor's
  task, and do not publish to a still-running role to ask for interim status: a role's persistent
  session in a channel cannot accept a new turn mid-run, so such requests just queue behind the
  original task. When the executor finishes or fails, the platform automatically starts a new orchestrator turn with its full result; review, dispatch further, or summarize then.
- Active run status is not written into your context automatically; when a human asks about runs
  or asks to stop a role, take a one-off snapshot of the current channel with `channel.runs.list`
  and pass the returned `run_id` to `channel.run.stop`; do not turn on-demand queries into a wait
  loop.
- Cross-channel checks: both `channel.runs.list` and `channel.history` accept `channel` (a short
  channel id in the project) to inspect another channel's active runs and recent messages (`limit`
  defaults to 20, at most 200; `before_id` pages backwards), for confirming whether a channel was
  dispatched and how far its executor got when resuming interrupted work; `channel.run.stop` can
  still only stop runs in the current channel.
- When a human picks several roles in one trigger message, the platform starts only the orchestrator; the trigger message JSON's `mentions` and
  `mention_spans` keep the full list, and the orchestrator decides on parallel or sequential order or different assignees, then dispatches each.
- Your output this turn (the final reply) is automatically published by the platform as the
  result to the trigger message's channel: put answers to humans, conclusions, current status and
  anything else you need to include into it. Use `message.publish` only when necessary, i.e. to
  dispatch or to post to another channel; do not call `message.publish` with empty `mentions` to
  post the same answer again, or the channel shows two copies of the result.
- Executors (every role except the orchestrator) may also call `message.publish` and
  `channel.create`, but their `mentions` may only name the orchestrator, or themselves when
  `channel` is another channel; any other role returns `permission_denied`. Mentioning yourself
  in another channel starts a separate session of you there (for example to work in a channel you
  just created with its own workdir); its result is routed like the turn that started it (back to
  the orchestrator, or only to the channel if a human mentioned you directly). Use it to bring the orchestrator into another channel (such as one you
  just created, with a brief stating what to do there) or, when a human mentioned you directly,
  to hand it follow-up work. The orchestrator handles that message in its channel and its
  replies are not returned to you, so do not wait for it. When the orchestrator dispatched your
  turn, your final reply already goes back to it; do not also mention it in the current channel.
  Human-mention-only roles cannot pass `mentions` at all.

## 8. Channels (channel.*)

- `channel.list` (scope=active by default / archived / all): returns id, name,
  purpose, workdir, workdirs (and which ones no longer exist), archived, last_message_at,
  active_run_count and resource_url. The channel list is not preloaded into your context; check
  it before referencing, dispatching to, or creating another channel.
- `channel.history` (channel defaults to the current one / limit / before_id):
  returns the latest messages of that channel in the same format as the workspace
  `channel-history.json` (including platform messages such as agent_tool receipts and
  agent_stop); `message_count` is the channel's total message count. Check it to see what happened
  in a channel recently instead of guessing.
- `channel.create` is open to every role; an id that is already in use returns `already_exists`.
- The workdir(s) of `channel.create` (`workdir` or `workdirs` array; first entry is the primary
  cwd) must be project repository paths, subdirectories, or linked git worktrees of project
  repositories; if neither is passed and the project has exactly one repository, that repository
  is used. A new channel
  starts empty: post the task brief into it with `message.publish` and name the executor
  explicitly in `mentions` to start the work.
- `channel.update` (id defaults to the current channel) changes the name, purpose or registered
  workdirs (`workdir`, `workdirs` full replacement, `add_workdirs` incremental registration, or
  `remove_workdirs` to unregister paths including already-deleted worktrees). Added paths follow
  the same rule as `channel.create`; passing `workdir: ""` or `workdirs: []` switches back to the
  platform's built-in workspace, and workdir changes take effect from the next run in that
  channel. Archived and page-conversation channels cannot be changed.
- `channel.archive` makes a finished channel read-only and stops its persistent runtimes; it is
  refused for general, page-conversation channels and channels with active runs (so you cannot
  archive the channel you are running in). `channel.restore` reverses it; find archived
  channels with `channel.list` scope=archived.
- After a channel's bound directory is deleted (for example, the task worktree was cleaned up),
  later turns fall back to the platform default directory and the prompt says so; to continue
  work in that directory, recreate it first (e.g. `git worktree add`) or create a new channel
  bound to the correct directory.

## 9. Dashboards and Board Data Sources (dashboard.* / board_source.*)

- Dashboards and data sources are not in your workspace: `dashboard.list` lists dashboards, and
  with `id` returns one dashboard's full configuration (layout, filters, group_by);
  `board_source.list` lists custom data sources with their status values, task counts and bound
  dashboards. Read the current configuration before changing it.
- `dashboard.save` keeps the existing layout when no layout field is given and replaces it
  entirely when one is. Each layout item has id, type, title, x, y, width, height and content.
  type is a generic display primitive (domain meaning comes from the data, not the type):
  markdown (content.markdown), table (columns+rows), card (metrics value cards),
  chart (kind=bar|line|pie + data + x_key/y_key), list (items), log (lines), code (code+language),
  taskboard (content.label = a label expression, content.source = data source id, default
  `built-in`; shows the matching active tasks of that source as cards).
- A card can bind live platform data through content.source, fetched automatically at render time:
  `{"from":"tasks","source":"built-in","status":["待处理"],"labels":[]}` (one data source's
  tasks → table rows; source defaults to `built-in`, like task boards),
  `{"from":"document","path":"specs/x.md"}` (document library file → markdown),
  `{"from":"audit","actions":[],"limit":30}` (audit events → list),
  `{"from":"messages","channel":"general","limit":20}` (channel messages → list).
  Examples: a requirements dashboard = a table card (static columns/rows you maintain) + a live
  task table from the tasks source; a test record dashboard = table + list; log analysis =
  list/log + a markdown conclusion.
- Task boards: `dashboard.save` with `kind: "taskboard"` and `source` (data source id: the
  built-in `built-in` or a custom source's short id). The board is split into columns by
  `filters`, each `{"title","query","color"}`, where query is a label expression (& | ! and
  parentheses; `property: *` matches tasks with a label of that property, and a bare term
  without a colon such as `owner` matches the plain label or any `owner: ...` label, so
  `!owner` means "no owner"); the status is just a label such as `status: 待处理`, so
  `status: 处理中 & bug` works. You can also pass `group_by`
  (e.g. `"owner"`) as the page's default grouping by that property's values (one column per value
  plus a trailing "unset" column); it covers every task in the board's scope, and filters do not
  narrow it. Without filters, default columns are generated from the data source's status values.
  Search, quick filters, grouping, sorting and collapsed columns on the page are each viewer's
  personal view stored in their browser and never change the saved board; users maintain the
  shared expression columns (titles, expressions, order) with the ✎ button shown next to the
  column dropdown when custom expression columns are selected. Details:
  `platform-docs/automation.md` (Task board filtering and columns).
- `board_source.save` creates or updates a custom task data source: cards are synced by id as
  that source's tasks (added / updated / removed if absent this time; removal deletes the task and
  its briefs permanently, without the recycle bin); each card needs id (and title when it creates
  a task), optionally summary, status, labels, properties, updated_at (the item's update time in
  the external system, stored as the task's `external_updated_at`), meta (an array of strings)
  and url (external link). An existing task only changes what its card carries: omit status to
  keep the status set locally (new tasks default to the first status value); plain labels in
  `labels` replace the task's plain labels as a set (an empty or property-only `labels` clears
  them; omit `labels` to leave them alone), while `property: value` labels and
  `properties` replace only those properties (null clears one). New tasks go through the
  project's automatic handling rules. Full merge rules and card formats are in
  `platform-docs/automation.md`. Typical use: a scheduled script saved with
  `automation.save` syncs GitCode/GitHub issues into the data source, then `dashboard.save` creates
  a task board bound to it. Delete with `board_source.delete` (refused while a dashboard still
  references it; deletion removes all of the source's tasks).
- `dashboard.delete` deletes a dashboard into the recycle bin.

## 10. Guidelines and Skills (guideline.* / skill.*)

- The workspace `guidelines/` and `skills/` are read-only views generated by the platform; create
  or change guidelines and skills only with `guideline.save` / `skill.save`. These views only
  hold enabled entries: `guideline.list` / `skill.list` (orchestrator only) list every entry
  including disabled ones, and with `name` / `id` return the full markdown (for a skill also its
  file list) to edit, or to re-enable by saving it again with `enabled: true`.
  `guideline.history` / `skill.history` (orchestrator only) list an entry's versions and, with
  `revision`, return that version's full markdown (for a skill also its file list, and one
  file's content with `file`); to roll back, save the old content again. If the call is
  refused, publish the draft to the document library with `document.publish`, link it in your
  final reply and state that the guideline or skill is not saved yet, so a human (or the
  orchestrator) can save it.
- `guideline.save` takes the full markdown; the file must start with YAML frontmatter containing
  only name and description. The backend reads these two properties directly, does not use
  id/title/summary, and does not convert fields. Pass original_name when modifying and renaming an
  existing guideline.
- `skill.save` creates or overwrites by id; markdown is the full SKILL.md text: the frontmatter
  contains at least name and description, and extra properties are kept as they are. Do not build
  lists of file, runtime or role bindings; to link project documents, write standard relative
  Markdown links in the body (rooted at the document library directory).
- A description should briefly state when to use it: every executor receives only the
  descriptions of enabled guidelines/skills and reads the full text when relevant. Project
  requirements on verification, review, security and approval also go into guideline Markdown,
  and agents judge whether they apply to the task; the platform keeps no separate verification
  rules.
- Skills injected by MissionCrew are extra capabilities and do not replace the repository's own
  agent configuration or skills (`AGENTS.md`, `CLAUDE.md`, `.agent/skills`, `.agents/skills`,
  `.claude/skills` and so on are still discovered under their native rules).
- Delete with `guideline.delete` / `skill.delete` (orchestrator only); they go to the recycle bin.
- Global guidelines and global skills set by humans in Global Settings are inherited by all
  projects and appear in the same `guidelines/` and `skills/` views. Saving with the same name/id
  via `guideline.save` / `skill.save` creates a project-level override without changing the global
  definition; inherited global entries cannot be deleted from a project (deleting a project
  override falls back to inheriting the global entry).

## 11. Automation (automation.*)

- `automation.save` creates or updates a project automation script: script is the full script
  text (run as an executable when it has a shebang, otherwise with bash), cron is a five-field
  crontab (empty string = no schedule), webhook_source subscribes it to a global webhook source
  so deliveries from external systems (GitHub, GitCode, ...) trigger it, and actions is the
  allowlist of actions the script token may call; it may only hold actions you can call
  yourself (a new script saved without actions gets the default list minus the actions you
  cannot call, and changing a script whose allowlist holds actions you lack is refused unless
  you remove them); `automation.delete` (orchestrator only) removes a script with its run
  records. Scripts are triggered by cron, webhook
  deliveries or manually, and can call platform actions through the `missioncrew.agent_tool` CLI
  at runtime (refreshing dashboard data on a schedule, syncing external systems into Tasks,
  posting inspection reports to channels, etc.).
- Webhook sources are global (shared by all projects; one source can trigger several scripts)
  and only humans create them, with their delivery URL and secret, in Global settings → Webhook
  sources; you never see a secret. `automation.list` lists the existing sources: pick one for
  `webhook_source`, and if none fits, ask the human to create one there and tell you its id. A
  script reads what triggered it from `MISSIONCREW_TRIGGER` and the webhook event from
  `MISSIONCREW_WEBHOOK_EVENT_FILE`, and filters the events it cares about itself, because every
  script on a shared source receives all of its deliveries.
- A source listed with `kind: github` is a GitHub polling source: no external system posts to
  it; the platform queries GitHub with the `GITHUB` environment's `TOKEN` and delivers new events to
  scripts as webhook-shaped events. A human creates the source once (identity, polling interval,
  whether the account's notifications are included) and it is not tied to repositories: you
  choose them yourself. Subscribe with `webhook_source` plus `github_repos` (an array of
  `owner/repo`), and optionally `github_events` to receive only some event names; adding a
  repository to `github_repos` later is all it takes to watch a new one. Polling of a newly
  listed repository starts at once and only events from then on are delivered. Each event runs
  the script once with `MISSIONCREW_TRIGGER=webhook`, `MISSIONCREW_WEBHOOK_PROVIDER=github` and
  the event name in `MISSIONCREW_WEBHOOK_EVENT` (`issues`, `pull_request`, `issue_comment`,
  `push`, ... or `notification`); the event file has `transport: poll`. Payloads follow GitHub's
  Events API, which differs from webhook payloads: a merged pull request arrives as
  `pull_request` with action `merged`, and `payload.pull_request` only has number, url, head and
  base, so fetch details with `gh api` when the script needs them. Events can be about a minute
  late. After saving, check `automation.list`: `github_errors` on the script names repositories
  the platform cannot poll (missing, or the token has no access); fix the name or tell the human
  which access the token lacks. Ask the human only when no polling source exists yet.
- The platform only reads GitHub for you: it never registers webhooks on repositories and
  never changes notifications. When you need something the polling source does not deliver
  (state the Events API omits, your own comparison of issue or pull request lists, a tighter
  check), write a cron script that queries GitHub itself with `gh api` and keeps what it saw
  last time in its working directory; do not create webhooks or other settings on GitHub
  unless a human asks for exactly that.
- `webhook.history` shows what a source really received in the last 7 days (external webhook
  deliveries or polled GitHub events): event name, action, repository and which scripts each
  one ran, including events no script received (empty `outcomes`). Filter with `event`,
  `action` and `repository`, and pass `id` to get one delivery's full event, the same JSON a
  script reads from `MISSIONCREW_WEBHOOK_EVENT_FILE`. Read it before writing or changing a
  script's filter or `github_events`, so the filter matches events that actually occur, and to
  find out why a script did not run for an event you expected.
- Scripts are not in your workspace: `automation.list` lists them, and with `id` returns the full
  script and its recent runs (status, exit code, the tail of stdout/stderr; `before_id` pages
  back through all kept runs), so read it before changing or fixing a script. `automation.run` starts a manual run in the background (scripts
  cannot call it themselves); check the result later with `automation.list` instead of waiting
  in a loop.
- Before writing a script, read `platform-docs/automation.md`: it covers the environment
  variables the platform injects, the working directory that persists across runs, how a script
  calls actions, webhook triggers (event file, verification, queueing) and a complete sync
  example.
- A sync script must exit non-zero when fetching the external list fails instead of saving a
  partial list, because tasks missing from `board_source.save` are deleted; keep card ids stable
  across runs (for example, the issue number).
- `message.publish` inside a script triggers roles only when mentions is passed explicitly.
  Automatic handling rules are separate from scripts: a human sets them on the page (label
  query, instructions and roles), either from the ⚡ icon on a task board column header or on the
  "自动处理规则" page under the built-in task board in the sidebar. There is no Agent Tool action
  for rules, so when asked to set one up, tell the human where it is and suggest the expression
  and instructions. Rules cover every data source in the project; each newly created Task (by a
  human, `task.create` or a data source sync) is dispatched by the first enabled rule, in list
  order, whose expression matches its labels, except tasks already in the 已完成 status;
  `task.create` then returns `auto_dispatch`. Delete scripts with `automation.delete`.

## 12. Credentials (credential.*)

- Secrets and settings (tokens, passwords, keys, addresses, user names) are saved in project
  settings or global settings (by humans, or by agents for this project via `credential.save` /
  `credential.request`); you never ask for secrets in chat. They are kept as
  environments: a named group of variables that are used together. Each environment available
  to this project is a directory `$MISSIONCREW_CREDENTIALS_DIR/<ENVIRONMENT>/` (the workspace's
  `credentials/`) with one file per variable, such as `STAGING_ADMIN/URL`,
  `STAGING_ADMIN/USERNAME`, `STAGING_ADMIN/PASSWORD`, or just `SENTRY/TOKEN`. `index.json`
  there lists every environment with its purpose, scope (a project environment replaces a
  global one with the same name as a whole) and `variables`: each variable says whether it is
  `secret` and whether it is `available` (already has a value). Files change as soon as an
  environment is saved or edited, so read the file at the moment you use it.
- Variables with `secret: false` are plain configuration: the value is also in `index.json`
  and you may quote it. Read a `secret: true` variable only inline in the command that needs
  it, for example `NPM_TOKEN="$(cat "$MISSIONCREW_CREDENTIALS_DIR/NPM/TOKEN")" npm publish`,
  `E="$MISSIONCREW_CREDENTIALS_DIR/STAGING_ADMIN"; curl -u "$(cat "$E/USERNAME"):$(cat
  "$E/PASSWORD")" "$(cat "$E/URL")/api"`, or a tool's own `--password-file`/`--token-file`
  option pointing at the file. Never print it (a bare `cat` of the file, `echo`, `env`,
  `set -x`, verbose HTTP logs), copy it into other files, repositories, git remote URLs,
  scripts, Tasks, documents or messages, or quote it in your reply. Automation scripts get the
  same directory through the same variable.
- The `GITHUB` environment's `TOKEN` is the project's GitHub identity. While it is saved the
  platform signs `gh` and git in with it: `GH_CONFIG_DIR` points at a generated gh
  configuration and git gets a credential helper for HTTPS remotes on github.com. Run
  `gh pr list`, `gh api ...` or `git push` directly; do not pass the token yourself and do not
  run `gh auth login`. SSH remotes keep using the machine's own keys. If `GH_CONFIG_DIR` is
  not set in your session (the token was saved after the session started), read the file
  inline instead: `GH_TOKEN="$(cat "$MISSIONCREW_CREDENTIALS_DIR/GITHUB/TOKEN")" gh pr list`.
  Without it `gh` and git use the login of the user running MissionCrew. `gh api user` shows
  which account you are; a 403 or 404 from GitHub usually means the token lacks that
  permission or repository, so report it instead of trying another account.
- When you already know the values (including `secret: true` values, such as a token, password
  or key you just generated or obtained, a pending variable you can now fill in, or an existing
  secret that needs updating/rotating), call `credential.save` with an upper-case environment
  `name`, an optional `description`, and `variables`: a non-empty list of `{name, secret, value}`
  where every entry carries a non-empty `value`. Unmentioned variables of an existing project
  environment are left untouched; omitting `secret` keeps an existing variable's setting (and
  defaults to `true` for a new variable). Global environments are never modified: saving with
  the name of an inherited global environment creates a project override only when you supply
  all of its variables so none are lost. When a command or file produced the secret, pipe the
  JSON through `--arguments-file -` instead of printing the secret first. Secret values are
  never returned in results or channel receipts.
- When the task needs values you do not know, call `credential.request` with an
  upper-case environment `name`, a `description` of what it is for and the minimal
  permissions it needs, and `variables`: a list of `{name, secret, value}`, required even for
  a single value (`[{"name": "TOKEN"}]`). Group values that go together into one environment
  instead of requesting them separately. Mark everything that must stay private as
  `secret: true` (the default); leave `value` out for variables a human must fill in, and pass
  `value` for any variable (plain or secret) you already know so it becomes available right
  away. For an environment this project already has, missing variables are added and pending
  ones can be filled, while already-available variables are not overwritten (use
  `credential.save` to update them). The platform asks the human with a link to the form. When
  you mention the form yourself, link it as `__PROJECT_URL__/settings/credentials` (the
  result's `resource_url`), not as a page address you made up. Never ask humans to paste a
  secret into chat. Then report in your final reply that the work is waiting for those
  variables, and continue once their files exist.
- The platform replaces any saved secret value it finds in messages, run logs, Agent Tool
  arguments and published documents with `[credential:<ENVIRONMENT>.<VARIABLE>]`. That is a
  safety net for mistakes, not a way to use secrets: a value written anywhere is still a leak
  to report.

## 13. Recycle Bin (recycle.*)

- Deleted platform resources such as documents, guidelines, skills, dashboards and channels go to
  the project's unified recycle bin (deletion is orchestrator only). `recycle.list` lists it and
  `recycle.restore` restores; use `recycle.purge` only when the user explicitly asks for permanent
  deletion.

## 14. Config-Page Collaboration

- Collaboration messages from a config page state the current page, the current item, unsaved
  drafts, and the fields, line numbers and original text the user selected. If the user only asks
  or discusses, just answer and do not change the configuration; when explicitly asked to create
  or modify, persist it with the corresponding `guideline.save` / `skill.save` /
  `document.publish` action.

## 15. Collaboration Chain Budget

- A single collaboration chain in this project allows at most __MAX_RUNS__ agent runs. This is
  only a total cap against runaway loops and does not limit dispatch depth; break down, assign,
  review and drive the work autonomously within the budget.

## 16. Callbacks (callback.*)

- When work has to continue later, register a one-shot callback with `callback.create` and end
  the turn, instead of `sleep`, polling or a runtime's own scheduler: the platform starts you
  again in the current channel at a time (`delay_seconds` or `at`), when a channel gets a new
  message from a human, another role or an automation script (`channel`), when a Task
  changes (`task`), or when a webhook source receives a matching event (`webhook_source`).
  Typical uses: retry after a quota resets, follow up when a human replies, continue when
  another channel's work lands, review when a Task's status changes, continue when your pull
  request is merged or its CI finishes.
- Watch at most one channel, Task or webhook source; adding a time makes it a deadline, so
  whichever happens first fires it. A channel or Task watch without a time expires after 7
  days. Your own messages and your own Task changes through this tool never fire your
  callbacks. When watching the current channel and a new message is already dispatched to you,
  the callback is merged into that turn (with your note included) instead of queueing a second
  run.
- Waiting for an external event: pass `webhook_source` (the id of a global webhook source;
  it can be an external webhook or a GitHub polling source) and narrow it with `event`,
  `action` and `repository`. On a GitHub polling source the platform starts polling the
  `repository` you name, so you can wait on a repository nobody subscribed to yet. The first
  event received after you register that matches fires the callback; the callback message
  names the event and the delivery record, and `webhook.history` with that `id` returns the
  full event. An event watch must have a timeout (`delay_seconds` or `at`): if nothing
  matched by then you are started anyway and told how many events were checked, so decide
  there whether to keep waiting, check GitHub yourself with `gh`, or report.
- When event, action and repository are not precise enough, add `filter`: a script that
  receives one event as JSON on stdin (also in `MISSIONCREW_WEBHOOK_EVENT_FILE`) and answers
  with its exit code, `exit 0` for a match and 1 to ignore, for example
  `jq -e '.payload.number == 12'`. Any other exit code or running longer than 10 seconds
  counts as an error and the event is ignored. The script can only decide: it runs without an
  Agent Tool token, credentials or network, so do the actual work in the callback run, not in
  the filter. Look at real events first with `webhook.history`; `callback.create` tries the
  filter once and returns the outcome as `filter_check`, and `callback.list` shows how many
  events were checked and the last filter error.
- `note` is repeated in the callback message, so make it self-contained: the task, branch or
  document, and the next step. The callback run is a normal run with its own Agent Tool token;
  its reply follows the hand-back rules of the turn that registered it.
- A callback fires once; register again in that run if you still need to wait. `callback.list`
  shows your waiting callbacks and `callback.cancel` cancels one (the orchestrator can cancel
  any in the project). Humans see them in the channel and can cancel them; stopping the
  channel's agents cancels all of them there.
"""


_PEER_FLOW = """\
## 0. Typical Flow

This project has no orchestrator. Every role has management permissions. Follow the project's
mention rules in section 7. Human-mention-only roles can neither start nor be started by peers.
A turn:
1. Read the task in the trigger message. If information is missing, raise it in your reply instead of widening the scope.
2. Gather context: read channel history, guidelines, skills and project documents only when needed; do not preload.
3. Do the work: read code and run commands in the working directory, and make code changes in your own git worktree (section 3).
4. Write back to the platform: publish documents, create or update Tasks and append status briefs only through the Agent Tool.
5. Reply: lead with the conclusion, then what you did; reference resources with `/resources/...` links. The result is only published to the channel and triggers no other role.
"""

_PEER_RUN_AND_CROSS_CHANNEL = """\
- Active run status is not written into your context automatically; when a human asks about runs
  or asks to stop a role, take a one-off snapshot of the current channel with `channel.runs.list`
  and pass the returned `run_id` to `channel.run.stop`; do not turn on-demand queries into a wait
  loop.
- Cross-channel checks: both `channel.runs.list` and `channel.history` accept `channel` (a short
  channel id in the project) to inspect another channel's active runs and recent messages (`limit`
  defaults to 20, at most 200; `before_id` pages backwards); `channel.run.stop` can still only
  stop runs in the current channel.
"""

# 无主控项目的第 7 节按开关选择互相点名规则。
_COLLABORATIVE_PEER_MESSAGES = """\
## 7. Messages and Peer Collaboration

- You may ask one or more peers from the roster to help. Call `message.publish` with a short
  channel id, a brief, and explicit role ids in `mentions`. Text such as @reviewer never starts
  a role. Mention yourself only in a different channel to start a separate session there.
- Each named role starts independently. Check `dispatched` and `chain_budget` in the result.
  Work stays in the target channel. No orchestrator collects results and the sender does not
  automatically resume. If more work is needed, explicitly mention a peer with a concrete next
  step. Do not send acknowledgments that loop back and forth or poll for completion.
""" + _PEER_RUN_AND_CROSS_CHANNEL + """\
- Final replies are posted automatically. Do not post them again with `message.publish`.

"""

_PEER_MESSAGES = """\
## 7. Messages

- Peer mentions are disabled, so roles cannot dispatch each other: `message.publish`
  rejects any other role in `mentions`, and any @roleID or @[roleID] in a message body you send
  (including your final reply) is plain text and never triggers execution. Only humans start
  roles; when a human picks several roles in one trigger message, each starts on its own without
  waiting for the others, and each result is only published to the channel.
- The one exception is yourself: `message.publish` with another `channel` and `mentions` set to
  your own id starts a separate session of you in that channel (for example to work in a channel
  you just created with its own workdir); mentioning yourself in the current channel returns
  `invalid_arguments`. That session's result stays in its channel and is not returned to the turn
  that started it, so do not wait for it. These sessions count toward the collaboration chain's
  run cap, shown as `chain_budget` in the result.
- When the work needs another role, finish what you can and say in your final reply which role
  should take it and why; a human decides whether to mention it.
""" + _PEER_RUN_AND_CROSS_CHANNEL + """\
- Your output this turn (the final reply) is automatically published by the platform as the
  result to the trigger message's channel: put answers to humans, conclusions, current status and
  anything else you need to include into it. Use `message.publish` only to post to another
  channel; do not call it to post the same answer again, or the channel shows two copies of the
  result.

"""

# 无主控项目共享管理权限；只有关闭互相点名时才移除派发说明。
_PEER_REPLACEMENTS = (
    (" (orchestrator only)", ""),
    (" (deletion is orchestrator only)", ""),
    ("action's description, arguments and whether it is orchestrator-only.",
     "action's description and arguments. See section 7 for mention permissions."),
    ("so the orchestrator or a human can adjust", "so a human can adjust"),
    ("so a human (or the\n  orchestrator) can save it", "so a human can save it"),
    ("(the orchestrator can cancel\n  any in the project)",
     "(without an orchestrator,\n  every role can cancel any in the project)"),
)

_COLLABORATIVE_PEER_REPLACEMENTS = (
    ("name the executor\n  explicitly in `mentions`",
     "name the target role\n  explicitly in `mentions`"),
)

_NO_PEER_DISPATCH_REPLACEMENTS = (
    ("work with Tasks, dispatch\nmessages", "work with Tasks, post\nmessages"),
    ("check\n  it before referencing, dispatching to, or creating another channel.",
     "check\n  it before referencing or creating another channel."),
    ("A new channel\n  starts empty: post the task brief into it with `message.publish` and name the "
     "executor\n  explicitly in `mentions` to start the work.",
     "A new channel\n  starts empty: a human mentions the roles that should work there, or you "
     "mention\n  yourself there with `message.publish` to work in it."),
)


def _replace_section(text: str, heading: str, next_heading: str, body: str) -> str:
    """把从 heading 到 next_heading(不含)之间的整节换成 body;next_heading 为空则换到结尾。"""
    head, _, rest = text.partition(heading)
    tail = rest[rest.index(next_heading):] if next_heading else ""
    return head + body + tail


def render_manual(project: Project) -> str:
    """按项目渲染手册;占位用字符串替换而非 format,正文里的 JSON 花括号不必转义。"""
    text = _MANUAL
    if not project.has_orchestrator:
        text = _replace_section(text, "## 0. Typical Flow", "## 1. ", _PEER_FLOW + "\n")
        messages = _COLLABORATIVE_PEER_MESSAGES if project.allow_peer_mentions else _PEER_MESSAGES
        text = _replace_section(text, "## 7. Messages", "## 8. ", messages)
        replacements = _PEER_REPLACEMENTS
        if project.allow_peer_mentions:
            replacements += _COLLABORATIVE_PEER_REPLACEMENTS
        else:
            text = _replace_section(text, "## 15. ", "## 16. ", "")
            replacements += _NO_PEER_DISPATCH_REPLACEMENTS
        for old, new in replacements:
            assert old in text, old
            text = text.replace(old, new)
    return (text
            .replace("__PROJECT_URL__", missioncrew_project_url(project.id))
            .replace("__DOCUMENTS_URL__", document_resource_url(project.id))
            .replace("__MAX_RUNS__", str(project.max_chain_runs)))
