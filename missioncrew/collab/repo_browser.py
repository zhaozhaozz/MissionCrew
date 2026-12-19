"""本地代码仓阅览引擎:目录树、文件预览、子目录 Git 识别、Git 状态/差异、提交图与 Worktree。

只读访问本地已绑定代码仓及其合法 Git Worktree:所有文件系统路径经白名单根与
``is_relative_to`` 双重校验,Git 参数统一经 ``--`` 隔离并禁用交互提示。
"""
from __future__ import annotations

import mimetypes
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional, Sequence

from .resource_urls import repo_resource_url

# 预览与差异大小上限,避免大文件或巨型 lockfile 拖垮接口与浏览器
MAX_PREVIEW_BYTES = 1024 * 1024        # 默认 1 MB
MAX_FULL_PREVIEW_BYTES = 5 * 1024 * 1024  # 显式请求完整加载时上限 5 MB
MAX_DIFF_BYTES = 512 * 1024
MAX_STATUS_ENTRIES = 5000
MAX_SCAN_DEPTH = 5
MAX_SCAN_DIRS = 5000
MAX_SEARCH_FILES = 15000
GIT_TIMEOUT = 15
GIT_FETCH_TIMEOUT = 60

# 子目录 Git 识别与搜索默认跳过的重型/构建目录(仍允许单独展开浏览)
_SCAN_SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox",
    ".next", ".nuxt", ".gradle", ".idea", ".vscode",
    "dist", "build", "out", "coverage", ".cache",
})

# 目录树聚合状态优先级(冲突 > 删除 > 修改 > 重命名 > 新增 > 未跟踪)
_STATUS_PRIORITY = {
    "U": 6,
    "D": 5,
    "M": 4,
    "R": 3,
    "C": 3,
    "T": 3,
    "A": 2,
    "?": 1,
}

_IMAGE_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".avif",
})
_AUDIO_EXTS = frozenset({".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"})
_VIDEO_EXTS = frozenset({".mp4", ".webm", ".mov", ".m4v", ".ogv"})
_MARKDOWN_EXTS = frozenset({".md", ".markdown", ".mdx"})
_HTML_EXTS = frozenset({".html", ".htm"})

_EXT_LANGUAGE = {
    ".py": "python", ".pyi": "python", ".pyw": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "typescript",
    ".json": "json", ".jsonc": "json", ".jsonl": "json",
    ".html": "html", ".htm": "html", ".xml": "xml", ".svg": "xml", ".xhtml": "html",
    ".css": "css", ".scss": "css", ".sass": "css", ".less": "css",
    ".sh": "bash", ".bash": "bash", ".zsh": "bash", ".fish": "bash",
    ".yml": "yaml", ".yaml": "yaml",
    ".toml": "toml", ".ini": "ini", ".cfg": "ini", ".conf": "ini", ".env": "bash",
    ".rs": "rust",
    ".go": "go",
    ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".scala": "java",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp",
    ".hpp": "cpp", ".hh": "cpp", ".hxx": "cpp",
    ".cs": "csharp",
    ".rb": "ruby", ".php": "php", ".swift": "swift", ".lua": "lua",
    ".sql": "sql",
    ".md": "markdown", ".markdown": "markdown", ".mdx": "markdown",
    ".diff": "diff", ".patch": "diff",
    ".dockerfile": "dockerfile",
    ".makefile": "makefile", ".mk": "makefile",
}

_NAME_LANGUAGE = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "gnumakefile": "makefile",
    "cmakelists.txt": "cmake",
    "gemfile": "ruby",
    "rakefile": "ruby",
    "procfile": "yaml",
    ".gitignore": "ini",
    ".gitattributes": "ini",
    ".editorconfig": "ini",
    ".dockerignore": "ini",
    ".env": "bash",
    ".bashrc": "bash",
    ".zshrc": "bash",
}

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
_SAFE_REF_RE = re.compile(r"^[^\s\x00-\x1f~^:?*\[\\]+$")
_URL_USERINFO_RE = re.compile(r"(https?://)[^@\s/]+@")
_FETCH_REF_LINE_RE = re.compile(
    r"^\s*(?:(?P<flag>[*+\-!t=])\s+)?(?P<summary>\S+(?:\s+\S+)?)\s+"
    r"(?P<remote_ref>\S+)\s+->\s+(?P<local_ref>\S+)(?:\s+(?P<note>\(.+\)))?\s*$"
)
_FETCH_LOCKS_GUARD = threading.Lock()
_FETCH_LOCKS: dict[str, threading.Lock] = {}


