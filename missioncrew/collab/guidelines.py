"""准则 Markdown 的 Git 版本存储、项目/全局索引与 Runtime 快照同步。"""
from __future__ import annotations

import re
import threading
from typing import Optional

from .documents import (GlobalGuidelineLibrary, GuidelineLibrary,
                        VersionedFileLibrary, global_guideline_library,
                        guideline_library_for)
from .project_context import write_guideline_context
from ..core.models import GuidelineDocument, Project
from ..core.store import Store


_GUIDELINE_NAME_RE = re.compile(r"[\w-]+")
_GLOBAL_LOCK_KEY = "__global__"
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _project_lock(project_id: str) -> threading.RLock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(project_id, threading.RLock())


def _validate_name(name: str, label: str = "准则 name") -> str:
    value = str(name or "").strip()
    if not _GUIDELINE_NAME_RE.fullmatch(value):
        raise ValueError(f"{label} 只能包含字母、数字、下划线、连字符")
    return value


def _path(name: str) -> str:
    return f"{_validate_name(name)}.md"


def _read_current(library: VersionedFileLibrary, name: str) -> str | None:
    try:
        return library.read(_path(name))
    except FileNotFoundError:
        return None


def _index_library_guidelines(
        library: VersionedFileLibrary,
        enabled_by_name: dict[str, bool]) -> list[GuidelineDocument]:
    markdown_files = [item for item in library.list_files()
                      if item["path"].endswith(".md") and "/" not in item["path"]]
    indexed: list[GuidelineDocument] = []
    for item in markdown_files:
        markdown = library.read(item["path"])
        guideline = GuidelineDocument.from_markdown(markdown)
        expected_path = _path(guideline.name)
        if item["path"] != expected_path:
            raise ValueError(
                f"准则文件名 {item['path']} 与 frontmatter name {guideline.name} 不一致")
        guideline.enabled = enabled_by_name.get(guideline.name, True)
        indexed.append(guideline)
    return indexed


def sync_global_guideline_library(store: Store) -> GlobalGuidelineLibrary:
    """以全局准则 Git 工作树为 Markdown 事实源刷新 global_guidelines 索引。"""
    library = global_guideline_library()
    with _project_lock(_GLOBAL_LOCK_KEY):
        current = store.list_global_guidelines()
        enabled_by_name = {item.name: item.enabled for item in current}
        indexed = _index_library_guidelines(library, enabled_by_name)
        if ([item.to_dict() for item in indexed]
                != [item.to_dict() for item in current]):
            store.replace_global_guidelines(indexed)
            refresh_all_guideline_contexts(store)
    return library


def refresh_all_guideline_contexts(store: Store) -> None:
    """全局准则变化时刷新全部项目的准则上下文目录。"""
    for project in store.list_projects():
        write_guideline_context(project, store=store)


def sync_guideline_library(store: Store, project: Project) -> GuidelineLibrary:
    """迁移旧数据，之后以 Git 工作树为 Markdown 事实源刷新项目索引。"""
    library = guideline_library_for(project.id)
    with _project_lock(project.id):
        markdown_files = [item for item in library.list_files()
                          if item["path"].endswith(".md") and "/" not in item["path"]]
        if not markdown_files and project.guidelines:
            # 一次性迁移：旧项目只有 Project JSON，没有版本化准则文件。
            for guideline in project.guidelines:
                library.write(
                    _path(guideline.name), guideline.render_markdown(),
                    actor="platform",
                    message=f"Import existing guideline {guideline.name}",
                )
            return library

        enabled_by_name = {item.name: item.enabled for item in project.guidelines}
        indexed = _index_library_guidelines(library, enabled_by_name)
        if ([item.to_dict() for item in indexed]
                != [item.to_dict() for item in project.guidelines]):
            project.guidelines = indexed
            store.put_project(project)
            write_guideline_context(project, store=store)
    return library


def sync_all_guideline_libraries(store: Store) -> None:
    sync_global_guideline_library(store)
    for project in store.list_projects():
        sync_guideline_library(store, project)


