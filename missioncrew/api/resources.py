"""本地代码仓端点:本地路径/git 仓的绑定、刷新、目录浏览与文件/Git 阅览。"""
from __future__ import annotations

import subprocess
from pathlib import Path
from urllib.parse import quote

from typing import Optional

from fastapi import FastAPI, HTTPException, Request

from ..collab.credentials import write_credential_context
from ..collab.github import github_env
from ..collab.recycle_bin import recycle_project_resource
from ..collab.resource_urls import repo_resource_url
from ..collab.repo_browser import (
    RepoBrowserError,
    _git_env,
    _scrub_url_credentials,
    build_repo_overview,
    fetch_repo_git,
    get_git_commit_detail,
    get_git_diff,
    get_git_log,
    get_repo_git_remotes,
    get_repo_git_status,
    get_repo_worktrees,
    inspect_repo_path,
    list_directory_tree,
    read_repo_file,
    read_repo_raw_bytes,
    search_repo_files,
)
from ..core.models import ProjectResource
from .context import ApiContext, etag_bytes_response
from .schemas import RepoGitFetch, ResourceAdd

_SANDBOXED_INLINE_TYPES = {"text/html", "application/xhtml+xml", "image/svg+xml"}


def _git_remotes(path: Path) -> list[dict]:
    """列出 git 仓的全部远程(name+url,fetch/push 去重)。"""
    try:
        proc = subprocess.run(["git", "-C", str(path), "remote", "-v"],
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    seen: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] not in seen:
            seen[parts[0]] = _scrub_url_credentials(parts[1])
    return [{"name": k, "url": v} for k, v in seen.items()]


def _resolve_project_resource(target: str, name: str) -> ProjectResource:
    """解析资源:远程地址 -> git 资源;本地路径若是 git 仓自动绑定其远程。"""
    raw = target.strip()
    if not raw:
        raise HTTPException(400, "资源路径或地址不能为空")
    looks_remote = raw.startswith(("http://", "https://", "git@", "ssh://"))
    if looks_remote:
        base = raw.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or "repo"
        return ProjectResource(id=base, kind="git", remote=raw, name=name or base)
    path = Path(raw).expanduser()
    if not path.is_dir():
        raise HTTPException(400, f"本地路径不存在或不是目录: {raw}")
    base = path.name
    if (path / ".git").exists():
        # 自动绑定远程:优先 origin,多远程时退而取第一个;无远程也算 git 资源
        remotes = _git_remotes(path)
        remote = next((r["url"] for r in remotes if r["name"] == "origin"),
                      remotes[0]["url"] if remotes else "")
        return ProjectResource(id=base, kind="git", path=str(path),
                               remote=remote, name=name or base)
    return ProjectResource(id=base, kind="path", path=str(path), name=name or base)