class RepoBrowserError(ValueError):
    """代码仓阅览层可向前端展示的错误(附带 HTTP 状态码)。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class DiscoveredGitRepo:
    """在本地代码仓根或其子目录下识别到的一个 Git 仓库。"""

    rel_path: str            # 相对当前 browse_root 的 POSIX 路径;根目录为 ""
    abs_path: Path           # git 仓库工作区根(enclosing 时仍指向 browse_root)
    toplevel: Path           # 实际 git toplevel(通常等于 abs_path;enclosing 时为上级目录)
    enclosing: bool = False  # browse_root 位于上级 git 仓内部
    enclosing_prefix: str = ""  # browse_root 相对 enclosing toplevel 的 POSIX 前缀
    is_submodule: bool = False
    is_linked_worktree: bool = False
    common_dir: str = ""


def _git_env() -> dict[str, str]:
    """干净的只读 git 子进程环境:不继承 GIT_DIR 等变量且禁止凭证弹窗。"""
    env = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        env.pop(key, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C.UTF-8"
    return env


def _run_git(cwd: Path, args: list[str], *,
             input_bytes: Optional[bytes] = None,
             timeout: int = GIT_TIMEOUT,
             text: bool = True,
             extra_env: Optional[dict[str, str]] = None) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(cwd), "-c", "core.quotepath=false", *args]
    env = _git_env()
    if extra_env:
        env.update(extra_env)
    run_kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": text,
        "encoding": "utf-8" if text else None,
        "errors": "replace" if text else None,
        "timeout": timeout,
        "env": env,
    }
    if input_bytes is not None:
        run_kwargs["input"] = input_bytes
    else:
        run_kwargs["stdin"] = subprocess.DEVNULL
    try:
        return subprocess.run(cmd, **run_kwargs)
    except subprocess.TimeoutExpired as exc:
        raise RepoBrowserError(f"Git 命令执行超时: {' '.join(args[:3])}", 504) from exc
    except OSError as exc:
        raise RepoBrowserError(f"无法执行 git: {exc}", 500) from exc


def _normalize_rel_path(raw: str, *, allow_empty: bool = True) -> str:
    """规范化 POSIX 相对路径并拦截空段/越界段。"""
    text = str(raw or "").replace("\\", "/").strip()
    if text in ("", ".", "/"):
        if allow_empty:
            return ""
        raise RepoBrowserError("路径不能为空", 400)
    if text.startswith("/") or "\x00" in text:
        raise RepoBrowserError("路径必须是仓库内相对路径", 400)
    parts: list[str] = []
    for part in text.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            raise RepoBrowserError("非法路径:不允许越出代码仓根目录", 400)
        parts.append(part)
    if not parts and not allow_empty:
        raise RepoBrowserError("路径不能为空", 400)
    return "/".join(parts)


def _validate_ref_arg(value: str, label: str = "引用") -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if text.startswith("-") or "\x00" in text or "\n" in text or "\r" in text:
        raise RepoBrowserError(f"非法的 {label}: {text}", 400)
    if not _SAFE_REF_RE.match(text):
        raise RepoBrowserError(f"非法的 {label}: {text}", 400)
    return text


def _safe_resolve_inside(root: Path, rel_path: str, *,
                         must_exist: bool = True) -> Path:
    """将相对路径解析到 root 内部,拒绝经符号链接逃逸到 root 之外。"""
    norm = _normalize_rel_path(rel_path, allow_empty=True)
    candidate = root / norm if norm else root
    if must_exist and not candidate.exists() and not candidate.is_symlink():
        raise RepoBrowserError(f"路径不存在: {norm or '.'}", 404)
    try:
        resolved = candidate.resolve(strict=must_exist)
    except FileNotFoundError as exc:
        raise RepoBrowserError(f"路径不存在: {norm or '.'}", 404) from exc
    except OSError as exc:
        raise RepoBrowserError(f"无法访问路径: {exc}", 400) from exc
    if not resolved.is_relative_to(root):
        raise RepoBrowserError("拒绝访问代码仓根目录之外的路径", 403)
    return resolved


def _inspect_dot_git(dot_git: Path) -> tuple[bool, bool]:
    """区分普通 .git 目录、submodule 与 linked worktree(.git 文件)。"""
    if not dot_git.is_file():
        return False, False
    try:
        content = dot_git.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return False, False
    if not content.lower().startswith("gitdir:"):
        return False, False
    target = content.split(":", 1)[1].strip().replace("\\", "/")
    is_worktree = "/worktrees/" in target or target.startswith("worktrees/")
    is_submodule = "/modules/" in target or target.startswith("modules/")
    return is_submodule, is_worktree


def _git_common_dir(repo_path: Path) -> str:
    proc = _run_git(repo_path, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if proc.returncode != 0:
        # 兼容极老版本 git(不支持 --path-format)
        proc = _run_git(repo_path, ["rev-parse", "--git-common-dir"])
        if proc.returncode != 0:
            return ""
        raw = proc.stdout.strip()
        if not raw:
            return ""
        p = Path(raw)
        if not p.is_absolute():
            p = (repo_path / p)
        try:
            return str(p.resolve())
        except OSError:
            return str(p)
    return proc.stdout.strip()


def discover_git_repos(root_path: Path) -> list[DiscoveredGitRepo]:
    """识别代码仓根及其子目录下的全部 Git 仓库(含 submodule / 嵌套仓库 / 上级包含仓库)。"""
    root = root_path.resolve()
    if not root.is_dir():
        return []

    found: list[DiscoveredGitRepo] = []
    seen_rel: set[str] = set()

    # 1. 检查根目录自身是否是 git 仓,或位于上级 git 仓内部
    root_dot_git = root / ".git"
    if root_dot_git.exists():
        is_sub, is_wt = _inspect_dot_git(root_dot_git)
        found.append(DiscoveredGitRepo(
            rel_path="",
            abs_path=root,
            toplevel=root,
            enclosing=False,
            enclosing_prefix="",
            is_submodule=is_sub,
            is_linked_worktree=is_wt,
            common_dir=_git_common_dir(root),
        ))
        seen_rel.add("")
    else:
        top_proc = _run_git(root, ["rev-parse", "--show-toplevel"])
        if top_proc.returncode == 0 and top_proc.stdout.strip():
            toplevel = Path(top_proc.stdout.strip()).resolve()
            if root.is_relative_to(toplevel) and toplevel != root:
                prefix = root.relative_to(toplevel).as_posix()
                found.append(DiscoveredGitRepo(
                    rel_path="",
                    abs_path=root,
                    toplevel=toplevel,
                    enclosing=True,
                    enclosing_prefix=prefix,
                    common_dir=_git_common_dir(root),
                ))
                seen_rel.add("")

    # 2. 有界广度优先扫描子目录,识别全部嵌套 git 仓(包含 .git 文件代表的 submodule/worktree)
    visited_inodes: set[tuple[int, int]] = set()
    try:
        st = root.stat()
        visited_inodes.add((st.st_dev, st.st_ino))
    except OSError:
        pass

    queue: list[tuple[Path, str, int]] = [(root, "", 0)]
    scanned = 0
    while queue and scanned < MAX_SCAN_DIRS:
        current, rel_prefix, depth = queue.pop(0)
        if depth >= MAX_SCAN_DEPTH:
            continue
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name in _SCAN_SKIP_DIRS:
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            inode = (st.st_dev, st.st_ino)
            if inode in visited_inodes:
                continue
            visited_inodes.add(inode)
            scanned += 1
            if scanned > MAX_SCAN_DIRS:
                break

            child_path = Path(entry.path)
            child_rel = f"{rel_prefix}/{name}" if rel_prefix else name
            dot_git = child_path / ".git"
            if dot_git.exists():
                if child_rel not in seen_rel:
                    is_sub, is_wt = _inspect_dot_git(dot_git)
                    found.append(DiscoveredGitRepo(
                        rel_path=child_rel,
                        abs_path=child_path.resolve(),
                        toplevel=child_path.resolve(),
                        is_submodule=is_sub,
                        is_linked_worktree=is_wt,
                        common_dir=_git_common_dir(child_path),
                    ))
                    seen_rel.add(child_rel)
                # 嵌套 git 仓里仍可能有更深层的 submodule,但限制多深入一层即可
                if depth + 1 < MAX_SCAN_DEPTH:
                    queue.append((child_path, child_rel, depth + 1))
            else:
                # 跳过其他隐藏目录(保留常见 worktree 目录名以便识别)
                if name.startswith(".") and name not in (".worktrees", ".git-worktrees", ".trees"):
                    continue
                queue.append((child_path, child_rel, depth + 1))

    found.sort(key=lambda r: (r.rel_path != "", r.rel_path.lower()))
    return found


def list_repo_worktrees(repo: DiscoveredGitRepo, *,
                        include_status: bool = True) -> list[dict[str, Any]]:
    """解析 ``git worktree list --porcelain`` 并补充存在性、提交标题与脏状态。"""
    proc = _run_git(repo.toplevel, ["worktree", "list", "--porcelain"])
    if proc.returncode != 0:
        return []

    raw_items: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in proc.stdout.splitlines():
        if not line.strip():
            if current.get("path"):
                raw_items.append(current)
            current = {}
            continue
        if line.startswith("worktree "):
            if current.get("path"):
                raw_items.append(current)
            current = {
                "path": line[len("worktree "):].strip(),
                "head": "",
                "branch": "",
                "detached": False,
                "bare": False,
                "locked": False,
                "locked_reason": "",
                "prunable": False,
                "prunable_reason": "",
            }
        elif line.startswith("HEAD "):
            current["head"] = line[5:].strip()
        elif line.startswith("branch "):
            ref = line[7:].strip()
            current["branch"] = ref.removeprefix("refs/heads/")
        elif line == "detached":
            current["detached"] = True
        elif line == "bare":
            current["bare"] = True
        elif line == "locked":
            current["locked"] = True
        elif line.startswith("locked "):
            current["locked"] = True
            current["locked_reason"] = line[7:].strip()
        elif line == "prunable":
            current["prunable"] = True
        elif line.startswith("prunable "):
            current["prunable"] = True
            current["prunable_reason"] = line[9:].strip()
    if current.get("path"):
        raw_items.append(current)

    resolved_repo_top = repo.toplevel.resolve()
    result: list[dict[str, Any]] = []
    for index, item in enumerate(raw_items):
        wt_path = Path(item["path"])
        exists = wt_path.is_dir()
        try:
            resolved_wt = wt_path.resolve() if exists else wt_path
        except OSError:
            resolved_wt = wt_path
        head = item["head"]
        unborn = head == "" or set(head) == {"0"}
        head_short = "" if unborn else head[:7]
        subject = ""
        if not unborn and exists and not item["bare"]:
            subj_proc = _run_git(resolved_wt, ["log", "-1", "--format=%s", head])
            if subj_proc.returncode == 0:
                subject = subj_proc.stdout.strip()
        dirty = False
        changes_count = 0
        if include_status and exists and not item["bare"]:
            st_proc = _run_git(resolved_wt, ["status", "--porcelain=v1", "-z"])
            if st_proc.returncode == 0 and st_proc.stdout:
                tokens = st_proc.stdout.split("\x00")
                i = 0
                while i < len(tokens):
                    tok = tokens[i]
                    if not tok:
                        i += 1
                        continue
                    changes_count += 1
                    if len(tok) >= 2 and (tok[0] in ("R", "C") or tok[1] in ("R", "C")):
                        i += 2
                    else:
                        i += 1
                dirty = changes_count > 0

        result.append({
            "path": str(resolved_wt),
            "name": resolved_wt.name or str(resolved_wt),
            "head": "" if unborn else head,
            "head_short": head_short,
            "branch": item["branch"],
            "detached": item["detached"],
            "bare": item["bare"],
            "unborn": unborn,
            "locked": item["locked"],
            "locked_reason": item["locked_reason"],
            "prunable": item["prunable"],
            "prunable_reason": item["prunable_reason"],
            "is_main": index == 0,
            "is_current": exists and resolved_wt == resolved_repo_top,
            "exists": exists,
            "dirty": dirty,
            "changes_count": changes_count,
            "subject": subject,
        })
    return result


def resolve_browse_root(resource_path: str, worktree: str = "") -> tuple[Path, Optional[dict[str, Any]]]:
    """解析并校验当前浏览根路径:允许资源主目录或该资源下任一 Git 仓的合法非 bare worktree。"""
    if not resource_path:
        raise RepoBrowserError("该代码仓没有本地路径(纯远程 git 仓),无法阅览文件", 400)
    main_root = Path(resource_path).expanduser()
    if not main_root.is_dir():
        raise RepoBrowserError(f"本地路径不存在或不是目录: {resource_path}", 404)
    main_root = main_root.resolve()
    if not worktree or not worktree.strip():
        return main_root, None

    requested = Path(worktree.strip()).expanduser()
    if not requested.is_dir():
        raise RepoBrowserError(f"指定的 Worktree 目录不存在: {worktree}", 404)
    requested = requested.resolve()
    if requested == main_root:
        return main_root, None

    # 校验白名单:必须在资源主目录下任一已发现 git 仓的 worktree 列表中
    repos = discover_git_repos(main_root)
    seen_common: set[str] = set()
    for repo in repos:
        key = repo.common_dir or str(repo.toplevel)
        if key in seen_common:
            continue
        seen_common.add(key)
        for wt in list_repo_worktrees(repo, include_status=False):
            if wt["exists"] and not wt["bare"] and Path(wt["path"]).resolve() == requested:
                return requested, wt
    raise RepoBrowserError("拒绝访问未关联到当前代码仓的 Worktree 路径", 403)


def _git_remotes(repo_path: Path, *,
                 redact: Optional[Callable[[str], str]] = None) -> list[dict[str, str]]:
    proc = _run_git(repo_path, ["remote", "-v"])
    if proc.returncode != 0:
        return []

    def clean_url(url: str) -> str:
        scrubbed = _scrub_url_credentials(url)
        return redact(scrubbed) if redact else scrubbed

    remotes: dict[str, dict[str, str]] = {}
    order: list[str] = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        name, sep, rest = line.partition("\t")
        kind = ""
        if sep:
            rest = rest.strip()
            if rest.endswith(" (fetch)"):
                url, kind = rest[:-8].strip(), "fetch"
            elif rest.endswith(" (push)"):
                url, kind = rest[:-7].strip(), "push"
            else:
                url = rest
        else:
            parts = line.split()
            if len(parts) < 2:
                continue
            name, url = parts[0], parts[1]
            if len(parts) >= 3:
                kind = parts[2].strip("()")
        if not name or not url:
            continue
        safe_url = clean_url(url)
        entry = remotes.get(name)
        if entry is None:
            entry = {"name": name, "url": safe_url, "push_url": ""}
            remotes[name] = entry
            order.append(name)
        if kind == "fetch":
            entry["url"] = safe_url
        elif kind == "push":
            entry["push_url"] = safe_url

    result: list[dict[str, str]] = []
    for name in order:
        entry = remotes[name]
        if entry["push_url"] == entry["url"]:
            entry["push_url"] = ""
        result.append(entry)
    return result


def _remote_branch_counts(repo_path: Path) -> dict[str, int]:
    """统计各远程在本地已缓存的远程追踪分支数量(不含 HEAD 符号引用)。"""
    proc = _run_git(
        repo_path,
        ["for-each-ref", "--format=%(refname)", "refs/remotes"],
    )
    if proc.returncode != 0:
        return {}
    counts: dict[str, int] = {}
    for line in proc.stdout.splitlines():
        ref = line.strip()
        if not ref.startswith("refs/remotes/"):
            continue
        rest = ref[len("refs/remotes/"):]
        remote_name, sep, branch_name = rest.partition("/")
        if not sep or not remote_name or branch_name == "HEAD":
            continue
        counts[remote_name] = counts.get(remote_name, 0) + 1
    return counts


def _current_upstream_remote(repo_path: Path) -> tuple[str, str]:
    """返回 (当前分支名, 当前分支追踪的上游远程名)。"""
    br_proc = _run_git(repo_path, ["symbolic-ref", "--quiet", "--short", "HEAD"])
    branch = br_proc.stdout.strip() if br_proc.returncode == 0 else ""
    if not branch:
        return "", ""
    rem_proc = _run_git(repo_path, ["config", "--get", f"branch.{branch}.remote"])
    upstream_remote = rem_proc.stdout.strip() if rem_proc.returncode == 0 else ""
    if upstream_remote == ".":
        upstream_remote = ""
    return branch, upstream_remote


def get_git_status(repo: DiscoveredGitRepo, *,
                   redact: Optional[Callable[[str], str]] = None) -> dict[str, Any]:
    """解析 ``git status --porcelain=v2 --branch -z -uall`` 为结构化状态与文件表。"""
    proc = _run_git(repo.toplevel, ["status", "--porcelain=v2", "--branch", "-z", "-uall"])
    if proc.returncode != 0:
        raise RepoBrowserError(f"读取 Git 状态失败: {proc.stderr.strip()}", 500)

    head = ""
    branch = ""
    detached = False
    unborn = False
    upstream = ""
    ahead = 0
    behind = 0

    staged: list[dict[str, Any]] = []
    unstaged: list[dict[str, Any]] = []
    untracked: list[dict[str, Any]] = []
    conflicted: list[dict[str, Any]] = []
    by_repo_path: dict[str, dict[str, Any]] = {}
    truncated = False

    tokens = proc.stdout.split("\x00")
    prefix_slash = f"{repo.enclosing_prefix}/" if repo.enclosing and repo.enclosing_prefix else ""

    def map_display_path(repo_rel: str) -> Optional[str]:
        """将相对 git toplevel 的路径映射为相对 browse_root 的路径。"""
        if prefix_slash:
            if not repo_rel.startswith(prefix_slash):
                return None
            local = repo_rel[len(prefix_slash):]
        else:
            local = repo_rel
        if repo.rel_path:
            return f"{repo.rel_path}/{local}" if local else repo.rel_path
        return local

    total_entries = 0
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry:
            continue
        if entry.startswith("# "):
            parts = entry.split(" ", 3)
            key = parts[1] if len(parts) > 1 else ""
            val = parts[2] if len(parts) > 2 else ""
            if key == "branch.oid":
                if val == "(initial)":
                    unborn = True
                    head = ""
                else:
                    head = val
            elif key == "branch.head":
                if val == "(detached)":
                    detached = True
                    branch = ""
                else:
                    branch = val
            elif key == "branch.upstream":
                upstream = val
            elif key == "branch.ab" and len(parts) >= 4:
                try:
                    ahead = abs(int(parts[2]))
                    behind = abs(int(parts[3]))
                except ValueError:
                    pass
            continue

        if total_entries >= MAX_STATUS_ENTRIES:
            truncated = True
            # 若跳过的是重命名条目,还需消费紧随的 orig_path
            if entry.startswith("2 ") and i < len(tokens):
                i += 1
            continue

        kind = entry[0]
        if kind == "1":
            # 1 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <path>
            parts = entry.split(" ", 8)
            if len(parts) < 9:
                continue
            xy = parts[1]
            repo_rel = parts[8]
            disp = map_display_path(repo_rel)
            if disp is None:
                continue
            x, y = xy[0], xy[1]
            item_base = {
                "path": disp,
                "repo_path": repo_rel,
                "orig_path": "",
                "index_status": "" if x == "." else x,
                "worktree_status": "" if y == "." else y,
            }
            if x != ".":
                staged.append({**item_base, "status": x})
            if y != ".":
                unstaged.append({**item_base, "status": y})
            by_repo_path[disp] = {
                **item_base,
                "status": y if y != "." else x,
                "untracked": False,
                "conflicted": False,
            }
            total_entries += 1
        elif kind == "2":
            # 2 <XY> <sub> <mH> <mI> <mW> <hH> <hI> <X><score> <path>\0<origPath>
            parts = entry.split(" ", 9)
            orig_path = tokens[i] if i < len(tokens) else ""
            i += 1
            if len(parts) < 10:
                continue
            xy = parts[1]
            repo_rel = parts[9]
            disp = map_display_path(repo_rel)
            if disp is None:
                continue
            x, y = xy[0], xy[1]
            item_base = {
                "path": disp,
                "repo_path": repo_rel,
                "orig_path": orig_path,
                "index_status": "" if x == "." else x,
                "worktree_status": "" if y == "." else y,
            }
            if x != ".":
                staged.append({**item_base, "status": x})
            if y != ".":
                unstaged.append({**item_base, "status": y})
            by_repo_path[disp] = {
                **item_base,
                "status": y if y != "." else x,
                "untracked": False,
                "conflicted": False,
            }
            total_entries += 1
        elif kind == "u":
            # u <XY> <sub> <m1> <m2> <m3> <mW> <h1> <h2> <h3> <path>
            parts = entry.split(" ", 10)
            if len(parts) < 11:
                continue
            xy = parts[1]
            repo_rel = parts[10]
            disp = map_display_path(repo_rel)
            if disp is None:
                continue
            item = {
                "path": disp,
                "repo_path": repo_rel,
                "orig_path": "",
                "status": "U",
                "index_status": xy[0],
                "worktree_status": xy[1],
            }
            conflicted.append(item)
            by_repo_path[disp] = {**item, "untracked": False, "conflicted": True}
            total_entries += 1
        elif kind == "?":
            repo_rel = entry[2:]
            disp = map_display_path(repo_rel)
            if disp is None:
                continue
            item = {
                "path": disp,
                "repo_path": repo_rel,
                "orig_path": "",
                "status": "?",
                "index_status": "",
                "worktree_status": "?",
            }
            untracked.append(item)
            by_repo_path[disp] = {**item, "untracked": True, "conflicted": False}
            total_entries += 1

    counts = {
        "staged": len(staged),
        "unstaged": len(unstaged),
        "untracked": len(untracked),
        "conflicted": len(conflicted),
        "total": len(by_repo_path),
    }
    return {
        "repo": {
            "rel_path": repo.rel_path,
            "name": repo.abs_path.name,
            "abs_path": str(repo.abs_path),
            "enclosing": repo.enclosing,
            "enclosing_prefix": repo.enclosing_prefix,
            "is_submodule": repo.is_submodule,
            "is_linked_worktree": repo.is_linked_worktree,
            "branch": branch,
            "head": head,
            "head_short": head[:7] if head else "",
            "detached": detached,
            "unborn": unborn,
            "upstream": upstream,
            "ahead": ahead,
            "behind": behind,
            "remotes": _git_remotes(repo.toplevel, redact=redact),
        },
        "staged": staged,
        "unstaged": unstaged,
        "untracked": untracked,
        "conflicted": conflicted,
        "counts": counts,
        "dirty": counts["total"] > 0,
        "truncated": truncated,
        "by_path": by_repo_path,
    }


def _find_owning_git_repo(rel_path: str, repos: list[DiscoveredGitRepo]) -> Optional[DiscoveredGitRepo]:
    """寻找包含 rel_path 的最深(最具体)的 Git 仓库。"""
    best: Optional[DiscoveredGitRepo] = None
    best_len = -1
    for repo in repos:
        if repo.rel_path == "":
            if best_len < 0:
                best = repo
                best_len = 0
        elif rel_path == repo.rel_path or rel_path.startswith(repo.rel_path + "/"):
            if len(repo.rel_path) > best_len:
                best = repo
                best_len = len(repo.rel_path)
    return best


def _select_git_repo(browse_root: Path, git_repo_rel: str = "") -> DiscoveredGitRepo:
    repos = discover_git_repos(browse_root)
    if not repos:
        raise RepoBrowserError("当前目录及其子目录未检测到 Git 仓库", 404)
    target = _normalize_rel_path(git_repo_rel, allow_empty=True)
    for repo in repos:
        if repo.rel_path == target:
            return repo
    if not target:
        return repos[0]
    raise RepoBrowserError(f"未找到指定的 Git 仓库: {target}", 404)


def _check_ignored(repo: DiscoveredGitRepo, rel_paths: list[str]) -> set[str]:
    """批量检查一批路径是否被 .gitignore 忽略(按目录子项调用,仅几十项)。"""
    if not rel_paths:
        return set()
    to_check: list[tuple[str, str]] = []
    for rel in rel_paths:
        if repo.rel_path:
            if not rel.startswith(repo.rel_path + "/"):
                continue
            local = rel[len(repo.rel_path) + 1:]
        else:
            local = rel
        if repo.enclosing and repo.enclosing_prefix:
            git_rel = f"{repo.enclosing_prefix}/{local}"
        else:
            git_rel = local
        to_check.append((rel, git_rel))
    if not to_check:
        return set()
    payload = ("\x00".join(git_rel for _, git_rel in to_check) + "\x00").encode("utf-8")
    proc = _run_git(repo.toplevel, ["check-ignore", "--stdin", "-z"],
                    input_bytes=payload, text=False)
    # git check-ignore 返回 0=有忽略项, 1=无忽略项, 128=错误
    if proc.returncode not in (0, 1):
        return set()
    ignored_git = {
        item.decode("utf-8", errors="replace")
        for item in proc.stdout.split(b"\x00") if item
    }
    return {rel for rel, git_rel in to_check if git_rel in ignored_git}


def _aggregate_dir_statuses(by_path: dict[str, dict[str, Any]]) -> dict[str, str]:
    """将变更文件的状态向上聚合到每一级祖先目录,供目录树显示变更圆点。"""
    dir_status: dict[str, str] = {}
    for file_path, info in by_path.items():
        st = info.get("status") or ""
        prio = _STATUS_PRIORITY.get(st, 0)
        if not prio:
            continue
        parts = file_path.split("/")
        for depth in range(1, len(parts)):
            folder = "/".join(parts[:depth])
            prev = dir_status.get(folder, "")
            if prio > _STATUS_PRIORITY.get(prev, 0):
                dir_status[folder] = st
    return dir_status


def build_repo_overview(resource: dict[str, Any], worktree: str = "", *,
                        redact: Optional[Callable[[str], str]] = None) -> dict[str, Any]:
    """代码仓总览:全部检测到的 Git 仓(含子目录仓)、状态计数、Worktree 清单与 README。"""
    safe_resource = dict(resource)
    if safe_resource.get("remote"):
        scrubbed_remote = _scrub_url_credentials(str(safe_resource["remote"]))
        safe_resource["remote"] = redact(scrubbed_remote) if redact else scrubbed_remote
    resource_path = str(safe_resource.get("path") or "")
    if not resource_path:
        return {
            "resource": safe_resource,
            "browse_root": "",
            "active_worktree": None,
            "is_worktree_view": False,
            "path_exists": False,
            "remote_only": True,
            "git_repos": [],
            "worktrees": [],
            "readme_path": None,
        }

    main_root = Path(resource_path).expanduser()
    if not main_root.is_dir():
        return {
            "resource": safe_resource,
            "browse_root": str(main_root),
            "active_worktree": None,
            "is_worktree_view": False,
            "path_exists": False,
            "remote_only": False,
            "git_repos": [],
            "worktrees": [],
            "readme_path": None,
        }

    browse_root, active_wt = resolve_browse_root(resource_path, worktree)
    repos = discover_git_repos(browse_root)

    # 汇总每个 git 仓的状态与 worktrees(按 common_dir 避免同一仓的多个 worktree 重复查询)
    wt_cache: dict[str, list[dict[str, Any]]] = {}
    git_repos_out: list[dict[str, Any]] = []
    all_worktrees: list[dict[str, Any]] = []
    seen_wt_groups: set[str] = set()

    for repo in repos:
        try:
            st = get_git_status(repo, redact=redact)
        except RepoBrowserError:
            continue
        common_key = repo.common_dir or str(repo.toplevel)
        if common_key not in wt_cache:
            wt_cache[common_key] = list_repo_worktrees(repo, include_status=True)
        worktrees = wt_cache[common_key]
        # 标注每条 worktree 是否为当前正在浏览的根
        enriched_wts = [
            {
                **wt,
                "is_browsing": wt["exists"] and Path(wt["path"]).resolve() == browse_root,
                "repo_rel_path": repo.rel_path,
                "repo_name": repo.abs_path.name,
            }
            for wt in worktrees
        ]
        repo_summary = {
            **st["repo"],
            "status_counts": st["counts"],
            "dirty": st["dirty"],
            "worktrees": enriched_wts,
            "worktree_count": len(enriched_wts),
        }
        git_repos_out.append(repo_summary)
        if common_key not in seen_wt_groups:
            seen_wt_groups.add(common_key)
            all_worktrees.extend(enriched_wts)

    # 检测根目录 README 供默认着陆页预览
    readme_path: Optional[str] = None
    for candidate in ("README.md", "readme.md", "README.MD", "README.markdown", "README.txt", "README"):
        p = browse_root / candidate
        if p.is_file():
            readme_path = candidate
            break

    return {
        "resource": safe_resource,
        "main_root": str(main_root.resolve()),
        "browse_root": str(browse_root),
        "active_worktree": active_wt,
        "is_worktree_view": active_wt is not None,
        "path_exists": True,
        "remote_only": False,
        "git_repos": git_repos_out,
        "worktrees": all_worktrees,
        "readme_path": readme_path,
    }


def list_directory_tree(resource_path: str, rel_dir: str = "", *,
                        show_hidden: bool = True,
                        worktree: str = "") -> dict[str, Any]:
    """懒加载单层目录树,附带文件/祖先目录 Git 状态、忽略标记及子目录 Git 仓识别。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    norm_dir = _normalize_rel_path(rel_dir, allow_empty=True)
    target_dir = _safe_resolve_inside(browse_root, norm_dir, must_exist=True)
    if not target_dir.is_dir():
        raise RepoBrowserError(f"不是目录: {norm_dir or '.'}", 400)

    repos = discover_git_repos(browse_root)
    repo_by_rel = {r.rel_path: r for r in repos}
    owning_repo = _find_owning_git_repo(norm_dir, repos)

    # 汇总当前目录所属 git 仓(以及位于本目录子树下的子目录 git 仓)的状态
    status_by_path: dict[str, dict[str, Any]] = {}
    dir_statuses: dict[str, str] = {}
    subrepo_meta: dict[str, dict[str, Any]] = {}

    relevant_repos: list[DiscoveredGitRepo] = []
    if owning_repo is not None:
        relevant_repos.append(owning_repo)
    prefix = f"{norm_dir}/" if norm_dir else ""
    for repo in repos:
        if repo is owning_repo:
            continue
        if not norm_dir or repo.rel_path.startswith(prefix):
            relevant_repos.append(repo)

    for repo in relevant_repos:
        try:
            st = get_git_status(repo)
        except RepoBrowserError:
            continue
        status_by_path.update(st["by_path"])
        for folder, code in _aggregate_dir_statuses(st["by_path"]).items():
            prev = dir_statuses.get(folder, "")
            if _STATUS_PRIORITY.get(code, 0) > _STATUS_PRIORITY.get(prev, 0):
                dir_statuses[folder] = code
        if repo.rel_path:
            subrepo_meta[repo.rel_path] = {
                "branch": st["repo"]["branch"] or (
                    f"@{st['repo']['head_short']}" if st["repo"]["detached"] else "(unborn)"),
                "dirty": st["dirty"],
                "changes_count": st["counts"]["total"],
                "is_submodule": repo.is_submodule,
                "is_linked_worktree": repo.is_linked_worktree,
            }
            # 如果子目录 git 仓有改动,也把脏标记传播到它的祖先文件夹
            if st["dirty"]:
                parts = repo.rel_path.split("/")
                for depth in range(1, len(parts) + 1):
                    folder = "/".join(parts[:depth])
                    prev = dir_statuses.get(folder, "")
                    if _STATUS_PRIORITY["M"] > _STATUS_PRIORITY.get(prev, 0):
                        dir_statuses[folder] = "M"

    raw_entries: list[dict[str, Any]] = []
    try:
        scandir_items = list(os.scandir(target_dir))
    except PermissionError as exc:
        raise RepoBrowserError(f"无权限读取目录: {norm_dir or '.'}", 403) from exc
    except OSError as exc:
        raise RepoBrowserError(f"无法读取目录: {exc}", 400) from exc

    for item in scandir_items:
        name = item.name
        if name == ".git":
            continue
        if not show_hidden and name.startswith("."):
            # 默认隐藏点文件,但若该隐藏目录自身就是已识别的 git 仓/worktree 容器(.worktrees)保留可见
            child_rel_probe = f"{norm_dir}/{name}" if norm_dir else name
            has_nested_repo = any(
                r.rel_path == child_rel_probe or r.rel_path.startswith(child_rel_probe + "/")
                for r in repos if r.rel_path
            )
            if not has_nested_repo:
                continue
        child_rel = f"{norm_dir}/{name}" if norm_dir else name
        is_symlink = item.is_symlink()
        symlink_target = ""
        if is_symlink:
            try:
                symlink_target = os.readlink(item.path)
            except OSError:
                symlink_target = ""
        try:
            is_dir = item.is_dir(follow_symlinks=True)
            st_stat = item.stat(follow_symlinks=True)
            size = 0 if is_dir else st_stat.st_size
            mtime = st_stat.st_mtime
        except OSError:
            # 悬空符号链接
            is_dir = False
            size = 0
            mtime = 0.0

        # 实时检查直接子目录是否有 .git(即使超过扫描深度也能立即识别)
        is_git_repo = child_rel in repo_by_rel
        sub_info = subrepo_meta.get(child_rel)
        if is_dir and not is_git_repo:
            child_path = Path(item.path)
            if (child_path / ".git").exists():
                is_git_repo = True
                is_sub, is_wt = _inspect_dot_git(child_path / ".git")
                sub_repo_obj = DiscoveredGitRepo(
                    rel_path=child_rel,
                    abs_path=child_path.resolve(),
                    toplevel=child_path.resolve(),
                    is_submodule=is_sub,
                    is_linked_worktree=is_wt,
                )
                try:
                    sub_st = get_git_status(sub_repo_obj)
                    sub_info = {
                        "branch": sub_st["repo"]["branch"] or (
                            f"@{sub_st['repo']['head_short']}" if sub_st["repo"]["detached"] else "(unborn)"),
                        "dirty": sub_st["dirty"],
                        "changes_count": sub_st["counts"]["total"],
                        "is_submodule": is_sub,
                        "is_linked_worktree": is_wt,
                    }
                except RepoBrowserError:
                    sub_info = {
                        "branch": "",
                        "dirty": False,
                        "changes_count": 0,
                        "is_submodule": is_sub,
                        "is_linked_worktree": is_wt,
                    }

        file_st = status_by_path.get(child_rel)
        raw_entries.append({
            "name": name,
            "path": child_rel,
            "kind": "dir" if is_dir else "file",
            "is_symlink": is_symlink,
            "symlink_target": symlink_target,
            "size": size,
            "mtime": mtime,
            "ignored": False,
            "git_status": file_st["status"] if file_st else "",
            "staged_status": file_st["index_status"] if file_st else "",
            "unstaged_status": file_st["worktree_status"] if file_st else "",
            "dir_status": dir_statuses.get(child_rel, "") if is_dir else "",
            "git_repo": is_git_repo,
            "git_repo_info": sub_info,
        })

    # 对本目录直系子项批量检查 .gitignore 忽略状态
    if owning_repo is not None and raw_entries:
        ignored_set = _check_ignored(owning_repo, [e["path"] for e in raw_entries])
        for entry in raw_entries:
            if entry["path"] in ignored_set:
                entry["ignored"] = True

    # 目录优先,再按名称不区分大小写排序
    raw_entries.sort(key=lambda e: (e["kind"] != "dir", e["name"].lower(), e["name"]))
    parent = str(PurePosixPath(norm_dir).parent) if norm_dir else None
    if parent == ".":
        parent = ""
    return {
        "path": norm_dir,
        "parent": parent,
        "owning_git_repo": owning_repo.rel_path if owning_repo is not None else None,
        "entries": raw_entries,
    }


