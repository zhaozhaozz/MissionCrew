"""Agent 可见的 MissionCrew 工作区。

每次聊天角色执行都会获得一个独立的 ``.missioncrew`` 目录。
该目录位于平台数据根而不是业务代码仓，集中提供项目文档、准则、Skills、
任务文件和（聊天执行时的）角色隔离频道历史。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from ..core.config import mc_home, workspaces_dir
from ..core.models import BUILTIN_SOURCE_ID, Project, Task
from .credentials import credential_context_dir, write_credential_context
from .documents import document_resource_url
from .guidelines import sync_global_guideline_library, sync_guideline_library
from .manual import render_manual
from .platform_docs import INDEX_NAME, sync_platform_docs
from .project_context import (guideline_context_dir, task_context_dir,
                              write_guideline_context)
from .resource_urls import missioncrew_project_url, repo_resource_url
from .skills import (link_points_to, relative_link_target, skill_context_dir,
                     sync_global_skill_library, sync_project_skill_library,
                     write_skill_context)

if TYPE_CHECKING:
    from .documents import DocumentLibrary
    from ..core.store import Store


_SAFE_SEGMENT_RE = re.compile(r"[\w-]+")
_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n(?P<header>.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_YAML_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)
_WORKSPACE_LOCKS: dict[str, threading.RLock] = {}
_WORKSPACE_LOCKS_GUARD = threading.Lock()
# Task 快照目录的内存级 stat 缓存(键为已解析目录路径),受对应目录锁保护:
# - _TASK_DIR_STATE[dir][filename] = (task_fingerprint, (mtime_ns, size, ino))
# - _TASK_UNTRACKED_STATE[dir][filename] = (mtime_ns, size, ino)
# 仅在文件 mtime 已越过粗粒度时钟窗口(_RACY_STAT_NS)时才直接按 stat 跳过,
# 防止毫秒内同长度篡改漏检。
_TASK_DIR_STATE: dict[str, dict[str, tuple[tuple, tuple[int, int, int]]]] = {}
_TASK_UNTRACKED_STATE: dict[str, dict[str, tuple[int, int, int]]] = {}
_RACY_STAT_NS = 100_000_000


@dataclass(frozen=True)
class AgentWorkspace:
    root: Path
    documents: Path
    guidelines: Path
    skills: Path
    tasks: Path
    channel_history: Path | None = None
    manual: Path | None = None       # 完整手册,Agent 按需读取
    platform_docs: Path | None = None   # MissionCrew 自身文档(仓库 docs/en/ 的副本)
    credentials: Path | None = None     # 项目可用凭据的共享目录入口(每份一个文件)


def _safe_segment(value: str) -> str:
    if _SAFE_SEGMENT_RE.fullmatch(value):
        return value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return f"item-{digest}"


def _workspace_lock(root: Path) -> threading.RLock:
    key = str(root.resolve())
    with _WORKSPACE_LOCKS_GUARD:
        return _WORKSPACE_LOCKS.setdefault(key, threading.RLock())


def chat_workspace_dir(project_id: str, channel_id: str, role_id: str) -> Path:
    """返回 channel×role 独立的 Agent harness 目录。"""
    channel_name = channel_id.removeprefix(f"{project_id}:")
    return (mc_home() / "agent-workspaces" / _safe_segment(project_id)
            / "channels" / _safe_segment(channel_name) / _safe_segment(role_id)
            / ".missioncrew").resolve()


def platform_history_dir(project_id: str, channel_id: str) -> Path:
    """平台内部的完整历史副本；它不会授权给执行角色。"""
    channel_name = channel_id.removeprefix(f"{project_id}:")
    return (mc_home() / "agent-workspaces" / _safe_segment(project_id)
            / "channels" / _safe_segment(channel_name) / "_platform"
            / ".missioncrew").resolve()


def channel_uploads_dir(project_id: str, channel_id: str) -> Path:
    """早期版本的频道附件目录(新附件存进文档库 upload/,见 documents.save_chat_upload);
    目录存在时装配仍授权给该频道的所有角色,旧消息里的附件路径继续可读。"""
    channel_name = channel_id.removeprefix(f"{project_id}:")
    return (mc_home() / "agent-workspaces" / _safe_segment(project_id)
            / "channels" / _safe_segment(channel_name) / "uploads").resolve()


def channel_page_context_dir(project_id: str, channel_id: str) -> Path:
    """Web 页面对话发到频道的正文快照目录；与附件目录同级,装配时授权给
    频道内所有角色,因此消息无论交给主控、单个角色还是多个角色都能读到。"""
    channel_name = channel_id.removeprefix(f"{project_id}:")
    return (mc_home() / "agent-workspaces" / _safe_segment(project_id)
            / "channels" / _safe_segment(channel_name) / "page-context").resolve()


def channel_workspace_root(project_id: str, channel_id: str) -> Path:
    """返回平台为该频道创建的专属目录根(含 uploads、page-context、各角色 .missioncrew 等)。"""
    channel_name = channel_id.removeprefix(f"{project_id}:")
    return (mc_home() / "agent-workspaces" / _safe_segment(project_id)
            / "channels" / _safe_segment(channel_name)).resolve()


def channel_default_workdir(channel_id: str) -> Path | None:
    """返回平台为该频道创建的内置专属工作目录;含非法字符的旧 id 返回 None。"""
    if not re.fullmatch(r"[\w:-]+", channel_id):
        return None
    return (mc_home() / "channels" / channel_id).resolve()


def _paths_overlap(first: Path, second: Path) -> bool:
    return (first == second or first.is_relative_to(second)
            or second.is_relative_to(first))


def is_channel_default_workdir_exclusive(
        store: "Store | None", channel_id: str, candidate: Path | None) -> bool:
    """仅当目录是平台为该频道单独生成的内置目录且未被其他频道或代码仓共享时返回 True。"""
    if candidate is None or candidate.is_symlink() or not candidate.is_dir():
        return False
    channels_root = (mc_home() / "channels").resolve()
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return False
    if resolved.parent != channels_root:
        return False
    if store is None:
        return True
    for other in store.list_channels():
        if other.id == channel_id:
            continue
        for other_raw in other.all_workdirs():
            try:
                other_path = Path(other_raw).expanduser().resolve()
            except OSError:
                continue
            if _paths_overlap(other_path, resolved):
                return False
    for project in store.list_projects():
        for repo in project.repos:
            if not repo.path:
                continue
            try:
                repo_path = Path(repo.path).expanduser().resolve()
            except OSError:
                continue
            if _paths_overlap(repo_path, resolved):
                return False
    return True


def purge_channel_workspaces(
        project_id: str, channel_id: str, store: "Store | None" = None) -> int:
    """删除平台持有的频道历史、上传文件、角色工作区和独占的内置默认工作目录。

    绝不触碰频道手动绑定的外部工作目录(channel.workdir)或项目共享目录。
    """
    removed = 0
    workspace = channel_workspace_root(project_id, channel_id)
    if workspace.is_symlink() or workspace.is_file():
        workspace.unlink()
        removed += 1
    elif workspace.is_dir():
        shutil.rmtree(workspace)
        removed += 1

    runtime_dir = channel_default_workdir(channel_id)
    if runtime_dir is not None and is_channel_default_workdir_exclusive(
            store, channel_id, runtime_dir):
        shutil.rmtree(runtime_dir)
        removed += 1
    return removed


def _legacy_task_workspace_dir(task_workdir: Path) -> Path:
    """返回旧阶段式 Task 的历史 harness 路径，仅供启动迁移。"""
    return (task_workdir / ".missioncrew").resolve()


def migrate_legacy_workspace_layout() -> int:
    """迁移旧版散落的 history/evidence/link/log，返回处理的路径数。"""
    migrated = 0
    home = mc_home().resolve()

    legacy_history = home / "channel-history"
    if legacy_history.is_dir():
        # 频道消息的事实源是 SQLite；新角色视图会在装配时从数据库完整重建。
        shutil.rmtree(legacy_history)
        migrated += 1

    def _move_logs(source: Path, destination: Path) -> None:
        nonlocal migrated
        for legacy_log in source.glob(".mc_last_output_*.log"):
            adapter = legacy_log.stem.removeprefix(".mc_last_output_")
            destination.mkdir(parents=True, exist_ok=True)
            target = destination / f"last-output-{adapter}.log"
            if target.exists():
                target.unlink()
            legacy_log.replace(target)
            migrated += 1

    channels = home / "channels"
    if channels.is_dir():
        for channel_dir in channels.iterdir():
            if not channel_dir.is_dir():
                continue
            documents = channel_dir / "documents"
            if documents.is_symlink():
                documents.unlink()
                migrated += 1
            legacy_runtime = (home / "agent-workspaces" / "_legacy" / "channels"
                              / _safe_segment(channel_dir.name) / "_platform"
                              / ".missioncrew" / "runtime")
            _move_logs(channel_dir, legacy_runtime)

    task_workspaces = home / "workspaces"
    if task_workspaces.is_dir():
        for task_dir in task_workspaces.iterdir():
            if not task_dir.is_dir():
                continue
            documents = task_dir / "documents"
            if documents.is_symlink():
                documents.unlink()
                migrated += 1
            harness = _legacy_task_workspace_dir(task_dir)
            legacy_evidence = task_dir / "evidence"
            evidence = harness / "evidence"
            if legacy_evidence.is_dir():
                evidence.parent.mkdir(parents=True, exist_ok=True)
                if not evidence.exists():
                    legacy_evidence.replace(evidence)
                else:
                    for item in legacy_evidence.iterdir():
                        target = evidence / item.name
                        if not target.exists():
                            item.replace(target)
                    try:
                        legacy_evidence.rmdir()
                    except OSError:
                        pass
                migrated += 1
            manifest = evidence / "manifest.json"
            if manifest.is_file():
                try:
                    entries = json.loads(manifest.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, UnicodeError, OSError):
                    entries = None
                if isinstance(entries, list):
                    changed = False
                    for entry in entries:
                        if (isinstance(entry, dict)
                                and isinstance(entry.get("path"), str)
                                and entry["path"].startswith("evidence/")):
                            entry["path"] = ".missioncrew/" + entry["path"]
                            changed = True
                    if changed:
                        _atomic_write_text(
                            manifest,
                            json.dumps(entries, ensure_ascii=False, indent=2) + "\n")
            _move_logs(task_dir, harness / "runtime")

    # A short-lived layout exposed the project document link as ``docs/``.
    # Only migrate platform-created symlinks; preserve any ordinary directory.
    for workspace_root in (home / "agent-workspaces", home / "workspaces"):
        if not workspace_root.is_dir():
            continue
        for temporary_docs in workspace_root.glob("**/.missioncrew/docs"):
            if not temporary_docs.is_symlink():
                continue
            documents = temporary_docs.parent / "documents"
            if documents.is_symlink() or documents.exists():
                temporary_docs.unlink()
            else:
                temporary_docs.rename(documents)
            migrated += 1
    return migrated


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.read_text(encoding="utf-8") == content:
            return
    except FileNotFoundError:
        pass
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
            handle.write(content)
            temporary = Path(handle.name)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_page_context_snapshot(project_id: str, channel_id: str,
                                page_kind: str, page_key: str, content: str) -> Path:
    """把页面正文写入频道级快照目录，并只向聊天消息暴露文件路径。"""
    if page_kind not in {"guidelines", "docs"}:
        raise ValueError("页面类型只支持 guidelines 或 docs")
    key_digest = hashlib.sha256(page_key.encode("utf-8")).hexdigest()[:12]
    content_digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    suffix = Path(page_key).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
        suffix = ".md" if page_kind == "guidelines" else ".txt"
    directory = channel_page_context_dir(project_id, channel_id) / page_kind
    path = directory / f"{key_digest}-{content_digest}{suffix}"
    with _workspace_lock(directory):
        _atomic_write_text(path, content)
    return path.resolve()


def _link_directory(link: Path, target: Path) -> None:
    """建立平台生成的目录链接(相对路径),并重建指向旧位置或绝对形式的链接。"""
    target.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        if link_points_to(link, target):
            return
        link.unlink()
    elif link.exists():
        raise RuntimeError(f"MissionCrew 工作区入口已被普通文件占用：{link}")
    link.symlink_to(relative_link_target(link, target), target_is_directory=True)


def _remove_managed_workspace_entry(path: Path) -> None:
    """仅清理平台拥有的 Agent workspace 条目，不触碰链接目标。"""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _link_managed_directory(link: Path, target: Path) -> bool:
    """把平台拥有的 workspace 目录收敛为共享实时视图入口。"""
    target.mkdir(parents=True, exist_ok=True)
    if link_points_to(link, target):
        return False
    if link.exists() or link.is_symlink():
        _remove_managed_workspace_entry(link)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(relative_link_target(link, target), target_is_directory=True)
    return True


def _project_workspace_roots(store: Store, project_id: str) -> list[Path]:
    """列出现有 Channel harness，并兼容迁移旧 Task harness。"""
    roots: set[Path] = set()
    channel_root = (mc_home() / "agent-workspaces" / _safe_segment(project_id)
                    / "channels")
    if channel_root.is_dir():
        for root in channel_root.glob("*/*/.missioncrew"):
            if root.is_dir():
                roots.add(root.resolve())
    for task in store.list_tasks():
        if task.project_id != project_id:
            continue
        root = _legacy_task_workspace_dir(workspaces_dir() / task.id)
        if root.is_dir():
            roots.add(root.resolve())
    return sorted(roots, key=str)


def migrate_resource_workspace_links(store: Store) -> int:
    """把历史准则与 Skill 目录替换为项目级实时视图。"""
    changed = 0
    for project in store.list_projects():
        write_guideline_context(project, store=store)
        write_skill_context(project, store=store)
        for root in _project_workspace_roots(store, project.id):
            targets = {
                "guidelines": guideline_context_dir(project),
                "skills": skill_context_dir(project),
            }
            for name, target in targets.items():
                entry = root / name
                if entry.exists() or entry.is_symlink():
                    changed += int(_link_managed_directory(entry, target))
    return changed


def _render_project_file(project: Project) -> str:
    repos = "\n".join(
        f"- {repo.name or repo.id} (id: `{repo.id}`"
        + (f", web: `{repo_resource_url(project.id, repo.id)}`" if repo.path else "")
        + f"): {repo.path or repo.remote or 'no local path configured'}"
        for repo in project.repos) or "- not configured"
    return (
        f"# {project.name}\n\n"
        f"- Project ID: `{project.id}`\n"
        f"- Description: {project.description or 'not provided'}\n"
        f"- Orchestrator: "
        + (f"`@{project.orchestrator_role_id}`" if project.has_orchestrator
           else ("none (all roles have equal permissions; peer mentions enabled)"
                 if project.allow_peer_mentions
                 else "none (all roles have equal permissions; peer mentions disabled)"))
        + "\n\n"
        f"## Local Repositories\n\n{repos}\n"
    )


def _render_workspace_readme(workspace: AgentWorkspace, project_id: str,
                             *, has_history: bool) -> str:
    """工作区目录说明;规则细节都在 manual.md,这里只留地图和三条硬约束。"""
    history = (
        "- `channel-history.json`: full history of the current channel; executors see a "
        "redacted view.\n"
        if has_history else "")
    return f"""# MissionCrew Agent Harness Workspace