def effective_guidelines(
        store: Store, project: Project, *, sync: bool = True
) -> list[tuple[GuidelineDocument, dict]]:
    """返回项目当前生效的全部准则(全局继承 + 项目覆盖/项目独有),按 name 排序。"""
    if sync:
        sync_global_guideline_library(store)
        sync_guideline_library(store, project)
    global_by_name = {g.name: g for g in store.list_global_guidelines()}
    project_by_name = {g.name: g for g in project.guidelines}
    states = store.list_inheritance_states(project_id=project.id, kind="guideline")
    result: list[tuple[GuidelineDocument, dict]] = []
    for name in sorted(set(global_by_name) | set(project_by_name)):
        if name in project_by_name:
            doc = project_by_name[name]
            has_global = name in global_by_name
            meta = {
                "scope": "project",
                "inherited": False,
                "overridden": has_global,
                "has_global": has_global,
                "global_enabled": global_by_name[name].enabled if has_global else None,
            }
            result.append((doc, meta))
        else:
            global_doc = global_by_name[name]
            state = states.get((project.id, "guideline", name))
            local_enabled = True if (state is None or state[0] is None) else state[0]
            effective_doc = GuidelineDocument(
                name=global_doc.name,
                description=global_doc.description,
                content=global_doc.content,
                enabled=bool(global_doc.enabled and local_enabled),
            )
            meta = {
                "scope": "global",
                "inherited": True,
                "overridden": False,
                "has_global": True,
                "global_enabled": global_doc.enabled,
            }
            result.append((effective_doc, meta))
    return result


def replace_guideline_library(project: Project, *, actor: str = "human") -> None:
    """兼容项目整对象 API：把显式传入的准则集合写回同一 Git 文件库。"""
    library = guideline_library_for(project.id)
    with _project_lock(project.id):
        desired = {_path(item.name): item.render_markdown()
                   for item in project.guidelines}
        existing = {item["path"] for item in library.list_files()
                    if item["path"].endswith(".md") and "/" not in item["path"]}
        for path in sorted(existing - set(desired)):
            library.delete(path, actor=actor)
        for path, markdown in desired.items():
            if _read_current(library, path.removesuffix(".md")) != markdown:
                library.write(
                    path, markdown, actor=actor,
                    message=f"Update guideline {path.removesuffix('.md')}",
                )


def save_guideline(store: Store, project: Project, markdown: str, *, enabled: bool,
                   actor: str, original_name: str = "", message: str = ""
                   ) -> tuple[GuidelineDocument, str]:
    """保存项目准则 Markdown；重命名和内容修改均使用共享 Git 文件库。"""
    guideline = GuidelineDocument.from_markdown(markdown, enabled)
    _validate_name(guideline.name)
    original_name = (_validate_name(original_name, "原准则 name")
                     if original_name else "")
    with _project_lock(project.id):
        current = store.get_project(project.id) or project
        library = sync_guideline_library(store, current)
        existing_names = {item.name for item in current.guidelines}
        if (original_name and original_name != guideline.name
                and guideline.name in existing_names):
            raise FileExistsError(f"准则已存在: {guideline.name}")

        source_name = original_name or guideline.name
        if source_name != guideline.name and _read_current(library, source_name) is not None:
            library.rename(
                _path(source_name), _path(guideline.name), actor=actor)

        rendered = guideline.render_markdown()
        revision = ""
        if _read_current(library, guideline.name) != rendered:
            revision = library.write(
                _path(guideline.name), rendered, actor=actor,
                message=(message or f"Update guideline {guideline.name}"),
            )
        if not revision:
            history = library.history(_path(guideline.name), 1)
            revision = history[0]["revision"] if history else ""

        replaced_names = {guideline.name, original_name} - {""}
        current.guidelines = [item for item in current.guidelines
                              if item.name not in replaced_names]
        current.guidelines.append(guideline)
        store.put_project(current)
        # 项目已创建覆盖版本,清掉残留的继承态启停记录
        store.clear_inheritance_state(
            project_id=current.id, kind="guideline", item_id=guideline.name)
        write_guideline_context(current, store=store)
        store.audit(
            actor, "guideline_saved",
            detail=(f"project={current.id} guideline={guideline.name} "
                    f"revision={revision[:10]}"),
        )
        return guideline, revision


def set_project_guideline_enabled(
        store: Store, project: Project, guideline_name: str, enabled: bool,
        *, actor: str = "human") -> tuple[GuidelineDocument, dict]:
    """切换项目内准则(含继承自全局的准则)的启停状态;对继承项不创建内容覆盖。"""
    name = _validate_name(guideline_name)
    with _project_lock(project.id):
        current = store.get_project(project.id) or project
        sync_guideline_library(store, current)
        own = next((item for item in current.guidelines if item.name == name), None)
        if own is not None:
            own.enabled = bool(enabled)
            store.put_project(current)
            write_guideline_context(current, store=store)
        else:
            sync_global_guideline_library(store)
            global_doc = store.get_global_guideline(name)
            if global_doc is None:
                raise FileNotFoundError("准则不存在")
            store.set_inheritance_state(
                current.id, "guideline", name, enabled=None if enabled else False)
            write_guideline_context(current, store=store)
        store.audit(
            actor, "guideline_enabled_changed",
            detail=f"project={current.id} guideline={name} enabled={str(bool(enabled)).lower()}",
        )
        found = next(
            (item for item in effective_guidelines(store, current, sync=False)
             if item[0].name == name), None)
        assert found is not None
        return found


