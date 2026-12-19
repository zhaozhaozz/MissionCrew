"""项目统一回收站：多资源删除、恢复、冲突、频道彻底释放磁盘与 Web 页面。"""
import io
import json
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from missioncrew.api import create_app
from missioncrew.collab.documents import guideline_library_for, library_for
from missioncrew.collab.recycle_bin import (list_recycle_items,
                                             recycle_bin_dir,
                                             recycle_skill,
                                             restore_recycle_item)
from missioncrew.collab.skills import (project_skill_library_dir,
                                       skill_context_dir)
from missioncrew.collab.workspace import (channel_default_workdir,
                                          channel_page_context_dir,
                                          channel_uploads_dir,
                                          channel_workspace_root,
                                          chat_workspace_dir,
                                          prepare_agent_workspace)
from missioncrew.core.config import db_path, mc_home


def _client():
    return TestClient(create_app())


def test_project_resources_share_one_recycle_bin_and_restore(seeded, tmp_path):
    client = _client()
    project_id = "webshop"

    library_for(project_id).write_bytes(
        "recycle/note.bin", b"\x00recover me\xff", overwrite=True)
    client.post(f"/api/projects/{project_id}/guidelines", json={
        "markdown": "---\nname: recycle-guide\ndescription: 回收测试\n---\n\n正文\n",
        "actor_role_id": "lead",
    })
    client.post(f"/api/projects/{project_id}/skills", json={
        "id": "recycle-skill",
        "markdown": "---\nname: recycle-skill\ndescription: 回收测试\n---\n\n正文\n",
        "enabled": False,
        "actor_role_id": "lead",
    })
    client.post(f"/api/projects/{project_id}/boards", json={
        "id": "recycle-board", "name": "回收面板", "actor_role_id": "lead",
    })
    channel = client.post("/api/chat/channels", json={
        "id": "recycle-channel", "name": "回收频道", "project_id": project_id,
        "actor_role_id": "lead",
    }).json()
    resource_dir = tmp_path / "recycle-resource"
    resource_dir.mkdir()
    resource = client.post(f"/api/projects/{project_id}/resources", json={
        "target": str(resource_dir), "name": "回收资源",
    }).json()
    # 继承自全局的角色不能在项目内直接删除（需停用或全局删除）；新建一个项目独有角色测试回收站
    assert client.delete(
        "/api/roles/reviewer", params={"project_id": project_id}
    ).status_code == 409
    assert client.post("/api/roles", json={
        "id": "custom-helper", "project_id": project_id,
        "name": "项目助手", "runtime_id": "std-1", "capabilities": ["coding"],
    }).status_code == 200
    assert seeded.get_role(project_id, "custom-helper") is not None

    content_channels = {}
    for kind, key in (
            ("docs", "recycle/note.bin"),
            ("guidelines", "recycle-guide"),
            ("skills", "recycle-skill")):
        content = client.post(
            f"/api/projects/{project_id}/content-channel", json={
                "content_kind": kind, "content_key": key, "label": key,
            }).json()
        content_channels[(kind, key)] = content["id"]
        seeded.add_message(
            content["id"], "human", "human", f"{kind} private conversation", [])

    responses = [
        client.delete(f"/api/projects/{project_id}/documents/file/recycle/note.bin"),
        client.delete(f"/api/projects/{project_id}/guidelines/recycle-guide",
                      params={"actor_role_id": "lead"}),
        client.delete(f"/api/projects/{project_id}/skills/recycle-skill",
                      params={"actor_role_id": "lead"}),
        client.delete(f"/api/projects/{project_id}/boards/recycle-board",
                      params={"actor_role_id": "lead"}),
        client.delete(f"/api/chat/channels/{channel['id']}"),
        client.delete("/api/roles/custom-helper", params={"project_id": project_id}),
        client.delete(f"/api/projects/{project_id}/resources/{resource['id']}"),
    ]
    assert all(response.status_code == 200 for response in responses)
    for response in responses[:3]:
        assert response.json()["conversation"]["recycled"] is True
        assert response.json()["conversation"]["recycle_item"]["resource_type"] == "channel"
    assert len(responses[2].json()["revision"]) == 40
    for channel_id in content_channels.values():
        assert seeded.get_channel(channel_id) is None
        assert seeded.all_messages(channel_id) == []

    listing = client.get(f"/api/projects/{project_id}/recycle-bin").json()
    assert listing["resource_url"] == "/resources/webshop/recycle-bin"
    assert {item["resource_type"] for item in listing["items"]} == {
        "document", "guideline", "skill", "dashboard", "channel", "role",
        "project_resource",
    }
    recycled_channels = {
        item["resource_id"] for item in listing["items"]
        if item["resource_type"] == "channel"
    }
    assert recycled_channels == {channel["id"], *content_channels.values()}
    assert all(item["resource_url"] == listing["resource_url"]
               and not any(key in item for key in ("metadata", "payload", "path"))
               for item in listing["items"])

    for item in listing["items"]:
        restored = client.post(
            f"/api/projects/{project_id}/recycle-bin/{item['id']}/restore",
            params={"actor_role_id": "lead"})
        assert restored.status_code == 200, restored.text

    assert client.get(f"/api/projects/{project_id}/recycle-bin").json()["items"] == []
    assert library_for(project_id).read_bytes("recycle/note.bin") == b"\x00recover me\xff"
    project = seeded.get_project(project_id)
    assert any(item.name == "recycle-guide" for item in project.guidelines)
    assert not next(item for item in project.skills
                    if item.id == "recycle-skill").enabled
    assert (project_skill_library_dir(project_id) / "recycle-skill" / "SKILL.md").is_file()
    skill_history = client.get(
        f"/api/projects/{project_id}/skills/recycle-skill/history").json()
    assert [row["message"].split()[0] for row in skill_history[:3]] == [
        "Restore", "Delete", "Save"]
    assert seeded.get_board(f"{project_id}:recycle-board") is not None
    assert seeded.get_channel(channel["id"]) is not None
    assert seeded.get_role(project_id, "custom-helper") is not None
    assert any(item.id == resource["id"] for item in seeded.get_project(project_id).repos)
    # 页面对话频道也随回收站恢复,历史消息一并还原
    for (kind, key), old_channel_id in content_channels.items():
        found = client.get(
            f"/api/projects/{project_id}/content-channel", params={
                "content_kind": kind, "content_key": key,
            })
        assert found.status_code == 200
        assert found.json()["id"] == old_channel_id
        assert [m["content"] for m in seeded.all_messages(old_channel_id)] == [
            f"{kind} private conversation"
        ]