def register(app: FastAPI, ctx: ApiContext) -> None:
    store = ctx.store

    @app.get("/api/fs/dirs")
    def fs_dirs(path: str = "", hidden: bool = False):
        """本地目录浏览(资源路径选择器用):列出子目录;默认从用户主目录开始,
        hidden=true 时包含隐藏目录。"""
        base = Path(path).expanduser() if path.strip() else Path.home()
        try:
            base = base.resolve()
            if not base.is_dir():
                raise HTTPException(400, f"不是目录: {base}")
            dirs = sorted(d.name for d in base.iterdir()
                          if d.is_dir() and (hidden or not d.name.startswith(".")))[:200]
        except PermissionError:
            raise HTTPException(400, f"无权限访问: {base}")
        except OSError as exc:
            raise HTTPException(400, f"无法读取目录: {exc}")
        parent = str(base.parent) if base.parent != base else ""
        is_git = (base / ".git").exists()
        return {"path": str(base), "parent": parent, "dirs": dirs,
                "is_git": is_git,
                "remotes": _git_remotes(base) if is_git else []}

    @app.post("/api/projects/{project_id}/resources")
    def add_resource(project_id: str, body: ResourceAdd):
        project = ctx.must_project(project_id)
        resource = _resolve_project_resource(body.target, body.name)
        taken = {r.id for r in project.repos}
        if resource.id in taken:   # id 冲突时追加序号
            n = 2
            while f"{resource.id}-{n}" in taken:
                n += 1
            resource.id = f"{resource.id}-{n}"
        project.repos.append(resource)
        store.put_project(project)
        store.audit("human", "resource_added",
                    detail=f"project={project_id} resource={resource.id} kind={resource.kind}")
        return {**resource.__dict__,
                "resource_url": repo_resource_url(project_id, resource.id)}

    @app.post("/api/projects/{project_id}/resources/{resource_id}/refresh")
    def refresh_resource(project_id: str, resource_id: str):
        """重新探测资源的 git 绑定:路径后来 init 了 git、换了远程等场景。"""
        project = ctx.must_project(project_id)
        res = next((r for r in project.repos if r.id == resource_id), None)
        if res is None:
            raise HTTPException(404, "资源不存在")
        if not res.path:
            raise HTTPException(400, "该资源没有本地路径(纯远程 git 资源),无需刷新")
        path = Path(res.path).expanduser()
        if not path.is_dir():
            raise HTTPException(400, f"本地路径已不存在: {res.path}")
        if (path / ".git").exists():
            remotes = _git_remotes(path)
            res.kind = "git"
            res.remote = next((r["url"] for r in remotes if r["name"] == "origin"),
                              remotes[0]["url"] if remotes else "")
        else:
            res.kind, res.remote = "path", ""
        store.put_project(project)
        store.audit("human", "resource_refreshed",
                    detail=f"project={project_id} resource={resource_id} "
                           f"kind={res.kind} remote={res.remote}")
        return {**res.__dict__,
                "resource_url": repo_resource_url(project_id, res.id)}

    @app.delete("/api/projects/{project_id}/resources/{resource_id}")
    def delete_resource(project_id: str, resource_id: str):
        project = ctx.must_project(project_id)
        try:
            item = recycle_project_resource(
                store, project, resource_id, actor="human")
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"ok": True, "recycle_item": item}

    def _must_resource(project_id: str, resource_id: str) -> ProjectResource:
        project = ctx.must_project(project_id)
        res = next((r for r in project.repos if r.id == resource_id), None)
        if res is None:
            raise HTTPException(404, "代码仓不存在")
        return res

    @app.get("/api/projects/{project_id}/resources/{resource_id}/overview")
    def resource_overview(project_id: str, resource_id: str, worktree: str = ""):
        res = _must_resource(project_id, resource_id)
        try:
            return build_repo_overview(
                res.__dict__, worktree=worktree, redact=store.redact_credentials)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/inspect")
    def resource_inspect(project_id: str, resource_id: str, path: str = "",
                         show_hidden: bool = True, worktree: str = "",
                         revision: str = "", git_repo: str = "",
                         full: bool = False):
        res = _must_resource(project_id, resource_id)
        try:
            payload = inspect_repo_path(
                res.path, path, show_hidden=show_hidden,
                worktree=worktree, revision=revision, git_repo=git_repo, full=full)
            return {
                "resource": {**res.__dict__,
                             "resource_url": repo_resource_url(project_id, res.id)},
                **payload,
            }
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/tree")
    def resource_tree(project_id: str, resource_id: str, path: str = "",
                      show_hidden: bool = True, worktree: str = ""):
        res = _must_resource(project_id, resource_id)
        try:
            return list_directory_tree(
                res.path, path, show_hidden=show_hidden, worktree=worktree)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/search")
    def resource_search(project_id: str, resource_id: str, q: str = "",
                        show_hidden: bool = True, worktree: str = "",
                        limit: int = 80):
        res = _must_resource(project_id, resource_id)
        try:
            return search_repo_files(
                res.path, q, show_hidden=show_hidden, worktree=worktree, limit=limit)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/file")
    def resource_file(project_id: str, resource_id: str, path: str,
                      worktree: str = "", revision: str = "",
                      git_repo: str = "", full: bool = False):
        res = _must_resource(project_id, resource_id)
        try:
            return read_repo_file(
                res.path, path, worktree=worktree, revision=revision,
                git_repo=git_repo, full=full)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/raw/{file_path:path}")
    def resource_raw(project_id: str, resource_id: str, file_path: str,
                     request: Request, worktree: str = "", revision: str = "",
                     git_repo: str = "", inline: bool = False):
        res = _must_resource(project_id, resource_id)
        try:
            content, filename, media_type = read_repo_raw_bytes(
                res.path, file_path, worktree=worktree,
                revision=revision, git_repo=git_repo)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        disposition = "inline" if inline else "attachment"
        headers = {
            "Content-Disposition": (
                f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}"),
            "X-Content-Type-Options": "nosniff",
        }
        if inline and media_type in _SANDBOXED_INLINE_TYPES:
            headers["Content-Security-Policy"] = (
                "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox")
        return etag_bytes_response(request, content, media_type, headers)

    @app.get("/api/projects/{project_id}/resources/{resource_id}/git/status")
    def resource_git_status(project_id: str, resource_id: str,
                            git_repo: str = "", worktree: str = ""):
        res = _must_resource(project_id, resource_id)
        try:
            return get_repo_git_status(
                res.path, git_repo=git_repo, worktree=worktree,
                redact=store.redact_credentials)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/git/diff")
    def resource_git_diff(project_id: str, resource_id: str, path: str,
                          git_repo: str = "", worktree: str = "",
                          staged: bool = False, untracked: bool = False,
                          commit: str = "", orig_path: str = ""):
        res = _must_resource(project_id, resource_id)
        try:
            return get_git_diff(
                res.path, path, git_repo=git_repo, worktree=worktree,
                staged=staged, untracked=untracked, commit=commit,
                orig_path=orig_path)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/git/log")
    def resource_git_log(project_id: str, resource_id: str,
                         git_repo: str = "", worktree: str = "",
                         branch: str = "", search: str = "",
                         path: str = "", limit: int = 100, skip: int = 0):
        res = _must_resource(project_id, resource_id)
        try:
            return get_git_log(
                res.path, git_repo=git_repo, worktree=worktree,
                branch=branch, search=search, file_path=path,
                limit=limit, skip=skip)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/git/commit")
    def resource_git_commit(project_id: str, resource_id: str, sha: str,
                            git_repo: str = "", worktree: str = ""):
        res = _must_resource(project_id, resource_id)
        try:
            return get_git_commit_detail(
                res.path, sha, git_repo=git_repo, worktree=worktree)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/git/worktrees")
    def resource_git_worktrees(project_id: str, resource_id: str, worktree: str = ""):
        res = _must_resource(project_id, resource_id)
        try:
            return get_repo_worktrees(res.path, worktree=worktree)
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.get("/api/projects/{project_id}/resources/{resource_id}/git/remotes")
    def resource_git_remotes(project_id: str, resource_id: str,
                             git_repo: str = "", worktree: str = "",
                             path: str = ""):
        """列出本地代码仓(或按路径归属子仓)的全部 Git 远程仓库。"""
        res = _must_resource(project_id, resource_id)
        try:
            return get_repo_git_remotes(
                res.path,
                git_repo=git_repo,
                worktree=worktree,
                rel_path=path,
                redact=store.redact_credentials,
            )
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc

    @app.post("/api/projects/{project_id}/resources/{resource_id}/git/fetch")
    def resource_git_fetch(project_id: str, resource_id: str,
                           body: Optional[RepoGitFetch] = None):
        """对本地代码仓执行 git fetch，刷新远程分支与提交（不改动工作区）。"""
        res = _must_resource(project_id, resource_id)
        req = body or RepoGitFetch()
        extra_env: dict[str, str] = {}
        try:
            credentials_dir = write_credential_context(store, project_id)
            extra_env = github_env(project_id, credentials_dir, base=_git_env())
        except OSError:
            extra_env = {}
        try:
            result = fetch_repo_git(
                res.path,
                git_repo=req.git_repo,
                worktree=req.worktree,
                rel_path=req.path,
                remote=req.remote,
                prune=req.prune,
                extra_env=extra_env,
                redact=store.redact_credentials,
            )
        except RepoBrowserError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        store.audit(
            "human", "resource_git_fetched",
            detail=f"project={project_id} resource={resource_id} "
                   f"git_repo={result['git_repo']} remotes={','.join(result['remotes'])} "
                   f"updated={result['updated_count']}",
        )
        return result