MissionCrew is a local agent harness: it assembles roles, runtimes/models, project context,
shared materials and channel collaboration; it is not the current business repository. This
`.missioncrew` directory is a dedicated workspace provided by the platform (`{workspace.root}`),
located outside the business repositories; files here never enter business commits.

## Layout

- `manual.md`: the full MissionCrew manual (platform rules, Agent Tool actions, file system
  boundaries, resource URL rules). Read the matching section before any platform operation.
- `platform-docs/`: MissionCrew's own documentation (read-only); `{INDEX_NAME}`
  there lists every document and what it covers. Search it when you need details of a platform
  mechanism that the manual does not give.
- `documents/`: entry to the project's versioned document library; collaboration drafts, reports
  and verification records also belong there.
- `tasks/`: shared read-only Markdown snapshots of project Tasks; change Tasks only through the Agent Tool.
- `guidelines/`: shared read-only view of enabled project guidelines, regenerated by the
  platform; decide from the description whether to read one.
- `skills/`: shared read-only view of enabled project skills, regenerated by the platform; read
  SKILL.md first, then use files in the same directory as needed.
- `credentials/`: secrets and settings saved for this project, one directory per
  environment (a group of variables) with one file per variable, such as `GITHUB/TOKEN`;
  `index.json` there lists what each is for. Usage rules are in section 12 of the manual.