def test_recycle_restore_conflict_keeps_item_and_purge_is_irreversible(seeded):
    client = _client()
    path = "recycle/conflict.md"
    url = f"/api/projects/webshop/documents/file/{path}"
    client.put(url, json={"content": "first"})
    deleted = client.delete(url).json()["recycle_item"]
    client.put(url, json={"content": "replacement"})

    forbidden = client.post(
        f"/api/projects/webshop/recycle-bin/{deleted['id']}/restore",
        params={"actor_role_id": "dev"})
    assert forbidden.status_code == 403
    conflict = client.post(
        f"/api/projects/webshop/recycle-bin/{deleted['id']}/restore",
        params={"actor_role_id": "lead"})
    assert conflict.status_code == 409
    assert library_for("webshop").read(path) == "replacement"
    assert [item["id"] for item in client.get(
        "/api/projects/webshop/recycle-bin").json()["items"]] == [deleted["id"]]

    purged = client.delete(
        f"/api/projects/webshop/recycle-bin/{deleted['id']}",
        params={"actor_role_id": "lead"})
    assert purged.status_code == 200
    assert client.post(
        f"/api/projects/webshop/recycle-bin/{deleted['id']}/restore",
        params={"actor_role_id": "lead"}).status_code == 404

    client.put("/api/projects/webshop/documents/file/recycle/empty.md",
               json={"content": "empty"})
    client.delete("/api/projects/webshop/documents/file/recycle/empty.md")
    assert client.delete("/api/projects/webshop/recycle-bin",
                         params={"actor_role_id": "dev"}).status_code == 403
    emptied = client.delete("/api/projects/webshop/recycle-bin",
                            params={"actor_role_id": "lead"})
    assert emptied.status_code == 200 and emptied.json()["purged"] == 1


def test_legacy_skill_trash_is_migrated_into_unified_bin(seeded):
    project_root = project_skill_library_dir("webshop").parent
    legacy = project_root / ".skill-trash" / "123" / "legacy-skill"
    legacy.mkdir(parents=True)
    (legacy / "SKILL.md").write_text(
        "---\nname: legacy-skill\ndescription: 旧回收目录\n---\n\n正文\n",
        encoding="utf-8")

    items = _client().get("/api/projects/webshop/recycle-bin").json()["items"]
    assert any(item["resource_type"] == "skill"
               and item["resource_id"] == "legacy-skill" for item in items)
    assert not (project_root / ".skill-trash").exists()


