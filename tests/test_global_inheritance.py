"""全局设置继承-覆盖模式测试：全局角色、全局准则、全局 Skills。"""
from __future__ import annotations

import io
from pathlib import Path
import sqlite3
import zipfile

from fastapi.testclient import TestClient
import pytest

from missioncrew.api import create_app
from missioncrew.collab.chat import ChatEngine
from missioncrew.collab.documents import library_for
from missioncrew.collab.project_context import (guideline_context_dir,
                                                project_allowed_dirs,
                                                project_resource_versions,
                                                render_project_context)
from missioncrew.collab.skills import (global_skill_library_dir,
                                       project_skill_library_dir,
                                       skill_context_dir)
from missioncrew.core.models import Backend, Project, Role
from missioncrew.core.store import Store


def _client(_store: Store | None = None) -> TestClient:
    return TestClient(create_app())


def _agent_call(client: TestClient, store: Store, role_id: str, action: str, arguments: dict):
    chat = ChatEngine(store)
    channel = store.get_channel("general")
    root_id = store.add_message(channel.id, "human", "human", f"@{role_id} check", [role_id])
    run_id = store.add_chat_run(channel.id, role_id, root_id, root_id, 0)
    store.update_chat_run(run_id, "running", backend_id="std-1")
    cfg = chat._assemble(
        channel, store.get_role("webshop", role_id), store.get_backend("std-1"),
        root_id, run_id=run_id,
    )
    token = Path(cfg.env["MISSIONCREW_AGENT_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    return client.post(
        "/api/agent/v1/actions",
        headers={"Authorization": f"Bearer {token}"},
        json={"action": action, "arguments": arguments},
    )


def _make_skill_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            zf.writestr(rel, content)
    return buf.getvalue()


def test_global_role_inherit_override_reset_and_guards(seeded):
    client = _client(seeded)
    # 新项目自动继承全部全局角色，不写入 roles 表
    assert client.post("/api/projects", json={"id": "alpha", "name": "Alpha"}).status_code == 200
    assert seeded.list_project_roles("alpha") == []

    # 列表返回继承/覆盖标记
    alpha_roles = {r["id"]: r for r in client.get("/api/projects/alpha/overview").json()["roles"]}
    assert alpha_roles["dev"]["inherited"] is True
    assert alpha_roles["dev"]["overridden"] is False
    assert alpha_roles["dev"]["has_global"] is True

    # 项目内切换启停与排序不破坏配置继承
    assert client.post("/api/roles/dev/enabled", json={
        "project_id": "alpha", "enabled": False,
    }).status_code == 200
    ids = [r["id"] for r in client.get("/api/projects/alpha/overview").json()["roles"]]
    reordered = [ids[0], ids[2], ids[1], *ids[3:]]
    assert client.post("/api/roles/reorder", json={
        "project_id": "alpha", "ids": reordered,
    }).status_code == 200
    assert seeded.list_project_roles("alpha") == []
    assert seeded.get_role("alpha", "dev").enabled is False

    # 编辑全局 dev -> 实时反映到 alpha（并保留 alpha 的本地停用状态和排序）
    global_dev = seeded.get_role_template("dev").to_dict()
    global_dev["name"] = "全局开发 v2"
    global_dev["description"] = "最新的全局开发说明"
    assert client.post("/api/role-templates", json=global_dev).status_code == 200
    dev_in_alpha = seeded.get_role("alpha", "dev")
    assert dev_in_alpha.name == "全局开发 v2"
    assert dev_in_alpha.description == "最新的全局开发说明"
    assert dev_in_alpha.enabled is False
    assert [r.id for r in seeded.list_roles("alpha")] == reordered

    # 项目修改 dev -> 转为项目覆盖，不再跟随全局变化
    override = dev_in_alpha.to_dict()
    override["name"] = "Alpha 专属开发"
    assert client.post("/api/roles", json=override).status_code == 200
    alpha_roles = {r["id"]: r for r in client.get("/api/projects/alpha/overview").json()["roles"]}
    assert alpha_roles["dev"]["inherited"] is False
    assert alpha_roles["dev"]["overridden"] is True
    assert alpha_roles["dev"]["has_global"] is True

    global_dev["name"] = "全局开发 v3"
    assert client.post("/api/role-templates", json=global_dev).status_code == 200
    assert seeded.get_role("alpha", "dev").name == "Alpha 专属开发"
    assert seeded.get_role("webshop", "dev").name == "全局开发 v3"

    # 恢复继承全局 -> 重新跟随全局 v3，同时保留本地启用状态
    reset = client.post("/api/roles/dev/reset", json={"project_id": "alpha"})
    assert reset.status_code == 200
    assert reset.json()["name"] == "全局开发 v3"
    assert reset.json()["inherited"] is True
    assert reset.json()["overridden"] is False
    assert seeded.get_role("alpha", "dev").name == "全局开发 v3"

    # 正在被某项目继承为主控的全局角色不能在全局删除或设为仅人工点名
    lead_tpl = seeded.get_role_template("lead").to_dict()
    lead_tpl["manual_only"] = True
    blocked_manual = client.post("/api/role-templates", json=lead_tpl)
    assert blocked_manual.status_code == 409 and "继承为主控" in blocked_manual.json()["detail"]
    blocked_delete = client.delete("/api/role-templates/lead")
    assert blocked_delete.status_code == 409 and "继承为主控" in blocked_delete.json()["detail"]

    # 删除未当主控的全局角色：继承项目移除它，已覆盖项目保留自己的副本
    reviewer_override = seeded.get_role("alpha", "reviewer").to_dict()
    reviewer_override["name"] = "Alpha 审查员"
    assert client.post("/api/roles", json=reviewer_override).status_code == 200
    assert client.delete("/api/role-templates/reviewer").status_code == 200
    assert seeded.get_role("webshop", "reviewer") is None
    assert seeded.get_role("alpha", "reviewer").name == "Alpha 审查员"
    # 删除全局角色后，原覆盖项变为普通项目独有角色（has_global=False），不可 reset 但可删除
    assert client.post("/api/roles/reviewer/reset", json={"project_id": "alpha"}).status_code == 404
    assert client.delete("/api/roles/reviewer", params={"project_id": "alpha"}).status_code == 200


def test_legacy_roles_db_migrates_untouched_copies_to_inheritance(tmp_path):
    """老库升级时：与全局模板字段一致的项目角色迁为继承，定制过的保留为项目覆盖。"""
    db_path = tmp_path / "legacy.sqlite3"
    # 先用当前 Store 建表，再清空迁移标志并手工写入旧式全量复制行
    store = Store(db_path)
    store.put_backend(Backend(id="std-1", name="Mock", adapter="mock", enabled=True))
    tpl_lead = Role(id="lead", project_id="", name="主控", runtime_id="std-1", sort_order=10)
    tpl_dev = Role(id="dev", project_id="", name="开发", runtime_id="std-1", sort_order=20)
    tpl_qa = Role(id="qa", project_id="", name="测试", runtime_id="std-1", sort_order=30)
    for role in (tpl_lead, tpl_dev, tpl_qa):
        store.put_role_template(role)
    store.put_project(Project(id="p1", name="P1", orchestrator_role_id="lead"))
    # lead：与全局完全一致，但自定义了 sort_order=50
    store.put_role(Role(id="lead", project_id="p1", name="主控", runtime_id="std-1", sort_order=50))
    # dev：与全局一致，但在本项目停用
    store.put_role(Role(id="dev", project_id="p1", name="开发", runtime_id="std-1",
                        enabled=False, sort_order=20))
    # qa：项目里改过 name -> 应保留为项目覆盖
    store.put_role(Role(id="qa", project_id="p1", name="P1 专属测试", runtime_id="std-1",
                        sort_order=30))
    # 清除迁移标记并重新打开 Store 触发一次性迁移
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM schema_meta WHERE key = 'roles_inheritance_migrated'")
        conn.commit()

    migrated = Store(db_path)
    explicit = {r.id for r in migrated.list_project_roles("p1")}
    assert explicit == {"qa"}
    # lead 和 dev 仍可查到，并保留了原来的 disabled 和 sort_order
    assert migrated.get_role("p1", "lead").sort_order == 50
    assert migrated.get_role("p1", "dev").enabled is False
    assert migrated.get_role("p1", "qa").name == "P1 专属测试"
    # 现在改全局 dev 名字，p1 的 dev 会实时跟随，同时保持停用状态
    tpl_dev.name = "全局开发新版"
    migrated.put_role_template(tpl_dev)
    assert migrated.get_role("p1", "dev").name == "全局开发新版"
    assert migrated.get_role("p1", "dev").enabled is False
    # qa 仍是项目覆盖，不受全局修改影响
    tpl_qa.name = "全局测试新版"
    migrated.put_role_template(tpl_qa)
    assert migrated.get_role("p1", "qa").name == "P1 专属测试"


def test_global_guidelines_inherit_override_reset_history_and_workspace(seeded):
    client = _client(seeded)
    assert client.post("/api/projects", json={"id": "beta", "name": "Beta"}).status_code == 200

    # 创建全局准则
    v1_md = "---\nname: security-baseline\ndescription: 安全基线\n---\n\n禁止硬编码密钥。\n"
    created = client.post("/api/global/guidelines", json={"markdown": v1_md})
    assert created.status_code == 200
    assert created.json()["scope"] == "global"
    assert len(created.json()["revision"]) == 40

    # 全局总览带薄条目（无全文、带指纹），且不包含在 project.guidelines 里
    overview = client.get("/api/overview").json()
    global_item = next(g for g in overview["global_guidelines"] if g["name"] == "security-baseline")
    assert "markdown" not in global_item and global_item["markdown_fingerprint"]
    webshop_ov = next(p for p in overview["projects"] if p["id"] == "webshop")
    assert all(g["name"] != "security-baseline" for g in webshop_ov["guidelines"])

    # 所有项目都继承该全局准则，且已物化到项目实时视图 & Prompt & 资源版本
    for pid in ("webshop", "beta"):
        items = {g["name"]: g for g in client.get(f"/api/projects/{pid}/guidelines").json()}
        assert items["security-baseline"]["inherited"] is True
        assert items["security-baseline"]["overridden"] is False
        assert items["security-baseline"]["enabled"] is True
        file_path = guideline_context_dir(seeded.get_project(pid)) / "security-baseline.md"
        assert file_path.is_file() and "禁止硬编码密钥" in file_path.read_text(encoding="utf-8")

    # /api/projects 回传项目整对象不会把全局准则落成项目覆盖
    assert client.post("/api/projects", json=webshop_ov).status_code == 200
    assert all(g.name != "security-baseline" for g in seeded.get_project("webshop").guidelines)

    # 项目本地停用不解除继承，且从视图移除；beta 不受影响
    assert client.post(
        "/api/projects/webshop/guidelines/security-baseline/enabled",
        json={"enabled": False},
    ).status_code == 200
    assert "security-baseline" in client.get("/api/projects/webshop/overview").json()["disabled_global_guidelines"]
    assert not (guideline_context_dir(seeded.get_project("webshop")) / "security-baseline.md").exists()
    assert (guideline_context_dir(seeded.get_project("beta")) / "security-baseline.md").is_file()

    # 全局更新 v2 -> beta 立即同步，webshop 仍停用但记录新指纹，重新启用后立即看到 v2
    v2_md = "---\nname: security-baseline\ndescription: 安全基线 v2\n---\n\n禁止硬编码密钥与明文密码。\n"
    updated = client.post("/api/global/guidelines", json={
        "original_name": "security-baseline", "markdown": v2_md,
    })
    assert updated.status_code == 200
    assert "明文密码" in (guideline_context_dir(seeded.get_project("beta")) / "security-baseline.md").read_text(encoding="utf-8")
    assert client.post(
        "/api/projects/webshop/guidelines/security-baseline/enabled",
        json={"enabled": True},
    ).status_code == 200
    assert "明文密码" in (guideline_context_dir(seeded.get_project("webshop")) / "security-baseline.md").read_text(encoding="utf-8")

    # 全局历史、比较、恢复
    hist = client.get("/api/global/guidelines/security-baseline/history").json()
    assert len(hist) == 2
    comp = client.post("/api/global/guidelines/security-baseline/compare", json={
        "from_revision": hist[1]["revision"], "to_revision": hist[0]["revision"],
    }).json()
    assert comp["identical"] is False
    # 项目内不能删除未覆盖的全局准则
    assert client.delete("/api/projects/webshop/guidelines/security-baseline").status_code == 409

    # 项目内保存同名准则 -> 成为项目覆盖，脱离全局更新；Prompt 反映覆盖版
    override_md = "---\nname: security-baseline\ndescription: Webshop 专用安全基线\n---\n\n仅 Webshop 规则。\n"
    assert client.post("/api/projects/webshop/guidelines", json={
        "original_name": "security-baseline", "markdown": override_md,
    }).status_code == 200
    ws_item = client.get("/api/projects/webshop/guidelines/security-baseline").json()
    assert ws_item["overridden"] is True and ws_item["inherited"] is False
    assert "仅 Webshop 规则" in (guideline_context_dir(seeded.get_project("webshop")) / "security-baseline.md").read_text(encoding="utf-8")

    # 全局再改 v3 -> beta 跟着变，webshop 保持覆盖版
    v3_md = "---\nname: security-baseline\ndescription: 安全基线 v3\n---\n\n全局 v3 规则。\n"
    assert client.post("/api/global/guidelines", json={
        "original_name": "security-baseline", "markdown": v3_md,
    }).status_code == 200
    assert "全局 v3 规则" in (guideline_context_dir(seeded.get_project("beta")) / "security-baseline.md").read_text(encoding="utf-8")
    assert "仅 Webshop 规则" in (guideline_context_dir(seeded.get_project("webshop")) / "security-baseline.md").read_text(encoding="utf-8")

    # 项目恢复继承全局 -> 覆盖版进回收站，实时视图立刻变回全局 v3
    reset = client.post("/api/projects/webshop/guidelines/security-baseline/reset")
    assert reset.status_code == 200
    assert reset.json()["inherited"] is True
    assert "全局 v3 规则" in (guideline_context_dir(seeded.get_project("webshop")) / "security-baseline.md").read_text(encoding="utf-8")
    assert any(i["resource_type"] == "guideline" and i["resource_id"] == "security-baseline"
               for i in client.get("/api/projects/webshop/recycle-bin").json()["items"])

    # Agent Tool: list 包含继承项，delete 继承项报错
    list_resp = _agent_call(client, seeded, "lead", "guideline.list", {})
    assert list_resp.status_code == 200
    assert any(g["name"] == "security-baseline" and g["inherited"] is True
               for g in list_resp.json()["result"]["guidelines"])
    del_resp = _agent_call(client, seeded, "lead", "guideline.delete",
                           {"name": "security-baseline"})
    assert del_resp.status_code == 409 and "继承自全局" in del_resp.json()["error"]["message"]

    # 全局删除 -> 未覆盖项目视图消失
    assert client.delete("/api/global/guidelines/security-baseline").status_code == 200
    assert not (guideline_context_dir(seeded.get_project("beta")) / "security-baseline.md").exists()
    assert not (guideline_context_dir(seeded.get_project("webshop")) / "security-baseline.md").exists()


def test_global_skills_inherit_override_companion_files_reset_and_workspace(seeded):
    client = _client(seeded)
    assert client.post("/api/projects", json={"id": "gamma", "name": "Gamma"}).status_code == 200

    # 通过 ZIP 导入全局 Skill（含 scripts/ 与 references/ 附属文件）
    zip_bytes = _make_skill_zip({
        "shared-lint/SKILL.md": "---\nname: Shared Lint\ndescription: 全局代码检查\n---\n\nRun `scripts/check.sh`.\n",
        "shared-lint/scripts/check.sh": "#!/bin/sh\necho global-ok\n",
        "shared-lint/references/rules.md": "# Global lint rules\n",
    })
    imported = client.post(
        "/api/global/skills/import-zip",
        content=zip_bytes,
        headers={"Content-Type": "application/zip", "X-MissionCrew-Filename": "shared-lint.zip"},
    )
    assert imported.status_code == 200
    assert imported.json()["imported"] == ["shared-lint"]

    # 全局总览薄结构 & 相对符号链接物化到各项目
    overview = client.get("/api/overview").json()
    g_skill = next(s for s in overview["global_skills"] if s["id"] == "shared-lint")
    assert "instructions" not in g_skill and g_skill["instructions_fingerprint"]

    for pid in ("webshop", "gamma"):
        project = seeded.get_project(pid)
        link = skill_context_dir(project) / "shared-lint"
        assert link.is_symlink()
        # 必须是相对路径符号链接，支持 MISSIONCREW_HOME 搬迁
        assert not link.readlink().is_absolute()
        assert (link / "SKILL.md").is_file()
        assert (link / "scripts" / "check.sh").is_file()
        allowed = project_allowed_dirs(project, library_for(pid), store=seeded)
        assert str(global_skill_library_dir().resolve()) in allowed
        prompt_ctx = render_project_context(project, library_for(pid), store=seeded)
        assert "shared-lint" in prompt_ctx and "全局代码检查" in prompt_ctx

    # 项目读取继承全局 Skill 的包内文件与历史
    file_resp = client.get("/api/projects/webshop/skills/shared-lint/file",
                           params={"path": "references/rules.md"})
    assert file_resp.status_code == 200 and "Global lint rules" in file_resp.json()["content"]
    assert len(client.get("/api/projects/webshop/skills/shared-lint/history").json()) >= 1
    assert client.delete("/api/projects/webshop/skills/shared-lint").status_code == 409

    # 项目本地停用不解除继承
    assert client.post(
        "/api/projects/webshop/skills/shared-lint/enabled", json={"enabled": False},
    ).status_code == 200
    assert not (skill_context_dir(seeded.get_project("webshop")) / "shared-lint").exists()
    assert (skill_context_dir(seeded.get_project("gamma")) / "shared-lint").is_symlink()
    assert client.post(
        "/api/projects/webshop/skills/shared-lint/enabled", json={"enabled": True},
    ).status_code == 200

    # 在 webshop 中编辑 SKILL.md -> 创建项目覆盖，并且保留从全局复制来的 scripts/ 与 references/
    override_md = "---\nname: Webshop Lint\ndescription: Webshop 定制检查\n---\n\nUse custom check.\n"
    saved = client.post("/api/projects/webshop/skills", json={
        "id": "shared-lint", "markdown": override_md, "enabled": True,
    })
    assert saved.status_code == 200
    ws_dir = project_skill_library_dir("webshop") / "shared-lint"
    assert (ws_dir / "scripts" / "check.sh").read_text(encoding="utf-8").strip().endswith("global-ok")
    assert (ws_dir / "references" / "rules.md").is_file()
    assert (skill_context_dir(seeded.get_project("webshop")) / "shared-lint").resolve() == ws_dir.resolve()

    # 全局更新后，gamma 拿到新版，webshop 保持项目覆盖；资源版本检测反映变化
    before_ver = project_resource_versions(seeded.get_project("gamma"), store=seeded)
    assert client.post("/api/global/skills", json={
        "id": "shared-lint",
        "markdown": "---\nname: Shared Lint v2\ndescription: 全局检查 v2\n---\n\nUpdated global.\n",
        "enabled": True,
    }).status_code == 200
    after_ver = project_resource_versions(seeded.get_project("gamma"), store=seeded)
    assert before_ver["skill:shared-lint"] != after_ver["skill:shared-lint"]
    assert "Updated global" in (skill_context_dir(seeded.get_project("gamma")) / "shared-lint" / "SKILL.md").read_text(encoding="utf-8")
    assert "Use custom check" in (skill_context_dir(seeded.get_project("webshop")) / "shared-lint" / "SKILL.md").read_text(encoding="utf-8")

    # 恢复继承全局 -> 项目覆盖目录进回收站，符号链接指回全局 Skill
    reset = client.post("/api/projects/webshop/skills/shared-lint/reset")
    assert reset.status_code == 200
    assert reset.json()["inherited"] is True
    assert any(i["resource_type"] == "skill" and i["resource_id"] == "shared-lint"
               for i in client.get("/api/projects/webshop/recycle-bin").json()["items"])
    ws_link = skill_context_dir(seeded.get_project("webshop")) / "shared-lint"
    assert ws_link.resolve() == (global_skill_library_dir() / "shared-lint").resolve()
    assert "Updated global" in (ws_link / "SKILL.md").read_text(encoding="utf-8")

    # Agent Tool: skill.list 显示继承状态，skill.delete 拒绝未覆盖全局项
    skill_list = _agent_call(client, seeded, "lead", "skill.list", {})
    assert skill_list.status_code == 200
    assert any(s["id"] == "shared-lint" and s["inherited"] is True
               for s in skill_list.json()["result"]["skills"])
    del_skill = _agent_call(client, seeded, "lead", "skill.delete", {"id": "shared-lint"})
    assert del_skill.status_code == 409 and "继承自全局" in del_skill.json()["error"]["message"]

    # 全局删除 -> 所有继承项目移除符号链接
    assert client.delete("/api/global/skills/shared-lint").status_code == 200
    assert not (skill_context_dir(seeded.get_project("gamma")) / "shared-lint").exists()
    assert not (skill_context_dir(seeded.get_project("webshop")) / "shared-lint").exists()


def test_global_settings_ui_exposes_inheritance_and_global_resources(seeded):
    client = _client(seeded)
    html = client.get("/").text
    settings_js = client.get("/assets/js/settings-runtime.js").text
    configs_js = client.get("/assets/js/project-configs.js").text
    router_js = client.get("/assets/js/router.js").text
    ui_js = client.get("/assets/js/ui.js").text
    ordered_sections = [
        "sec-global-runtimes",
        "sec-global-models",
        "sec-global-roles",
        "sec-global-guidelines",
        "sec-global-skills",
        "global-credential-section",
        "webhook-source-section",
        "notify-settings-section",
    ]
    section_positions = [html.index(f'id="{sec}"') for sec in ordered_sections]
    assert section_positions == sorted(section_positions)
    subnav_positions = [html.index(f"scrollToSec('{sec}')") for sec in ordered_sections]
    assert subnav_positions == sorted(subnav_positions)
    for marker in ("global-guideline-table", "global-skill-table",
                   "guideline-scope-bar", "skill-scope-bar"):
        assert marker in html
    assert "renderGlobalGuidelinesTable" in settings_js
    assert "renderGlobalSkillsTable" in settings_js
    assert "updateInfoIcon" in settings_js
    assert "<th>更新能力</th>" not in settings_js
    assert "runtime-update-tip" in settings_js
    assert "runtime-update-cmd" in settings_js
    assert "openGlobalGuidelineEditor" in configs_js
    assert "openGlobalSkillEditor" in configs_js
    assert "resetProjectGuidelineToGlobal" in configs_js
    assert "resetProjectSkillToGlobal" in configs_js
    assert "/global-settings/guidelines" in router_js
    assert "/global-settings/skills" in router_js
    assert "effectiveProjGuidelines" in ui_js
    assert "effectiveProjSkills" in ui_js
