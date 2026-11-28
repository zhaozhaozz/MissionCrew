"""项目与全局准则、Skill 端点(继承-覆盖模式)。"""
from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException, Request

from ..collab.content_channels import rebind_content_channel
from ..collab.documents import global_guideline_library
from ..collab.guidelines import (_GUIDELINE_NAME_RE, delete_global_guideline,
                                 effective_guidelines, global_guideline_history,
                                 guideline_history, read_global_guideline_version,
                                 read_guideline_version, reset_project_guideline,
                                 restore_global_guideline, restore_guideline,
                                 save_global_guideline,
                                 save_guideline as save_guideline_document,
                                 set_global_guideline_enabled,
                                 set_project_guideline_enabled,
                                 sync_global_guideline_library,
                                 sync_guideline_library)
from ..collab.recycle_bin import recycle_guideline, recycle_skill
from ..collab.resource_urls import guideline_resource_url, skill_resource_url
from ..collab.skills import (delete_global_skill, effective_skills,
                             global_skill_history, global_skill_library_dir,
                             global_skill_library_info,
                             import_global_skill_folder, import_global_skill_zip,
                             import_skill_folder, import_skill_zip,
                             project_skill_library_dir, read_global_skill_version,
                             read_skill_file, read_skill_version,
                             reset_project_skill, restore_global_skill_version,
                             restore_skill_version, save_global_skill,
                             save_global_skill_markdown, save_project_skill,
                             save_project_skill_markdown, set_global_skill_enabled,
                             set_project_skill_enabled, skill_history,
                             skill_library_info, sync_global_skill_library,
                             sync_project_skill_library)
from ..collab.skill_versions import (global_skill_version_library,
                                     skill_version_library)
from ..core.models import ProjectSkill
from .context import MENTION_ID_RE, ApiContext
from .diffutil import (_NonTextDocumentError, _decode_pure_text,
                       build_diff_ops, build_text_diff)
from .schemas import (EnabledInput, GuidelineCompare, GuidelineInput,
                      GuidelineRestore, SkillCompare, SkillFolderImport,
                      SkillInput, SkillRestore)