def test_skill_delete_failure_rolls_back_package_index_and_live_view(
        seeded, monkeypatch):
    client = _client()
    response = client.post("/api/projects/webshop/skills", json={
        "id": "rollback-skill",
        "markdown": ("---\nname: rollback-skill\ndescription: 回滚测试\n"
                     "---\n\n正文\n"),
        "enabled": True,
        "actor_role_id": "lead",
    })
    assert response.status_code == 200
    project = seeded.get_project("webshop")
    original_put_project = seeded.put_project
    calls = 0

    def fail_once(value):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("injected project index failure")
        return original_put_project(value)

    monkeypatch.setattr(seeded, "put_project", fail_once)
    try:
        recycle_skill(seeded, project, "rollback-skill", actor="test")
    except RuntimeError as exc:
        assert str(exc) == "injected project index failure"
    else:
        raise AssertionError("故障注入应使删除失败")

    restored_project = seeded.get_project("webshop")
    assert any(item.id == "rollback-skill" and item.enabled
               for item in restored_project.skills)
    assert (project_skill_library_dir("webshop")
            / "rollback-skill" / "SKILL.md").is_file()
    assert (skill_context_dir(restored_project) / "rollback-skill").is_symlink()
    assert list_recycle_items("webshop") == []


def test_skill_restore_failure_keeps_recycle_item_and_deleted_state(
        seeded, monkeypatch):
    client = _client()
    response = client.post("/api/projects/webshop/skills", json={
        "id": "restore-rollback-skill",
        "markdown": ("---\nname: restore-rollback-skill\n"
                     "description: 恢复回滚测试\n---\n\n正文\n"),
        "actor_role_id": "lead",
    })
    assert response.status_code == 200
    project = seeded.get_project("webshop")
    item = recycle_skill(
        seeded, project, "restore-rollback-skill", actor="test")
    original_put_project = seeded.put_project
    calls = 0

    def fail_once(value):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("injected restore index failure")
        return original_put_project(value)

    monkeypatch.setattr(seeded, "put_project", fail_once)
    try:
        restore_recycle_item(
            seeded, seeded.get_project("webshop"), item["id"], actor="test")
    except RuntimeError as exc:
        assert str(exc) == "injected restore index failure"
    else:
        raise AssertionError("故障注入应使恢复失败")

    current = seeded.get_project("webshop")
    assert all(skill.id != "restore-rollback-skill" for skill in current.skills)
    assert not (project_skill_library_dir("webshop")
                / "restore-rollback-skill").exists()
    context_entry = skill_context_dir(current) / "restore-rollback-skill"
    assert not context_entry.exists() and not context_entry.is_symlink()
    assert [entry["id"] for entry in list_recycle_items("webshop")] == [item["id"]]


def test_recycle_bin_page_is_one_project_level_view(seeded):
    html = _client().get("/resources/webshop/recycle-bin").text
    router = Path("missioncrew/web/js/router.js").read_text(encoding="utf-8")
    page = Path("missioncrew/web/js/recycle-bin.js").read_text(encoding="utf-8")
    markdown = Path("missioncrew/web/js/markdown.js").read_text(encoding="utf-8")

    assert 'id="nav-recycle-bin"' in html
    assert 'id="recycle-bin-view"' in html
    assert 'id="recycle-bin-table"' in html
    assert 'src="/assets/js/recycle-bin.js"' in html
    assert 'route.tab = "recycle-bin"' in router
    assert 'missionCrewResourceUrl(currentProject, "recycle-bin")' in router
    assert '"recycle-bin",' in markdown
    for function in ("renderRecycleBin", "restoreRecycleItem",
                     "purgeRecycleItem", "emptyRecycleBin"):
        assert f"function {function}" in page


def _sqlite_disk_bytes() -> int:
    base = db_path()
    total = 0
    for suffix in ("", "-wal", "-shm"):
        path = Path(f"{base}{suffix}")
        if path.is_file():
            total += path.stat().st_size
    return total