def search_repo_files(resource_path: str, query: str, *,
                      show_hidden: bool = True,
                      worktree: str = "",
                      limit: int = 80) -> dict[str, Any]:
    """按文件名/路径子串快速搜索代码仓内的文件与目录。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    needle = str(query or "").strip().lower()
    if not needle:
        return {"query": "", "results": [], "truncated": False}
    limit = max(1, min(limit, 300))

    matches: list[tuple[int, dict[str, Any]]] = []
    scanned = 0
    truncated = False

    for root_str, dirnames, filenames in os.walk(browse_root):
        rel_dir = Path(root_str).relative_to(browse_root).as_posix()
        if rel_dir == ".":
            rel_dir = ""
        # 原地剪枝跳过重型目录与 .git
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SCAN_SKIP_DIRS and (show_hidden or not d.startswith("."))
        )
        for d in dirnames:
            scanned += 1
            if scanned > MAX_SEARCH_FILES:
                truncated = True
                break
            rel = f"{rel_dir}/{d}" if rel_dir else d
            if needle in rel.lower():
                score = 0 if d.lower().startswith(needle) else (1 if needle in d.lower() else 2)
                matches.append((score, {"path": rel, "name": d, "kind": "dir"}))
        if truncated:
            break
        for f in sorted(filenames):
            if not show_hidden and f.startswith("."):
                continue
            scanned += 1
            if scanned > MAX_SEARCH_FILES:
                truncated = True
                break
            rel = f"{rel_dir}/{f}" if rel_dir else f
            if needle in rel.lower():
                score = 0 if f.lower().startswith(needle) else (1 if needle in f.lower() else 2)
                matches.append((score, {"path": rel, "name": f, "kind": "file"}))
        if truncated:
            break

    matches.sort(key=lambda pair: (pair[0], len(pair[1]["path"]), pair[1]["path"].lower()))
    return {
        "query": query.strip(),
        "results": [item for _, item in matches[:limit]],
        "total_matched": len(matches),
        "truncated": truncated or len(matches) > limit,
    }


def _detect_language(filename: str) -> str:
    lower = filename.lower()
    if lower in _NAME_LANGUAGE:
        return _NAME_LANGUAGE[lower]
    ext = Path(lower).suffix
    return _EXT_LANGUAGE.get(ext, "")


def _classify_file(filename: str, raw: bytes) -> tuple[str, Optional[str]]:
    """根据扩展名与字节内容判定预览类型,可解码时返回文本内容。"""
    ext = Path(filename.lower()).suffix
    if ext == ".svg":
        try:
            return "svg", raw.decode("utf-8")
        except UnicodeDecodeError:
            return "image", None
    if ext in _IMAGE_EXTS:
        return "image", None
    if ext in _AUDIO_EXTS:
        return "audio", None
    if ext in _VIDEO_EXTS:
        return "video", None
    if ext == ".pdf":
        return "pdf", None

    # 二进制探测:前 8KB 含 NUL 字节视为二进制
    if b"\x00" in raw[:8192]:
        return "binary", None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return "binary", None

    if ext in _MARKDOWN_EXTS:
        return "markdown", text
    if ext in _HTML_EXTS:
        return "html", text
    return "text", text


def _read_git_blob(repo: DiscoveredGitRepo, revision: str, repo_rel_path: str) -> bytes:
    rev = _validate_ref_arg(revision, "提交版本")
    rel = _normalize_rel_path(repo_rel_path, allow_empty=False)
    proc = _run_git(repo.toplevel, ["show", f"{rev}:{rel}"], text=False)
    if proc.returncode != 0:
        raise RepoBrowserError(f"在版本 {rev} 中找不到文件: {rel}", 404)
    return proc.stdout


def read_repo_file(resource_path: str, rel_path: str, *,
                   worktree: str = "",
                   revision: str = "",
                   git_repo: str = "",
                   full: bool = False) -> dict[str, Any]:
    """读取代码仓文件供前端预览(支持当前工作区文件或指定 Git 提交版本)。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    norm_path = _normalize_rel_path(rel_path, allow_empty=False)
    cap = MAX_FULL_PREVIEW_BYTES if full else MAX_PREVIEW_BYTES

    if revision:
        if git_repo:
            repo = _select_git_repo(browse_root, git_repo)
        else:
            repos = discover_git_repos(browse_root)
            repo = _find_owning_git_repo(norm_path, repos) or _select_git_repo(browse_root, "")
        repo_rel = _repo_rel_from_display(repo, norm_path) if (repo.rel_path or repo.enclosing) else norm_path
        raw_all = _read_git_blob(repo, revision, repo_rel)
        total_size = len(raw_all)
        truncated = total_size > cap
        raw = raw_all[:cap]
        mtime = 0.0
        name = PurePosixPath(norm_path).name
        kind, text = _classify_file(name, raw)
        if truncated and text is not None:
            # 截断可能落在多字节字符边缘,重新宽容解码
            text = raw.decode("utf-8", errors="ignore")
        return {
            "path": norm_path,
            "name": name,
            "kind": kind,
            "language": _detect_language(name),
            "size": total_size,
            "mtime": mtime,
            "lines": text.count("\n") + 1 if text else 0,
            "content": text,
            "truncated": truncated,
            "encoding": "utf-8" if text is not None else "",
            "revision": revision,
            "git_repo": repo.rel_path,
            "git_status": None,
        }

    try:
        target = _safe_resolve_inside(browse_root, norm_path, must_exist=True)
    except RepoBrowserError as exc:
        if exc.status_code == 404:
            branch = _current_branch_hint(browse_root, norm_path)
            if branch:
                raise RepoBrowserError(
                    f"当前工作区（分支 {branch}）中找不到路径: {norm_path}；"
                    "若该文件位于其他分支或提交，可指定 ?rev=<分支或提交> 预览",
                    404,
                ) from exc
        raise
    if not target.is_file():
        raise RepoBrowserError(f"不是文件: {norm_path}", 400)
    st_stat = target.stat()
    total_size = st_stat.st_size
    truncated = total_size > cap
    with target.open("rb") as fh:
        raw = fh.read(cap)

    name = target.name
    kind, text = _classify_file(name, raw)
    if truncated and text is None and kind == "binary":
        # 如果是大文本文件在 cap 边界截断了 UTF-8 多字节字符,不误判成二进制
        if b"\x00" not in raw[:8192]:
            try:
                text = raw[:-4].decode("utf-8") if len(raw) > 4 else raw.decode("utf-8", errors="ignore")
                ext = Path(name.lower()).suffix
                kind = "markdown" if ext in _MARKDOWN_EXTS else ("html" if ext in _HTML_EXTS else "text")
            except UnicodeDecodeError:
                pass

    # 查该文件所属 git 仓与未提交状态
    repos = discover_git_repos(browse_root)
    owning = _find_owning_git_repo(norm_path, repos)
    file_git_status = None
    if owning is not None:
        try:
            st_info = get_git_status(owning)
            entry = st_info["by_path"].get(norm_path)
            if entry:
                file_git_status = {
                    "status": entry["status"],
                    "staged": entry["index_status"],
                    "unstaged": entry["worktree_status"],
                    "untracked": entry["untracked"],
                    "conflicted": entry["conflicted"],
                    "repo_path": entry["repo_path"],
                    "orig_path": entry["orig_path"],
                    "has_diff": True,
                }
        except RepoBrowserError:
            pass

    return {
        "path": norm_path,
        "name": name,
        "kind": kind,
        "language": _detect_language(name),
        "size": total_size,
        "mtime": st_stat.st_mtime,
        "lines": text.count("\n") + 1 if text else 0,
        "content": text,
        "truncated": truncated,
        "encoding": "utf-8" if text is not None else "",
        "revision": "",
        "git_repo": owning.rel_path if owning is not None else None,
        "git_status": file_git_status,
    }


