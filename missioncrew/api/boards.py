"""自定义面板端点:面板 CRUD 与卡片数据源实时解析。"""
from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, HTTPException, Query

from ..collab import board_sources
from ..collab.documents import library_for
from ..collab.recycle_bin import recycle_dashboard
from ..collab.resource_urls import dashboard_resource_url
from ..core.models import (BOARD_KINDS, BOARD_WIDGET_TYPES, LEGACY_STATUS_TEXT,
                           Board, BoardWidget)
from .context import MENTION_ID_RE, ApiContext
from .schemas import BoardInput, WidgetDataInput


def register(app: FastAPI, ctx: ApiContext) -> None:
    store = ctx.store

    @app.get("/api/projects/{project_id}/boards")
    def list_boards(project_id: str):
        ctx.must_project(project_id)
        return [{**board.to_dict(),
                 "resource_url": dashboard_resource_url(project_id, board.id)}
                for board in store.list_boards(project_id)]

    @app.get("/api/projects/{project_id}/board_sources")
    def list_board_sources(project_id: str):
        """任务看板可选数据源清单(内置 + 本项目自定义,创建/编辑对话框用)。"""
        ctx.must_project(project_id)
        return board_sources.describe_sources(store, project_id)

    @app.get("/api/projects/{project_id}/boards/{board_id}/data")
    def taskboard_data(project_id: str, board_id: str, scope: str = "active",
                       view_group_by: Optional[str] = None,
                       filter_query: str = "", search: str = "",
                       filter_label: list[str] = Query(default=[]),
                       missing_property: list[str] = Query(default=[])):
        """解析任务看板数据,可用临时视图参数独立筛选/分列,不修改保存的配置。"""
        ctx.must_project(project_id)
        full_id = ctx.namespaced_id(project_id, board_id, "面板")
        board = store.get_board(full_id)
        if board is None or board.project_id != project_id:
            raise HTTPException(404, "面板不存在")
        if board.kind != "taskboard":
            raise HTTPException(400, "该面板不是任务看板")
        try:
            return board_sources.resolve_board_data(
                store, project_id, board.source, board.filters,
                group_by=board.group_by, scope=scope,
                view_group_by=view_group_by, filter_query=filter_query,
                search=search, filter_labels=filter_label,
                missing_properties=missing_property)
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @app.get("/api/projects/{project_id}/builtin_board/data")
    def builtin_board_data(project_id: str, scope: str = "active",
                           view_group_by: Optional[str] = None,
                           filter_query: str = "", search: str = "",
                           filter_label: list[str] = Query(default=[]),
                           missing_property: list[str] = Query(default=[])):
        """内置任务看板:与自定义任务看板同一渲染协议,只差数据源固定为 built-in、
        四个状态筛选列锁定不可删,以及配置(自定义列/分列属性)存在项目对象上。"""
        project = ctx.must_project(project_id)
        pinned = board_sources.default_filters(
            board_sources.source_status_values(
                store, project_id, board_sources.BUILTIN_SOURCE_ID))
        # 自定义列中与锁定列同表达式的条目只标记该锁定列被排到的位置;
        # 未标记的锁定列按默认顺序排在最前。
        by_query = {item["query"].casefold(): item for item in pinned}
        placed = {item["query"].casefold() for item in project.task_board_filters}
        ordered = [(item, True) for item in pinned if item["query"].casefold() not in placed]
        for item in project.task_board_filters:
            hit = by_query.get(item["query"].casefold())
            ordered.append((hit, True) if hit else (item, False))
        try:
            data = board_sources.resolve_board_data(
                store, project_id, board_sources.BUILTIN_SOURCE_ID,
                [item for item, _ in ordered], group_by=project.task_board_group_by,
                scope=scope, view_group_by=view_group_by,
                filter_query=filter_query, search=search,
                filter_labels=filter_label, missing_properties=missing_property)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if not data["group_by"]:   # 分组模式下列是属性取值,没有锁定概念
            for column, (_, locked) in zip(data["columns"], ordered):
                column["locked"] = locked
        # 筛选配置带 locked 标记回传:锁定的状态列不可删,自定义列可增删,两者都可排序
        data["filters"] = [{**item, "locked": locked} for item, locked in ordered]
        return data

    def _resolve_widget_source(project_id: str, source: dict):
        """解析卡片数据源:卡片是通用展示原语,领域数据从平台实时取。"""
        kind = source.get("from")
        if kind == "tasks":
            # 与任务看板同口径:只取一个数据源(缺省内置源)的任务
            try:
                source_id = board_sources.require_source(
                    store, project_id, source.get("source"))
            except ValueError as exc:
                return {"error": str(exc)}
            # 状态按文本比较(不区分大小写);旧枚举(open/in_progress…)映射成状态文本
            want_status = {LEGACY_STATUS_TEXT.get(str(s).lower(), str(s)).lower()
                           for s in source.get("status") or []}
            want_labels = source.get("labels") or []
            want_channels = source.get("channel_ids") or []
            rows = []
            for t in store.list_tasks(project_id, source_id=source_id):
                if t.archived and not source.get("include_archived", False):
                    continue
                if want_status and t.status.lower() not in want_status:
                    continue
                if want_channels and not set(t.channel_ids) & set(want_channels):
                    continue
                if want_labels and not set(t.labels) & set(want_labels):
                    continue
                rows.append({"id": t.id, "标题": t.title, "状态": t.status,
                             "简介": t.summary,
                             "频道": ", ".join(t.channel_ids),
                             "标签": ", ".join(t.labels)})
            return {"rows": rows}
        if kind == "audit":
            actions = source.get("actions") or []
            limit = min(int(source.get("limit", 30)), 200)
            rows = []
            for a in store.list_audit(limit=200):
                if actions and a["action"] not in actions:
                    continue
                if project_id not in (a.get("detail") or "") and a.get("task_id", "") == "":
                    # 审计明细里带项目标记的才算本项目(任务审计经 task_id 关联)
                    if f"project={project_id}" not in (a.get("detail") or ""):
                        continue
                rows.append({"text": f"{a['actor']} {a['action']} {a['detail']}"[:200]})
                if len(rows) >= limit:
                    break
            return {"items": rows}
        if kind == "document":
            path = str(source.get("path", ""))
            try:
                text = library_for(project_id).read(path)
            except (ValueError, FileNotFoundError, UnicodeDecodeError) as exc:
                return {"error": f"文档不可读: {exc}"}
            return {"markdown": text, "text": text}
        if kind == "messages":
            raw = str(source.get("channel", ""))
            cid = raw if raw.startswith(f"{project_id}:") else f"{project_id}:{raw}"
            channel = store.get_channel(cid) or store.get_channel(raw)
            if channel is None or channel.project_id != project_id:
                return {"error": f"频道不存在: {raw}"}
            limit = min(int(source.get("limit", 20)), 100)
            return {"items": [
                {"text": f"[{m['author']}] {m['content'][:160]}"}
                for m in store.recent_messages(channel.id, limit)]}
        return {"error": f"未知数据源: {kind}"}

    @app.post("/api/projects/{project_id}/widget_data")
    def widget_data(project_id: str, body: WidgetDataInput):
        """批量解析面板卡片的数据源(保存的面板与编辑预览共用)。"""
        ctx.must_project(project_id)
        resolved = {}
        for w in body.widgets:
            content = w.get("content") or {}
            if not w.get("id"):
                continue
            if w.get("type") == "taskboard":   # content.source 是数据源 id,不是取数绑定
                resolved[w["id"]] = board_sources.resolve_taskboard_widget(
                    store, project_id, content)
            elif isinstance(content.get("source"), dict):
                resolved[w["id"]] = _resolve_widget_source(
                    project_id, content["source"])
        return resolved

    @app.post("/api/projects/{project_id}/boards")
    def save_board(project_id: str, body: BoardInput):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, body.actor_role_id)
        board_id = ctx.namespaced_id(project_id, body.id, "面板")
        widgets = None
        if body.layout is not None:
            widgets = []
            seen = set()
            try:
                for raw in body.layout:
                    widget = BoardWidget(**raw)
                    if not MENTION_ID_RE.fullmatch(widget.id) or widget.id in seen:
                        raise ValueError("组件 id 必须合法且不能重复")
                    if widget.x < 0 or widget.y < 0 or not 1 <= widget.width <= 12 \
                            or not 1 <= widget.height <= 100:
                        raise ValueError("组件位置必须非负，宽度为 1..12，高度为 1..100")
                    if widget.type not in BOARD_WIDGET_TYPES:
                        raise ValueError(f"未知组件类型 {widget.type},"
                                         f"可用: {', '.join(sorted(BOARD_WIDGET_TYPES))}")
                    seen.add(widget.id)
                    widgets.append(widget)
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, f"面板布局不合法: {exc}")
        existing = store.get_board(board_id)
        board = existing or Board(
            id=board_id, project_id=project_id,
            created_by_role_id=body.actor_role_id or "",
        )
        if board.project_id != project_id:
            raise HTTPException(400, "面板不属于当前项目")
        board.name = body.name or board.name or body.id
        if body.description is not None:   # 缺省保留,避免只改名时清空
            board.description = body.description
        if widgets is not None:
            board.layout = widgets
        if body.kind is not None:
            if body.kind not in BOARD_KINDS:
                raise HTTPException(
                    400, f"kind 必须是 {'/'.join(sorted(BOARD_KINDS))}")
            board.kind = body.kind
        if body.source is not None:
            if not board_sources.source_exists(store, project_id, body.source):
                known = [s["id"] for s in
                         board_sources.describe_sources(store, project_id)]
                raise HTTPException(
                    400, f"未知数据源 {body.source},"
                         f"可用: {', '.join(sorted(known))}")
            board.source = body.source
        if body.filters is not None:
            try:
                board.filters = board_sources.validate_filters(body.filters)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        if body.group_by is not None:
            try:
                board.group_by = board_sources.validate_group_by(body.group_by)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        # 新建看板未显式给筛选列时,把数据源状态取值物化为默认筛选列,
        # 用户后续可在看板上直接增删列
        if (board.kind == "taskboard" and existing is None
                and body.filters is None):
            board.filters = board_sources.default_filters(
                board_sources.source_status_values(
                    store, project_id, board.source))
        store.put_board(board)
        store.audit(actor, "board_saved", detail=f"project={project_id} board={board_id}")
        return {**board.to_dict(),
                "resource_url": dashboard_resource_url(project_id, board.id)}

    @app.delete("/api/projects/{project_id}/boards/{board_id}")
    def delete_board(project_id: str, board_id: str,
                     actor_role_id: Optional[str] = None):
        project = ctx.must_project(project_id)
        actor = ctx.validate_orchestrator_actor(project, actor_role_id)
        full_id = ctx.namespaced_id(project_id, board_id, "面板")
        board = store.get_board(full_id)
        if board is None or board.project_id != project_id:
            raise HTTPException(404, "面板不存在")
        short_id = full_id.removeprefix(f"{project_id}:")
        channel, stopped = ctx.prepare_content_channel_deletion(
            project_id, "custom", short_id)
        item = recycle_dashboard(store, project, full_id, actor=actor)
        conversation = ctx.recycle_content_channel(
            project, channel, actor=actor, stopped_runtimes=stopped)
        return {"ok": True, "recycle_item": item, "conversation": conversation}