def test_channel_recycle_restore_and_purge_releases_disk_without_touching_shared(
        seeded, tmp_path):
    """频道移入回收站后可完整还原；从回收站永久删除后释放消息、附件、专属目录与 SQLite 空间，
    绝不删除频道手动绑定的外部工作目录或符号链接指向的项目共享目录。"""
    client = _client()
    project_id = "webshop"
    project = seeded.get_project(project_id)

    # 共享文档 + 外部共享工作目录(绝不能被删)
    library = library_for(project_id)
    library.write("shared/keep.md", "# keep me\n", "human", "seed shared doc")
    external_workdir = tmp_path / "shared-external-repo"
    external_workdir.mkdir()
    external_file = external_workdir / "README.md"
    external_file.write_text("do not delete external workdir", encoding="utf-8")

    # 频道 A: 使用平台内置专属默认工作目录 + 上传大附件 + 角色 harness(含指向共享目录的 symlink)
    ch_a = client.post("/api/chat/channels", json={
        "id": "disk-chan", "name": "disk-chan", "project_id": project_id,
        "actor_role_id": "lead",
    }).json()["id"]
    # 频道 B: 绑定外部共享目录(且故意给另一频道测试共享保护)
    ch_b = client.post("/api/chat/channels", json={
        "id": "bound-chan", "name": "bound-chan", "project_id": project_id,
        "workdir": str(external_workdir), "actor_role_id": "lead",
    }).json()["id"]

    # 写入大量消息、运行事件、回调、用量，以及附件、页面快照、角色 harness 与内置默认工作目录文件
    big_text = "A" * 200_000
    msg_ids = [
        seeded.add_message(ch_a, "human", "human", f"msg-{i}-{big_text}", [])
        for i in range(6)
    ]
    run_id = seeded.add_chat_run(ch_a, "lead", msg_ids[0], msg_ids[0], 0)
    seeded.append_run_event(run_id, "text", "E" * 200_000)
    seeded.update_chat_run(run_id, "done", backend_id="eco-1")
    event_count_before = len(
        seeded._query("SELECT * FROM run_events WHERE run_id=?", (run_id,)))
    assert event_count_before > 0
    seeded.add_chat_callback(
        project_id=project_id, channel=ch_a, role_id="lead",
        note="提醒检查", fire_at=time.time() + 3600)
    usage_id = seeded.start_runtime_usage(
        backend_id="eco-1", adapter="mock", mode="persistent",
        transport="mock", project_id=project_id, role_id="lead",
        session_key=f"{ch_a}::lead")
    seeded.finish_runtime_usage(usage_id, True)

    # 早期版本的附件留在频道目录,随频道打包进回收站;现在的附件存进文档库,不随频道删除
    uploaded_file = channel_uploads_dir(project_id, ch_a) / "1700000000000-big.png"
    uploaded_file.parent.mkdir(parents=True, exist_ok=True)
    uploaded_file.write_bytes(b"\x89PNG" + b"X" * 120_000)
    doc_attachment = client.post(
        f"/api/chat/{ch_a}/uploads", params={"filename": "spec.txt"}, content=b"spec")
    assert doc_attachment.status_code == 200
    doc_attachment_path = doc_attachment.json()["path"]

    page_ctx = channel_page_context_dir(project_id, ch_a) / "docs" / "snap.md"
    page_ctx.parent.mkdir(parents=True, exist_ok=True)
    page_ctx.write_text("snapshot", encoding="utf-8")

    # 装配真实角色工作区(内含指向项目 documents/guidelines/skills/credentials 的相对符号链接)
    workspace_info, _ = prepare_agent_workspace(
        seeded, project, library, chat_workspace_dir(project_id, ch_a, "lead"),
        has_history=True)
    assert workspace_info.documents.is_symlink()

    default_dir = channel_default_workdir(ch_a)
    assert default_dir is not None
    default_dir.mkdir(parents=True, exist_ok=True)
    default_artifact = default_dir / "build-output.bin"
    default_artifact.write_bytes(b"B" * 150_000)

    # 给频道 B 也准备上传文件与角色 harness,并确保 external_workdir 不被碰
    upload_b = channel_uploads_dir(project_id, ch_b) / "1700000000000-b.txt"
    upload_b.parent.mkdir(parents=True, exist_ok=True)
    upload_b.write_bytes(b"b-file")
    prepare_agent_workspace(
        seeded, project, library, chat_workspace_dir(project_id, ch_b, "lead"),
        has_history=True)

    db_size_before = _sqlite_disk_bytes()

    # 1. 删除频道 A 移入回收站:原目录与 SQLite 主表立刻清空,且回收站大小包含附件与默认目录
    deleted = client.delete(f"/api/chat/channels/{ch_a}")
    assert deleted.status_code == 200
    item_a = deleted.json()["recycle_item"]
    assert item_a["size"] >= 270_000
    assert seeded.get_channel(ch_a) is None
    assert seeded.all_messages(ch_a) == []
    assert seeded._query("SELECT * FROM chat_runs WHERE channel=?", (ch_a,)) == []
    assert seeded._query("SELECT * FROM run_events WHERE run_id=?", (run_id,)) == []
    assert seeded._query("SELECT * FROM chat_callbacks WHERE channel=?", (ch_a,)) == []
    assert seeded._query(
        "SELECT * FROM runtime_usage WHERE session_key=?", (f"{ch_a}::lead",)) == []
    assert not channel_workspace_root(project_id, ch_a).exists()
    assert not default_dir.exists()
    # 共享文档与聊天附件(文档库 upload/)未受影响
    assert library.read("shared/keep.md") == "# keep me\n"
    assert library.read_bytes(doc_attachment_path) == b"spec"

    # 2. 恢复频道 A:所有消息、运行、事件、附件、页面快照、默认工作目录与符号链接全部还原
    restored = client.post(
        f"/api/projects/{project_id}/recycle-bin/{item_a['id']}/restore",
        params={"actor_role_id": "lead"})
    assert restored.status_code == 200
    assert [m["id"] for m in seeded.all_messages(ch_a)] == msg_ids
    assert len(seeded._query("SELECT * FROM chat_runs WHERE channel=?", (ch_a,))) == 1
    assert len(seeded._query("SELECT * FROM run_events WHERE run_id=?", (run_id,))) == event_count_before
    assert uploaded_file.is_file() and uploaded_file.stat().st_size == 120_004
    assert page_ctx.read_text(encoding="utf-8") == "snapshot"
    assert default_artifact.is_file() and default_artifact.stat().st_size == 150_000
    assert workspace_info.documents.is_symlink()
    assert (workspace_info.documents / "shared" / "keep.md").is_file()

    # 3. 再次删除频道 A 并在回收站前先新建同名频道(验证不串台,且永久删除旧回收项绝不误删新频道)
    item_a2 = client.delete(f"/api/chat/channels/{ch_a}").json()["recycle_item"]
    recreated = client.post("/api/chat/channels", json={
        "id": "disk-chan", "name": "disk-chan", "project_id": project_id,
        "actor_role_id": "lead",
    })
    assert recreated.status_code == 200
    assert seeded.all_messages(ch_a) == []
    new_msg_id = seeded.add_message(ch_a, "human", "human", "brand new message", [])
    # 同名新频道的频道目录与旧回收项指向同一路径:永久删除旧回收项不得误删它
    new_upload = channel_uploads_dir(project_id, ch_a) / "1700000000001-fresh.txt"
    new_upload.parent.mkdir(parents=True, exist_ok=True)
    new_upload.write_bytes(b"fresh")
    # 恢复旧回收项因同名冲突返回 409
    assert client.post(
        f"/api/projects/{project_id}/recycle-bin/{item_a2['id']}/restore",
        params={"actor_role_id": "lead"}).status_code == 409

    # 永久删除旧回收项:回收站目录彻底消失,SQLite 体积真正缩小,新建的同名频道完好无损
    recycle_item_path = recycle_bin_dir(project_id) / item_a2["id"]
    assert recycle_item_path.is_dir()
    purged = client.delete(
        f"/api/projects/{project_id}/recycle-bin/{item_a2['id']}",
        params={"actor_role_id": "lead"})
    assert purged.status_code == 200
    assert not recycle_item_path.exists()
    assert [m["id"] for m in seeded.all_messages(ch_a)] == [new_msg_id]
    assert new_upload.read_bytes() == b"fresh"
    # SQLite 经 VACUUM + wal_checkpoint 释放了大消息和运行事件占用的磁盘
    db_size_after = _sqlite_disk_bytes()
    assert db_size_after < db_size_before - 500_000

    # 4. 删除并永久清除绑定了外部共享工作目录的频道 B:上传和专属工作区被清除,外部目录与共享文档完好无损
    item_b = client.delete(f"/api/chat/channels/{ch_b}").json()["recycle_item"]
    assert client.delete(
        f"/api/projects/{project_id}/recycle-bin/{item_b['id']}",
        params={"actor_role_id": "lead"}).status_code == 200
    assert not channel_workspace_root(project_id, ch_b).exists()
    assert external_workdir.is_dir()
    assert external_file.read_text(encoding="utf-8") == "do not delete external workdir"
    assert library.read("shared/keep.md") == "# keep me\n"