- `project.md`: project summary and repositories; `temp/`: temporary directory when the project
  has no convention, cleaned up when the task ends.
{history}
## Must Follow

- Keep workspace files out of business repositories and put task temporary files in the
  repository's conventional directory or `temp/`; directories, git worktrees and path failure
  handling are in section 3 of the manual.
- Make code changes in your own git worktree, not in a shared repository checkout; how to create,
  reuse and hand one off is also in section 3 of the manual.
- Changes to MissionCrew resources (documents, Tasks, messages, channels, dashboards, guidelines,
  skills) must go through the Agent Tool; do not read or print `.agent-tool-token`, and do not
  pass `--run-id` when calling it.
- Reference platform resources in channels as
  `{missioncrew_project_url(project_id)}/<resource type>/<stable id>`, and documents as
  `{document_resource_url(project_id)}/<path in the document library>`; never output absolute
  paths of this workspace, the real `.missioncrew` path or `file://` links.
"""


def _render_task(task: Task, briefs: list[dict] | None = None) -> str:
    attributes = {
        "id": task.id,
        "title": task.title,
        "summary": task.summary,
        "status": task.status,
        "labels": task.labels,
        "channel_ids": task.channel_ids,
        # 自定义源的任务标明来源;同步来的再带同步键与原始链接,Agent 才能回到 Issue 等原始条目
        **({"source": task.source_id}
           if task.source_id != BUILTIN_SOURCE_ID else {}),
        **({"external_id": task.external_id} if task.external_id else {}),
        **({"url": task.url} if task.url else {}),
        **({"meta": task.meta} if task.meta else {}),
        **({"external_updated_at": task.external_updated_at}
           if task.external_updated_at else {}),
        "snapshot_updated_at": task.updated_at,
        "status_briefs": [
            {key: brief.get(key) for key in
             ("id", "status", "author", "author_type", "created_at", "content")}
            for brief in (briefs or [])
        ],
    }
    header = yaml.dump(
        attributes, Dumper=_YAML_DUMPER, allow_unicode=True, sort_keys=False,
        default_flow_style=False).strip()
    body = task.body.rstrip()
    return f"---\n{header}\n---\n" + (f"\n{body}\n" if body else "")


def _task_path(directory: Path, task_id: str) -> Path:
    return directory / f"{_safe_segment(task_id)}.md"


def _task_snapshot_fingerprint(
        task: Task, brief_stat: tuple[int, int, float]) -> tuple:
    return (
        task.id,
        task.title,
        task.summary,
        task.body,
        tuple(task.labels),
        tuple(task.channel_ids),
        task.source_id,
        task.external_id,
        task.url,
        json.dumps(task.meta, ensure_ascii=False, sort_keys=True) if task.meta else "",
        task.external_updated_at,
        task.updated_at,
        brief_stat,
    )


def _file_stat_key(path: Path) -> tuple[int, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _is_generated_task_file(directory: Path, path: Path) -> str | None:
    """判断文件是否为平台生成的 Task 快照;若是则返回其中的 task_id,否则返回 None。"""
    try:
        parsed = _parse_task_file(path)
    except (OSError, UnicodeError, ValueError):
        return None
    if parsed is None:
        return None
    attributes, _body = parsed
    task_id = attributes.get("id")
    if (isinstance(task_id, str)
            and "snapshot_updated_at" in attributes
            and "status_briefs" in attributes
            and path == _task_path(directory, task_id)):
        return task_id
    return None


def sync_task_file(store: Store, project_id: str, task_id: str,
                   directory: Path) -> None:
    """增量刷新或清理单个 Task 的 Markdown 快照(O(1),不扫描目录其余文件)。"""
    directory.mkdir(parents=True, exist_ok=True)
    resolved_dir = directory.resolve()
    dir_key = str(resolved_dir)
    with _workspace_lock(resolved_dir):
        dir_state = _TASK_DIR_STATE.setdefault(dir_key, {})
        untracked_state = _TASK_UNTRACKED_STATE.setdefault(dir_key, {})
        path = _task_path(resolved_dir, task_id)
        task = store.get_task(task_id)
        if task is None or task.project_id != project_id or task.archived:
            if path.is_file() and _is_generated_task_file(resolved_dir, path) == task_id:
                path.unlink(missing_ok=True)
            dir_state.pop(path.name, None)
            untracked_state.pop(path.name, None)
            return
        briefs = store.list_task_briefs(task.id)
        brief_stat = store.list_task_brief_stats([task.id]).get(
            task.id, (0, 0, 0.0))
        fp = _task_snapshot_fingerprint(task, brief_stat)
        _atomic_write_text(path, _render_task(task, briefs))
        stat_key = _file_stat_key(path)
        if stat_key is not None:
            dir_state[path.name] = (fp, stat_key)
        else:
            dir_state.pop(path.name, None)
        untracked_state.pop(path.name, None)


def write_task_files(store: Store, project_id: str, directory: Path) -> None:
    """把项目活跃任务原子同步为 Markdown 快照目录。

    仅对缺失、内容变更、磁盘被篡改或超出活跃集合的文件做解析/渲染与写入,
    并批量查询状态简报,避免上千条 Task 时全量重复 YAML 编解码与 N+1 查库。
    """
    directory.mkdir(parents=True, exist_ok=True)
    resolved_dir = directory.resolve()
    dir_key = str(resolved_dir)
    with _workspace_lock(resolved_dir):
        tasks = {
            task.id: task
            for task in store.list_tasks(project_id, include_archived=False)
        }
        brief_stats = (
            store.list_task_brief_stats(list(tasks)) if tasks else {})
        expected_by_name = {
            _task_path(resolved_dir, task.id).name: task
            for task in tasks.values()
        }
        dir_state = _TASK_DIR_STATE.setdefault(dir_key, {})
        untracked_state = _TASK_UNTRACKED_STATE.setdefault(dir_key, {})
        now_ns = time.time_ns()

        existing_stats: dict[str, tuple[int, int, int]] = {}
        seen_untracked: set[str] = set()
        # 只检查不在活跃任务集合中的 .md 文件,活跃文件直接按 stat 缓存比对,
        # 省掉对数千个未变文件逐个 yaml.load 的开销。
        with os.scandir(resolved_dir) as entries:
            for entry in entries:
                name = entry.name
                if not name.endswith(".md"):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                stat_key = (st.st_mtime_ns, st.st_size, st.st_ino)
                if name in expected_by_name:
                    existing_stats[name] = stat_key
                    continue
                cached_untracked = untracked_state.get(name)
                if (cached_untracked == stat_key
                        and now_ns - stat_key[0] > _RACY_STAT_NS):
                    seen_untracked.add(name)
                    continue
                path = resolved_dir / name
                found_id = _is_generated_task_file(resolved_dir, path)
                if found_id is not None and found_id not in tasks:
                    path.unlink(missing_ok=True)
                    dir_state.pop(name, None)
                    untracked_state.pop(name, None)
                else:
                    untracked_state[name] = stat_key
                    seen_untracked.add(name)

        dirty: list[tuple[str, Task, tuple]] = []
        for name, task in expected_by_name.items():
            fp = _task_snapshot_fingerprint(
                task, brief_stats.get(task.id, (0, 0, 0.0)))
            stat_key = existing_stats.get(name)
            cached = dir_state.get(name)
            if (stat_key is not None and cached is not None
                    and cached[0] == fp and cached[1] == stat_key
                    and now_ns - stat_key[0] > _RACY_STAT_NS):
                continue
            dirty.append((name, task, fp))

        if dirty:
            briefs_by_task = store.list_task_briefs_bulk(
                [task.id for _name, task, _fp in dirty])
            for name, task, fp in dirty:
                path = resolved_dir / name
                _atomic_write_text(
                    path, _render_task(task, briefs_by_task.get(task.id, [])))
                new_stat = _file_stat_key(path)
                if new_stat is not None:
                    dir_state[name] = (fp, new_stat)
                else:
                    dir_state.pop(name, None)

        # 清理已离开目录的缓存项
        for stale in list(dir_state):
            if stale not in expected_by_name:
                dir_state.pop(stale, None)
        for stale in list(untracked_state):
            if stale not in seen_untracked:
                untracked_state.pop(stale, None)


def _parse_task_file(path: Path) -> tuple[dict, str] | None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith(("---\n", "---\r\n")):
        return None
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError("Task YAML frontmatter 缺少结束分隔符 ---")
    try:
        attributes = yaml.load(match.group("header"), Loader=_YAML_LOADER) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"frontmatter 不是有效 YAML：{exc}") from exc
    if not isinstance(attributes, dict):
        raise ValueError("frontmatter 必须是对象")
    body = text[match.end():]
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]
    return attributes, body.rstrip()


def prepare_agent_workspace(store: Store, project: Project,
                            library: DocumentLibrary, root: Path,
                            *, has_history: bool = False) -> tuple[AgentWorkspace, list[str]]:
    """创建/刷新一个 Agent 可见的隔离 ``.missioncrew`` 工作区。"""
    root = root.resolve()
    workspace = AgentWorkspace(
        root=root,
        documents=root / "documents",
        guidelines=root / "guidelines",
        skills=root / "skills",
        tasks=root / "tasks",
        channel_history=(root / "channel-history.json") if has_history else None,
        manual=root / "manual.md",
        platform_docs=root / "platform-docs",
        credentials=root / "credentials",
    )
    with _workspace_lock(root):
        root.mkdir(parents=True, exist_ok=True)
        sync_global_guideline_library(store)
        sync_global_skill_library(store)
        project, _ = sync_project_skill_library(store, project)
        temporary_docs = root / "docs"
        if temporary_docs.is_symlink():
            if workspace.documents.is_symlink() or workspace.documents.exists():
                temporary_docs.unlink()
            else:
                temporary_docs.rename(workspace.documents)
        _link_directory(workspace.documents, library.root)
        write_guideline_context(project, store=store)
        _link_managed_directory(
            workspace.guidelines, guideline_context_dir(project))
        (root / "guidelines.json").unlink(missing_ok=True)

        write_skill_context(project, store=store)
        _link_managed_directory(workspace.skills, skill_context_dir(project))
        _link_managed_directory(workspace.platform_docs, sync_platform_docs())
        # 凭据与准则同为项目级共享视图:人改了凭据,所有工作区下一条命令就读到新值
        write_credential_context(store, project.id)
        _link_managed_directory(workspace.credentials, credential_context_dir(project.id))

        # Task 快照同准则/Skill/凭据一样收敛为项目级共享只读视图,避免每个
        # channel×role 工作区各自复制上千份 .md
        shared_tasks = task_context_dir(project.id)
        write_task_files(store, project.id, shared_tasks)
        _link_managed_directory(workspace.tasks, shared_tasks)
        _atomic_write_text(root / "project.md", _render_project_file(project))
        _atomic_write_text(root / "manual.md", render_manual(project))
        _atomic_write_text(
            root / "README.md",
            _render_workspace_readme(workspace, project.id, has_history=has_history))
        error_file = root / "task-sync-errors.log"
        error_file.unlink(missing_ok=True)
        return workspace, []