def reset_project_guideline(
        store: Store, project: Project, guideline_name: str,
        *, actor: str = "human") -> tuple[GuidelineDocument, dict]:
    """放弃项目对同名全局准则的覆盖,恢复继承全局(覆盖版移入项目回收站)。"""
    from .recycle_bin import recycle_guideline
    name = _validate_name(guideline_name)
    sync_global_guideline_library(store)
    if store.get_global_guideline(name) is None:
        raise FileNotFoundError("不存在同名全局准则")
    with _project_lock(project.id):
        current = store.get_project(project.id) or project
        sync_guideline_library(store, current)
        if any(item.name == name for item in current.guidelines):
            recycle_guideline(store, current, name, actor=actor)
            current = store.get_project(project.id) or current
        store.clear_inheritance_state(
            project_id=current.id, kind="guideline", item_id=name)
        write_guideline_context(current, store=store)
        store.audit(
            actor, "guideline_reset_to_global",
            detail=f"project={current.id} guideline={name}",
        )
        found = next(
            (item for item in effective_guidelines(store, current, sync=False)
             if item[0].name == name), None)
        assert found is not None
        return found


def guideline_history(store: Store, project: Project, guideline_name: str,
                      limit: int = 100) -> list[dict]:
    name = _validate_name(guideline_name)
    sync_guideline_library(store, project)
    if any(item.name == name for item in project.guidelines):
        return guideline_library_for(project.id).history(_path(name), limit)
    sync_global_guideline_library(store)
    if store.get_global_guideline(name) is not None:
        return global_guideline_library().history(_path(name), limit)
    raise FileNotFoundError("准则不存在")


def read_guideline_version(store: Store, project: Project, guideline_name: str,
                           revision: str) -> dict:
    name = _validate_name(guideline_name)
    sync_guideline_library(store, project)
    current = next((item for item in project.guidelines if item.name == name), None)
    if current is not None:
        library: VersionedFileLibrary = guideline_library_for(project.id)
        enabled = current.enabled
    else:
        sync_global_guideline_library(store)
        global_doc = store.get_global_guideline(name)
        if global_doc is None:
            raise FileNotFoundError("准则不存在")
        library = global_guideline_library()
        state = store.get_inheritance_state(project.id, "guideline", name)
        local_enabled = True if state[0] is None else state[0]
        enabled = bool(global_doc.enabled and local_enabled)
    markdown = library.read_history(_path(name), revision)
    parsed = GuidelineDocument.from_markdown(markdown, enabled)
    row = next((item for item in library.history(_path(name), 500)
                if item["revision"] == revision), None)
    if row is None:
        raise FileNotFoundError(f"准则版本不存在: {revision}")
    return {**row, **parsed.to_dict()}


def restore_guideline(store: Store, project: Project, guideline_name: str,
                      revision: str, *, actor: str
                      ) -> tuple[GuidelineDocument, str]:
    sync_guideline_library(store, project)
    current = next((item for item in project.guidelines
                    if item.name == guideline_name), None)
    if current is None:
        sync_global_guideline_library(store)
        if store.get_global_guideline(guideline_name) is not None:
            raise PermissionError("该准则继承自全局，请到全局设置恢复历史版本，或先在本项目覆盖")
        raise FileNotFoundError("准则不存在")
    version = read_guideline_version(
        store, project, guideline_name, revision)
    return save_guideline(
        store, project, version["markdown"], enabled=current.enabled,
        actor=actor, original_name=guideline_name,
        message=f"Restore guideline {guideline_name} to {revision[:10]}",
    )


def delete_guideline(store: Store, project: Project, guideline_name: str,
                     *, actor: str) -> str:
    name = _validate_name(guideline_name)
    with _project_lock(project.id):
        current = store.get_project(project.id) or project
        if not any(item.name == name for item in current.guidelines):
            raise FileNotFoundError("准则不存在")
        library = sync_guideline_library(store, current)
        revision = library.delete(_path(name), actor=actor)
        current.guidelines = [item for item in current.guidelines if item.name != name]
        store.put_project(current)
        write_guideline_context(current, store=store)
        store.audit(
            actor, "guideline_deleted",
            detail=(f"project={project.id} guideline={name} "
                    f"revision={revision[:10]}"),
        )
        return revision