def test_shared_default_workdir_is_not_deleted_and_git_history_is_preserved(seeded):
    """若另一频道把 workdir 指向了某频道的内置默认目录,该目录视为共享不会被删除;
    文档与准则在回收站永久删除后,Git 历史完整保留。"""
    client = _client()
    project_id = "webshop"

    ch1 = client.post("/api/chat/channels", json={
        "id": "owner-ch", "name": "owner-ch", "project_id": project_id,
        "actor_role_id": "lead",
    }).json()["id"]
    shared_dir = channel_default_workdir(ch1)
    assert shared_dir is not None
    shared_dir.mkdir(parents=True, exist_ok=True)
    shared_marker = shared_dir / "shared.txt"
    shared_marker.write_text("still used by ch2", encoding="utf-8")

    # 另一频道把 workdir 指向了 ch1 的默认目录
    client.post("/api/chat/channels", json={
        "id": "borrowing-ch", "name": "borrowing-ch", "project_id": project_id,
        "workdir": str(shared_dir), "actor_role_id": "lead",
    })

    item = client.delete(f"/api/chat/channels/{ch1}").json()["recycle_item"]
    assert client.delete(
        f"/api/projects/{project_id}/recycle-bin/{item['id']}",
        params={"actor_role_id": "lead"}).status_code == 200
    assert shared_marker.read_text(encoding="utf-8") == "still used by ch2"

    # 文档删除并从回收站永久删除后:工作树与回收站副本已删除,但 Git 历史仍可回读
    library = library_for(project_id)
    rev = library.write("git-kept.md", "version one\n", "human", "add doc")
    doc_item = client.delete(
        f"/api/projects/{project_id}/documents/file/git-kept.md").json()["recycle_item"]
    assert client.delete(
        f"/api/projects/{project_id}/recycle-bin/{doc_item['id']}",
        params={"actor_role_id": "lead"}).status_code == 200
    assert not (library.root / "git-kept.md").exists()
    assert not (recycle_bin_dir(project_id) / doc_item["id"]).exists()
    assert library.read("git-kept.md", revision=rev) == "version one\n"

    # 准则同理保留 Git 历史
    saved_g = client.post(f"/api/projects/{project_id}/guidelines", json={
        "markdown": "---\nname: keep-git-guide\ndescription: git\n---\n\n内容\n",
        "actor_role_id": "lead",
    }).json()
    g_item = client.delete(
        f"/api/projects/{project_id}/guidelines/keep-git-guide",
        params={"actor_role_id": "lead"}).json()["recycle_item"]
    assert client.delete(
        f"/api/projects/{project_id}/recycle-bin/{g_item['id']}",
        params={"actor_role_id": "lead"}).status_code == 200
    assert "内容" in guideline_library_for(project_id).read(
        "keep-git-guide.md", revision=saved_g["revision"])


