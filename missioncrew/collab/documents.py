"""项目版本文件库：普通目录作为工作树，独立 Git 仓库保存历史。"""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath

from ..core.config import global_dir, projects_dir
from .resource_urls import missioncrew_resource_url

_PROJECT_ID_RE = re.compile(r"[\w-]+")
_REVISION_RE = re.compile(r"[0-9a-fA-F]{7,40}")
_TASK_DOCS_ROOT_RE = re.compile(
    r"/?[^\s`\"'()<>\[\]]*?\.missioncrew/workspaces/"
    r"[^\s`\"'()<>\[\]]*?/\.missioncrew/documents"
)
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


@lru_cache(maxsize=512)
def _exact_root_re(root: str) -> re.Pattern[str]:
    return re.compile(re.escape(root) + r"(?=$|[/\s`\"'()<>\[\]])")


@lru_cache(maxsize=256)
def _workspace_docs_root_re(project_id: str) -> re.Pattern[str]:
    safe_project = re.escape(project_id)
    return re.compile(
        rf"/?[^\s`\"'()<>\[\]]*?\.missioncrew/agent-workspaces/"
        rf"{safe_project}/[^\s`\"'()<>\[\]]*?/\.missioncrew/documents"
    )


def _project_lock(project_id: str) -> threading.RLock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(project_id, threading.RLock())


def safe_relative_path(value: str) -> str:
    """校验 API/Prompt 中的文档引用，禁止绝对路径和目录逃逸。"""
    raw = value.replace("\\", "/").strip()
    path = PurePosixPath(raw)
    if (not raw or raw.endswith("/") or path.is_absolute()
            or any(part in ("", ".", "..") for part in path.parts)):
        raise ValueError("文档路径必须是文档库内的相对路径")
    if path.parts[0] == ".git" or "\x00" in raw:
        raise ValueError("文档路径不合法")
    return path.as_posix()


def safe_directory_path(value: str) -> str:
    """校验文档库内的相对目录路径，禁止空路径、绝对路径、.git 和目录逃逸。"""
    raw = value.replace("\\", "/").strip().rstrip("/")
    path = PurePosixPath(raw)
    if (not raw or path.is_absolute()
            or any(part in ("", ".", "..") for part in path.parts)):
        raise ValueError("目录路径必须是文档库内的相对路径")
    if path.parts[0] == ".git" or "\x00" in raw:
        raise ValueError("目录路径不合法")
    return path.as_posix()


def document_resource_url(project_id: str, relative: str | None = None) -> str:
    """返回不暴露平台数据目录的、可由 Web 打开的项目文档 URL。"""
    base = missioncrew_resource_url(project_id, "documents")
    if relative is None:
        return base
    rel = safe_relative_path(relative)
    return missioncrew_resource_url(project_id, "documents", *rel.split("/"))


def normalize_document_resource_urls(text: str, project_id: str,
                                     local_roots: list[str | Path]) -> str:
    """把 Agent 回复里的文档库真实目录替换成 MissionCrew 资源 URL。

    Runtime 仍需真实路径读写，但频道消息、动作消息和失败摘要不能把平台
    数据目录当成 Web 链接发布。workspace 符号链接使用单独模式兼容。
    """
    normalized = str(text)
    if not normalized or ("/" not in normalized and "\\" not in normalized):
        return normalized
    resource_root = document_resource_url(project_id)
    roots: set[str] = set()
    for value in local_roots:
        raw = str(value)
        if not raw:
            continue
        path = Path(raw).expanduser()
        raw_root = str(path).rstrip("/")
        if raw_root and raw_root in normalized:
            roots.add(raw_root)
        try:
            resolved_root = str(path.resolve()).rstrip("/")
        except OSError:
            resolved_root = ""
        if resolved_root and resolved_root in normalized:
            roots.add(resolved_root)
    for root in sorted(roots, key=len, reverse=True):
        normalized = _exact_root_re(root).sub(resource_root, normalized)

    # Agent 常回显 harness 中的 documents 符号链接，而不是它解析后的真实
    # 文档库目录。只替换链接根；后续相对路径原样保留为资源 URL 路径。
    if ".missioncrew/agent-workspaces/" in normalized:
        normalized = _workspace_docs_root_re(project_id).sub(
            resource_root, normalized)
    if ".missioncrew/workspaces/" in normalized:
        normalized = _TASK_DOCS_ROOT_RE.sub(resource_root, normalized)
    return normalized