def read_repo_raw_bytes(resource_path: str, rel_path: str, *,
                        worktree: str = "",
                        revision: str = "",
                        git_repo: str = "") -> tuple[bytes, str, str]:
    """读取原文件字节用于下载或图片/HTML 内联预览,返回 (bytes, filename, media_type)。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    norm_path = _normalize_rel_path(rel_path, allow_empty=False)
    if revision:
        if git_repo:
            repo = _select_git_repo(browse_root, git_repo)
        else:
            repos = discover_git_repos(browse_root)
            repo = _find_owning_git_repo(norm_path, repos) or _select_git_repo(browse_root, "")
        repo_rel = _repo_rel_from_display(repo, norm_path) if (repo.rel_path or repo.enclosing) else norm_path
        data = _read_git_blob(repo, revision, repo_rel)
        filename = PurePosixPath(norm_path).name
    else:
        target = _safe_resolve_inside(browse_root, norm_path, must_exist=True)
        if not target.is_file():
            raise RepoBrowserError(f"不是文件: {norm_path}", 400)
        if target.stat().st_size > 100 * 1024 * 1024:
            raise RepoBrowserError("文件超过 100 MB,请直接在本地文件系统打开", 413)
        data = target.read_bytes()
        filename = target.name
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return data, filename, media_type


def parse_unified_diff(diff_text: str) -> dict[str, Any]:
    """解析标准 git unified diff 为结构化 hunk 列表与增删统计。"""
    hunks: list[dict[str, Any]] = []
    current_hunk: Optional[dict[str, Any]] = None
    old_no = 0
    new_no = 0
    additions = 0
    deletions = 0
    is_binary = False

    for line in diff_text.splitlines():
        if line.startswith("Binary files ") or line == "GIT binary patch":
            is_binary = True
            continue
        hunk_match = _HUNK_RE.match(line)
        if hunk_match:
            old_no = int(hunk_match.group(1))
            new_no = int(hunk_match.group(3))
            current_hunk = {
                "header": line,
                "old_start": old_no,
                "new_start": new_no,
                "lines": [],
            }
            hunks.append(current_hunk)
            continue
        if current_hunk is None:
            continue
        if line.startswith("+"):
            additions += 1
            current_hunk["lines"].append({
                "kind": "add", "old_no": None, "new_no": new_no, "text": line[1:],
            })
            new_no += 1
        elif line.startswith("-"):
            deletions += 1
            current_hunk["lines"].append({
                "kind": "del", "old_no": old_no, "new_no": None, "text": line[1:],
            })
            old_no += 1
        elif line.startswith(" "):
            current_hunk["lines"].append({
                "kind": "context", "old_no": old_no, "new_no": new_no, "text": line[1:],
            })
            old_no += 1
            new_no += 1
        elif line.startswith("\\"):
            current_hunk["lines"].append({
                "kind": "meta", "old_no": None, "new_no": None, "text": line,
            })

    return {
        "is_binary": is_binary,
        "additions": additions,
        "deletions": deletions,
        "hunks": hunks,
    }


def _repo_rel_from_display(repo: DiscoveredGitRepo, path: str) -> str:
    """将相对 browse_root 的路径转为相对 git toplevel 的路径。"""
    norm = _normalize_rel_path(path, allow_empty=False)
    if repo.rel_path:
        prefix = repo.rel_path + "/"
        if norm.startswith(prefix):
            local = norm[len(prefix):]
        else:
            local = norm
    else:
        local = norm
    if repo.enclosing and repo.enclosing_prefix:
        if not local.startswith(repo.enclosing_prefix + "/"):
            return f"{repo.enclosing_prefix}/{local}"
    return local


def get_git_diff(resource_path: str, file_path: str, *,
                 git_repo: str = "",
                 worktree: str = "",
                 staged: bool = False,
                 untracked: bool = False,
                 commit: str = "",
                 orig_path: str = "") -> dict[str, Any]:
    """获取工作区(暂存/未暂存/未跟踪)或指定提交中单个文件的结构化差异。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    repo = _select_git_repo(browse_root, git_repo)

    if commit:
        sha = _validate_ref_arg(commit, "提交哈希")
        repo_rel = _normalize_rel_path(file_path, allow_empty=False)
        path_args = [repo_rel]
        if orig_path:
            norm_orig = _normalize_rel_path(orig_path, allow_empty=False)
            if norm_orig != repo_rel:
                path_args = [norm_orig, repo_rel]
        proc = _run_git(
            repo.toplevel,
            ["show", "--format=", "--first-parent", "-m", "-p", "-M", sha, "--", *path_args],
        )
        if proc.returncode != 0:
            raise RepoBrowserError(f"读取提交差异失败: {proc.stderr.strip()}", 400)
        raw_diff = proc.stdout
    elif untracked:
        norm_path = _normalize_rel_path(file_path, allow_empty=False)
        target = _safe_resolve_inside(browse_root, norm_path, must_exist=True)
        if not target.is_file():
            raise RepoBrowserError(f"不是文件: {norm_path}", 400)
        raw_bytes = target.read_bytes()
        truncated = len(raw_bytes) > MAX_DIFF_BYTES
        sample = raw_bytes[:MAX_DIFF_BYTES]
        if b"\x00" in sample[:8192]:
            return {
                "path": norm_path,
                "orig_path": "",
                "staged": False,
                "untracked": True,
                "commit": "",
                "is_binary": True,
                "truncated": truncated,
                "additions": 0,
                "deletions": 0,
                "hunks": [],
            }
        text = sample.decode("utf-8", errors="replace")
        lines = text.splitlines()
        return {
            "path": norm_path,
            "orig_path": "",
            "staged": False,
            "untracked": True,
            "commit": "",
            "is_binary": False,
            "truncated": truncated,
            "additions": len(lines),
            "deletions": 0,
            "hunks": [{
                "header": f"@@ -0,0 +1,{len(lines)} @@ (未跟踪新文件)",
                "old_start": 0,
                "new_start": 1,
                "lines": [
                    {"kind": "add", "old_no": None, "new_no": idx + 1, "text": line}
                    for idx, line in enumerate(lines)
                ],
            }] if lines else [],
        }
    else:
        repo_rel = _repo_rel_from_display(repo, file_path)
        path_args = [repo_rel]
        if orig_path:
            norm_orig = _normalize_rel_path(orig_path, allow_empty=False)
            if norm_orig != repo_rel:
                path_args = [norm_orig, repo_rel]
        args = ["diff", "-M"]
        if staged:
            args.append("--cached")
        args.extend(["--", *path_args])
        proc = _run_git(repo.toplevel, args)
        if proc.returncode != 0:
            raise RepoBrowserError(f"读取文件差异失败: {proc.stderr.strip()}", 400)
        raw_diff = proc.stdout

    truncated = len(raw_diff.encode("utf-8", errors="replace")) > MAX_DIFF_BYTES
    if truncated:
        raw_diff = raw_diff[:MAX_DIFF_BYTES]
    parsed = parse_unified_diff(raw_diff)
    return {
        "path": file_path,
        "orig_path": orig_path,
        "staged": staged,
        "untracked": untracked,
        "commit": commit,
        "truncated": truncated,
        **parsed,
    }