def test_legacy_unisolated_recycled_channel_is_cleaned_on_purge(seeded):
    """兼容旧版留在回收站里的频道条目(未打包隔离数据):在回收站永久删除时一并清理残留消息与目录。"""
    client = _client()
    project_id = "webshop"
    legacy_id = f"{project_id}:legacy-ch"
    seeded.add_message(legacy_id, "human", "human", "legacy residual msg", [])
    legacy_upload = channel_uploads_dir(project_id, legacy_id) / "old.png"
    legacy_upload.parent.mkdir(parents=True, exist_ok=True)
    legacy_upload.write_bytes(b"old-bytes")
    legacy_workdir = mc_home() / "channels" / legacy_id
    legacy_workdir.mkdir(parents=True, exist_ok=True)
    (legacy_workdir / "temp.txt").write_text("old", encoding="utf-8")

    # 模拟旧版只存了 manifest + payload(无 isolated 标志)的回收站条目
    item_id = "rb_1700000000000_abcdef123456"
    item_dir = recycle_bin_dir(project_id) / item_id
    item_dir.mkdir(parents=True)
    snapshot = {"id": legacy_id, "name": "legacy-ch", "project_id": project_id}
    (item_dir / "payload").write_text(json.dumps(snapshot), encoding="utf-8")
    (item_dir / "manifest.json").write_text(json.dumps({
        "id": item_id, "project_id": project_id, "resource_type": "channel",
        "resource_id": legacy_id, "name": "legacy-ch", "deleted_at": time.time(),
        "actor": "human", "size": 64, "metadata": {"snapshot": snapshot},
    }), encoding="utf-8")

    resp = client.delete(
        f"/api/projects/{project_id}/recycle-bin/{item_id}",
        params={"actor_role_id": "lead"})
    assert resp.status_code == 200
    assert not item_dir.exists()
    assert seeded.all_messages(legacy_id) == []
    assert not legacy_upload.parent.parent.exists()
    assert not legacy_workdir.exists()


