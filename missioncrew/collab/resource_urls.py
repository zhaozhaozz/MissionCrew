"""MissionCrew 资源的稳定 Web URL。

这些 URL 是面向聊天消息和 Web 导航的公开标识，不对应平台数据目录。
Runtime 读写仍使用 ExecutionConfig 中显式授权的真实路径。
"""
from __future__ import annotations

import re
from urllib.parse import quote


_PROJECT_ID_RE = re.compile(r"[\w-]+")
RESOURCE_TYPES = frozenset({
    "documents", "channels", "tasks", "dashboards", "guidelines", "skills",
    "automations", "recycle-bin", "settings", "repos",
})
# 项目设置页里可以直达的分区(页面上对应 id 为 sec-proj-<分区> 的区块)
SETTINGS_SECTIONS = frozenset({"info", "notify", "res", "roles", "credentials"})


def missioncrew_project_url(project_id: str) -> str:
    """返回项目资源 URL 的公共前缀。"""
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise ValueError("项目 id 只能包含字母、数字、下划线、连字符")
    return f"/resources/{quote(project_id, safe='')}"


def missioncrew_resource_url(project_id: str, resource_type: str,
                             *segments: str) -> str:
    """用逐段编码的稳定标识构造 MissionCrew 资源 URL。"""
    if resource_type not in RESOURCE_TYPES:
        raise ValueError(f"未知 MissionCrew 资源类型: {resource_type}")
    base = f"{missioncrew_project_url(project_id)}/{resource_type}"
    clean_segments = []
    for segment in segments:
        value = str(segment).strip()
        if not value or value in (".", "..") or "/" in value or "\\" in value:
            raise ValueError("资源 URL 标识必须是非空的单一路径段")
        clean_segments.append(quote(value, safe=""))
    return "/".join((base, *clean_segments))


def _short_project_id(project_id: str, item_id: str) -> str:
    return str(item_id).removeprefix(f"{project_id}:")


def channel_resource_url(project_id: str, channel_id: str) -> str:
    return missioncrew_resource_url(
        project_id, "channels", _short_project_id(project_id, channel_id))


def task_resource_url(project_id: str, task_id: str) -> str:
    return missioncrew_resource_url(project_id, "tasks", task_id)


def dashboard_resource_url(project_id: str, board_id: str | None = None) -> str:
    """返回面板 URL；``tasks`` 是平台内置任务看板。"""
    if board_id is None:
        return missioncrew_resource_url(project_id, "dashboards")
    return missioncrew_resource_url(
        project_id, "dashboards", _short_project_id(project_id, board_id))


def automation_resource_url(project_id: str, automation_id: str) -> str:
    return missioncrew_resource_url(
        project_id, "automations", _short_project_id(project_id, automation_id))


def settings_resource_url(project_id: str, section: str | None = None) -> str:
    """返回项目设置页的 URL;给出分区时打开后直接滚到该分区(如 ``credentials``)。"""
    if section is None:
        return missioncrew_resource_url(project_id, "settings")
    if section not in SETTINGS_SECTIONS:
        raise ValueError(f"未知项目设置分区: {section}")
    return missioncrew_resource_url(project_id, "settings", section)


def guideline_resource_url(project_id: str, guideline_name: str) -> str:
    return missioncrew_resource_url(project_id, "guidelines", guideline_name)


def skill_resource_url(project_id: str, skill_id: str,
                       relative: str | None = None) -> str:
    segments = [skill_id]
    if relative:
        parts = relative.replace("\\", "/").split("/")
        if any(not part or part in (".", "..") for part in parts):
            raise ValueError("Skill 文件路径必须是 Skill 目录内的相对路径")
        segments.extend(parts)
    return missioncrew_resource_url(project_id, "skills", *segments)


def repo_resource_url(project_id: str, repo_id: str,
                      relative: str | None = None, *,
                      worktree: str | None = None,
                      rev: str | None = None,
                      line: int | None = None,
                      end_line: int | None = None) -> str:
    """构造本地代码仓及其文件/目录的公开 Web URL。"""
    segments = [repo_id]
    if relative:
        cleaned = relative.replace("\\", "/").strip("/")
        if cleaned:
            parts = cleaned.split("/")
            if any(not part or part in (".", "..") for part in parts):
                raise ValueError("代码仓路径必须是仓库内的相对路径")
            segments.extend(parts)
    url = missioncrew_resource_url(project_id, "repos", *segments)
    qs_parts = []
    if worktree:
        qs_parts.append(f"wt={quote(str(worktree).strip(), safe='')}")
    if rev:
        qs_parts.append(f"rev={quote(str(rev).strip(), safe='')}")
    if qs_parts:
        url += "?" + "&".join(qs_parts)
    if line is not None and line > 0:
        url += f"#L{int(line)}"
        if end_line is not None and end_line > line:
            url += f"-L{int(end_line)}"
    return url