def _parse_refs_decoration(raw_d: str, head_branch: str) -> list[dict[str, Any]]:
    """解析 ``git log --format=%D`` 的引用列表(HEAD/本地分支/远程分支/标签/stash)。"""
    refs: list[dict[str, Any]] = []
    if not raw_d.strip():
        return refs
    for token in raw_d.split(","):
        item = token.strip()
        if not item:
            continue
        if item.startswith("HEAD -> "):
            branch_name = item[len("HEAD -> "):].strip()
            refs.append({
                "kind": "head",
                "name": branch_name,
                "label": branch_name,
                "is_head": True,
            })
        elif item == "HEAD":
            refs.append({
                "kind": "head",
                "name": "HEAD",
                "label": "HEAD",
                "is_head": True,
            })
        elif item.startswith("tag: "):
            tag_name = item[len("tag: "):].strip()
            refs.append({
                "kind": "tag",
                "name": tag_name,
                "label": tag_name,
                "is_head": False,
            })
        elif item == "refs/stash":
            refs.append({
                "kind": "stash",
                "name": "stash",
                "label": "stash",
                "is_head": False,
            })
        elif " -> " in item:
            # 如 origin/HEAD -> origin/main,冗余的远程符号引用直接忽略
            continue
        elif "/" in item:
            # 区分远程分支(refs/remotes 已在 for-each-ref 已知,这里做启发式/后续精确覆盖)
            refs.append({
                "kind": "branch_or_remote",
                "name": item,
                "label": item,
                "is_head": item == head_branch,
            })
        else:
            refs.append({
                "kind": "local",
                "name": item,
                "label": item,
                "is_head": item == head_branch,
            })
    return refs