def test_document_directory_zip_download_and_security(seeded, tmp_path):
    """整个文档目录打包成 ZIP 下载:保留嵌套结构与中文名,跳过符号链接,拒绝非法或不存在目录。"""
    client = _client()
    project_id = "webshop"
    library = library_for(project_id)
    library.write("设计文档/一期/架构.md", "# 架构设计\n", "human", "add arch")
    library.write_bytes(
        "设计文档/一期/assets/图1.png", b"\x89PNG\x0d\x0a\x1a\x0aimg", overwrite=True)
    library.write("设计文档/其他.md", "outside subdir\n", "human", "add sibling")

    # 目录里放置指向外部敏感文件的符号链接:ZIP 打包必须跳过,绝不泄露
    secret = tmp_path / "host-secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")
    (library.root / "设计文档" / "一期" / "leak.txt").symlink_to(secret)

    response = client.get(
        f"/api/projects/{project_id}/documents/directory/download/设计文档/一期")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    assert "%E4%B8%80%E6%9C%9F.zip" in response.headers["content-disposition"]
    assert response.headers["x-content-type-options"] == "nosniff"

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = sorted(archive.namelist())
        assert names == ["一期/assets/图1.png", "一期/架构.md"]
        assert archive.read("一期/架构.md").decode("utf-8") == "# 架构设计\n"
        assert archive.read("一期/assets/图1.png") == b"\x89PNG\x0d\x0a\x1a\x0aimg"

    # 非法路径、文件而非目录、不存在目录均被拒绝
    assert client.get(
        f"/api/projects/{project_id}/documents/directory/download/..").status_code in (400, 404)
    assert client.get(
        f"/api/projects/{project_id}/documents/directory/download/.git").status_code == 400
    assert client.get(
        f"/api/projects/{project_id}/documents/directory/download/设计文档/其他.md").status_code == 404
    assert client.get(
        f"/api/projects/{project_id}/documents/directory/download/nope").status_code == 404


