"""角色配置:固定 runtime/model、定位/能力/偏好与管理 API。"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from missioncrew.core import seed as seed_mod
from missioncrew.collab.chat import ChatEngine
from missioncrew.core.models import Backend, Project, Role
from missioncrew.api import create_app
from missioncrew.runtime import runtime_manager


# ---- 角色元数据 + 固定执行组合 ----

def test_abilities_fixed_and_preference_free_text():
    r = Role(id="x", runtime_id="std-1", model="pro",
             capabilities=["coding", "multimodal"], preference="前端,偏好 React")
    assert r.ability_labels() == ["代码执行", "图像/视觉输入"]   # 能力是固定选项
    assert r.preference == "前端,偏好 React"                     # 偏好是自由文本
    # 旧版 traits 标签自动迁移为偏好文本
    legacy = Role.from_dict({"id": "y", "project_id": "p", "runtime_id": "std-1",
                             "model": "", "traits": ["deep", "quality"]})
    assert legacy.preference == "深度攻坚、高质量"
    assert legacy.enabled is True
    assert legacy.usage_linkage_enabled is False


def test_default_roles_are_bound_once_to_runtime_and_model(seeded):
    roles = seeded.list_roles("webshop")
    assert roles and all(r.runtime_id for r in roles)
    assert seeded.get_role("webshop", "expert").runtime_id == "exp-1"
    assert seeded.get_role("webshop", "tester").runtime_id == "eco-1"


def test_fixed_runtime_and_model(seeded):
    seeded.put_role(Role(id="fixed", project_id="webshop", name="固定",
                         runtime_id="std-1", model="custom-model"))
    chat = ChatEngine(seeded, max_workers=2)
    channel = seeded.get_channel("general")
    role = seeded.get_role("webshop", "fixed")
    backend, reason = chat._pick_backend(channel, role)
    assert backend.id == "std-1"
    assert backend.model == "custom-model"      # 本次执行用固定模型
    assert seeded.get_backend("std-1").model == "pro"  # 注册表不被改写
    assert "固定组合" in reason


def test_preferences_do_not_reroute_fixed_runtime(seeded):
    seeded.put_role(Role(id="cheap-expert", project_id="webshop", runtime_id="exp-1",
                         model="ultra", preference="快速低成本"))
    chat = ChatEngine(seeded, max_workers=2)
    backend, _ = chat._pick_backend(seeded.get_channel("general"),
                                    seeded.get_role("webshop", "cheap-expert"))
    assert backend.id == "exp-1" and backend.model == "ultra"


def test_fixed_runtime_disabled_reports_unavailable(seeded):
    b = seeded.get_backend("std-1")
    b.enabled = False
    seeded.put_backend(b)
    seeded.put_role(Role(id="fixed", project_id="webshop", runtime_id="std-1", model="pro"))
    chat = ChatEngine(seeded, max_workers=2)
    backend, reason = chat._pick_backend(seeded.get_channel("general"),
                                         seeded.get_role("webshop", "fixed"))
    assert backend is None and "不可用" in reason


# ---- 管理 API ----

@pytest.fixture()
def client(seeded):
    return TestClient(create_app())


def test_role_crud_api(client):
    body = {"id": "writer", "project_id": "webshop", "name": "写手",
            "runtime_id": "std-1", "model": "pro", "capabilities": ["coding"],
            "description": "自由文本人格", "preference": "文档写作", "color": "#123456"}
    assert client.post("/api/roles", json=body).status_code == 200
    roles = {r["id"]: r for r in client.get("/api/roles").json()}
    assert roles["writer"]["preference"] == "文档写作"
    assert roles["writer"]["runtime_id"] == "std-1"
    assert roles["writer"]["model"] == "pro"
    assert roles["writer"]["description"] == "自由文本人格"
    assert roles["writer"]["enabled"] is True
    assert roles["writer"]["usage_linkage_enabled"] is False
    assert roles["writer"]["max_concurrency"] == 0          # 默认不限
    assert client.post("/api/roles", json={**body, "max_concurrency": 3}).status_code == 200
    assert client.post("/api/roles", json={**body, "max_concurrency": -1}).status_code == 422
    roles = {r["id"]: r for r in client.get("/api/roles").json()}
    assert roles["writer"]["max_concurrency"] == 3
    assert client.delete("/api/roles/writer?project_id=webshop").status_code == 200
    assert "writer" not in {r["id"] for r in client.get("/api/roles").json()}


def test_project_role_batch_import_requires_confirmed_overwrites_and_preserves_live_state(
        client, seeded):
    original = seeded.get_role("webshop", "dev")
    original_order = original.sort_order
    assert client.post("/api/roles/dev/enabled", json={
        "project_id": "webshop", "enabled": False,
    }).status_code == 200
    roles = [
        {
            "id": "imported-writer", "name": "导入写手", "runtime_id": "std-1",
            "model": "pro", "capabilities": ["coding"], "preference": "文档",
        },
        {
            "id": "dev", "name": "导入开发者", "runtime_id": "std-1",
            "model": "pro", "capabilities": ["coding"], "preference": "后端",
        },
    ]

    denied = client.post("/api/roles/import", json={
        "project_id": "webshop", "roles": roles, "overwrite_ids": [],
    })
    assert denied.status_code == 409
    assert "@dev" in denied.json()["detail"]
    # 整批先校验再落库，前面的新增项不会留下半批数据。
    assert seeded.get_role("webshop", "imported-writer") is None

    imported = client.post("/api/roles/import", json={
        "project_id": "webshop", "roles": roles, "overwrite_ids": ["dev"],
    })
    assert imported.status_code == 200
    assert imported.json() == {
        "ok": True,
        "imported_ids": ["imported-writer", "dev"],
        "overwritten_ids": ["dev"],
    }
    dev = seeded.get_role("webshop", "dev")
    writer = seeded.get_role("webshop", "imported-writer")
    assert dev.name == "导入开发者"
    assert dev.enabled is False               # 实时启停状态不随配置导入改变
    assert dev.sort_order == original_order   # 覆盖不改变现有位置
    assert writer.project_id == "webshop" and writer.enabled is True
    assert writer.sort_order > max(
        role.sort_order for role in seeded.list_roles("webshop") if role.id != writer.id)


def test_global_role_batch_import_requires_confirmed_overwrites_and_keeps_order(
        client, seeded):
    original = seeded.get_role_template("lead")
    roles = [
        {"id": "imported-lead", "name": "新模板", "runtime_id": "std-1", "model": "pro"},
        {"id": "lead", "name": "导入主控", "runtime_id": "exp-1", "model": "ultra"},
    ]
    denied = client.post("/api/role-templates/import", json={
        "roles": roles, "overwrite_ids": [],
    })
    assert denied.status_code == 409
    assert seeded.get_role_template("imported-lead") is None

    imported = client.post("/api/role-templates/import", json={
        "roles": roles, "overwrite_ids": ["lead"],
    })
    assert imported.status_code == 200
    assert imported.json()["overwritten_ids"] == ["lead"]
    lead = seeded.get_role_template("lead")
    added = seeded.get_role_template("imported-lead")
    assert lead.name == "导入主控" and lead.project_id == ""
    assert lead.sort_order == original.sort_order
    assert added.sort_order > max(
        role.sort_order for role in seeded.list_role_templates() if role.id != added.id)


def test_role_batch_import_rejects_duplicate_ids_before_writing(client, seeded):
    duplicate = {"id": "batch-dup", "runtime_id": "std-1", "model": "pro"}
    response = client.post("/api/roles/import", json={
        "project_id": "webshop", "roles": [duplicate, duplicate], "overwrite_ids": [],
    })
    assert response.status_code == 400
    assert "重复角色 id" in response.json()["detail"]
    assert seeded.get_role("webshop", "batch-dup") is None


def test_role_can_be_temporarily_disabled_without_stopping_existing_run(
        client, seeded):
    role = seeded.get_role("webshop", "dev")
    original = role.to_dict()
    message_id = seeded.add_message(
        "general", "human", "human", "@dev 已接受的任务", ["dev"])
    run_id = seeded.add_chat_run(
        "general", "dev", message_id, message_id, 0)

    disabled = client.post("/api/roles/dev/enabled", json={
        "project_id": "webshop", "enabled": False,
    })
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    stored = seeded.get_role("webshop", "dev")
    assert stored.enabled is False
    assert {key: stored.to_dict()[key] for key in original if key != "enabled"} == {
        key: value for key, value in original.items() if key != "enabled"}
    assert seeded.get_chat_run(run_id)["status"] == "queued"
    overview = client.get("/api/projects/webshop/overview").json()
    assert next(role for role in overview["roles"]
                if role["id"] == "dev")["enabled"] is False

    stale_form = {**original, "name": "开发者新名称", "enabled": True}
    edited = client.post("/api/roles", json=stale_form)
    assert edited.status_code == 200
    assert edited.json()["name"] == "开发者新名称"
    assert edited.json()["enabled"] is False

    enabled = client.post("/api/roles/dev/enabled", json={
        "project_id": "webshop", "enabled": True,
    })
    assert enabled.status_code == 200
    assert seeded.get_role("webshop", "dev").enabled is True
    assert any(event["action"] == "role_enabled_changed"
               for event in seeded.list_audit(limit=10))


def test_current_orchestrator_cannot_be_disabled_or_selected_while_disabled(
        client, seeded):
    denied = client.post("/api/roles/lead/enabled", json={
        "project_id": "webshop", "enabled": False,
    })
    assert denied.status_code == 409
    assert "先为项目选择其他已启用主控" in denied.json()["detail"]
    assert seeded.get_role("webshop", "lead").enabled is True

    lead = seeded.get_role("webshop", "lead").to_dict()
    lead["enabled"] = False
    bypass = client.post("/api/roles", json=lead)
    assert bypass.status_code == 200
    assert bypass.json()["enabled"] is True
    assert seeded.get_role("webshop", "lead").enabled is True

    assert client.post("/api/roles/expert/enabled", json={
        "project_id": "webshop", "enabled": False,
    }).status_code == 200
    project = seeded.get_project("webshop").to_dict()
    project["orchestrator_role_id"] = "expert"
    selected = client.post("/api/projects", json=project)
    assert selected.status_code == 400
    assert "主控角色已停用" in selected.json()["detail"]


def test_global_role_templates_seed_new_projects_as_equal_peers_by_default(client, seeded):
    templates = client.get("/api/role-templates").json()
    assert [role["id"] for role in templates][:3] == ["lead", "dev", "reviewer"]
    assert client.get("/api/overview").json()["role_templates"] == templates

    coordinator = {
        "id": "coordinator", "name": "协调者", "runtime_id": "exp-1",
        "model": "ultra", "effort": "high", "capabilities": ["reasoning"],
        "description": "负责新项目调度", "preference": "先规划", "color": "#112233",
        "usage_linkage_enabled": True,
    }
    assert client.post("/api/role-templates", json=coordinator).status_code == 200
    ids = ["coordinator", *[role["id"] for role in templates]]
    assert client.post("/api/role-templates/reorder", json={"ids": ids}).status_code == 200

    # 新项目默认无主控(所有角色地位平等),同时继承全部全局角色
    created = client.post("/api/projects", json={"id": "templated", "name": "Templated"})
    assert created.status_code == 200
    assert created.json()["orchestrator_role_id"] == ""
    copied = seeded.get_role("templated", "coordinator")
    assert (copied.runtime_id, copied.model, copied.effort) == ("exp-1", "ultra", "high")
    assert copied.usage_linkage_enabled is True
    assert copied.description == "负责新项目调度"
    assert [role.id for role in seeded.list_roles("templated")] == ids

    # 显式指定 orchestrator_role_id 时仍可创建带主控的新项目
    with_orch = client.post("/api/projects", json={
        "id": "with-orch", "name": "WithOrch", "orchestrator_role_id": "coordinator"})
    assert with_orch.status_code == 200
    assert with_orch.json()["orchestrator_role_id"] == "coordinator"

    # 全局角色采用继承-覆盖模式：全局修改实时反映到所有未覆盖的项目（含已有项目与新项目）。
    coordinator["name"] = "新名称"
    assert client.post("/api/role-templates", json=coordinator).status_code == 200
    assert seeded.get_role("templated", "coordinator").name == "新名称"
    assert seeded.get_project("webshop").orchestrator_role_id == "lead"
    assert seeded.get_role("webshop", "coordinator").name == "新名称"

    # 项目单独修改后变为项目覆盖，不再跟随全局变化；点击恢复继承全局后重新随全局联动。
    project_copy = seeded.get_role("templated", "coordinator").to_dict()
    project_copy["name"] = "项目专属协调者"
    assert client.post("/api/roles", json=project_copy).status_code == 200
    coordinator["name"] = "全局再次改名"
    assert client.post("/api/role-templates", json=coordinator).status_code == 200
    assert seeded.get_role("templated", "coordinator").name == "项目专属协调者"
    assert seeded.get_role("webshop", "coordinator").name == "全局再次改名"

    reset = client.post("/api/roles/coordinator/reset", json={"project_id": "templated"})
    assert reset.status_code == 200
    assert reset.json()["inherited"] is True
    assert seeded.get_role("templated", "coordinator").name == "全局再次改名"


def test_global_role_template_validation_and_delete_guard(client, seeded):
    bad = client.post("/api/role-templates", json={
        "id": "bad", "runtime_id": "missing", "capabilities": ["coding"],
    })
    assert bad.status_code == 400 and "runtime 不存在" in bad.json()["detail"]

    templates = seeded.list_role_templates()
    for role in templates[1:]:
        seeded.delete_role_template(role.id)
    only = seeded.list_role_templates()[0]
    denied = client.delete(f"/api/role-templates/{only.id}")
    assert denied.status_code == 409 and "至少保留一个" in denied.json()["detail"]


def test_new_project_rejects_unavailable_template_runtime_without_partial_write(client, seeded):
    template = seeded.list_role_templates()[0]
    backend = seeded.get_backend(template.runtime_id)
    backend.enabled = False
    seeded.put_backend(backend)
    response = client.post("/api/projects", json={"id": "blocked", "name": "Blocked"})
    assert response.status_code == 400
    assert f"@{template.id}" in response.json()["detail"] and "已停用" in response.json()["detail"]
    assert seeded.get_project("blocked") is None
    assert seeded.list_roles("blocked") == []


def test_role_api_rejects_unknown_trait_and_bad_id(client):
    p = {"project_id": "webshop", "runtime_id": "std-1", "model": "pro"}
    assert client.post("/api/roles", json={"id": "x", "capabilities": ["nope"], **p}).status_code == 400
    # 退役的职责类标签不再是合法能力选项
    assert client.post("/api/roles", json={"id": "x", "capabilities": ["review"], **p}).status_code == 400
    assert client.post("/api/roles", json={"id": "bad name", **p}).status_code == 400
    assert client.post("/api/roles", json={"id": "y", **{**p, "runtime_id": "ghost"}}).status_code == 400
    # runtime 是定义角色时的必选项:缺字段 422,显式传空 400
    assert client.post("/api/roles", json={"id": "no-rt", "project_id": "webshop"}).status_code == 422
    empty = client.post("/api/roles", json={"id": "no-rt", "project_id": "webshop", "runtime_id": ""})
    assert empty.status_code == 400 and "必须选择 runtime" in empty.json()["detail"]
    # 角色必须归属已存在的项目
    assert client.post("/api/roles", json={"id": "z", **{**p, "project_id": "ghost"}}).status_code == 400


def test_legacy_auto_routed_role_is_migrated_once(seeded):
    seeded._put("roles", "webshop:legacy", {
        "id": "legacy", "project_id": "webshop", "name": "旧角色",
        "required_capabilities": [], "traits": ["security"],
        "pinned_backend": None, "pinned_model": None,
        "min_tier": "standard", "max_tier": "expert",
    })
    assert seed_mod.ensure_role_bindings(seeded) == 1
    role = seeded.get_role("webshop", "legacy")
    # 职责类标签不再进能力位:security 的含义只保留在偏好文本里,
    # 但绑定仍按职责倾向落在具备 security 能力位的后端上
    assert role.runtime_id == "rev-1" and role.model == "pro"
    assert role.capabilities == []
    assert "安全审查" in role.preference
    assert "pinned_backend" not in role.to_dict() and "min_tier" not in role.to_dict()


def test_retired_ability_tags_migrate_into_preference():
    """v0.5:代码评审/安全审查/多 Agent 编排从能力词表退役,读取即迁移。"""
    role = Role.from_dict({
        "id": "old", "project_id": "p", "runtime_id": "std-1",
        "capabilities": ["coding", "review", "security", "sub_agents"],
        "preference": "严谨",
    })
    assert role.capabilities == ["coding"]
    assert role.preference == "严谨、代码评审、安全审查、多 Agent 编排"
    # 已有同名片段不重复;子串命中(如否定表述)不算已含,宁重勿丢
    same = Role.from_dict({"id": "x", "project_id": "p", "runtime_id": "std-1",
                           "capabilities": ["review"], "preference": "代码评审,严谨"})
    assert same.capabilities == [] and same.preference == "代码评审,严谨"
    neg = Role.from_dict({"id": "y", "project_id": "p", "runtime_id": "std-1",
                          "capabilities": ["review"], "preference": "不做代码评审"})
    assert neg.preference == "不做代码评审、代码评审"


def test_seed_binding_keeps_duty_affinity(seeded):
    """评审/安全角色的职责在偏好文本里,绑定仍应选 review/security 后端。"""
    assert seeded.get_role("webshop", "reviewer").runtime_id == "rev-1"
    assert seeded.get_role("webshop", "secure").runtime_id == "rev-1"


def test_legacy_project_rules_migrate_to_a_guideline():
    project = Project.from_dict({
        "id": "legacy", "name": "旧项目",
        "rules": [{
            "match": {"task_type": "bug"},
            "require_evidence": ["reproduction"],
            "require_gates": ["human_approval"],
            "note": "先复现再修复",
        }],
    })
    assert not hasattr(project, "rules")
    guideline = next(g for g in project.guidelines
                     if g.name == "migrated-validation-rules")
    assert guideline.description == "从旧验证规则迁移的任务执行与验证指导。"
    assert '适用条件：`{"task_type": "bug"}`' in guideline.content
    assert "原证据要求：reproduction" in guideline.content
    assert "原门禁要求：human_approval" in guideline.content
    assert "先复现再修复" in guideline.content
    persisted = project.to_dict()
    assert "rules" not in persisted
    assert len(Project.from_dict(persisted).guidelines) == 1


def test_new_project_requires_an_enabled_runtime(store):
    empty_client = TestClient(create_app())
    response = empty_client.post("/api/projects", json={"id": "empty", "name": "Empty"})
    assert response.status_code == 400
    assert "runtime" in response.json()["detail"]


def test_enabling_first_runtime_initializes_global_role_templates(store):
    store.put_backend(Backend(id="paused", name="Paused", adapter="mock", enabled=False))
    empty_client = TestClient(create_app())
    assert empty_client.get("/api/role-templates").json() == []
    assert empty_client.post("/api/backends", json={"id": "paused", "enabled": True}).status_code == 200
    templates = empty_client.get("/api/role-templates").json()
    assert len(templates) == 1
    assert templates[0]["id"] == "paused"
    assert templates[0]["name"] == "Paused"
    assert templates[0]["runtime_id"] == "paused"
    assert templates[0]["model"] == ""
    assert templates[0]["effort"] == ""
    assert templates[0]["capabilities"] == []
    assert templates[0]["preference"] == ""


def test_detect_backends_creates_equal_agent_name_roles_with_no_orchestrator(
        store, monkeypatch):
    """首次检测 CLI 按识别到的各 Agent 名称建平等角色(默认模型/强度、统一描述、无主控)。"""
    from missioncrew.runtime import runtime_manager

    detected = [
        Backend(id="claude", name="claude (本地)", adapter="claude_code",
                models=["", "haiku", "sonnet", "opus"], binary_path="/usr/bin/claude"),
        Backend(id="codex", name="codex (本地)", adapter="codex",
                binary_path="/usr/bin/codex"),
        Backend(id="antigravity", name="agy (本地)", adapter="antigravity",
                binary_path="/usr/bin/agy"),
        Backend(id="kimi", name="kimi (本地)", adapter="kimi",
                binary_path="/usr/bin/kimi"),
        # 尚未配置自定义模型的 pi 在存在其他 CLI 时不生成不可用的空角色
        Backend(id="pi", name="pi (本地)", adapter="pi",
                models=[], binary_path="/tmp/pi"),
    ]
    monkeypatch.setattr(
        runtime_manager, "detect_report",
        lambda: [{"id": b.id, "installed": True, "adapter": b.adapter,
                  "binary": b.id, "path": b.binary_path, "version": "1.0"}
                 for b in detected])
    monkeypatch.setattr(runtime_manager, "detect_backends", lambda _report=None: list(detected))

    empty_client = TestClient(create_app())
    res = empty_client.post("/api/backends/detect")
    assert res.status_code == 200

    templates = empty_client.get("/api/role-templates").json()
    assert [(r["id"], r["name"], r["runtime_id"]) for r in templates] == [
        ("claude", "Claude", "claude"),
        ("codex", "Codex", "codex"),
        ("antigravity", "Antigravity", "antigravity"),
        ("kimi", "Kimi", "kimi"),
    ]
    # 模型、推理力度默认,能力与偏好为空,描述统一不区分角色
    descriptions = {r["description"] for r in templates}
    assert len(descriptions) == 1 and next(iter(descriptions))
    assert all(r["model"] == "" and r["effort"] == "" for r in templates)
    assert all(r["capabilities"] == [] and r["preference"] == "" for r in templates)

    # 默认项目不设主控(地位平等)
    default_proj = store.get_project("default")
    assert default_proj is not None
    assert default_proj.orchestrator_role_id == ""
    assert [r.id for r in store.list_roles("default")] == [
        "claude", "codex", "antigravity", "kimi"]

    # 用户删除 @kimi 后再次重新检测不会复活已删角色;新安装的 @grok 会自动补建
    assert empty_client.delete("/api/role-templates/kimi").status_code == 200
    detected.append(Backend(id="grok", name="grok (本地)", adapter="grok_build",
                            binary_path="/usr/bin/grok"))
    assert empty_client.post("/api/backends/detect").status_code == 200
    after_ids = [r["id"] for r in empty_client.get("/api/role-templates").json()]
    assert after_ids == ["claude", "codex", "antigravity", "grok"]


def test_runtime_in_use_cannot_be_removed(client, seeded):
    assert client.delete("/api/backends/std-1").status_code == 409


def test_backend_model_list_is_not_editable(client, seeded):
    """模型清单由工具自带,不接受写入——角色引用因此不会被改没。"""
    seeded.put_backend(Backend(
        id="listed", name="listed", adapter="mock", models=["small", "large"]))
    seeded.put_role(Role(id="list-user", project_id="webshop",
                         runtime_id="listed", model="large"))
    response = client.post("/api/backends", json={
        "id": "listed", "name": "renamed", "models": ["small"]})
    assert response.status_code == 200
    assert response.json()["name"] == "renamed"                 # 其它字段照常可改
    assert seeded.get_backend("listed").models == ["small", "large"]


def test_legacy_model_ladder_migrates_to_names(seeded):
    """旧记录的 [{name,tier,cost}] 阶梯读取时退化为模型名。"""
    from missioncrew.core.models import Backend as B
    b = B.from_dict({"id": "old", "name": "old", "adapter": "mock",
                     "models": [{"name": "small", "tier": "economy", "cost": 1},
                                {"name": "", "tier": "standard", "cost": 5}]})
    assert b.models == ["small", ""]
    assert [u.model for u in b.units()] == ["small", ""]
    assert {u.tier for u in b.units()} == {b.tier}              # 档位一律取工具级


# ---- 项目第一层级:隔离与初始化 ----

def test_new_project_seeds_roles_and_channel(client, seeded):
    client.post("/api/projects", json={"id": "alpha", "name": "Alpha"})
    role_ids = {r.id for r in seeded.list_roles("alpha")}
    assert {"lead", "dev", "reviewer"} <= role_ids
    assert all(r.runtime_id for r in seeded.list_roles("alpha"))
    chans = seeded.list_channels("alpha")
    assert len(chans) == 1 and chans[0].id == "alpha:general"


def test_roles_isolated_between_projects(client, seeded):
    """A 项目的角色在 B 项目的频道里 @ 不到:项目之间互不相干。"""
    client.post("/api/projects", json={"id": "alpha", "name": "Alpha"})
    seeded.put_role(Role(id="only-a", project_id="alpha", name="A专属",
                         runtime_id="std-1", model="pro"))
    chat = ChatEngine(seeded, max_workers=2)
    # webshop 的 general 频道里 @alpha 的专属角色:不触发
    chat.post("general", "human", "@only-a 在吗?@[dev] 你也看看。")
    chat.wait_idle()
    agents = {m["author"] for m in seeded.list_messages("general")
              if m["author_type"] == "agent"}
    assert agents == {"dev"}


def test_delete_project_cascades_roles_and_channels(client, seeded):
    client.post("/api/projects", json={"id": "alpha", "name": "Alpha"})
    assert seeded.list_roles("alpha")
    client.delete("/api/projects/alpha")
    assert not seeded.list_roles("alpha")
    assert not seeded.list_channels("alpha")


def test_channel_id_namespaced_by_project(client, seeded):
    r = client.post("/api/chat/channels",
                    json={"id": "repo", "project_id": "webshop"})
    assert r.status_code == 200
    assert r.json()["id"] == "webshop:repo"
    # 不给项目或项目不存在:拒绝
    assert client.post("/api/chat/channels", json={"id": "x"}).status_code == 400
    assert client.post("/api/chat/channels",
                       json={"id": "x", "project_id": "ghost"}).status_code == 400


def test_channel_id_derived_from_grouped_name(client, seeded):
    # 名称里的 `/` 只用于侧栏分组;不给 id 时由名称推导,`/` 换成连字符
    r = client.post("/api/chat/channels",
                    json={"name": "backend / api", "project_id": "webshop"})
    assert r.status_code == 200
    assert (r.json()["id"], r.json()["name"]) == ("webshop:backend-api", "backend / api")
    assert client.post("/api/chat/channels", json={
        "name": "backend/api", "project_id": "webshop"}).status_code == 400
    assert client.post("/api/chat/channels", json={
        "name": "/", "project_id": "webshop"}).status_code == 400


def test_channel_archive_restore_and_delete_api(client, seeded):
    created = client.post("/api/chat/channels", json={
        "id": "release", "project_id": "webshop", "purpose": "发布讨论",
    })
    assert created.status_code == 200
    channel_id = created.json()["id"]

    assert client.post("/api/chat/channels/general/archive").status_code == 409
    assert client.delete("/api/chat/channels/general").status_code == 409

    archived = client.post(f"/api/chat/channels/{channel_id}/archive")
    assert archived.status_code == 200 and archived.json()["archived"] is True
    overview_channel = next(
        channel for channel in client.get(
            "/api/projects/webshop/channels?scope=archived").json()["channels"]
        if channel["id"] == channel_id)
    assert overview_channel["archived"] is True
    blocked = client.post(f"/api/chat/{channel_id}/messages", json={
        "author": "human", "content": "归档后不能继续发送", "mentions": [],
    })
    assert blocked.status_code == 409

    restored = client.post(f"/api/chat/channels/{channel_id}/restore")
    assert restored.status_code == 200 and restored.json()["archived"] is False
    assert client.delete(f"/api/chat/channels/{channel_id}").status_code == 200
    assert seeded.get_channel(channel_id) is None


def test_active_channel_cannot_be_archived_or_deleted(client, seeded):
    created = client.post("/api/chat/channels", json={
        "id": "running", "project_id": "webshop",
    }).json()
    trigger = seeded.add_message(created["id"], "human", "human", "run", [])
    run_id = seeded.add_chat_run(created["id"], "lead", trigger, trigger, 0)
    assert client.post(f"/api/chat/channels/{created['id']}/archive").status_code == 409
    assert client.delete(f"/api/chat/channels/{created['id']}").status_code == 409
    seeded.update_chat_run(run_id, "done")
    assert client.post(f"/api/chat/channels/{created['id']}/archive").status_code == 200


def test_backend_update_api(client, seeded):
    r = client.post("/api/backends", json={"id": "eco-1", "enabled": False, "tier": "standard"})
    assert r.status_code == 200
    b = seeded.get_backend("eco-1")
    assert b.enabled is False and b.tier == "standard"
    assert client.post("/api/backends", json={"id": "eco-1", "tier": "ultra"}).status_code == 400


def test_traits_endpoint(client):
    d = client.get("/api/traits").json()
    assert d["abilities"]["multimodal"] == "图像/视觉输入"   # 能力固定选项词表
    # 职责/runtime 特性不属于角色能力词表(后端能力位是独立词表,不受影响)
    assert not {"review", "security", "sub_agents"} & set(d["abilities"])
    assert d["tiers"] == ["economy", "standard", "expert"]


# ---- 运行时页(仿 Multica):工具矩阵 + 状态,不含档位/成本配置 ----

def test_detect_report_lists_all_supported_tools():
    from missioncrew.runtime.adapters import KNOWN_CLIS, detect_report
    report = detect_report(with_version=False)
    assert {i["binary"] for i in report} == {b for b, *_ in KNOWN_CLIS}
    for i in report:
        assert isinstance(i["installed"], bool)
        if i["installed"]:
            assert i["path"]


def test_spa_fallback_serves_page_for_clean_urls(client):
    """干净 URL:非 API 路径返回页面,由前端路由还原;API 未知路径仍 404。"""
    r = client.get("/default/settings")
    assert r.status_code == 200 and "MissionCrew" in r.text
    assert client.get("/webshop/chat/general").status_code == 200


def test_channel_sidebar_exposes_filter_archive_restore_and_delete(client):
    html = client.get("/").text
    ui = client.get("/assets/js/ui.js").text
    router = client.get("/assets/js/router.js").text
    channels = client.get("/assets/js/channels.js").text
    css = client.get("/assets/css/app.css").text

    assert 'id="channel-filter-btn"' in html and 'id="channel-filter-menu"' in html
    assert all(label in html for label in ("全部", "活跃", "已归档"))
    assert 'id="channel-archive-banner"' in html
    assert 'id="channel-head"' in html and 'class="role-help"' in html
    assert 'id="sec-proj-chans"' not in html and 'id="chan-table"' not in html
    assert "输入 @ 后从列表选择角色；单个角色直接执行，多个角色交给主控协调" in html
    assert "CHANNEL_FILTERS" in ui and "channelIsGeneral" in ui
    assert "channelActivity" in ui and "visibleProjChannels" in ui
    assert "visibleProjChannels()" in router and "channelSidebarHtml(chans)" in router
    for function in ("archiveChannel", "restoreChannel", "deleteChannel",
                     "renderChannelFilter", "renderChannelState"):
        assert f"function {function}" in channels
    # general 菜单只能编辑、不能归档/删除:见 test_sidebar_channel_menu_offers_edit_where_allowed
    assert "永久清空对话" not in channels and "移入项目回收站" in channels
    assert "内容专属频道" in channels
    assert all(label in channels for label in ("用途", "工作目录", "创建者"))
    assert ".channel-filter-menu" in css and ".channel-actions-menu" in css
    assert client.get("/api/nonexistent").status_code == 404


def test_automation_ui_uses_sidebar_and_full_detail_view(client):
    html = client.get("/").text
    router = client.get("/assets/js/router.js").text
    automations = client.get("/assets/js/automations.js").text
    markdown = client.get("/assets/js/markdown.js").text

    assert html.index('id="sec-automations"') < html.index('id="sec-roles"')
    assert 'id="automation-list"' in html
    assert 'id="automations-view"' in html and 'id="automation-detail"' in html
    assert 'id="sec-proj-automations"' not in html
    assert 'id="automation-table"' not in html
    assert '"automations"' in markdown and 'tab === "automations"' in router
    assert "function selectAutomation" in automations
    assert "function renderAutomationPage" in automations
    assert "function automationEditorHtml" in automations
    assert "function cancelAutomationEdit" in automations
    assert "function confirmAutomationDiscard" in automations
    assert "registerViewerDirtyChecker(automationFormDirty)" in automations
    assert 'openFormDialog(automation ? `编辑脚本' not in automations
    assert '<textarea id="af-desc" class="automation-description-input"' in automations
    assert "crontab(五段;留空 = 不定时)" in automations
    # 定时与 webhook 两种触发可同时开启;webhook 选择全局来源,不在脚本里管密钥
    assert 'id="af-webhook-source"' in automations
    assert "/webhook/secret" not in automations
    assert 'class="automation-trigger-editor"' in automations
    assert automations.index('class="automation-trigger-editor"') > automations.index("<h3>配置</h3>")
    assert all(label in automations for label in
               ("描述", "定时", "配置", "脚本预览", "运行记录"))
    assert 'class="automation-cron-help"' in automations
    assert all(text in automations for text in
               ("分 时 日 月 周", "工作日 9:00", "每 15 分钟"))


def test_shared_dialog_headers_do_not_duplicate_bottom_cancel_actions(client):
    html = client.get("/").text
    # Form dialogs and alert/confirm/prompt dialogs already render their close/cancel
    # action in the footer; their headers should contain only the title.
    assert '<div class="dlg-head"><strong id="fdlg-title"></strong></div>' in html
    assert '<div class="dlg-head"><strong id="udlg-title"></strong></div>' in html
    assert 'onclick="fdlg.close()">取消</button></div>' not in html
    assert 'onclick="_udlgClose(null)">关闭</button></div>' not in html


def test_tools_endpoint_merges_registration_state(client):
    rows = client.get("/api/backends/tools").json()
    by_id = {r["id"]: r for r in rows}
    # 内置工具矩阵全部列出;种子里的 mock 工具作为已注册项附加
    assert "claude" in by_id and "eco-1" in by_id
    assert by_id["eco-1"]["registered"] is True
    assert [r["installed"] for r in rows] == sorted(
        (r["installed"] for r in rows), reverse=True)
    for r in rows:  # 运行时页不暴露档位/成本/能力
        assert "tier" not in r and "cost_per_run" not in r and "capabilities" not in r


def test_global_settings_exposes_new_project_role_templates(client):
    html = client.get("/").text
    js = client.get("/assets/js/settings-runtime.js").text
    assert 'id="global-role-table"' in html
    assert "默认无主控" in html
    assert "新项目默认主控" not in js
    assert "/api/role-templates/reorder" in js
    assert "editGlobalRoleTemplate" in js


def test_system_runtime_status_page_and_api_cover_all_instance_modes(
        client, seeded, monkeypatch):
    data = client.get("/api/runtime/status").json()
    assert {row["id"] for row in data["backends"]} == {
        backend.id for backend in seeded.list_backends()}
    assert set(data["summary"]) >= {
        "backends", "live_instances", "running", "persistent", "one_shot"}
    assert all("projects" in row and "roles" in row for row in data["backends"])
    html = client.get("/").text
    router = client.get("/assets/js/router.js").text
    js = client.get("/assets/js/runtime-status.js").text
    assert 'id="nav-runtime-status"' in html
    assert 'id="runtime-running-count"' in html
    assert 'id="runtime-status-view"' in html
    assert 'id="runtime-usage-cards"' in html
    assert '"runtime-status"' in router
    assert "/api/runtime/status" in js
    assert "/api/runtime/usage" in js
    assert 'id="runtime-usage-linkage-switch"' not in html
    assert "/api/runtime/usage/role-linkage" not in js
    assert "/api/runtime/usage/role-linkage" not in client.get(
        "/openapi.json").json()["paths"]
    assert "runtimeUsageCard" in js
    assert "runtimeUsageTimeProgress" in js
    assert "runtime-usage-time-marker" in js
    assert "runtime-usage-title-metrics" in js
    assert "refreshRuntimeIndicators" in js
    assert '["starting", "running"].includes(instance.state)' in js
    # 后台命令(跨 turn 存活)另有沙漏标记,与前台「运行中」区分:侧栏频道、频道头部、
    # 角色栏与运行状态导航都按 Runtime 实例快照的 background_tasks 点亮
    channels = client.get("/assets/js/channels.js").text
    assert 'id="runtime-background-count"' in html
    assert ".role-background-marker" in js and ".channel-background-marker" in js
    assert 'String(instance.session_key || "").split("::")[0]' in js
    assert "个后台命令仍在运行,不阻塞对话" in js
    assert 'class="role-background-marker"' in router
    assert 'class="channel-background-marker"' in channels
    assert 'class="channel-background-marker channel-head-marker"' in channels
    assert "function pollRuntimeStatus() {\n  renderRuntimeStatus();" in js
    # 进入页面复用服务端缓存;只有"立即刷新"按钮才强制重探各 Runtime,并给出反馈。
    assert "if (force) refreshes.push(renderRuntimeUsage(refreshUsage));" in js
    assert 'if (tab === "runtime-status") renderRuntimeStatus(true);' in router
    assert 'onclick="renderRuntimeStatus(true, true)">立即刷新' in html
    assert "正在重新读取账户限额…" in js
    assert "renderRuntimeUsage(force)" not in js
    assert 'data-runtime-role="${esc(r.id)}"' in router
    assert "Claude stream-json" in js and "Codex app-server" in js
    assert "ACP stdio" in js and "命令行执行" in js
    monkeypatch.setattr(runtime_manager, "account_usage", lambda backends, refresh=False: {
        "generated_at": 1,
        "cache_ttl_seconds": 60,
        "summary": {"supported": 1, "available": 1, "unavailable": 0},
        "usage": [{
            "backend_id": "codex", "backend_name": "Codex", "adapter": "codex",
            "status": "ok", "source": "codex_app_server", "fetched_at": 1,
            "plan": "pro", "windows": [], "metrics": [], "message": "",
        }],
    })
    account_usage = client.get("/api/runtime/usage?refresh=true").json()
    assert account_usage["summary"]["available"] == 1
    usage_id = seeded.start_runtime_usage(
        backend_id="codex", adapter="codex", mode="persistent",
        transport="codex-app-server", task_id="chat:42", stage_name="chat",
        project_id="webshop", role_id="lead",
        session_key="general::lead", model="gpt-test", effort="high",
        workdir="/work/project",
    )
    seeded.finish_runtime_usage(usage_id, True, "done")
    history = client.get("/api/runtime/history?limit=10").json()["history"]
    assert history[0]["backend_id"] == "codex"
    assert history[0]["status"] == "succeeded"
    assert history[0]["mode"] == "persistent"
    assert (history[0]["project_id"], history[0]["role_id"]) == ("webshop", "lead")
    assert 'id="runtime-status-history"' in html
    assert "/api/runtime/history?limit=100" in js
    assert "使用历史" in html and "已中断" in js
    assert "backend.projects" in js and "instance.project_id" in js
    assert "setInterval(pollRuntimeStatus, 10000)" in client.get(
        "/assets/js/main.js").text


def test_usage_role_linkage_api_disables_and_restores_related_roles(
        client, seeded, monkeypatch):
    dev = seeded.get_role("webshop", "dev")
    runtime_id = dev.runtime_id
    unlinked = Role(
        id="third-party", project_id="webshop", runtime_id=runtime_id,
        model=dev.model)
    seeded.put_role(unlinked)
    body = dev.to_dict()
    body["usage_linkage_enabled"] = True
    assert client.post("/api/roles", json=body).status_code == 200
    monkeypatch.setattr(runtime_manager, "account_usage", lambda backends, refresh=False: {
        "generated_at": 100,
        "cache_ttl_seconds": 60,
        "summary": {"supported": 1, "available": 1, "unavailable": 0},
        "usage": [{
            "backend_id": runtime_id, "backend_name": "Standard",
            "adapter": "mock", "status": "ok", "source": "test",
            "windows": [{
                "key": "weekly", "label": "本周", "used_percent": 100,
                "resets_at": 2_000_000_000, "duration_minutes": 10080,
            }],
        }],
    })

    usage = client.get("/api/runtime/usage?refresh=true")

    assert usage.status_code == 200
    assert usage.json()["role_linkage"]["linked_role_count"] == 1
    assert seeded.get_role("webshop", "dev").enabled is False
    assert seeded.get_role("webshop", "third-party").enabled is True
    overview_role = next(
        role for role in client.get("/api/projects/webshop/overview")
        .json()["roles"] if role["id"] == "dev")
    assert overview_role["usage_auto_disabled"] is True
    assert overview_role["usage_disabled_until"] == 2_000_000_000

    body = seeded.get_role("webshop", "dev").to_dict()
    body["usage_linkage_enabled"] = False
    disabled = client.post("/api/roles", json=body)

    assert disabled.status_code == 200
    assert seeded.get_role("webshop", "dev").enabled is True


def test_project_role_form_can_import_global_template(client):
    html = client.get("/").text
    js = client.get("/assets/js/roles.js").text
    router = client.get("/assets/js/router.js").text
    sidebar = client.get("/assets/js/sidebar.js").text
    ui = client.get("/assets/js/ui.js").text
    assert "新增角色时也可从全局角色预填" in html
    assert "启停开关只控制本项目的新任务且不解除全局继承" in html
    assert "从全局角色预填（可选）" in js
    assert "resetRoleToGlobal" in js
    assert "恢复继承全局" in js
    assert "importGlobalRoleTemplate" in js
    assert "globalRoleTemplates().find" in js
    assert "项目中已存在角色" in js
    assert "确认覆盖角色" in js
    assert "角色已覆盖" in js
    assert "/api/roles/${encodeURIComponent(id)}/enabled" in js
    assert "已在运行的任务不会中断" in js
    assert "activeProjRoles().map" in router
    assert "activeProjRoles().filter" in sidebar
    assert "const activeProjRoles" in ui
    assert "roleUsageLinkageField" in ui
    assert "rf-usage-linkage" in ui
    assert "usage_linkage_enabled" in js
    settings_runtime = client.get("/assets/js/settings-runtime.js").text
    assert "roleUsageLinkageField(role)" in settings_runtime
    assert "usage_linkage_enabled" in settings_runtime


def test_role_settings_expose_selective_file_import_export_with_overwrite_preview(client):
    html = client.get("/").text
    js = client.get("/assets/js/roles.js").text
    css = client.get("/assets/css/app.css").text
    openapi = client.get("/openapi.json").json()["paths"]
    assert "chooseRoleImportFile('project')" in html
    assert "openRoleExportDialog('project')" in html
    assert "chooseRoleImportFile('global')" in html
    assert "openRoleExportDialog('global')" in html
    assert 'const ROLE_FILE_FORMAT = "missioncrew.roles"' in js
    assert 'data-role-transfer-index="${index}"' in js
    assert "将覆盖现有角色" in js
    assert "不会覆盖现有角色" in js
    assert "overwrite_ids" in js
    assert "role-transfer-name" in js
    assert ".form .role-transfer-item { display: flex" in css
    assert ".role-transfer-main { display: flex" in css
    assert "/api/roles/import" in openapi
    assert "/api/role-templates/import" in openapi


# ---- 模型清单来自 runtime(仿 Multica 动态发现) ----

def test_backend_models_endpoint_merges_own_list_and_runtime(client, seeded, monkeypatch):
    from missioncrew.runtime import adapters
    seeded.put_backend(Backend(
        id="listed", name="listed", adapter="mock", models=["small"]))
    monkeypatch.setattr(adapters, "list_runtime_model_catalog",
                        lambda b, timeout=25: (["dyn/alpha", "dyn/beta"], {}))
    d = client.get("/api/backends/listed/models").json()
    assert d["configured"] == ["small"]                       # 工具自带清单
    assert d["discovered"] == ["dyn/alpha", "dyn/beta"]       # runtime 动态目录
    assert d["efforts"] == {}                                 # 该工具不自报按模型档位
    assert client.get("/api/backends/ghost/models").status_code == 404


def test_backend_models_cache_refresh_and_update_invalidation(client, seeded, monkeypatch):
    """目录缓存 10 分钟;?refresh=true 立即重探,工具更新后缓存作废。

    工具的模型目录会在 CLI 没升级时变化(grok 联网续期时从 xAI 刷新自己的
    models_cache.json),所以角色编辑器需要一条不等缓存过期的重探入口。"""
    from missioncrew.runtime import adapters
    seeded.put_backend(Backend(id="kimi", name="kimi", adapter="kimi",
                               binary_path="/usr/bin/kimi", version="0.43.1"))
    live = {"models": ["k2"]}
    probes = []

    def fake_catalog(b, timeout=25):
        probes.append(b.id)
        return list(live["models"]), {}

    monkeypatch.setattr(adapters, "list_runtime_model_catalog", fake_catalog)
    assert client.get("/api/backends/kimi/models").json()["discovered"] == ["k2"]
    live["models"] = ["k3", "k2"]                              # 厂商放出新模型
    assert client.get("/api/backends/kimi/models").json()["discovered"] == ["k2"]   # 缓存内复用
    refreshed = client.get("/api/backends/kimi/models?refresh=true").json()
    assert refreshed["discovered"] == ["k3", "k2"]
    assert probes == ["kimi", "kimi"]

    # 工具更新后作废缓存:下一次普通查询就重探,不必等 10 分钟
    live["models"] = ["k4", "k3", "k2"]
    monkeypatch.setattr(adapters, "run_update", lambda b, timeout=600: (True, "done"))
    monkeypatch.setattr("missioncrew.runtime.manager.shutil.which",
                        lambda name: "/usr/bin/kimi")
    monkeypatch.setattr(adapters, "_cli_version", lambda binary: "0.43.2")
    assert client.post("/api/backends/kimi/update").json()["version"] == "0.43.2"
    assert client.get("/api/backends/kimi/models").json()["discovered"] == ["k4", "k3", "k2"]
    assert probes == ["kimi"] * 3


def test_role_editors_offer_model_catalog_refresh(client):
    """模型清单在页面内只复用 10 分钟,项目角色与全局模板两个编辑器都有强制重探入口。"""
    roles = client.get("/assets/js/roles.js").text
    settings_runtime = client.get("/assets/js/settings-runtime.js").text
    css = client.get("/assets/css/app.css").text
    assert "const MODEL_CATALOG_TTL_MS = 10 * 60 * 1000" in roles
    assert 'onclick="refreshModelOptions(true)"' in roles
    assert '"?refresh=true"' in roles
    assert "${modelCatalogLabel()}" in roles
    assert "${modelCatalogLabel()}" in settings_runtime
    assert ".form .label-with-action { display: flex; align-items: baseline" in css


def test_claude_splits_aliases_and_versioned_ids():
    """claude 无枚举命令:别名进工具自带清单,带版本号的型号才归 runtime 目录。"""
    from missioncrew.runtime import adapters
    own = adapters.KNOWN_MODELS["claude_code"]
    assert own == ["", "haiku", "sonnet", "opus", "fable"]     # CLI 默认排第一
    catalog = adapters.list_runtime_models(
        Backend(id="c", name="c", adapter="claude_code"))
    assert all(m.startswith("claude-") for m in catalog)       # 目录里没有别名
    assert {"claude-opus-5", "claude-sonnet-5", "claude-fable-5",
            "claude-opus-4-8"} <= set(catalog)


def test_save_role_accepts_runtime_discovered_model(client, seeded, monkeypatch):
    from missioncrew.runtime import adapters
    seeded.put_backend(Backend(
        id="laddered", name="laddered", adapter="mock", models=["small"]))
    monkeypatch.setattr(adapters, "list_runtime_model_catalog",
                        lambda b, timeout=25: (["dyn/alpha"], {}))
    ok = client.post("/api/roles", json={
        "id": "dyn-user", "project_id": "webshop", "runtime_id": "laddered",
        "model": "dyn/alpha"})
    assert ok.status_code == 200                              # 阶梯外但 runtime 提供
    bad = client.post("/api/roles", json={
        "id": "bad-user", "project_id": "webshop", "runtime_id": "laddered",
        "model": "nonexistent-model"})
    assert bad.status_code == 400                             # 两个目录都没有:拒绝
    # 空模型 = CLI 默认,即使配置阶梯非空且不含空名条目也总是合法
    cli_default = client.post("/api/roles", json={
        "id": "cli-default", "project_id": "webshop", "runtime_id": "laddered"})
    assert cli_default.status_code == 200
    assert cli_default.json()["model"] == ""


def test_save_role_validates_effort_against_selected_model(client, seeded, monkeypatch):
    """工具自报按模型档位时按模型校验:CLI 对越界档位静默回落,只能在保存时拦。"""
    from missioncrew.runtime import adapters
    seeded.put_backend(Backend(
        id="reasoner", name="reasoner", adapter="mock", models=["big", "small"]))
    monkeypatch.setattr(
        adapters, "list_runtime_model_catalog",
        lambda b, timeout=25: (["big", "small"],
                               {"big": ["low", "medium", "high"],
                                "small": ["low", "medium"]}))

    ok = client.post("/api/roles", json={
        "id": "big-high", "project_id": "webshop", "runtime_id": "reasoner",
        "model": "big", "effort": "high"})
    assert ok.status_code == 200 and ok.json()["effort"] == "high"

    bad = client.post("/api/roles", json={
        "id": "small-high", "project_id": "webshop", "runtime_id": "reasoner",
        "model": "small", "effort": "high"})
    assert bad.status_code == 400
    assert "small" in bad.json()["detail"]                    # 报清楚是哪个模型
    assert "low/medium" in bad.json()["detail"]               # 以及该模型可选什么

    # 模型留空(CLI 默认):不知道最终跑哪个模型,按 adapter 级档位放行
    cli_default = client.post("/api/roles", json={
        "id": "default-high", "project_id": "webshop", "runtime_id": "reasoner",
        "effort": "high"})
    assert cli_default.status_code == 200


def test_role_editor_recomputes_effort_when_model_changes(client):
    """换模型要重算 effort 下拉,否则用户看到的是上一个模型的档位。"""
    js = client.get("/assets/js/roles.js").text
    assert 'id="rf-model" onchange="refreshEffortOptions()"' in js
    assert "modelCatalogCache[bid]?.efforts?.[model]" in js


def test_save_role_rejects_disabled_runtime(client, seeded):
    seeded.put_backend(Backend(id="paused", name="停用中", adapter="mock",
                               enabled=False))
    r = client.post("/api/roles", json={
        "id": "on-paused", "project_id": "webshop", "runtime_id": "paused"})
    assert r.status_code == 400 and "已停用" in r.json()["detail"]


# ---- 角色排序:项目内手工顺序,影响设置页/侧栏/名册 ----

def test_seeded_roles_follow_template_order_not_alphabetical(seeded):
    assert [r.id for r in seeded.list_roles("webshop")][:3] == ["lead", "dev", "reviewer"]


def test_reorder_roles_api(client, seeded):
    ids = [r.id for r in seeded.list_roles("webshop")]
    ids.append(ids.pop(0))       # 第一个角色移到末尾
    assert client.post("/api/roles/reorder",
                       json={"project_id": "webshop", "ids": ids}).status_code == 200
    assert [x.id for x in seeded.list_roles("webshop")] == ids
    # 不完整或含未知 id:整体拒绝,顺序不变
    bad = client.post("/api/roles/reorder", json={"project_id": "webshop", "ids": ids[:-1]})
    ghost = client.post("/api/roles/reorder",
                        json={"project_id": "webshop", "ids": [*ids[:-1], "ghost"]})
    assert bad.status_code == 400 and ghost.status_code == 400
    assert [x.id for x in seeded.list_roles("webshop")] == ids


def test_new_role_appended_and_edit_keeps_position(client, seeded):
    p = {"project_id": "webshop", "runtime_id": "std-1", "model": "pro"}
    client.post("/api/roles", json={"id": "newbie", **p})
    assert seeded.list_roles("webshop")[-1].id == "newbie"
    # 编辑已有角色(请求不带 sort_order)不改变它的位置
    first = seeded.list_roles("webshop")[0]
    client.post("/api/roles", json={"id": first.id, "name": "改名", **p})
    roles = seeded.list_roles("webshop")
    assert roles[0].id == first.id and roles[0].name == "改名"


# ---- effort(推理力度):仅支持的 runtime 可配,并注入本次执行 ----

def test_role_effort_saved_only_for_supporting_runtime(client, seeded):
    p = {"project_id": "webshop", "runtime_id": "std-1", "model": "pro"}
    # 种子后端是 mock 适配器,支持 low/medium/high
    ok = client.post("/api/roles", json={"id": "deep", "effort": "high", **p})
    assert ok.status_code == 200 and ok.json()["effort"] == "high"
    bad = client.post("/api/roles", json={"id": "deep2", "effort": "extreme", **p})
    assert bad.status_code == 400 and "effort" in bad.json()["detail"]
    # 不支持 effort 的适配器:非空拒绝,空值(CLI 默认)放行
    seeded.put_backend(Backend(id="plain", name="plain", adapter="opencode"))
    deny = client.post("/api/roles", json={
        "id": "on-plain", "project_id": "webshop", "runtime_id": "plain",
        "effort": "high"})
    assert deny.status_code == 400 and "不支持 effort" in deny.json()["detail"]
    empty = client.post("/api/roles", json={
        "id": "on-plain", "project_id": "webshop", "runtime_id": "plain"})
    assert empty.status_code == 200 and empty.json()["effort"] == ""


def test_role_effort_flows_into_execution_config(seeded):
    seeded.put_role(Role(id="deep", project_id="webshop", name="深想",
                         runtime_id="std-1", model="pro", effort="high"))
    chat = ChatEngine(seeded, max_workers=2)
    channel = seeded.get_channel("general")
    role = seeded.get_role("webshop", "deep")
    backend, reason = chat._pick_backend(channel, role)
    assert "effort=high" in reason
    cfg = chat._assemble(channel, role, backend, msg_id=0)
    assert cfg.effort == "high"
    assert "/effort=high" in cfg.prompt          # 固定执行组合对角色可见


def test_effort_rendered_into_cli_commands():
    from missioncrew.runtime import adapters
    claude = adapters.render_command(adapters.DEFAULT_COMMANDS["claude_code"],
                                     "work", "opus", "/docs", effort="high")
    assert claude[claude.index("--effort") + 1] == "high"
    codex = adapters.render_command(adapters.DEFAULT_COMMANDS["codex"],
                                    "work", "gpt-test", "/docs", effort="xhigh")
    assert codex[codex.index("-c") + 1] == "model_reasoning_effort=xhigh"
    # 空 effort:占位符连同紧邻标志一起移除,回到 CLI 默认
    plain = adapters.render_command(adapters.DEFAULT_COMMANDS["claude_code"],
                                    "work", "opus", "/docs")
    assert "--effort" not in plain and all("{effort}" not in t for t in plain)
    plain_codex = adapters.render_command(adapters.DEFAULT_COMMANDS["codex"],
                                          "work", "", "")
    assert "-c" not in plain_codex and plain_codex[-1] == "work"


def test_traits_endpoint_exposes_effort_options(client):
    d = client.get("/api/traits").json()
    assert d["effort_options"]["claude_code"] == ["low", "medium", "high", "xhigh", "max"]
    assert "mock" in d["effort_options"]


# ---- 执行组合在定义时固定,不做运行时路由 ----

def test_unbound_role_gets_clear_error(seeded):
    seeded.put_role(Role(id="ghost-rt", project_id="webshop", name="幽灵",
                         capabilities=["multimodal"]))   # 异常状态:未绑定 runtime
    chat = ChatEngine(seeded, max_workers=2)
    backend, reason = chat._pick_backend(seeded.get_channel("general"),
                                         seeded.get_role("webshop", "ghost-rt"))
    assert backend is None and "未绑定 runtime" in reason


def test_set_role_runtime_action_no_longer_supported(seeded):
    """主控只在预定义角色中选人,不再有改绑 runtime 的控制动作。"""
    chat = ChatEngine(seeded, max_workers=2)
    before = seeded.get_role("webshop", "dev")
    reply = chat._apply_orchestrator_actions(
        seeded.get_project("webshop"), "lead",
        '<missioncrew-action>{"action":"set_role_runtime","role":"dev",'
        '"runtime":"exp-1","model":"ultra"}</missioncrew-action>',
        root_id=1, depth=0)
    assert "不支持的动作" in reply
    after = seeded.get_role("webshop", "dev")
    assert (after.runtime_id, after.model) == (before.runtime_id, before.model)


# ---- 聊天角色栏的悬停卡片 ----

WEB = Path(__file__).resolve().parents[1] / "missioncrew" / "web"


def test_chat_role_bar_buttons_open_hover_card_instead_of_title():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    router = (WEB / "js" / "router.js").read_text(encoding="utf-8")
    card = (WEB / "js" / "role-card.js").read_text(encoding="utf-8")
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")

    assert 'src="/assets/js/role-card.js"' in html
    bar = router[router.index('getElementById("role-bar").innerHTML'):]
    bar = bar[:bar.index("refreshRuntimeIndicators()")]
    assert 'data-role-card="${esc(r.id)}"' in bar
    assert "title=" not in bar            # 原生提示会和卡片叠着出现
    for function in ("roleCardHtml", "showRoleCard", "positionRoleCard", "hideRoleCard"):
        assert f"function {function}" in card
    assert "miniMarkdown(" in card        # 描述与文档预览同一渲染器
    assert ".role-hover-card" in css


def test_role_hover_card_renders_profile_with_markdown_description():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute the browser role card renderer")
    role = {
        "id": "dev", "name": "开发 <b>", "color": "#3564d7", "enabled": True,
        "runtime_id": "cc-1", "model": "opus", "effort": "high",
        "capabilities": ["coding", "web_search"], "preference": "后端 & Python",
        "usage_linkage_enabled": True,
        "description": "## 定位\n\n负责 **实现**。\n\n- 先读 `AGENTS.md`\n- 再写代码",
    }
    script = r"""