def _list_refs(repo: DiscoveredGitRepo) -> dict[str, Any]:
    proc = _run_git(
        repo.toplevel,
        [
            "for-each-ref",
            "--sort=-committerdate",
            "--format=%(refname)\t%(objectname)\t%(upstream:short)\t%(HEAD)",
            "refs/heads", "refs/remotes", "refs/tags",
        ],
    )
    local: list[dict[str, Any]] = []
    remote: list[dict[str, Any]] = []
    tags: list[dict[str, Any]] = []
    current = ""
    remote_names: set[str] = set()

    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            refname, obj, upstream, head_flag = parts[0], parts[1], parts[2], parts[3]
            if refname.startswith("refs/heads/"):
                name = refname[len("refs/heads/"):]
                is_head = head_flag.strip() == "*"
                if is_head:
                    current = name
                local.append({
                    "name": name,
                    "hash": obj,
                    "upstream": upstream,
                    "is_head": is_head,
                })
            elif refname.startswith("refs/remotes/"):
                name = refname[len("refs/remotes/"):]
                if name.endswith("/HEAD"):
                    continue
                remote_name, _, short = name.partition("/")
                remote_names.add(name)
                remote.append({
                    "name": name,
                    "remote": remote_name,
                    "short": short,
                    "hash": obj,
                })
            elif refname.startswith("refs/tags/"):
                name = refname[len("refs/tags/"):]
                tags.append({"name": name, "hash": obj})

    return {
        "current": current,
        "local": local,
        "remote": remote,
        "tags": tags,
        "_remote_set": remote_names,
    }


def _refine_refs(raw_refs: list[dict[str, Any]], remote_set: set[str]) -> list[dict[str, Any]]:
    refined: list[dict[str, Any]] = []
    for r in raw_refs:
        if r["kind"] == "branch_or_remote":
            if r["name"] in remote_set:
                remote_name, _, short = r["name"].partition("/")
                refined.append({
                    "kind": "remote",
                    "name": r["name"],
                    "remote": remote_name,
                    "short": short,
                    "label": r["name"],
                    "is_head": False,
                })
            else:
                refined.append({**r, "kind": "local"})
        else:
            refined.append(r)
    return refined


def get_git_log(resource_path: str, *,
                git_repo: str = "",
                worktree: str = "",
                branch: str = "",
                search: str = "",
                file_path: str = "",
                limit: int = 100,
                skip: int = 0) -> dict[str, Any]:
    """返回 Git Graph 提交记录列表(含分支、标签、父提交、工作区未提交摘要)。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    repo = _select_git_repo(browse_root, git_repo)
    limit = max(1, min(limit, 500))
    skip = max(0, skip)

    st = get_git_status(repo)
    refs_info = _list_refs(repo)
    remote_set: set[str] = refs_info.pop("_remote_set")
    head_branch = st["repo"]["branch"]

    if st["repo"]["unborn"]:
        return {
            "repo": st["repo"],
            "head": "",
            "head_branch": head_branch,
            "unborn": True,
            "uncommitted": st["counts"],
            "branches": refs_info,
            "commits": [],
            "has_more": False,
            "skip": skip,
            "limit": limit,
        }

    fmt = "%H%x1f%P%x1f%D%x1f%an%x1f%ae%x1f%at%x1f%cn%x1f%ct%x1f%s%x1e"
    base_args = ["log", "--date-order", f"--format={fmt}"]

    branch_clean = _validate_ref_arg(branch, "分支/引用") if branch else ""
    if branch_clean:
        base_args.append(branch_clean)
    else:
        base_args.append("--all")

    path_filter = _repo_rel_from_display(repo, file_path) if file_path else ""
    search_text = str(search or "").strip().lower()

    def parse_records(stdout: str) -> list[dict[str, Any]]:
        commits: list[dict[str, Any]] = []
        for rec in stdout.split("\x1e"):
            rec = rec.strip("\r\n")
            if not rec:
                continue
            fields = rec.split("\x1f")
            if len(fields) < 9:
                continue
            sha = fields[0].strip()
            parents = [p for p in fields[1].split() if p]
            raw_refs = _parse_refs_decoration(fields[2], head_branch)
            refs = _refine_refs(raw_refs, remote_set)
            commits.append({
                "hash": sha,
                "short_hash": sha[:7],
                "parents": parents,
                "refs": refs,
                "author_name": fields[3],
                "author_email": fields[4],
                "author_time": int(fields[5]) if fields[5].isdigit() else 0,
                "committer_name": fields[6],
                "committer_time": int(fields[7]) if fields[7].isdigit() else 0,
                "subject": fields[8],
            })
        return commits

    if search_text:
        # 联合搜索提交说明、作者、邮箱、分支/标签名与 SHA 前缀:先扫描最近 3000 条(极快)
        args = [*base_args, "-n", "3000"]
        if path_filter:
            args.extend(["--", path_filter])
        proc = _run_git(repo.toplevel, args)
        if proc.returncode != 0:
            raise RepoBrowserError(f"读取 Git 记录失败: {proc.stderr.strip()}", 400)
        all_commits = parse_records(proc.stdout)
        matched = [
            c for c in all_commits
            if (search_text in c["subject"].lower()
                or search_text in c["author_name"].lower()
                or search_text in c["author_email"].lower()
                or c["hash"].lower().startswith(search_text)
                or any(search_text in r["name"].lower() for r in c["refs"]))
        ]
        # 若近 3000 条未命中,再兜底查历史全文 grep 或精确 SHA
        if not matched:
            rev_proc = _run_git(repo.toplevel, ["rev-parse", "--verify", "--quiet", f"{search_text}^{{commit}}"])
            if rev_proc.returncode == 0 and rev_proc.stdout.strip():
                one = _run_git(repo.toplevel, ["log", "-1", f"--format={fmt}", rev_proc.stdout.strip()])
                if one.returncode == 0:
                    matched = parse_records(one.stdout)
            if not matched:
                grep_args = [*base_args, "--regexp-ignore-case", "--fixed-strings",
                             f"--grep={search_text}", "-n", str(skip + limit + 1)]
                if path_filter:
                    grep_args.extend(["--", path_filter])
                grep_proc = _run_git(repo.toplevel, grep_args)
                if grep_proc.returncode == 0:
                    matched = parse_records(grep_proc.stdout)
        page = matched[skip:skip + limit]
        has_more = len(matched) > skip + limit
    else:
        args = [*base_args, f"--skip={skip}", "-n", str(limit + 1)]
        if path_filter:
            args.extend(["--", path_filter])
        proc = _run_git(repo.toplevel, args)
        if proc.returncode != 0:
            raise RepoBrowserError(f"读取 Git 记录失败: {proc.stderr.strip()}", 400)
        parsed = parse_records(proc.stdout)
        has_more = len(parsed) > limit
        page = parsed[:limit]

    return {
        "repo": st["repo"],
        "head": st["repo"]["head"],
        "head_branch": head_branch,
        "unborn": False,
        "uncommitted": st["counts"],
        "branches": refs_info,
        "commits": page,
        "has_more": has_more,
        "skip": skip,
        "limit": limit,
    }


def _parse_commit_files(repo: DiscoveredGitRepo, sha: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """返回单次提交变更的文件列表(含重命名与增删行数统计),兼容根提交与合并提交。"""
    ns_proc = _run_git(
        repo.toplevel,
        ["diff-tree", "--root", "--no-commit-id", "-r", "-M", "-m", "--first-parent",
         "--name-status", "-z", sha],
    )
    if ns_proc.returncode != 0:
        return [], {"files": 0, "additions": 0, "deletions": 0}

    files: list[dict[str, Any]] = []
    by_path: dict[str, dict[str, Any]] = {}
    tokens = ns_proc.stdout.split("\x00")
    i = 0
    while i < len(tokens):
        code = tokens[i]
        i += 1
        if not code:
            continue
        status_char = code[0]
        if status_char in ("R", "C"):
            orig_path = tokens[i] if i < len(tokens) else ""
            new_path = tokens[i + 1] if i + 1 < len(tokens) else ""
            i += 2
            item = {
                "path": new_path,
                "orig_path": orig_path,
                "status": status_char,
                "additions": 0,
                "deletions": 0,
                "binary": False,
            }
        else:
            path = tokens[i] if i < len(tokens) else ""
            i += 1
            item = {
                "path": path,
                "orig_path": "",
                "status": status_char,
                "additions": 0,
                "deletions": 0,
                "binary": False,
            }
        if item["path"]:
            files.append(item)
            by_path[item["path"]] = item

    # 补充每个文件的增删行统计
    num_proc = _run_git(
        repo.toplevel,
        ["diff-tree", "--root", "--no-commit-id", "-r", "-M", "-m", "--first-parent",
         "--numstat", "-z", sha],
    )
    total_add = 0
    total_del = 0
    if num_proc.returncode == 0:
        ntokens = num_proc.stdout.split("\x00")
        j = 0
        while j < len(ntokens):
            tok = ntokens[j]
            j += 1
            if not tok:
                continue
            parts = tok.split("\t", 2)
            if len(parts) < 3:
                continue
            add_s, del_s, path_field = parts
            if path_field == "":
                # -z 下重命名条目格式为 "<add>\t<del>\t\0<orig>\0<new>\0"
                _orig = ntokens[j] if j < len(ntokens) else ""
                path_field = ntokens[j + 1] if j + 1 < len(ntokens) else ""
                j += 2
            target = by_path.get(path_field)
            if not target:
                continue
            if add_s == "-" or del_s == "-":
                target["binary"] = True
            else:
                a = int(add_s) if add_s.isdigit() else 0
                d = int(del_s) if del_s.isdigit() else 0
                target["additions"] = a
                target["deletions"] = d
                total_add += a
                total_del += d

    return files, {"files": len(files), "additions": total_add, "deletions": total_del}


def get_git_commit_detail(resource_path: str, sha: str, *,
                          git_repo: str = "",
                          worktree: str = "") -> dict[str, Any]:
    """获取单条提交的完整元数据、提交说明正文与变更文件清单。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    repo = _select_git_repo(browse_root, git_repo)
    clean_sha = _validate_ref_arg(sha, "提交哈希")
    if not clean_sha:
        raise RepoBrowserError("缺少提交哈希", 400)

    fmt = "%H%x1f%P%x1f%D%x1f%an%x1f%ae%x1f%at%x1f%cn%x1f%ce%x1f%ct%x1f%s%x1f%b"
    proc = _run_git(repo.toplevel, ["show", "-s", f"--format={fmt}", clean_sha])
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RepoBrowserError(f"找不到提交: {clean_sha}", 404)

    fields = proc.stdout.split("\x1f", 10)
    if len(fields) < 11:
        raise RepoBrowserError(f"解析提交信息失败: {clean_sha}", 500)

    refs_info = _list_refs(repo)
    remote_set: set[str] = refs_info.pop("_remote_set")
    full_sha = fields[0].strip()
    parents = [p for p in fields[1].split() if p]
    raw_refs = _parse_refs_decoration(fields[2], refs_info["current"])
    refs = _refine_refs(raw_refs, remote_set)
    files, stats = _parse_commit_files(repo, full_sha)

    return {
        "hash": full_sha,
        "short_hash": full_sha[:7],
        "parents": parents,
        "refs": refs,
        "author_name": fields[3],
        "author_email": fields[4],
        "author_time": int(fields[5]) if fields[5].isdigit() else 0,
        "committer_name": fields[6],
        "committer_email": fields[7],
        "committer_time": int(fields[8]) if fields[8].isdigit() else 0,
        "subject": fields[9],
        "body": fields[10].strip(),
        "stats": stats,
        "files": files,
    }


