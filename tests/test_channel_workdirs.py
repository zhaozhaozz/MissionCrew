"""频道多工作目录与 Git Worktree 轻登记机制测试。"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from missioncrew.api import create_app
from missioncrew.collab.agent_tools import AgentToolError
from missioncrew.collab.chat import ChatEngine
from missioncrew.collab.repo_browser import (inspect_channel_workdir,
                                             is_allowed_project_workdir)
from missioncrew.core.models import Channel, ProjectResource


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True, capture_output=True, text=True,
    )
    return proc.stdout.strip()


def _init_git_repo(path: Path, filename: str = "README.md") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test User")
    (path / filename).write_text("hello\n", encoding="utf-8")
    _git(path, "add", filename)
    _git(path, "commit", "-m", "initial")
    return path


def _identity(store, chat: ChatEngine, role_id: str = "dev"):
    channel = store.get_channel("general")
    root_id = store.add_message(
        channel.id, "human", "human", f"@{role_id} 执行", [role_id])
    run_id = store.add_chat_run(channel.id, role_id, root_id, root_id, 0)
    store.update_chat_run(run_id, "running", backend_id="std-1")
    config = chat._assemble(
        channel, store.get_role("webshop", role_id),
        store.get_backend("std-1"), root_id, run_id=run_id)
    token = Path(config.env["MISSIONCREW_AGENT_TOKEN_FILE"]).read_text().strip()
    return chat.agent_tools.authenticate(token), run_id


def _call(chat, identity, run_id, action, arguments=None):
    return chat.agent_tools.execute(
        identity, action, arguments or {}, run_id,
        f"{action.replace('.', '-')}-{time.time_ns()}")


def test_channel_model_workdirs_normalization_and_backward_compat(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()

    # 旧数据只有 workdir 没有 workdirs
    legacy = Channel.from_dict({
        "id": "p:old", "name": "old", "project_id": "p", "workdir": str(a)})
    assert legacy.workdir == str(a)
    assert legacy.workdirs == [str(a)]

    # 传入多个目录自动去重,首项即 workdir
    multi = Channel(
        id="p:multi", name="multi", project_id="p",
        workdirs=[str(a), str(b), f"{a}/"])
    assert multi.workdir == str(a)
    assert multi.workdirs == [str(a), str(b)]
    assert multi.all_workdirs() == [str(a), str(b)]

    multi.set_workdirs([])
    assert multi.workdir is None
    assert multi.workdirs == []


def test_worktree_whitelist_accepts_linked_worktree_and_rejects_forged_dot_git(
        tmp_path):
    repo_a = _init_git_repo(tmp_path / "backend")
    wt_in = repo_a / ".worktrees" / "feat-a"
    wt_ext = tmp_path / "backend-wt-ext"
    _git(repo_a, "worktree", "add", "-b", "feat/a", str(wt_in))
    _git(repo_a, "worktree", "add", "-b", "feat/ext", str(wt_ext))
    (wt_ext / "sub").mkdir()

    # 伪造的仓外 .git 文件(指向真实 repo_a 的 .git/worktrees/fake,但未登记在 git worktree)
    forged = tmp_path / "forged-wt"
    forged.mkdir()
    (forged / ".git").write_text(
        f"gitdir: {repo_a / '.git' / 'worktrees' / 'fake'}\n", encoding="utf-8")

    unrelated = _init_git_repo(tmp_path / "other")
    repos = [ProjectResource(id="backend", kind="git", path=str(repo_a), name="backend")]

    assert is_allowed_project_workdir(repos, repo_a)
    assert is_allowed_project_workdir(repos, wt_in)
    assert is_allowed_project_workdir(repos, wt_ext)
    assert is_allowed_project_workdir(repos, wt_ext / "sub")
    assert not is_allowed_project_workdir(repos, forged)
    assert not is_allowed_project_workdir(repos, unrelated)

    # 仓内 .worktrees/<name> 优先识别为 linked worktree 而非主仓普通子目录
    info_in = inspect_channel_workdir(str(wt_in), repos, project_id="webshop")
    assert info_in["is_worktree"] is True
    assert info_in["branch"] == "feat/a"
    assert info_in["repo_id"] == "backend"
    assert info_in["browse_worktree"] == str(wt_in.resolve())
    assert info_in["rel_path"] == ""
    assert "?wt=" in info_in["resource_url"]

    # 仓外 linked worktree 及其子目录也能反查回项目代码仓
    info_sub = inspect_channel_workdir(str(wt_ext / "sub"), repos, project_id="webshop")
    assert info_sub["is_worktree"] is True
    assert info_sub["branch"] == "feat/ext"
    assert info_sub["repo_id"] == "backend"
    assert info_sub["browse_worktree"] == str(wt_ext.resolve())
    assert info_sub["rel_path"] == "sub"


def test_agent_tool_multi_workdir_registration_and_removal(seeded, tmp_path):
    repo_a = _init_git_repo(tmp_path / "backend")
    repo_b = _init_git_repo(tmp_path / "frontend")
    wt_a = tmp_path / "backend-wt-auth"
    wt_b = repo_b / ".worktrees" / "auth"
    _git(repo_a, "worktree", "add", "-b", "feat/auth", str(wt_a))
    _git(repo_b, "worktree", "add", "-b", "feat/auth", str(wt_b))

    project = seeded.get_project("webshop")
    project.repos = [
        ProjectResource(id="backend", kind="git", path=str(repo_a), name="backend"),
        ProjectResource(id="frontend", kind="git", path=str(repo_b), name="frontend"),
    ]
    seeded.put_project(project)
    chat = ChatEngine(seeded)
    # 普通执行角色(@dev)即可创建频道并登记多仓 worktree
    identity, run_id = _identity(seeded, chat, role_id="dev")

    created = _call(chat, identity, run_id, "channel.create", {
        "id": "auth", "name": "登录改造", "purpose": "前后端联调",
        "workdirs": [str(wt_a)],
    })
    assert created["channel"]["workdir"] == str(wt_a)
    assert created["channel"]["workdirs"] == [str(wt_a)]

    # 增量追加第二个仓的 worktree(支持单串或数组)
    added = _call(chat, identity, run_id, "channel.update", {
        "id": "auth", "add_workdirs": str(wt_b),
    })
    assert added["changed"] == ["workdirs"]
    assert added["channel"]["workdirs"] == [str(wt_a), str(wt_b)]
    assert "已登记工作目录 2 个" in added["summary"]

    # 重复追加幂等,无变化
    noop = _call(chat, identity, run_id, "channel.update", {
        "id": "auth", "add_workdirs": [str(wt_b)],
    })
    assert noop["changed"] == []

    # 先从磁盘删除 worktree,再调用 remove_workdirs 注销仍应成功
    _git(repo_b, "worktree", "remove", "--force", str(wt_b))
    listed = _call(chat, identity, run_id, "channel.list")
    auth_row = next(row for row in listed["channels"] if row["id"] == "auth")
    assert auth_row["workdirs"] == [str(wt_a), str(wt_b)]
    assert auth_row["missing_workdirs"] == [str(wt_b)]

    removed = _call(chat, identity, run_id, "channel.update", {
        "id": "auth", "remove_workdirs": [str(wt_b)],
    })
    assert removed["changed"] == ["workdirs"]
    assert removed["channel"]["workdirs"] == [str(wt_a)]

    # 拒绝登记不属于项目任何仓或其 worktree 的外部目录
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(AgentToolError) as err:
        _call(chat, identity, run_id, "channel.update", {
            "id": "auth", "add_workdirs": [str(outside)],
        })
    assert err.value.code == "permission_denied"


def test_chat_assemble_injects_all_registered_workdirs_into_prompt_and_policy(
        seeded, tmp_path):
    repo_a = _init_git_repo(tmp_path / "backend")
    repo_b = _init_git_repo(tmp_path / "frontend")
    wt_a = tmp_path / "backend-wt-1"
    wt_b = tmp_path / "frontend-wt-1"
    _git(repo_a, "worktree", "add", "-b", "feat/a", str(wt_a))
    _git(repo_b, "worktree", "add", "-b", "feat/b", str(wt_b))

    project = seeded.get_project("webshop")
    project.repos = [
        ProjectResource(id="backend", kind="git", path=str(repo_a), name="backend"),
        ProjectResource(id="frontend", kind="git", path=str(repo_b), name="frontend"),
    ]
    seeded.put_project(project)
    ch = Channel(
        id="webshop:multi", name="multi", project_id="webshop",
        workdirs=[str(wt_a), str(wt_b)],
    )
    seeded.put_channel(ch)

    chat = ChatEngine(seeded)
    msg_id = seeded.add_message(ch.id, "human", "human", "@dev 开始", ["dev"])
    config = chat._assemble(
        ch, seeded.get_role("webshop", "dev"),
        seeded.get_backend("std-1"), msg_id)

    assert Path(config.workdir).resolve() == wt_a.resolve()
    assert str(wt_a.resolve()) in config.runtime_policy.writable_paths
    assert str(wt_b.resolve()) in config.runtime_policy.writable_paths
    assert str(wt_b.resolve()) in config.runtime_policy.readable_paths
    assert "Channel registered workdirs" in config.common_prompt
    assert f"`{wt_a}`" in config.common_prompt
    assert f"`{wt_b}`" in config.common_prompt
    assert "branch `feat/a`" in config.common_prompt
    assert "branch `feat/b`" in config.common_prompt

    # 主控在同一频道也看到已登记的多目录,且项目清单快照记录全部 workdirs 供差异提示使用
    lead_cfg = chat._assemble(
        ch, seeded.get_role("webshop", "lead"),
        seeded.get_backend("std-1"), msg_id)
    assert "Channel registered workdirs" in lead_cfg.common_prompt
    _, roster_snap = chat._roster_snapshot(
        project, seeded.get_role("webshop", "lead"), lambda r: f"- @{r.id}")
    assert f"workdirs {wt_a}, {wt_b}" in roster_snap["channel:multi"][1]

    # 单目录且本身是 linked worktree 时提示直接复用,不再套娃建 worktree
    single = Channel(
        id="webshop:single-wt", name="single-wt", project_id="webshop",
        workdirs=[str(wt_a)],
    )
    seeded.put_channel(single)
    single_cfg = chat._assemble(
        single, seeded.get_role("webshop", "dev"),
        seeded.get_backend("std-1"), msg_id)
    assert "Registered channel worktree:" in single_cfg.common_prompt
    assert "reuse it instead of creating a duplicate" in single_cfg.common_prompt
    assert "branch `feat/a`" in single_cfg.common_prompt


def test_api_channel_workdirs_inspect_and_repo_drawer_roundtrip(
        seeded, tmp_path):
    client = TestClient(create_app())

    repo_a = _init_git_repo(tmp_path / "backend")
    repo_b = _init_git_repo(tmp_path / "frontend")
    wt_a = tmp_path / "backend-wt-ui"
    wt_b = repo_b / ".worktrees" / "ui"
    _git(repo_a, "worktree", "add", "-b", "feat/ui-a", str(wt_a))
    _git(repo_b, "worktree", "add", "-b", "feat/ui-b", str(wt_b))
    # 在 wt_a 制造未提交修改
    (wt_a / "README.md").write_text("changed\n", encoding="utf-8")

    # 绑定两个代码仓到 webshop 项目
    r1 = client.post("/api/projects/webshop/resources",
                     json={"target": str(repo_a), "name": "backend"})
    r2 = client.post("/api/projects/webshop/resources",
                     json={"target": str(repo_b), "name": "frontend"})
    assert r1.status_code == 200 and r2.status_code == 200

    # 创建带多个 workdirs 的频道
    res = client.post("/api/chat/channels", json={
        "name": "feat-ui",
        "project_id": "webshop",
        "purpose": "前后端改动",
        "workdirs": [str(wt_a), str(wt_b)],
    })
    assert res.status_code == 200
    cid = res.json()["id"]
    assert res.json()["workdirs"] == [str(wt_a), str(wt_b)]

    # 按需探测工作目录与 Git 状态
    inspected = client.get(f"/api/chat/channels/{cid}/workdirs")
    assert inspected.status_code == 200
    payload = inspected.json()
    assert payload["worktree_count"] == 2
    assert payload["dirty_worktree_count"] == 1
    assert payload["missing_count"] == 0

    first, second = payload["workdirs"]
    assert first["is_primary"] is True
    assert first["is_worktree"] is True
    assert first["branch"] == "feat/ui-a"
    assert first["dirty"] is True
    assert first["changes_count"] == 1
    assert first["repo_id"] == r1.json()["id"]
    assert second["is_primary"] is False
    assert second["branch"] == "feat/ui-b"
    assert second["dirty"] is False
    assert second["repo_id"] == r2.json()["id"]

    # 用返回的 repo_id + browse_worktree 直接调代码仓预览端点,端到端打通
    preview = client.get(
        f"/api/projects/webshop/resources/{first['repo_id']}/inspect",
        params={"path": first["rel_path"], "worktree": first["browse_worktree"]},
    )
    assert preview.status_code == 200
    assert preview.json()["active_worktree"]["branch"] == "feat/ui-a"

    # PATCH 增量移除一个目录
    patched = client.patch(f"/api/chat/channels/{cid}",
                           json={"remove_workdirs": [str(wt_b)]})
    assert patched.status_code == 200
    assert patched.json()["workdirs"] == [str(wt_a)]