# ---- 全局准则 CRUD(所有项目继承) ----

def save_global_guideline(
        store: Store, markdown: str, *, enabled: bool = True,
        actor: str = "human", original_name: str = "", message: str = ""
) -> tuple[GuidelineDocument, str]:
    guideline = GuidelineDocument.from_markdown(markdown, enabled)
    _validate_name(guideline.name)
    original_name = (_validate_name(original_name, "原准则 name")
                     if original_name else "")
    with _project_lock(_GLOBAL_LOCK_KEY):
        library = sync_global_guideline_library(store)
        current = store.list_global_guidelines()
        existing_names = {item.name for item in current}
        if (original_name and original_name != guideline.name
                and guideline.name in existing_names):
            raise FileExistsError(f"全局准则已存在: {guideline.name}")

        source_name = original_name or guideline.name
        if source_name != guideline.name and _read_current(library, source_name) is not None:
            library.rename(_path(source_name), _path(guideline.name), actor=actor)

        rendered = guideline.render_markdown()
        revision = ""
        if _read_current(library, guideline.name) != rendered:
            revision = library.write(
                _path(guideline.name), rendered, actor=actor,
                message=(message or f"Update global guideline {guideline.name}"),
            )
        if not revision:
            history = library.history(_path(guideline.name), 1)
            revision = history[0]["revision"] if history else ""

        replaced = {guideline.name, original_name} - {""}
        next_items = [item for item in current if item.name not in replaced]
        next_items.append(guideline)
        store.replace_global_guidelines(next_items)
        refresh_all_guideline_contexts(store)
        store.audit(
            actor, "global_guideline_saved",
            detail=f"guideline={guideline.name} revision={revision[:10]}",
        )
        return guideline, revision


def set_global_guideline_enabled(
        store: Store, guideline_name: str, enabled: bool,
        *, actor: str = "human") -> GuidelineDocument:
    name = _validate_name(guideline_name)
    with _project_lock(_GLOBAL_LOCK_KEY):
        sync_global_guideline_library(store)
        doc = store.get_global_guideline(name)
        if doc is None:
            raise FileNotFoundError("全局准则不存在")
        doc.enabled = bool(enabled)
        store.put_global_guideline(doc)
        refresh_all_guideline_contexts(store)
        store.audit(
            actor, "global_guideline_enabled_changed",
            detail=f"guideline={name} enabled={str(doc.enabled).lower()}",
        )
        return doc


def global_guideline_history(store: Store, guideline_name: str,
                             limit: int = 100) -> list[dict]:
    name = _validate_name(guideline_name)
    library = sync_global_guideline_library(store)
    if store.get_global_guideline(name) is None:
        raise FileNotFoundError("全局准则不存在")
    return library.history(_path(name), limit)


def read_global_guideline_version(store: Store, guideline_name: str,
                                  revision: str) -> dict:
    name = _validate_name(guideline_name)
    library = sync_global_guideline_library(store)
    current = store.get_global_guideline(name)
    if current is None:
        raise FileNotFoundError("全局准则不存在")
    markdown = library.read_history(_path(name), revision)
    parsed = GuidelineDocument.from_markdown(markdown, current.enabled)
    row = next((item for item in library.history(_path(name), 500)
                if item["revision"] == revision), None)
    if row is None:
        raise FileNotFoundError(f"全局准则版本不存在: {revision}")
    return {**row, **parsed.to_dict()}


def restore_global_guideline(
        store: Store, guideline_name: str, revision: str,
        *, actor: str = "human") -> tuple[GuidelineDocument, str]:
    sync_global_guideline_library(store)
    current = store.get_global_guideline(guideline_name)
    if current is None:
        raise FileNotFoundError("全局准则不存在")
    version = read_global_guideline_version(store, guideline_name, revision)
    return save_global_guideline(
        store, version["markdown"], enabled=current.enabled,
        actor=actor, original_name=guideline_name,
        message=f"Restore global guideline {guideline_name} to {revision[:10]}",
    )


def delete_global_guideline(store: Store, guideline_name: str,
                            *, actor: str = "human") -> str:
    name = _validate_name(guideline_name)
    with _project_lock(_GLOBAL_LOCK_KEY):
        library = sync_global_guideline_library(store)
        if store.get_global_guideline(name) is None:
            raise FileNotFoundError("全局准则不存在")
        revision = library.delete(_path(name), actor=actor)
        store.delete_global_guideline(name)
        refresh_all_guideline_contexts(store)
        store.audit(
            actor, "global_guideline_deleted",
            detail=f"guideline={name} revision={revision[:10]}",
        )
        return revision