def register(app: FastAPI, ctx: ApiContext) -> None:
    store = ctx.store

    def _compare_guideline_lib(library, guideline_name: str, body: GuidelineCompare) -> dict:
        path = f"{guideline_name}.md"
        try:
            before = _decode_pure_text(
                library.read_history(path, body.from_revision).encode("utf-8"))
            after = _decode_pure_text(
                library.read_history(path, body.to_revision).encode("utf-8"))
        except (UnicodeDecodeError, _NonTextDocumentError) as exc:
            raise HTTPException(415, "二进制或非 UTF-8 内容不能比较版本") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        label_a = f"{path}@{body.from_revision[:10]}"
        label_b = f"{path}@{body.to_revision[:10]}"
        return {
            "guideline": guideline_name,
            "from_revision": body.from_revision,
            "to_revision": body.to_revision,
            **build_text_diff(before, after, label_a, label_b),
            "ops": build_diff_ops(before, after),
        }

    def _compare_skill_versions(versions, skill_id: str, body: SkillCompare) -> dict:
        try:
            before = versions.comparison_text(skill_id, body.from_revision)
            after = versions.comparison_text(skill_id, body.to_revision)
            changes = versions.file_changes(
                skill_id, body.from_revision, body.to_revision)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        label_a = f"{skill_id}@{body.from_revision[:10]}"
        label_b = f"{skill_id}@{body.to_revision[:10]}"
        text_diff = build_text_diff(before, after, label_a, label_b)
        return {
            "skill_id": skill_id,
            "from_revision": body.from_revision,
            "to_revision": body.to_revision,
            "file_changes": changes,
            **text_diff,
            # 文件权限也是 Skill 包内容；仅 chmod 时文本 diff 为空，包仍不相同。
            "identical": not changes,
            "ops": build_diff_ops(before, after),
        }

    # ---- 项目准则(含全局继承与覆盖) ----

    @app.get("/api/projects/{project_id}/guidelines")
    def list_guidelines(project_id: str):
        project = ctx.must_project(project_id)
        return [{**g.to_dict(), **meta,
                 "resource_url": guideline_resource_url(project_id, g.name)}
                for g, meta in effective_guidelines(store, project)]

    @app.get("/api/projects/{project_id}/guidelines/{guideline_name}")
    def get_guideline(project_id: str, guideline_name: str):
        """单条准则全文(支持项目准则与继承的全局准则);总览只带元信息,编辑器按需拉取正文。"""
        project = ctx.must_project(project_id)
        for guideline, meta in effective_guidelines(store, project):
            if guideline.name == guideline_name:
                return {**guideline.to_dict(), **meta,
                        "resource_url": guideline_resource_url(
                            project_id, guideline.name)}
        raise HTTPException(404, "准则文档不存在")

    @app.post("/api/projects/{project_id}/guidelines")
    def save_guideline(project_id: str, body: GuidelineInput):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        try:
            guideline, revision = save_guideline_document(
                store, project, body.markdown, enabled=body.enabled, actor=actor,
                original_name=(body.original_name or "").strip())
        except FileExistsError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        rebind_content_channel(
            store, project, "guidelines", body.original_name or "",
            guideline.name, guideline.name)
        global_doc = store.get_global_guideline(guideline.name)
        has_global = global_doc is not None
        return {**guideline.to_dict(),
                "scope": "project", "inherited": False,
                "overridden": has_global, "has_global": has_global,
                "global_enabled": global_doc.enabled if has_global else None,
                "resource_url": guideline_resource_url(project_id, guideline.name),
                "revision": revision}

    @app.post("/api/projects/{project_id}/guidelines/{guideline_name}/enabled")
    def set_guideline_enabled(project_id: str, guideline_name: str,
                              body: EnabledInput):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        try:
            guideline, meta = set_project_guideline_enabled(
                store, project, guideline_name, body.enabled, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**guideline.to_dict(), **meta,
                "resource_url": guideline_resource_url(project_id, guideline.name)}

    @app.post("/api/projects/{project_id}/guidelines/{guideline_name}/reset")
    def reset_guideline_to_global(project_id: str, guideline_name: str,
                                  actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        try:
            guideline, meta = reset_project_guideline(
                store, project, guideline_name, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**guideline.to_dict(), **meta,
                "resource_url": guideline_resource_url(project_id, guideline.name)}

    @app.get("/api/projects/{project_id}/guidelines/{guideline_name}/history")
    def list_guideline_history(project_id: str, guideline_name: str,
                               limit: int = 100):
        project = ctx.must_project(project_id)
        try:
            return guideline_history(store, project, guideline_name, limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/projects/{project_id}/guidelines/{guideline_name}/history/{revision}")
    def get_guideline_history_version(project_id: str, guideline_name: str,
                                      revision: str):
        project = ctx.must_project(project_id)
        try:
            return read_guideline_version(
                store, project, guideline_name, revision)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/projects/{project_id}/guidelines/{guideline_name}/compare")
    def compare_guideline_versions(project_id: str, guideline_name: str,
                                   body: GuidelineCompare):
        """比较同一准则的两个历史版本，返回 unified diff 与行级操作。"""
        project = ctx.must_project(project_id)
        if not _GUIDELINE_NAME_RE.fullmatch(guideline_name):
            raise HTTPException(400, "准则 name 只能包含字母、数字、下划线、连字符")
        library = sync_guideline_library(store, project)
        if any(item.name == guideline_name for item in project.guidelines):
            return _compare_guideline_lib(library, guideline_name, body)
        global_lib = sync_global_guideline_library(store)
        if store.get_global_guideline(guideline_name) is not None:
            return _compare_guideline_lib(global_lib, guideline_name, body)
        raise HTTPException(404, "准则不存在")

    @app.post("/api/projects/{project_id}/guidelines/{guideline_name}/restore")
    def restore_guideline_version(project_id: str, guideline_name: str,
                                  body: GuidelineRestore):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        try:
            guideline, restored = restore_guideline(
                store, project, guideline_name, body.revision, actor=actor)
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except FileExistsError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        store.audit(
            actor, "guideline_restored",
            detail=(f"project={project_id} guideline={guideline.name} "
                    f"from={body.revision[:10]} revision={restored[:10]}"),
        )
        return {**guideline.to_dict(),
                "resource_url": guideline_resource_url(project_id, guideline.name),
                "revision": restored}

    @app.delete("/api/projects/{project_id}/guidelines/{guideline_name}")
    def delete_guideline(project_id: str, guideline_name: str,
                         actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        sync_guideline_library(store, project)
        if not any(item.name == guideline_name for item in project.guidelines):
            sync_global_guideline_library(store)
            if store.get_global_guideline(guideline_name) is not None:
                raise HTTPException(
                    409, "该准则继承自全局，不能在项目内删除；可在本项目停用，或到全局设置中删除")
        try:
            channel, stopped = ctx.prepare_content_channel_deletion(
                project_id, "guidelines", guideline_name)
            item = recycle_guideline(
                store, project, guideline_name, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        conversation = ctx.recycle_content_channel(
            project, channel, actor=actor, stopped_runtimes=stopped)
        return {"ok": True, "revision": item["revision"],
                "recycle_item": item, "conversation": conversation}

    # ---- 全局准则(所有项目继承) ----

    @app.get("/api/global/guidelines")
    def list_global_guidelines():
        sync_global_guideline_library(store)
        return [{**g.to_dict(), "scope": "global"}
                for g in store.list_global_guidelines()]

    @app.get("/api/global/guidelines/{guideline_name}")
    def get_global_guideline(guideline_name: str):
        sync_global_guideline_library(store)
        doc = store.get_global_guideline(guideline_name)
        if doc is None:
            raise HTTPException(404, "全局准则不存在")
        return {**doc.to_dict(), "scope": "global"}

    @app.post("/api/global/guidelines")
    def save_global_guideline_endpoint(body: GuidelineInput):
        try:
            guideline, revision = save_global_guideline(
                store, body.markdown, enabled=body.enabled, actor="human",
                original_name=(body.original_name or "").strip())
        except FileExistsError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {**guideline.to_dict(), "scope": "global", "revision": revision}

    @app.post("/api/global/guidelines/{guideline_name}/enabled")
    def set_global_guideline_enabled_endpoint(guideline_name: str,
                                              body: EnabledInput):
        try:
            guideline = set_global_guideline_enabled(
                store, guideline_name, body.enabled, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**guideline.to_dict(), "scope": "global"}

    @app.get("/api/global/guidelines/{guideline_name}/history")
    def list_global_guideline_history(guideline_name: str, limit: int = 100):
        try:
            return global_guideline_history(store, guideline_name, limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/global/guidelines/{guideline_name}/history/{revision}")
    def get_global_guideline_history_version(guideline_name: str, revision: str):
        try:
            return read_global_guideline_version(store, guideline_name, revision)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/global/guidelines/{guideline_name}/compare")
    def compare_global_guideline_versions(guideline_name: str,
                                          body: GuidelineCompare):
        if not _GUIDELINE_NAME_RE.fullmatch(guideline_name):
            raise HTTPException(400, "准则 name 只能包含字母、数字、下划线、连字符")
        library = sync_global_guideline_library(store)
        if store.get_global_guideline(guideline_name) is None:
            raise HTTPException(404, "全局准则不存在")
        return _compare_guideline_lib(library, guideline_name, body)

    @app.post("/api/global/guidelines/{guideline_name}/restore")
    def restore_global_guideline_version(guideline_name: str,
                                         body: GuidelineRestore):
        try:
            guideline, restored = restore_global_guideline(
                store, guideline_name, body.revision, actor="human")
        except FileExistsError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**guideline.to_dict(), "scope": "global", "revision": restored}

    @app.delete("/api/global/guidelines/{guideline_name}")
    def delete_global_guideline_endpoint(guideline_name: str):
        try:
            revision = delete_global_guideline(store, guideline_name, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"ok": True, "revision": revision}

    # ---- 项目 Skills(含全局继承与覆盖) ----

    @app.get("/api/projects/{project_id}/skills")
    def list_skills(project_id: str):
        project = ctx.must_project(project_id)
        return [{**s.__dict__, **meta,
                 "resource_url": skill_resource_url(project_id, s.id)}
                for s, _path, meta in effective_skills(store, project)]

    @app.get("/api/projects/{project_id}/skills/library")
    def get_skill_library(project_id: str):
        return skill_library_info(store, ctx.must_project(project_id))

    @app.post("/api/projects/{project_id}/skills")
    def save_skill(project_id: str, body: SkillInput):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        if not MENTION_ID_RE.fullmatch(body.id):
            raise HTTPException(400, "Skill id 只能包含字母、数字、下划线、连字符")
        try:
            if body.markdown is not None:
                saved, revision = save_project_skill_markdown(
                    store, project, body.id, body.markdown,
                    enabled=body.enabled, actor=actor)
            else:
                skill = ProjectSkill(**body.model_dump(exclude={"actor_role_id", "markdown"}))
                saved, revision = save_project_skill(store, project, skill, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        global_skill = store.get_global_skill(saved.id)
        has_global = global_skill is not None
        return {**saved.__dict__,
                "scope": "project", "inherited": False,
                "overridden": has_global, "has_global": has_global,
                "global_enabled": global_skill.enabled if has_global else None,
                "resource_url": skill_resource_url(project_id, saved.id),
                "revision": revision}

    @app.post("/api/projects/{project_id}/skills/{skill_id}/enabled")
    def set_skill_enabled(project_id: str, skill_id: str, body: EnabledInput):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        try:
            skill, meta = set_project_skill_enabled(
                store, project, skill_id, body.enabled, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**skill.__dict__, **meta,
                "resource_url": skill_resource_url(project_id, skill.id)}

    @app.post("/api/projects/{project_id}/skills/{skill_id}/reset")
    def reset_skill_to_global(project_id: str, skill_id: str,
                              actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        try:
            skill, meta = reset_project_skill(
                store, project, skill_id, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**skill.__dict__, **meta,
                "resource_url": skill_resource_url(project_id, skill.id)}

    @app.get("/api/projects/{project_id}/skills/{skill_id}/history")
    def list_skill_history(project_id: str, skill_id: str, limit: int = 100):
        project = ctx.must_project(project_id)
        try:
            return skill_history(store, project, skill_id, limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/projects/{project_id}/skills/{skill_id}/history/{revision}")
    def get_skill_history_version(project_id: str, skill_id: str,
                                  revision: str):
        project = ctx.must_project(project_id)
        try:
            info = read_skill_version(store, project, skill_id, revision)
            return {**info,
                    "resource_url": skill_resource_url(project_id, skill_id)}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/projects/{project_id}/skills/{skill_id}/compare")
    def compare_skill_versions(project_id: str, skill_id: str,
                               body: SkillCompare):
        project = ctx.must_project(project_id)
        try:
            skill_history(store, project, skill_id, 1)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        versions = (skill_version_library(project_id)
                    if any(s.id == skill_id for s in project.skills)
                    else global_skill_version_library())
        return _compare_skill_versions(versions, skill_id, body)

    @app.post("/api/projects/{project_id}/skills/{skill_id}/restore")
    def restore_skill_history_version(project_id: str, skill_id: str,
                                      body: SkillRestore):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        try:
            skill, revision = restore_skill_version(
                store, project, skill_id, body.revision, actor=actor)
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**skill.__dict__, "revision": revision,
                "resource_url": skill_resource_url(project_id, skill.id)}

    @app.get("/api/projects/{project_id}/skills/{skill_id}/file")
    def read_skill_file_endpoint(project_id: str, skill_id: str, path: str,
                                 revision: Optional[str] = None):
        project = ctx.must_project(project_id)
        if not MENTION_ID_RE.fullmatch(skill_id):
            raise HTTPException(400, "Skill id 不合法")
        own_dir = project_skill_library_dir(project.id) / skill_id
        is_project = own_dir.is_dir()
        directory = own_dir if is_project else global_skill_library_dir() / skill_id
        if not directory.is_dir():
            raise HTTPException(404, "Skill 不存在")
        try:
            if revision:
                versions = (skill_version_library(project.id)
                            if is_project else global_skill_version_library())
                content, truncated = versions.read_text(skill_id, path, revision)
            else:
                content, truncated = read_skill_file(directory, path)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        result = {
            "path": path, "content": content, "truncated": truncated,
            "resource_url": skill_resource_url(project_id, skill_id, path),
        }
        if revision:
            result["revision"] = revision
        return result

    @app.post("/api/projects/{project_id}/skills/import-folder")
    def import_skills_from_folder(project_id: str, body: SkillFolderImport):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        try:
            return import_skill_folder(
                store, project, body.path, overwrite=body.overwrite, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/projects/{project_id}/skills/import-zip")
    async def import_skills_from_zip(project_id: str, request: Request,
                                     overwrite: bool = False,
                                     actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        try:
            return import_skill_zip(
                store, project, await request.body(), overwrite=overwrite, actor=actor)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/projects/{project_id}/skills/rescan")
    def rescan_skill_library(project_id: str,
                             actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        return skill_library_info(
            store, project, history_actor=actor,
            history_message="Rescan project Skill library")

    @app.delete("/api/projects/{project_id}/skills/{skill_id}")
    def delete_skill(project_id: str, skill_id: str,
                     actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        if not MENTION_ID_RE.fullmatch(skill_id):
            raise HTTPException(400, "Skill id 不合法")
        if not any(item.id == skill_id for item in project.skills):
            sync_global_skill_library(store)
            if store.get_global_skill(skill_id) is not None:
                raise HTTPException(
                    409, "该 Skill 继承自全局，不能在项目内删除；可在本项目停用，或到全局设置中删除")
        try:
            channel, stopped = ctx.prepare_content_channel_deletion(
                project_id, "skills", skill_id)
            item = recycle_skill(store, project, skill_id, actor=actor)
        except FileNotFoundError as exc:
            raise HTTPException(404, "Skill 不存在") from exc
        conversation = ctx.recycle_content_channel(
            project, channel, actor=actor, stopped_runtimes=stopped)
        return {"ok": True, "recycle_item": item,
                "revision": item["revision"],
                "conversation": conversation}

    # ---- 全局 Skills(所有项目继承) ----

    @app.get("/api/global/skills")
    def list_global_skills():
        skills, _ = sync_global_skill_library(store)
        return [{**s.__dict__, "scope": "global"} for s in skills]

    @app.get("/api/global/skills/library")
    def get_global_skill_library():
        return global_skill_library_info(store)

    @app.post("/api/global/skills")
    def save_global_skill_endpoint(body: SkillInput):
        if not MENTION_ID_RE.fullmatch(body.id):
            raise HTTPException(400, "Skill id 只能包含字母、数字、下划线、连字符")
        try:
            if body.markdown is not None:
                saved, revision = save_global_skill_markdown(
                    store, body.id, body.markdown, enabled=body.enabled, actor="human")
            else:
                skill = ProjectSkill(**body.model_dump(exclude={"actor_role_id", "markdown"}))
                saved, revision = save_global_skill(store, skill, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {**saved.__dict__, "scope": "global", "revision": revision}

    @app.post("/api/global/skills/{skill_id}/enabled")
    def set_global_skill_enabled_endpoint(skill_id: str, body: EnabledInput):
        try:
            skill = set_global_skill_enabled(
                store, skill_id, body.enabled, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**skill.__dict__, "scope": "global"}

    @app.get("/api/global/skills/{skill_id}/history")
    def list_global_skill_history(skill_id: str, limit: int = 100):
        try:
            return global_skill_history(store, skill_id, limit)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/global/skills/{skill_id}/history/{revision}")
    def get_global_skill_history_version(skill_id: str, revision: str):
        try:
            return read_global_skill_version(store, skill_id, revision)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/global/skills/{skill_id}/compare")
    def compare_global_skill_versions(skill_id: str, body: SkillCompare):
        try:
            global_skill_history(store, skill_id, 1)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return _compare_skill_versions(global_skill_version_library(), skill_id, body)

    @app.post("/api/global/skills/{skill_id}/restore")
    def restore_global_skill_history_version(skill_id: str, body: SkillRestore):
        try:
            skill, revision = restore_global_skill_version(
                store, skill_id, body.revision, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {**skill.__dict__, "scope": "global", "revision": revision}

    @app.get("/api/global/skills/{skill_id}/file")
    def read_global_skill_file_endpoint(skill_id: str, path: str,
                                        revision: Optional[str] = None):
        if not MENTION_ID_RE.fullmatch(skill_id):
            raise HTTPException(400, "Skill id 不合法")
        directory = global_skill_library_dir() / skill_id
        if not directory.is_dir():
            raise HTTPException(404, "全局 Skill 不存在")
        try:
            if revision:
                content, truncated = global_skill_version_library().read_text(
                    skill_id, path, revision)
            else:
                content, truncated = read_skill_file(directory, path)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        result = {"path": path, "content": content, "truncated": truncated}
        if revision:
            result["revision"] = revision
        return result

    @app.post("/api/global/skills/import-folder")
    def import_global_skills_from_folder(body: SkillFolderImport):
        try:
            return import_global_skill_folder(
                store, body.path, overwrite=body.overwrite, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/global/skills/import-zip")
    async def import_global_skills_from_zip(request: Request,
                                            overwrite: bool = False):
        try:
            return import_global_skill_zip(
                store, await request.body(), overwrite=overwrite, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/global/skills/rescan")
    def rescan_global_skill_library():
        return global_skill_library_info(
            store, history_actor="human",
            history_message="Rescan global Skill library")

    @app.delete("/api/global/skills/{skill_id}")
    def delete_global_skill_endpoint(skill_id: str):
        try:
            revision = delete_global_skill(store, skill_id, actor="human")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"ok": True, "revision": revision}