class VersionedFileLibrary:
    """普通文件工作树 + 独立 bare Git 的共享版本存储。

    `root` 不包含 `.git`，因此交给任意 Runtime 时就是普通目录；Git 元数据
    保存在同级独立目录，Runtime 无法误改历史。
    """

    def __init__(self, project_id: str, directory_name: str,
                 history_name: str, label: str, *, root_dir: Path | None = None):
        if root_dir is None:
            if not _PROJECT_ID_RE.fullmatch(project_id):
                raise ValueError("项目 id 只能包含字母、数字、下划线、连字符")
            base_root = projects_dir() / project_id
            lock_key = project_id
        else:
            base_root = root_dir
            lock_key = f"root:{base_root.resolve()}"
        self.root = base_root / directory_name
        self.repo = base_root / history_name
        self.label = label
        self._lock = _project_lock(lock_key)
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            if not self.repo.exists():
                base_root.mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    ["git", "init", "--bare", "--quiet", str(self.repo)],
                    check=True, capture_output=True, text=True,
                )
                self.commit_changes(
                    "platform", f"Initialize {label} library", allow_empty=True)

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        cmd = ["git", f"--git-dir={self.repo}", f"--work-tree={self.root}", *args]
        with self._lock:
            return subprocess.run(cmd, check=check, capture_output=True, text=True)

    def _path(self, relative: str) -> tuple[str, Path]:
        rel = safe_relative_path(relative)
        candidate = self.root / rel
        root = self.root.resolve()
        resolved_parent = candidate.parent.resolve()
        if not resolved_parent.is_relative_to(root):
            raise ValueError("文档路径不能离开文档库")
        if candidate.is_symlink() or (candidate.exists() and not candidate.resolve().is_relative_to(root)):
            raise ValueError("文档路径不能通过符号链接离开文档库")
        return rel, candidate

    def list_files(self) -> list[dict]:
        """用 os.scandir 递归列举工作树普通文件，按路径段排序（避免 rglob 逐项构造 Path）。"""
        root_str = str(self.root)
        prefix_len = len(root_str) + 1
        files: list[dict] = []
        stack = [root_str]
        while stack:
            current = stack.pop()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if current == root_str and entry.name == ".git":
                                continue
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            stat = entry.stat(follow_symlinks=False)
                            rel = entry.path[prefix_len:]
                            if os.sep != "/":
                                rel = rel.replace(os.sep, "/")
                            files.append({
                                "path": rel,
                                "size": stat.st_size,
                                "modified_at": stat.st_mtime,
                            })
            except OSError:
                continue
        files.sort(key=lambda item: item["path"].split("/"))
        return files

    def read(self, relative: str, revision: str | None = None) -> str:
        rel, path = self._path(relative)
        if revision:
            if not _REVISION_RE.fullmatch(revision):
                raise ValueError("版本号不合法")
            proc = self._git("show", f"{revision}:{rel}", check=False)
            if proc.returncode:
                raise FileNotFoundError(f"版本 {revision} 中不存在{self.label} {rel}")
            return proc.stdout
        if not path.is_file() or path.is_symlink():
            raise FileNotFoundError(f"{self.label}不存在: {rel}")
        return path.read_text(encoding="utf-8")

    def read_bytes(self, relative: str, revision: str | None = None) -> bytes:
        """读取任意文档字节，供二进制下载和历史版本下载使用。"""
        with self._lock:
            rel, path = self._path(relative)
            if revision:
                if not _REVISION_RE.fullmatch(revision):
                    raise ValueError("版本号不合法")
                proc = subprocess.run(
                    ["git", f"--git-dir={self.repo}", f"--work-tree={self.root}",
                     "show", f"{revision}:{rel}"],
                    check=False, capture_output=True,
                )
                if proc.returncode:
                    raise FileNotFoundError(
                        f"版本 {revision} 中不存在{self.label} {rel}")
                return proc.stdout
            if not path.is_file() or path.is_symlink():
                raise FileNotFoundError(f"{self.label}不存在: {rel}")
            return path.read_bytes()

    def write(self, relative: str, content: str, actor: str = "human",
              message: str = "") -> str:
        with self._lock:
            rel, path = self._path(relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            return self.commit_changes(actor, message or f"Update {rel}")

    def write_bytes(self, relative: str, content: bytes, actor: str = "human",
                    message: str = "", overwrite: bool = False) -> str:
        """保存上传的原始字节并记录文档库版本。"""
        with self._lock:
            rel, path = self._path(relative)
            if path.exists() and not path.is_file():
                raise ValueError(f"{self.label}路径不是普通文件: {rel}")
            if path.is_file() and not overwrite:
                raise FileExistsError(f"{self.label}已存在: {rel}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            return self.commit_changes(actor, message or f"Upload {rel}")

    def _directory_path(self, directory: str) -> tuple[str, Path]:
        dir_rel = safe_directory_path(directory)
        root = self.root.resolve()
        current = self.root
        for part in PurePosixPath(dir_rel).parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("目录路径不能通过符号链接离开文档库")
        if not current.is_dir():
            raise FileNotFoundError(f"{self.label}目录不存在: {dir_rel}")
        if not current.resolve().is_relative_to(root):
            raise ValueError("目录路径不能离开文档库")
        return dir_rel, current

    def list_directory_files(self, directory: str) -> list[str]:
        """按字典序返回目录下全部普通文件的相对路径(跳过符号链接)。"""
        with self._lock:
            dir_rel, target = self._directory_path(directory)
            root = self.root.resolve()
            files: list[str] = []
            for current, _dirs, names in os.walk(target, followlinks=False):
                base = Path(current)
                for name in names:
                    entry = base / name
                    if entry.is_symlink() or not entry.is_file():
                        continue
                    if not entry.resolve().is_relative_to(root):
                        continue
                    files.append(entry.relative_to(self.root).as_posix())
            if not files:
                raise FileNotFoundError(f"{self.label}目录不存在或为空: {dir_rel}")
            return sorted(files)

    def zip_directory(self, directory: str, destination: Path) -> tuple[str, int]:
        """把目录下全部文件流式压缩进 destination，返回 (下载文件名, 文件数)。"""
        with self._lock:
            dir_rel, _ = self._directory_path(directory)
            files = self.list_directory_files(dir_rel)
            folder_name = PurePosixPath(dir_rel).name
            prefix = f"{dir_rel}/"
            with zipfile.ZipFile(
                    destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for rel in files:
                    full_path = self.root / rel
                    inner = rel.removeprefix(prefix)
                    arcname = f"{folder_name}/{inner}"
                    info = zipfile.ZipInfo.from_file(full_path, arcname)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    if info.date_time[0] < 1980:
                        info.date_time = (1980, 1, 1, 0, 0, 0)
                    with full_path.open("rb") as src, archive.open(info, "w") as dst:
                        shutil.copyfileobj(src, dst)
            return f"{folder_name}.zip", len(files)

    def delete(self, relative: str, actor: str = "human") -> str:
        with self._lock:
            rel, path = self._path(relative)
            if not path.is_file() or path.is_symlink():
                raise FileNotFoundError(f"{self.label}不存在: {rel}")
            path.unlink()
            return self.commit_changes(actor, f"Delete {rel}")

    def delete_directory(self, directory: str, actor: str = "human") -> tuple[list[str], str]:
        """删除目录下全部普通文件并清理空目录，生成单次 Git 提交。"""
        with self._lock:
            dir_rel, target = self._directory_path(directory)
            files = self.list_directory_files(dir_rel)
            for rel in files:
                (self.root / rel).unlink()
            for current, _dirs, _names in os.walk(target, topdown=False, followlinks=False):
                try:
                    Path(current).rmdir()
                except OSError:
                    pass
            # 顺带清理因删除而变空的祖先目录(不越过工作树根)
            parent = target.parent
            root = self.root.resolve()
            while parent.resolve() != root and parent.resolve().is_relative_to(root):
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
            revision = self.commit_changes(actor, f"Delete directory {dir_rel}")
            return files, revision

    def rename(self, source: str, target: str, actor: str = "human") -> str:
        """以独立 commit 重命名文件，让 ``git log --follow`` 稳定追踪旧路径。"""
        with self._lock:
            source_rel, source_path = self._path(source)
            target_rel, target_path = self._path(target)
            if not source_path.is_file() or source_path.is_symlink():
                raise FileNotFoundError(f"{self.label}不存在: {source_rel}")
            if target_path.exists():
                raise FileExistsError(f"{self.label}已存在: {target_rel}")
            target_path.parent.mkdir(parents=True, exist_ok=True)
            source_path.rename(target_path)
            return self.commit_changes(
                actor, f"Rename {source_rel} to {target_rel}")

    def restore(self, relative: str, revision: str, actor: str = "human") -> str:
        """把某文件恢复到历史版本(作为新版本写入,历史保持完整可追溯)。"""
        with self._lock:
            content = self.read_history_bytes(relative, revision)  # 兼容文本和二进制
            rel, path = self._path(relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            return self.commit_changes(actor, f"Restore {rel} to {revision[:10]}")

    def commit_changes(self, actor: str, message: str, allow_empty: bool = False) -> str:
        """把普通目录中的直接写入快照成一个版本；无变化时返回空字符串。"""
        with self._lock:
            self._git("add", "--all")
            if not allow_empty and self._git("diff", "--cached", "--quiet", check=False).returncode == 0:
                return ""
            clean_actor = " ".join(actor.split())[:80] or "platform"
            clean_message = " ".join(message.split())[:200] or f"Update project {self.label}"
            env = {
                **os.environ,
                "GIT_AUTHOR_NAME": clean_actor,
                "GIT_AUTHOR_EMAIL": "missioncrew@local",
                "GIT_COMMITTER_NAME": clean_actor,
                "GIT_COMMITTER_EMAIL": "missioncrew@local",
            }
            cmd = ["git", f"--git-dir={self.repo}", f"--work-tree={self.root}",
                   "commit", "--quiet", "--allow-empty", "-m", clean_message]
            subprocess.run(cmd, check=True, capture_output=True, text=True, env=env)
            return self._git("rev-parse", "HEAD").stdout.strip()

    def history(self, relative: str | None = None, limit: int = 100) -> list[dict]:
        args = ["log", f"--max-count={max(1, min(limit, 500))}",
                "--format=%H%x1f%at%x1f%an%x1f%s"]
        if relative:
            rel, _ = self._path(relative)
            # 记录每个 commit 当时的真实文件名，重命名后的历史版本仍可读取。
            args = ["-c", "core.quotepath=false", "log", "--follow",
                    f"--max-count={max(1, min(limit, 500))}",
                    "--format=%x1e%H%x1f%at%x1f%an%x1f%s", "--name-only", "--", rel]
        proc = self._git(*args, check=False)
        if proc.returncode:
            return []
        result = []
        if relative:
            for record in proc.stdout.split("\x1e"):
                lines = [line for line in record.splitlines() if line.strip()]
                if not lines:
                    continue
                parts = lines[0].split("\x1f", 3)
                if len(parts) != 4:
                    continue
                revision_path = next(
                    (path for path in reversed(lines[1:])
                     if self._git("cat-file", "-e", f"{parts[0]}:{path}",
                                  check=False).returncode == 0),
                    rel,
                )
                result.append({
                    "revision": parts[0], "created_at": float(parts[1]),
                    "actor": parts[2], "message": parts[3],
                    "path": revision_path,
                })
            return result
        for line in proc.stdout.splitlines():
            parts = line.split("\x1f", 3)
            if len(parts) == 4:
                result.append({
                    "revision": parts[0], "created_at": float(parts[1]),
                    "actor": parts[2], "message": parts[3],
                })
        return result

    def read_history_bytes(self, relative: str, revision: str) -> bytes:
        """按历史记录里的当时路径读取版本，兼容文件重命名。"""
        if not _REVISION_RE.fullmatch(revision):
            raise ValueError("版本号不合法")
        row = next((item for item in self.history(relative, 500)
                    if item["revision"] == revision), None)
        if row is None:
            raise FileNotFoundError(f"{self.label}版本不存在: {revision}")
        return self.read_bytes(row.get("path") or relative, revision)

    def read_history(self, relative: str, revision: str) -> str:
        return self.read_history_bytes(relative, revision).decode("utf-8")


class DocumentLibrary(VersionedFileLibrary):
    def __init__(self, project_id: str):
        super().__init__(project_id, "documents", "document-history.git", "文档")


class GuidelineLibrary(VersionedFileLibrary):
    def __init__(self, project_id: str):
        super().__init__(project_id, "guidelines", "guideline-history.git", "准则")


class GlobalGuidelineLibrary(VersionedFileLibrary):
    def __init__(self):
        super().__init__("", "guidelines", "guideline-history.git", "全局准则",
                         root_dir=global_dir())


def library_for(project_id: str) -> DocumentLibrary:
    return DocumentLibrary(project_id)


CHAT_UPLOAD_DIR = "upload"
# 附件文件名只保留可移植字符;路径分隔符与控制字符一律替换,防止越界写入
_UNSAFE_UPLOAD_NAME_RE = re.compile(r"[^\w.\-\u4e00-\u9fff]+")


def save_chat_upload(project_id: str, filename: str, content: bytes, *,
                     now: datetime | None = None) -> str:
    """把聊天输入框上传或粘贴的文件存进文档库,返回文档库内的相对路径。

    路径是 ``upload/<YYYY-MM>/<YYYYMMDD-HHMMSS>-<原文件名>``(服务器本地时间);同一秒
    出现同名文件时在扩展名前补 ``-1``、``-2``,不覆盖已有文档。每个附件是一个文档版本。
    """
    stamp = now or datetime.now()
    base = (_UNSAFE_UPLOAD_NAME_RE.sub("_", PurePosixPath(filename).name)
            .strip("._") or "file")
    stem, suffix = PurePosixPath(base).stem, PurePosixPath(base).suffix
    library = library_for(project_id)
    for counter in range(100):
        name = f"{stamp:%Y%m%d-%H%M%S}-{stem}{f'-{counter}' if counter else ''}{suffix}"
        relative = f"{CHAT_UPLOAD_DIR}/{stamp:%Y-%m}/{name}"
        try:
            library.write_bytes(relative, content, actor="human",
                                message=f"Upload chat attachment {relative}")
            return relative
        except FileExistsError:
            continue
    raise FileExistsError(f"附件重名过多: {base}")


def guideline_library_for(project_id: str) -> GuidelineLibrary:
    return GuidelineLibrary(project_id)


def global_guideline_library() -> GlobalGuidelineLibrary:
    return GlobalGuidelineLibrary()


def archive_library(project_id: str) -> str:
    """删除项目时归档文档、准则及历史，避免重建同名项目读到旧资料。"""
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise ValueError("项目 id 只能包含字母、数字、下划线、连字符")
    with _project_lock(project_id):
        source = projects_dir() / project_id
        if not source.exists():
            return ""
        archive_root = projects_dir() / ".archive"
        archive_root.mkdir(parents=True, exist_ok=True)
        target = archive_root / f"{project_id}-{int(time.time() * 1000)}"
        source.rename(target)
        return str(target)