const fs = require("fs"), vm = require("vm");
const [markdownJs, cardJs, roleJson] = process.argv.slice(1);
const noop = () => {};
const context = {
  location: { origin: "http://localhost" },
  document: { addEventListener: noop }, window: { addEventListener: noop },
  esc: v => String(v ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]),
  overview: { backends: [{ id: "cc-1", name: "Claude Code" }] },
  projObj: () => ({ orchestrator_role_id: "dev" }),
  traitMeta: { abilities: { coding: "代码执行", web_search: "联网检索" } },
  roleDisabledReason: () => "",
  roleConcurrencyPill: () => "",
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(markdownJs, "utf8"), context);
vm.runInContext(fs.readFileSync(cardJs, "utf8"), context);
process.stdout.write(vm.runInContext(`roleCardHtml(${roleJson})`, context));
"""
    result = subprocess.run(
        [node, "-e", script, str(WEB / "js" / "markdown.js"),
         str(WEB / "js" / "role-card.js"), json.dumps(role)],
        text=True, capture_output=True, check=True)
    html = result.stdout
    assert "<b>@dev</b>" in html and "开发 &lt;b&gt;" in html
    assert "主控" in html and "用量联动" in html
    assert "Claude Code / opus / effort high" in html      # runtime 显示名而非 id
    assert html.count('<span class="pill">') == 2 + 1      # 两个能力 + 用量联动
    assert "后端 &amp; Python" in html
    assert ">定位</h2>" in html and "<strong>实现</strong>" in html
    assert "<li>" in html and "<code>AGENTS.md<button" in html


def test_manual_only_role_round_trips_and_cannot_be_orchestrator(client, seeded):
    """仅人工点名是角色自身的开关:项目角色与全局模板都能保存;主控不能开启。"""
    body = seeded.get_role("webshop", "expert").to_dict()
    body["manual_only"] = True
    assert client.post("/api/roles", json=body).status_code == 200
    assert seeded.get_role("webshop", "expert").manual_only is True
    overview_role = next(
        role for role in client.get("/api/projects/webshop/overview")
        .json()["roles"] if role["id"] == "expert")
    assert overview_role["manual_only"] is True

    lead = seeded.get_role("webshop", "lead").to_dict()
    lead["manual_only"] = True
    rejected = client.post("/api/roles", json=lead)
    assert rejected.status_code == 409
    assert "不能设为仅人工点名" in rejected.json()["detail"]
    assert seeded.get_role("webshop", "lead").manual_only is False
    imported = client.post("/api/roles/import", json={
        "project_id": "webshop", "roles": [lead], "overwrite_ids": ["lead"],
    })
    assert imported.status_code == 409
    assert seeded.get_role("webshop", "lead").manual_only is False

    project = seeded.get_project("webshop").to_dict()
    project["orchestrator_role_id"] = "expert"
    selected = client.post("/api/projects", json=project)
    assert selected.status_code == 400
    assert "仅人工点名的角色不能作为主控" in selected.json()["detail"]
    assert seeded.get_project("webshop").orchestrator_role_id == "lead"

    template = client.get("/api/role-templates").json()[1]
    template["manual_only"] = True
    assert client.post("/api/role-templates", json=template).status_code == 200
    assert seeded.get_role_template(template["id"]).manual_only is True

    ui = client.get("/assets/js/ui.js").text
    assert "roleManualOnlyField" in ui and "rf-manual-only" in ui
    for name in ("roles.js", "settings-runtime.js", "role-card.js", "router.js"):
        assert "manual_only" in client.get(f"/assets/js/{name}").text, name
    assert ("!role.manual_only || role.id === selectedId"
            in client.get("/assets/js/settings-project.js").text)