def _list_git_tree_at_revision(repo: DiscoveredGitRepo, revision: str,
                               repo_rel: str, *, display_dir: str = "",
                               show_hidden: bool = True) -> dict[str, Any]:
    """按指定 Git 分支/标签/提交列出目录内容(不依赖当前工作区检出)。"""
    rev = _validate_ref_arg(revision, "分支/提交")
    tree_spec = f"{rev}:{repo_rel}" if repo_rel else f"{rev}^{{tree}}"
    proc = _run_git(repo.toplevel, ["ls-tree", "-l", "-z", tree_spec])
    if proc.returncode != 0:
        raise RepoBrowserError(f"在版本 {rev} 中找不到目录: {display_dir or repo_rel or '.'}", 404)

    entries: list[dict[str, Any]] = []
    for raw_entry in proc.stdout.split("\x00"):
        if not raw_entry or "\t" not in raw_entry:
            continue
        meta, name = raw_entry.split("\t", 1)
        if not name or name == ".git":
            continue
        if not show_hidden and name.startswith("."):
            continue
        parts = meta.split()
        obj_type = parts[1] if len(parts) > 1 else "blob"
        size_str = parts[3] if len(parts) > 3 else "-"
        is_dir = obj_type in ("tree", "commit")
        child_rel = f"{display_dir}/{name}" if display_dir else name
        entries.append({
            "name": name,
            "path": child_rel,
            "kind": "dir" if is_dir else "file",
            "is_symlink": False,
            "symlink_target": "",
            "size": 0 if is_dir or not size_str.isdigit() else int(size_str),
            "mtime": 0.0,
            "ignored": False,
            "git_status": "",
            "staged_status": "",
            "unstaged_status": "",
            "dir_status": "",
            "git_repo": obj_type == "commit",
            "git_repo_info": None,
        })
    entries.sort(key=lambda e: (e["kind"] != "dir", e["name"].lower(), e["name"]))
    parent = str(PurePosixPath(display_dir).parent) if display_dir else None
    if parent == ".":
        parent = ""
    return {
        "path": display_dir,
        "parent": parent,
        "owning_git_repo": repo.rel_path,
        "entries": entries,
    }


def _current_branch_hint(browse_root: Path, norm_path: str) -> str:
    repos = discover_git_repos(browse_root)
    owning = _find_owning_git_repo(norm_path, repos)
    if owning is None:
        return ""
    proc = _run_git(owning.toplevel, ["branch", "--show-current"])
    branch = proc.stdout.strip() if proc.returncode == 0 else ""
    if not branch:
        head_proc = _run_git(owning.toplevel, ["rev-parse", "--short", "HEAD"])
        branch = f"HEAD@{head_proc.stdout.strip()}" if head_proc.returncode == 0 and head_proc.stdout.strip() else ""
    return branch


def inspect_repo_path(resource_path: str, rel_path: str = "", *,
                      show_hidden: bool = True,
                      worktree: str = "",
                      revision: str = "",
                      git_repo: str = "",
                      full: bool = False) -> dict[str, Any]:
    """探测代码仓内路径是目录还是文件并一次返回对应的预览载荷(支持工作区或指定 Git 版本)。"""
    browse_root, active_wt = resolve_browse_root(resource_path, worktree)
    norm_path = _normalize_rel_path(rel_path, allow_empty=True)

    if revision and revision.strip():
        rev = _validate_ref_arg(revision, "分支/提交")
        if git_repo:
            repo = _select_git_repo(browse_root, git_repo)
        else:
            repos = discover_git_repos(browse_root)
            repo = _find_owning_git_repo(norm_path, repos) or _select_git_repo(browse_root, "")
        if not norm_path or (repo.rel_path and norm_path == repo.rel_path):
            repo_rel = repo.enclosing_prefix if repo.enclosing else ""
            obj_type = "tree"
        else:
            repo_rel = _repo_rel_from_display(repo, norm_path) if (repo.rel_path or repo.enclosing) else norm_path
            cat = _run_git(repo.toplevel, ["cat-file", "-t", f"{rev}:{repo_rel}"])
            if cat.returncode != 0:
                raise RepoBrowserError(f"在分支/提交 {rev} 中找不到路径: {norm_path}", 404)
            obj_type = cat.stdout.strip()
        if obj_type == "tree":
            tree = _list_git_tree_at_revision(
                repo, rev, repo_rel, display_dir=norm_path, show_hidden=show_hidden)
            return {
                "kind": "dir",
                "browse_root": str(browse_root),
                "active_worktree": active_wt,
                "revision": rev,
                "git_repo": repo.rel_path,
                "tree": tree,
            }
        if obj_type == "blob":
            file_info = read_repo_file(
                resource_path, norm_path, worktree=worktree,
                revision=rev, git_repo=repo.rel_path, full=full)
            return {
                "kind": "file",
                "browse_root": str(browse_root),
                "active_worktree": active_wt,
                "revision": rev,
                "git_repo": repo.rel_path,
                "file": file_info,
            }
        raise RepoBrowserError(f"不支持预览该 Git 对象类型 ({obj_type}): {norm_path}", 400)

    try:
        target = _safe_resolve_inside(browse_root, norm_path, must_exist=True)
    except RepoBrowserError as exc:
        if exc.status_code == 404 and norm_path:
            branch = _current_branch_hint(browse_root, norm_path)
            if branch:
                raise RepoBrowserError(
                    f"当前工作区（分支 {branch}）中找不到路径: {norm_path}；"
                    "若该文件位于其他分支或提交，可指定 ?rev=<分支或提交> 预览",
                    404,
                ) from exc
        raise
    if target.is_dir():
        tree = list_directory_tree(
            resource_path, norm_path, show_hidden=show_hidden, worktree=worktree)
        return {
            "kind": "dir",
            "browse_root": str(browse_root),
            "active_worktree": active_wt,
            "revision": "",
            "tree": tree,
        }
    if target.is_file():
        file_info = read_repo_file(
            resource_path, norm_path, worktree=worktree, full=full)
        return {
            "kind": "file",
            "browse_root": str(browse_root),
            "active_worktree": active_wt,
            "revision": "",
            "file": file_info,
        }
    raise RepoBrowserError(f"不支持预览该路径类型: {norm_path or '.'}", 400)


def get_repo_git_status(resource_path: str, *,
                        git_repo: str = "",
                        worktree: str = "",
                        redact: Optional[Callable[[str], str]] = None) -> dict[str, Any]:
    """返回指定(或默认)Git 仓的完整状态分组清单(不含内部索引字典)。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    repo = _select_git_repo(browse_root, git_repo)
    result = get_git_status(repo, redact=redact)
    result.pop("by_path", None)
    return result


def get_repo_worktrees(resource_path: str, *,
                       worktree: str = "") -> dict[str, Any]:
    """列出当前浏览根及其子目录所有 Git 仓关联的 Worktree 分组。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    repos = discover_git_repos(browse_root)
    groups: list[dict[str, Any]] = []
    seen_common: set[str] = set()
    for repo in repos:
        key = repo.common_dir or str(repo.toplevel)
        if key in seen_common:
            continue
        seen_common.add(key)
        wts = list_repo_worktrees(repo, include_status=True)
        groups.append({
            "repo_rel_path": repo.rel_path,
            "repo_name": repo.abs_path.name,
            "worktrees": [
                {
                    **wt,
                    "is_browsing": wt["exists"] and Path(wt["path"]).resolve() == browse_root,
                }
                for wt in wts
            ],
        })
    return {"browse_root": str(browse_root), "groups": groups}


def _scrub_url_credentials(text: str) -> str:
    return _URL_USERINFO_RE.sub(r"\1***@", text)


def _fetch_lock(key: str) -> threading.Lock:
    with _FETCH_LOCKS_GUARD:
        lock = _FETCH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _FETCH_LOCKS[key] = lock
        return lock