def test_document_directory_delete_recycles_all_files_and_channels_atomically(seeded):
    """删除整个文档目录:单次 Git 提交删除,所有文件与关联页面频道进回收站且可恢复,
    任意子文档频道在运行时整体 409 拦截不删任何文件。"""
    client = _client()
    project_id = "webshop"
    library = library_for(project_id)
    rev_a = library.write("specs/v2/a.md", "# A\n", "human", "add a")
    library.write_bytes("specs/v2/sub/b.bin", b"\x00bin\xff", overwrite=True)
    library.write("specs/v1/keep.md", "# keep\n", "human", "add keep")

    ch_a = client.post(f"/api/projects/{project_id}/content-channel", json={
        "content_kind": "docs", "content_key": "specs/v2/a.md", "label": "a.md",
    }).json()["id"]
    ch_b = client.post(f"/api/projects/{project_id}/content-channel", json={
        "content_kind": "docs", "content_key": "specs/v2/sub/b.bin", "label": "b.bin",
    }).json()["id"]
    trigger = seeded.add_message(ch_a, "human", "human", "working on a", [])
    run_id = seeded.add_chat_run(ch_a, "lead", trigger, trigger, 0)

    # 目录下任意文档的页面频道有活动运行:整个目录删除 409,且没有任何文件被删
    blocked = client.delete(
        f"/api/projects/{project_id}/documents/directory/specs/v2")
    assert blocked.status_code == 409
    assert library.read("specs/v2/a.md") == "# A\n"
    assert library.read_bytes("specs/v2/sub/b.bin") == b"\x00bin\xff"
    assert seeded.get_channel(ch_a) is not None and seeded.get_channel(ch_b) is not None

    # 运行结束后删除整个目录
    seeded.update_chat_run(run_id, "done")
    history_before = len(library.history(limit=50))
    deleted = client.delete(
        f"/api/projects/{project_id}/documents/directory/specs/v2")
    assert deleted.status_code == 200
    body = deleted.json()
    assert body["directory"] == "specs/v2"
    assert body["count"] == 2
    assert body["deleted_paths"] == ["specs/v2/a.md", "specs/v2/sub/b.bin"]
    assert len(body["recycle_items"]) == 2
    assert len(body["conversations"]) == 2
    assert all(c["recycled"] is True for c in body["conversations"])

    # 工作树中目录已清除,同级 specs/v1 保留,只增加 1 条 Git 提交,历史仍可回读
    assert not (library.root / "specs" / "v2").exists()
    assert library.read("specs/v1/keep.md") == "# keep\n"
    assert len(library.history(limit=50)) == history_before + 1
    assert library.read("specs/v2/a.md", revision=rev_a) == "# A\n"
    assert seeded.get_channel(ch_a) is None and seeded.get_channel(ch_b) is None

    # 回收站里可单独恢复文件与频道
    listing = client.get(f"/api/projects/{project_id}/recycle-bin").json()["items"]
    assert {i["resource_id"] for i in listing if i["resource_type"] == "document"} == {
        "specs/v2/a.md", "specs/v2/sub/b.bin",
    }
    assert {i["resource_id"] for i in listing if i["resource_type"] == "channel"} == {
        ch_a, ch_b,
    }
    for item in listing:
        assert client.post(
            f"/api/projects/{project_id}/recycle-bin/{item['id']}/restore",
            params={"actor_role_id": "lead"}).status_code == 200
    assert library.read("specs/v2/a.md") == "# A\n"
    assert library.read_bytes("specs/v2/sub/b.bin") == b"\x00bin\xff"
    assert seeded.get_channel(ch_a) is not None
    assert [m["content"] for m in seeded.all_messages(ch_a)] == ["working on a"]

    # 删完整个顶层目录 specs:空目录不残留
    assert client.delete(
        f"/api/projects/{project_id}/documents/directory/specs").status_code == 200
    assert not (library.root / "specs").exists()
    assert client.delete(
        f"/api/projects/{project_id}/documents/directory/specs").status_code == 404


def test_document_sidebar_exposes_directory_zip_download_and_delete(seeded):
    client = _client()
    js = client.get("/assets/js/documents.js").text
    css = client.get("/assets/css/app.css").text
    for symbol in (
            "toggleDocDirActions", "documentDirectoryDownloadUrl",
            "downloadDocumentDirectory", "deleteDocumentDirectory",
            "下载 ZIP", "删除目录"):
        assert symbol in js
    assert ".side-tree-dir" in css and ".doc-dir-name" in css

    node = shutil.which("node")
    if node is None:
        return
    script = r"""
const fs = require("fs");
const vm = require("vm");
const context = {
  document: { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
              createElement: () => ({ click() {}, remove() {} }), body: { appendChild() {} } },
  currentProject: "webshop",
  currentTab: "docs",
  currentChan: null,
  esc: v => String(v ?? "").replace(/[&<>"]/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]),
  createTextViewer: () => ({ activate() {}, hasUnsaved: () => false, render: async () => {} }),
  registerViewerDirtyChecker() {},
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/documents.js", "utf8"), context);
vm.runInContext(`
  docFilesMeta = [
    { path: "设计/一期/a.md", size: 10, modified_at: 1 },
    { path: "设计/b.md", size: 20, modified_at: 2 },
  ];
  docExpanded.add("设计");
`, context);
const html = context.documentSidebarHtml();
const url = context.documentDirectoryDownloadUrl("设计/一期");
process.stdout.write(JSON.stringify({ html, url }));
"""
    web_js = Path(__file__).resolve().parent.parent / "missioncrew" / "web" / "js"
    result = subprocess.run([node, "-e", script, str(web_js)], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert 'data-dir="设计"' in data["html"] and 'data-dir="设计/一期"' in data["html"]
    assert "downloadDocumentDirectory(this.dataset.dir)" in data["html"]
    assert "deleteDocumentDirectory(this.dataset.dir)" in data["html"]
    assert data["url"] == "/api/projects/webshop/documents/directory/download/%E8%AE%BE%E8%AE%A1/%E4%B8%80%E6%9C%9F"