def _parse_git_fetch_output(output: str) -> list[dict[str, str]]:
    """从 git fetch 输出中提取发生变化的远程引用条目。"""
    kind_by_flag = {
        "*": "new",
        "+": "forced",
        "-": "deleted",
        "t": "tag",
        "!": "rejected",
    }
    updates: list[dict[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or " -> " not in line:
            continue
        if line.startswith(("From ", "Fetching ", "error:", "fatal:", "warning:")):
            continue
        match = _FETCH_REF_LINE_RE.match(raw_line)
        if match:
            flag = match.group("flag") or ""
            summary = match.group("summary") or ""
            kind = kind_by_flag.get(flag, "updated")
            if flag == "=":
                continue
            updates.append({
                "kind": kind,
                "summary": summary,
                "remote_ref": match.group("remote_ref"),
                "local_ref": match.group("local_ref"),
                "line": line,
            })
        else:
            left, _, right = line.partition(" -> ")
            updates.append({
                "kind": "updated",
                "summary": left.strip(),
                "remote_ref": "",
                "local_ref": right.strip().split()[0] if right.strip() else "",
                "line": line,
            })
    return updates


def _resolve_target_git_repo(
    resource_path: str, *,
    git_repo: str = "",
    worktree: str = "",
    rel_path: str = "",
) -> tuple[Path, DiscoveredGitRepo]:
    """按 git_repo 或文件相对路径解析出要操作的目标本地 Git 仓。"""
    browse_root, _ = resolve_browse_root(resource_path, worktree)
    if git_repo:
        repo = _select_git_repo(browse_root, git_repo)
    elif rel_path:
        norm = _normalize_rel_path(rel_path, allow_empty=True)
        repos = discover_git_repos(browse_root)
        repo = _find_owning_git_repo(norm, repos) or _select_git_repo(browse_root, "")
    else:
        repo = _select_git_repo(browse_root, "")
    return browse_root, repo


def get_repo_git_remotes(resource_path: str, *,
                         git_repo: str = "",
                         worktree: str = "",
                         rel_path: str = "",
                         redact: Optional[Callable[[str], str]] = None) -> dict[str, Any]:
    """列出已绑定本地代码仓(或按路径归属的子仓)的全部远程仓库。"""
    _, repo = _resolve_target_git_repo(
        resource_path, git_repo=git_repo, worktree=worktree, rel_path=rel_path)
    remotes = _git_remotes(repo.toplevel, redact=redact)
    branch_counts = _remote_branch_counts(repo.toplevel)
    branch, upstream_remote = _current_upstream_remote(repo.toplevel)
    enriched = [
        {
            **item,
            "branch_count": branch_counts.get(item["name"], 0),
            "is_upstream": bool(upstream_remote and item["name"] == upstream_remote),
        }
        for item in remotes
    ]
    return {
        "git_repo": repo.rel_path,
        "repo_name": repo.abs_path.name,
        "branch": branch,
        "upstream_remote": upstream_remote,
        "remotes": enriched,
    }


def fetch_repo_git(resource_path: str, *,
                   git_repo: str = "",
                   worktree: str = "",
                   rel_path: str = "",
                   remote: str = "",
                   prune: bool = True,
                   extra_env: Optional[dict[str, str]] = None,
                   redact: Optional[Callable[[str], str]] = None) -> dict[str, Any]:
    """对已绑定本地代码仓执行只更新远程追踪引用的 ``git fetch``（不改动工作区和本地分支）。"""
    _, repo = _resolve_target_git_repo(
        resource_path, git_repo=git_repo, worktree=worktree, rel_path=rel_path)

    remotes = _git_remotes(repo.toplevel, redact=redact)
    if not remotes:
        raise RepoBrowserError("当前 Git 仓库未配置远程仓库，无法执行 git fetch", 400)
    remote_names = [item["name"] for item in remotes]
    target_remote = ""
    if remote and remote.strip():
        target_remote = _validate_ref_arg(remote, "远程仓库")
        if target_remote not in remote_names:
            raise RepoBrowserError(f"未找到远程仓库: {target_remote}", 404)

    args = ["fetch"]
    if prune:
        args.append("--prune")
    if target_remote:
        args.extend(["--", target_remote])
        fetched_remotes = [target_remote]
    else:
        args.append("--all")
        fetched_remotes = remote_names

    def clean(text: str) -> str:
        scrubbed = _scrub_url_credentials(text)
        return redact(scrubbed) if redact else scrubbed

    lock_key = repo.common_dir or str(repo.toplevel)
    lock = _fetch_lock(lock_key)
    if not lock.acquire(blocking=False):
        raise RepoBrowserError("该仓库正在执行 git fetch，请稍候", 409)
    started = time.monotonic()
    try:
        proc = _run_git(
            repo.toplevel, args,
            timeout=GIT_FETCH_TIMEOUT, extra_env=extra_env,
        )
    finally:
        lock.release()
    duration_ms = round((time.monotonic() - started) * 1000)

    combined = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
    cleaned_output = clean(combined)
    if proc.returncode != 0:
        err_lines = [
            line.strip() for line in cleaned_output.splitlines()
            if line.strip() and not line.strip().startswith("Fetching ")
        ]
        detail = "; ".join(err_lines[:4])[:400] or f"退出码 {proc.returncode}"
        raise RepoBrowserError(f"git fetch 失败: {detail}", 502)

    updated_refs = _parse_git_fetch_output(cleaned_output)
    return {
        "ok": True,
        "git_repo": repo.rel_path,
        "repo_name": repo.abs_path.name,
        "remotes": fetched_remotes,
        "updated_refs": updated_refs,
        "updated_count": len(updated_refs),
        "up_to_date": len(updated_refs) == 0,
        "duration_ms": duration_ms,
        "output": cleaned_output[:4000],
    }


def _resolve_git_path(base: Path, raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = base / path
    try:
        return path.resolve()
    except OSError:
        return path


def _inspect_git_dir_meta(target: Path) -> Optional[dict[str, Any]]:
    """探测目录所属 Git 仓元信息(toplevel、git_dir、common_dir、是否 linked worktree)。"""
    proc = _run_git(
        target,
        ["rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir",
         "--is-inside-work-tree"],
        timeout=5,
    )
    if proc.returncode != 0:
        return None
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if len(lines) < 4 or lines[3].lower() != "true":
        return None
    try:
        toplevel = Path(lines[0]).resolve()
    except OSError:
        return None
    git_dir = _resolve_git_path(target, lines[1])
    common_dir = _resolve_git_path(target, lines[2])
    is_worktree = git_dir != common_dir and git_dir.is_relative_to(common_dir)
    return {
        "toplevel": toplevel,
        "git_dir": git_dir,
        "common_dir": common_dir,
        "is_worktree": is_worktree,
    }


def _quick_git_branch(target: Path) -> tuple[str, str, bool]:
    """轻量读取当前分支与短提交号(不扫描工作区脏状态),供 Prompt 装配使用。"""
    proc = _run_git(target, ["symbolic-ref", "--short", "-q", "HEAD"], timeout=5)
    head_proc = _run_git(target, ["rev-parse", "--short", "HEAD"], timeout=5)
    head_short = head_proc.stdout.strip() if head_proc.returncode == 0 else ""
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip(), head_short, False
    return "", head_short, bool(head_short)


def _quick_git_status(target: Path) -> dict[str, Any]:
    """一次 git status --porcelain=v2 --branch 读取分支、短提交与未提交变更数。"""
    proc = _run_git(target, ["status", "--porcelain=v2", "--branch"], timeout=5)
    if proc.returncode != 0:
        branch, head_short, detached = _quick_git_branch(target)
        return {
            "branch": branch,
            "head_short": head_short,
            "detached": detached,
            "dirty": False,
            "changes_count": 0,
        }
    branch = ""
    head_short = ""
    detached = False
    changes_count = 0
    for line in proc.stdout.splitlines():
        if line.startswith("# branch.oid "):
            oid = line[len("# branch.oid "):].strip()
            if oid and oid != "(initial)":
                head_short = oid[:7]
        elif line.startswith("# branch.head "):
            head = line[len("# branch.head "):].strip()
            if head == "(detached)":
                detached = True
                branch = ""
            elif head:
                branch = head
        elif line and not line.startswith("# "):
            changes_count += 1
    return {
        "branch": branch,
        "head_short": head_short,
        "detached": detached,
        "dirty": changes_count > 0,
        "changes_count": changes_count,
    }


def _worktree_registered_in_repo(repo_toplevel: Path, wt_root: Path) -> bool:
    """确认 wt_root 真实登记在 repo_toplevel 的 git worktree 列表里(防止伪造 .git 文件)。"""
    stub = DiscoveredGitRepo(
        rel_path="", abs_path=repo_toplevel, toplevel=repo_toplevel)
    for wt in list_repo_worktrees(stub, include_status=False):
        if not wt["exists"] or wt["bare"]:
            continue
        try:
            if Path(wt["path"]).resolve() == wt_root:
                return True
        except OSError:
            continue
    return False


def match_project_workdir(
        project_repos: Sequence[Any],
        target_path: Path) -> Optional[dict[str, Any]]:
    """把本地目录匹配到所属的项目代码仓:

    1. 若目录位于某个项目 Git 仓的合法 linked worktree 内(无论该 worktree 在仓内
       ``.worktrees/`` 还是仓外兄弟目录),优先识别为该仓的 worktree;
    2. 否则若目录位于某个项目本地路径或其子目录内,返回该资源与相对路径;
    3. 均不匹配返回 None。
    """
    try:
        resolved = target_path.expanduser().resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_dir():
        return None

    git_meta = _inspect_git_dir_meta(resolved)
    # 1. 优先识别 linked git worktree,避免仓内 .worktrees/<name> 被当成主仓普通子目录
    if git_meta is not None and git_meta["is_worktree"]:
        wt_root: Path = git_meta["toplevel"]
        target_common = str(git_meta["common_dir"])
        for resource in project_repos:
            raw_path = (resource if isinstance(resource, str)
                        else (getattr(resource, "path", "") or ""))
            if not raw_path:
                continue
            res_id = (Path(raw_path).name or "repo" if isinstance(resource, str)
                      else (getattr(resource, "id", "") or Path(raw_path).name or "repo"))
            res_name = (res_id if isinstance(resource, str)
                        else (getattr(resource, "name", "") or res_id))
            res_root = Path(raw_path).expanduser()
            if not res_root.is_dir():
                continue
            try:
                res_root = res_root.resolve()
            except OSError:
                continue
            # 快速路径:资源根自身就是 git 仓
            if (res_root / ".git").exists():
                if _git_common_dir(res_root) == target_common:
                    if _worktree_registered_in_repo(res_root, wt_root):
                        rel = ("" if resolved == wt_root
                               else resolved.relative_to(wt_root).as_posix())
                        return {
                            "repo_id": res_id,
                            "repo_name": res_name,
                            "rel_path": rel,
                            "browse_worktree": str(wt_root),
                            "is_worktree": True,
                            "git_meta": git_meta,
                        }
                continue
            # 回退路径:资源目录本身不是 git 仓,但包含嵌套子 git 仓
            seen_common: set[str] = set()
            for repo in discover_git_repos(res_root):
                key = repo.common_dir or str(repo.toplevel)
                if key in seen_common:
                    continue
                seen_common.add(key)
                if repo.common_dir == target_common:
                    if _worktree_registered_in_repo(repo.toplevel, wt_root):
                        rel = ("" if resolved == wt_root
                               else resolved.relative_to(wt_root).as_posix())
                        return {
                            "repo_id": res_id,
                            "repo_name": res_name,
                            "rel_path": rel,
                            "browse_worktree": str(wt_root),
                            "is_worktree": True,
                            "git_meta": git_meta,
                        }

    # 2. 匹配项目代码仓路径或其子目录(多仓嵌套时选路径最长/最具体的那个)
    best: Optional[tuple[int, str, str, Path]] = None
    for resource in project_repos:
        raw_path = (resource if isinstance(resource, str)
                    else (getattr(resource, "path", "") or ""))
        if not raw_path:
            continue
        res_id = (Path(raw_path).name or "repo" if isinstance(resource, str)
                  else (getattr(resource, "id", "") or Path(raw_path).name or "repo"))
        res_name = (res_id if isinstance(resource, str)
                    else (getattr(resource, "name", "") or res_id))
        res_root = Path(raw_path).expanduser()
        if not res_root.is_dir():
            continue
        try:
            res_root = res_root.resolve()
        except OSError:
            continue
        if resolved.is_relative_to(res_root):
            depth = len(res_root.parts)
            if best is None or depth > best[0]:
                best = (depth, res_id, res_name, res_root)
    if best is not None:
        _, res_id, res_name, res_root = best
        rel = "" if resolved == res_root else resolved.relative_to(res_root).as_posix()
        return {
            "repo_id": res_id,
            "repo_name": res_name,
            "rel_path": rel,
            "browse_worktree": "",
            "is_worktree": bool(git_meta and git_meta["is_worktree"]),
            "git_meta": git_meta,
        }
    return None


def is_allowed_project_workdir(
        project_repos: Sequence[Any], target_path: Path) -> bool:
    """校验目录是否是项目代码仓、其子目录或其关联的合法 git worktree。"""
    return match_project_workdir(project_repos, target_path) is not None


def inspect_channel_workdir(
        path_str: str,
        project_repos: Sequence[Any],
        *,
        project_id: str = "",
        include_status: bool = True,
        is_primary: bool = False) -> dict[str, Any]:
    """只读探测一条频道已登记工作目录的存在性、Git/Worktree 状态与代码仓归属。"""
    raw = str(path_str or "").strip()
    candidate = Path(raw).expanduser()
    exists = bool(raw) and candidate.is_dir()
    name = candidate.name or raw
    if not exists:
        return {
            "path": raw,
            "name": name,
            "is_primary": is_primary,
            "exists": False,
            "is_git": False,
            "is_worktree": False,
            "worktree_root": "",
            "branch": "",
            "head_short": "",
            "detached": False,
            "dirty": False,
            "changes_count": 0,
            "repo_id": "",
            "repo_name": "",
            "rel_path": "",
            "browse_worktree": "",
            "resource_url": "",
        }
    resolved = candidate.resolve()
    matched = match_project_workdir(project_repos, resolved)
    git_meta = (matched["git_meta"] if matched is not None
                else _inspect_git_dir_meta(resolved))
    is_git = git_meta is not None
    is_worktree = bool(git_meta and git_meta["is_worktree"])
    worktree_root = str(git_meta["toplevel"]) if is_worktree and git_meta else ""
    if is_git:
        if include_status:
            status = _quick_git_status(resolved)
        else:
            branch, head_short, detached = _quick_git_branch(resolved)
            status = {
                "branch": branch,
                "head_short": head_short,
                "detached": detached,
                "dirty": False,
                "changes_count": 0,
            }
    else:
        status = {
            "branch": "",
            "head_short": "",
            "detached": False,
            "dirty": False,
            "changes_count": 0,
        }
    repo_id = matched["repo_id"] if matched else ""
    repo_name = matched["repo_name"] if matched else ""
    rel_path = matched["rel_path"] if matched else ""
    browse_wt = matched["browse_worktree"] if matched else ""
    url = ""
    if project_id and repo_id:
        try:
            url = repo_resource_url(
                project_id, repo_id, rel_path or None,
                worktree=browse_wt or None)
        except ValueError:
            url = ""
    return {
        "path": raw,
        "name": name,
        "is_primary": is_primary,
        "exists": True,
        "is_git": is_git,
        "is_worktree": is_worktree,
        "worktree_root": worktree_root,
        "branch": status["branch"],
        "head_short": status["head_short"],
        "detached": status["detached"],
        "dirty": status["dirty"],
        "changes_count": status["changes_count"],
        "repo_id": repo_id,
        "repo_name": repo_name,
        "rel_path": rel_path,
        "browse_worktree": browse_wt,
        "resource_url": url,
    }
