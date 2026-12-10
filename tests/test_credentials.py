"""凭据(环境):全局 + 项目继承、secret 列表隐藏与网页按需查看、工作区文件下发、
各写入口脱敏、credential.request,以及旧版单值凭据到环境的迁移。"""
from __future__ import annotations

import base64
import json
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from missioncrew.api import create_app
from missioncrew.collab.automations import AutomationService, save_automation
from missioncrew.collab.chat import ChatEngine
from missioncrew.collab.credentials import (credential_context_dir, delete_credential,
                                            effective_credentials, save_environment,
                                            write_credential_context)
from missioncrew.collab.github import github_token
from missioncrew.core.models import Project
from missioncrew.core.store import Store

GITHUB = "ghp_" + "a1B2c3D4e5" * 4          # 44 字符,像真的 GitHub token
PROJECT_GITHUB = "ghp_" + "Z9y8X7w6V5" * 4
NPM = "npm_" + "0123456789abcdef" * 2


def _secret(store, project_id: str, environment: str, value: str, *,
            variable: str = "TOKEN", description=None):
    """存一个只有单个 secret 变量的环境,如 GITHUB/TOKEN、NPM/TOKEN。"""
    return save_environment(store, project_id=project_id, name=environment,
                            description=description,
                            variables=[{"name": variable, "value": value}])[0]


def _run(store, chat: ChatEngine, role_id: str = "lead"):
    """在 general 起一个活动 Run 并装配,返回 (配置, 按该身份调用动作的函数)。"""
    channel = store.get_channel("general")
    root_id = store.add_message(channel.id, "human", "human", f"@{role_id} 执行", [role_id])
    run_id = store.add_chat_run(channel.id, role_id, root_id, root_id, 0)
    store.update_chat_run(run_id, "running", backend_id="std-1")
    config = chat._assemble(channel, store.get_role("webshop", role_id),
                            store.get_backend("std-1"), root_id, run_id=run_id)
    identity = chat.agent_tools.authenticate(
        Path(config.env["MISSIONCREW_AGENT_TOKEN_FILE"]).read_text().strip())

    def call(action, arguments):
        return chat.agent_tools.execute(
            identity, action, arguments, run_id, f"{action.replace('.', '-')}-{time.time_ns()}")
    return config, call


def _wait_runs(store, automation_id, count, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = store.list_automation_runs(automation_id, 50)
        if len(runs) >= count and all(run["status"] != "running" for run in runs):
            return list(reversed(runs))
        time.sleep(0.05)
    raise AssertionError("automation runs did not finish in time")


# ---- 存储与继承 ----

def test_secret_is_stored_apart_from_metadata_and_project_overrides_global(seeded):
    _secret(seeded, "", "GITHUB", f"  {GITHUB}\n", description="org PAT")
    _secret(seeded, "", "NPM", NPM)
    _secret(seeded, "webshop", "GITHUB", PROJECT_GITHUB, description="webshop only")

    rows = seeded._query("SELECT data, value FROM credentials ORDER BY id")
    assert all(GITHUB not in row["data"] and PROJECT_GITHUB not in row["data"] for row in rows)
    assert seeded.credential_secrets("", "GITHUB") == {"TOKEN": GITHUB}     # 首尾空白已去掉
    meta = seeded.get_credential("", "GITHUB")
    assert meta.has_value and meta.variable("TOKEN").fingerprint == "…" + GITHUB[-4:]
    assert seeded.get_credential("webshop", "GITHUB").id == "webshop:GITHUB"

    effective = {item.name: item for item in effective_credentials(seeded, "webshop")}
    assert effective["GITHUB"].project_id == "webshop"
    assert effective["NPM"].project_id == ""

    for name, variables in (("github", [{"name": "TOKEN", "value": "x" * 12}]),
                            ("NEW_ONE", [{"name": "TOKEN"}]),               # 新建必须给值
                            ("EMPTY", [{"name": "TOKEN", "value": "   "}])):
        with pytest.raises(ValueError):
            save_environment(seeded, project_id="", name=name, variables=variables)
    with pytest.raises(LookupError):
        _secret(seeded, "missing", "X", "y" * 12)


def test_credential_directory_follows_inheritance_and_changes(seeded):
    seeded.put_project(Project(id="other", name="Other"))
    _secret(seeded, "", "GITHUB", GITHUB)
    _secret(seeded, "webshop", "GITHUB", PROJECT_GITHUB)
    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"
    _secret(seeded, "webshop", "DEPLOY", pem, variable="KEY")

    webshop = write_credential_context(seeded, "webshop")
    other = credential_context_dir("other")
    assert webshop.stat().st_mode & 0o777 == 0o700
    assert (webshop / "GITHUB").stat().st_mode & 0o777 == 0o700
    assert (webshop / "GITHUB" / "TOKEN").read_text() == PROJECT_GITHUB
    assert (webshop / "GITHUB" / "TOKEN").stat().st_mode & 0o777 == 0o600
    assert (webshop / "DEPLOY" / "KEY").read_text() == pem + "\n"       # 多行值保留结尾换行
    # 全局环境保存时已写入所有项目的目录
    assert (other / "GITHUB" / "TOKEN").read_text() == GITHUB
    index = json.loads((webshop / "index.json").read_text())
    assert [item["name"] for item in index["credentials"]] == ["DEPLOY", "GITHUB"]
    assert index["credentials"][1] == {
        "name": "GITHUB", "description": "", "scope": "project",
        "variables": [{"name": "TOKEN", "secret": True, "available": True}]}
    assert GITHUB not in (webshop / "index.json").read_text()

    # 删掉项目覆盖后回落到全局那个;删掉全局后所有项目都没有了
    delete_credential(seeded, project_id="webshop", name="GITHUB")
    assert (webshop / "GITHUB" / "TOKEN").read_text() == GITHUB
    delete_credential(seeded, project_id="", name="GITHUB")
    assert not (webshop / "GITHUB").exists() and not (other / "GITHUB").exists()
    with pytest.raises(LookupError):
        delete_credential(seeded, project_id="", name="GITHUB")


# ---- 脱敏 ----

def test_messages_are_redacted_and_mention_offsets_stay_valid(seeded):
    _secret(seeded, "", "GITHUB", GITHUB)
    content = f"token {GITHUB} 给 @dev 看"
    start = content.index("@dev")
    msg_id = seeded.add_message("general", "human", "human", content, ["dev"],
                                mention_spans=[{"role_id": "dev", "start": start,
                                                "end": start + 4}])
    message = seeded.get_message(msg_id)
    assert message["content"] == "token [credential:GITHUB.TOKEN] 给 @dev 看"
    [span] = json.loads(message["mention_spans"])
    assert message["content"][span["start"]:span["end"]] == "@dev"
    # URL 编码形式同样替换;短于 8 个字符的值不替换,免得误伤正文
    _secret(seeded, "", "DOOR", "1234", variable="PIN")
    _secret(seeded, "", "WEIRD", "a+b/c=d" * 2, variable="KEY")
    msg_id = seeded.add_message("general", "agent", "agent",
                                "https://x/?k=a%2Bb%2Fc%3Dda%2Bb%2Fc%3Dd pin 1234", [])
    assert seeded.get_message(msg_id)["content"] == "https://x/?k=[credential:WEIRD.KEY] pin 1234"


def test_run_events_redact_values_split_across_stream_deltas(seeded):
    _secret(seeded, "", "GITHUB", GITHUB)
    run_id = seeded.add_chat_run("general", "lead", 1, 1, 0)
    text = f"the token is {GITHUB} done"
    for index in range(0, len(text), 5):        # 模拟流式输出的小片段
        seeded.append_run_event(run_id, "text", text[index:index + 5])
    seeded.append_run_event(run_id, "tool_result", f"stdout: {GITHUB}")
    seeded.append_run_event(run_id, "usage", json.dumps({"note": GITHUB}))
    events = seeded._query("SELECT kind, content FROM run_events WHERE run_id=?", (run_id,))
    joined = "".join(row["content"] for row in events)
    assert GITHUB not in joined
    assert events[0]["content"] == "the token is [credential:GITHUB.TOKEN] done"
    assert json.loads(events[2]["content"]) == {"note": "[credential:GITHUB.TOKEN]"}


# ---- Agent 工作区与提示词 ----

def test_workspace_exposes_credential_files_but_prompt_only_names(seeded):
    _secret(seeded, "", "GITHUB", GITHUB, description="org PAT")
    _secret(seeded, "webshop", "NPM", NPM)
    chat = ChatEngine(seeded, max_workers=2)
    config, _call = _run(seeded, chat, "dev")

    directory = Path(config.env["MISSIONCREW_CREDENTIALS_DIR"])
    assert directory.name == "credentials" and directory.is_symlink()
    assert directory.resolve() == credential_context_dir("webshop")
    assert str(credential_context_dir("webshop")) in config.allowed_dirs
    assert (directory / "GITHUB" / "TOKEN").read_text() == GITHUB
    assert "one file each): `GITHUB` (TOKEN); `NPM` (TOKEN)." in config.common_prompt
    everything = config.prompt + config.common_prompt + config.turn_prompt
    assert GITHUB not in everything and NPM not in everything
    manual = Path(config.env["MISSIONCREW_MANUAL"]).read_text()
    assert "## 12. Credentials (credential.*)" in manual

    # 人替换值后,既有工作区立即读到新值,不必重新装配
    _secret(seeded, "", "GITHUB", PROJECT_GITHUB)
    assert (directory / "GITHUB" / "TOKEN").read_text() == PROJECT_GITHUB


def test_credential_request_registers_pending_variables_and_posts_link(seeded):
    _secret(seeded, "", "GITHUB", GITHUB)
    chat = ChatEngine(seeded, max_workers=2)
    config, call = _run(seeded, chat, "dev")

    result = call("credential.request", {"name": "SENTRY",
                                         "description": "上报错误,project:read 权限",
                                         "variables": [{"name": "TOKEN"}]})
    assert result["credential"] == {
        "name": "SENTRY", "description": "上报错误,project:read 权限", "status": "pending",
        "variables": [{"name": "TOKEN", "secret": True, "status": "pending"}]}
    pending = seeded.get_credential("webshop", "SENTRY")
    assert not pending.has_value and pending.requested_by == "role:dev"
    receipt = seeded.list_messages("general")[-1]
    # 回执里的表单链接是资源 URL(聊天里能点开),同一个地址也回给角色,供它转述时引用
    form_url = "/resources/webshop/settings/credentials"
    assert "`credential.request`" in receipt["content"]
    assert f"[项目设置 → 凭据]({form_url})" in receipt["content"]
    assert result["resource_url"] == form_url
    # 待填写的不下发文件;人填写后出现在目录里,请求方信息清空
    directory = Path(config.env["MISSIONCREW_CREDENTIALS_DIR"])
    assert not (directory / "SENTRY").exists()
    _secret(seeded, "webshop", "SENTRY", "s" * 40)
    assert (directory / "SENTRY" / "TOKEN").read_text() == "s" * 40
    assert seeded.get_credential("webshop", "SENTRY").requested_by == ""

    for arguments, code in (
            ({"name": "GITHUB", "description": "x", "variables": [{"name": "TOKEN"}]},
             "already_exists"),
            ({"name": "bad-name", "description": "x", "variables": [{"name": "TOKEN"}]},
             "invalid_arguments"),
            ({"name": "OTHER", "variables": [{"name": "TOKEN"}]}, "invalid_arguments"),
            # 凭据一律是环境:不带 variables 的旧式单值请求被拒绝并说明怎么写
            ({"name": "OTHER", "description": "x"}, "invalid_arguments"),
            # GitHub 身份必须是 secret
            ({"name": "GITHUB", "description": "x",
              "variables": [{"name": "TOKEN", "secret": False, "value": "x"}]},
             "invalid_arguments")):
        with pytest.raises(Exception) as exc:
            call("credential.request", arguments)
        assert getattr(exc.value, "code", "") == code, (arguments, exc.value)


def test_agent_tool_arguments_and_published_files_are_redacted(seeded):
    _secret(seeded, "", "GITHUB", GITHUB)
    chat = ChatEngine(seeded, max_workers=2)
    _config, call = _run(seeded, chat, "lead")

    created = call("task.create", {"title": "接入 CI", "body": f"用 {GITHUB} 调 API",
                                   "labels": [f"token: {GITHUB}"]})
    task = seeded.get_task(created["task"]["id"])
    assert GITHUB not in json.dumps(task.to_dict(), ensure_ascii=False)
    assert "[credential:GITHUB.TOKEN]" in task.body

    call("document.publish", {
        "path": "notes/ci.md",
        "content_base64": base64.b64encode(f"token={GITHUB}\n".encode()).decode()})
    from missioncrew.collab.documents import library_for
    published = (library_for("webshop").root / "notes" / "ci.md").read_text()
    assert published == "token=[credential:GITHUB.TOKEN]\n"


# ---- 自动化脚本 ----

def test_automation_reads_credentials_and_its_output_is_redacted(seeded):
    _secret(seeded, "", "NPM", NPM)
    chat = ChatEngine(seeded, max_workers=2)
    service = AutomationService(seeded, chat.agent_tools)
    automation, _ = save_automation(seeded, "webshop", id="leaky", script=(
        'test -s "$MISSIONCREW_CREDENTIALS_DIR/NPM/TOKEN" && echo ok\n'
        'cat "$MISSIONCREW_CREDENTIALS_DIR/NPM/TOKEN" >&2\n'))
    service.trigger(automation)
    [run] = _wait_runs(seeded, automation.id, 1)
    assert run["stdout"].strip() == "ok"
    assert run["stderr"] == "[credential:NPM.TOKEN]"     # 脚本误打印的值落库前已替换
    with pytest.raises(Exception) as exc:     # 脚本身份不能请求凭据
        chat.agent_tools.execute(
            chat.agent_tools.authenticate(
                chat.agent_tools.issue_automation_token(automation, 600)),
            "credential.request", {"name": "X", "description": "x",
                                   "variables": [{"name": "TOKEN"}]}, None, "req-1")
    assert getattr(exc.value, "code", "") == "permission_denied", exc.value


# ---- HTTP API ----

def test_api_never_returns_secrets_and_lists_inherited_environments(seeded):
    token = [{"name": "TOKEN", "value": GITHUB}]
    with TestClient(create_app()) as client:
        created = client.post("/api/credentials", json={
            "name": "GITHUB", "description": "org PAT", "variables": token})
        assert created.status_code == 200, created.text
        assert created.json()["created"] is True and created.json()["scope"] == "global"
        assert client.post("/api/credentials", json={
            "name": "bad", "variables": token}).status_code == 400
        assert client.post("/api/credentials", json={"name": "NEW_ONE"}).status_code == 422
        assert client.post("/api/credentials", json={
            "name": "NEW_ONE", "variables": [{"name": "TOKEN"}]}).status_code == 400
        assert client.post("/api/projects/missing/credentials", json={
            "name": "X", "variables": token}).status_code == 404
        saved = client.post("/api/projects/webshop/credentials", json={
            "name": "GITHUB", "variables": [{"name": "TOKEN", "value": PROJECT_GITHUB}]})
        assert saved.status_code == 200 and saved.json()["id"] == "webshop:GITHUB"
        # 只改用途不动值
        assert client.post("/api/credentials", json={
            "name": "GITHUB", "description": "renamed",
            "variables": [{"name": "TOKEN"}]}).status_code == 200
        assert seeded.credential_secrets("", "GITHUB") == {"TOKEN": GITHUB}
        # 表单以为自己在新建时带 create:名字已被占用就拒绝,不整份换掉已有环境
        taken = client.post("/api/credentials", json={
            "name": "GITHUB", "create": True,
            "variables": [{"name": "OTHER", "value": "o" * 12}]})
        assert taken.status_code == 409 and "已存在" in taken.json()["detail"]
        assert seeded.credential_secrets("", "GITHUB") == {"TOKEN": GITHUB}

        listed = client.get("/api/projects/webshop/credentials").json()
        assert [item["name"] for item in listed["credentials"]] == ["GITHUB"]
        [inherited] = listed["inherited"]
        assert inherited["overridden"] is True and inherited["description"] == "renamed"
        everything = json.dumps([
            listed, client.get("/api/credentials").json(),
            client.get("/api/overview").json(),
            client.get("/api/projects/webshop/overview").json()], ensure_ascii=False)
        assert GITHUB not in everything and PROJECT_GITHUB not in everything

        assert client.delete("/api/projects/webshop/credentials/GITHUB").json() == {
            "deleted": True}
        assert client.delete("/api/projects/webshop/credentials/GITHUB").status_code == 404
        assert client.delete("/api/credentials/GITHUB").json() == {"deleted": True}


def test_api_reveals_credential_secrets_on_demand_with_no_store_and_audit(seeded):
    """网页按需查看 secret 走专用 /secrets 端点(带 Cache-Control: no-store 与审计),
    普通变量与待填变量不出现,常规列表/总览/保存接口仍绝不返回 secret 原文。"""
    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nline-1\nline-2\n-----END OPENSSH PRIVATE KEY-----"
    with TestClient(create_app()) as client:
        client.post("/api/credentials", json={
            "name": "GLOBAL_API", "description": "全局 API",
            "variables": [
                {"name": "URL", "secret": False, "value": "https://api.example.com"},
                {"name": "TOKEN", "secret": True, "value": GITHUB},
            ],
        })
        client.post("/api/projects/webshop/credentials", json={
            "name": "LOCAL_BOT", "description": "本机 Bot",
            "variables": [
                {"name": "USERNAME", "secret": False, "value": "admin-operator"},
                {"name": "PASSWORD", "secret": True, "value": BOT_PASSWORD},
                {"name": "PEM_KEY", "secret": True, "value": pem},
            ],
        })
        # 追加一个待填写的 secret 变量,不应出现在 /secrets 返回值里
        chat = ChatEngine(seeded, max_workers=2)
        _config, call = _run(seeded, chat, "dev")
        call("credential.request", {
            "name": "LOCAL_BOT", "description": "补一个待填变量",
            "variables": [{"name": "PENDING_KEY"}],
        })

        global_resp = client.get("/api/credentials/GLOBAL_API/secrets")
        assert global_resp.status_code == 200, global_resp.text
        assert global_resp.headers.get("cache-control") == "no-store"
        assert global_resp.json() == {
            "name": "GLOBAL_API", "scope": "global", "secrets": {"TOKEN": GITHUB},
        }

        proj_resp = client.get("/api/projects/webshop/credentials/LOCAL_BOT/secrets")
        assert proj_resp.status_code == 200, proj_resp.text
        assert proj_resp.headers.get("cache-control") == "no-store"
        assert proj_resp.json() == {
            "name": "LOCAL_BOT", "scope": "project",
            "secrets": {"PASSWORD": BOT_PASSWORD, "PEM_KEY": pem},
        }

        # 不存在的环境/项目返回 404;项目端点不越权读全局环境
        assert client.get("/api/credentials/MISSING/secrets").status_code == 404
        assert client.get("/api/projects/missing/credentials/LOCAL_BOT/secrets").status_code == 404
        assert client.get("/api/projects/webshop/credentials/MISSING/secrets").status_code == 404
        assert client.get("/api/projects/webshop/credentials/GLOBAL_API/secrets").status_code == 404

        # 常规列表与总览接口依然不包含 secret 原文
        regular = json.dumps([
            client.get("/api/credentials").json(),
            client.get("/api/projects/webshop/credentials").json(),
            client.get("/api/overview").json(),
            client.get("/api/projects/webshop/overview").json(),
        ], ensure_ascii=False)
        assert GITHUB not in regular and BOT_PASSWORD not in regular and pem not in regular

    # 审计只记录查看行为和环境信息,不记录 secret 原文
    audits = seeded._query(
        "SELECT actor, action, detail FROM audit WHERE action='credential_secrets_viewed' ORDER BY id")
    assert len(audits) == 2
    assert audits[0]["actor"] == "human" and "scope=global" in audits[0]["detail"] and "name=GLOBAL_API" in audits[0]["detail"]
    assert audits[1]["actor"] == "human" and "scope=project" in audits[1]["detail"] and "name=LOCAL_BOT" in audits[1]["detail"]
    audit_text = " ".join(row["detail"] for row in audits)
    assert GITHUB not in audit_text and BOT_PASSWORD not in audit_text and pem not in audit_text


def test_deleting_project_drops_its_credentials_and_directory(seeded):
    with TestClient(create_app()) as client:
        client.post("/api/projects", json={"id": "tmp", "name": "Tmp"})
        _secret(seeded, "tmp", "X", "x" * 20)
        assert (credential_context_dir("tmp") / "X" / "TOKEN").exists()
        assert client.delete("/api/projects/tmp").status_code == 200
    assert seeded.list_credentials("tmp") == []
    assert not credential_context_dir("tmp").exists()


# ---- 多个变量的环境:每个变量各自标记是否 secret ----

BOT_PASSWORD = "p@ss-" + "Qw3rTy9z" * 3
BOT_VARIABLES = [{"name": "URL", "secret": False, "value": "http://127.0.0.1:8791"},
                 {"name": "USERNAME", "secret": False, "value": "admin-operator"},
                 {"name": "PASSWORD", "secret": True, "value": BOT_PASSWORD}]


def test_environment_keeps_secret_values_apart_and_writes_a_directory(seeded):
    environment, created = save_environment(
        seeded, project_id="webshop", name="LOCAL_BOT", description="本机 Bot 控制台",
        variables=BOT_VARIABLES)
    assert created and environment.has_value
    # 元数据里只有普通变量的值;secret 只留指纹,原文只在 value 列
    data = json.dumps(seeded.get_credential("webshop", "LOCAL_BOT").to_dict())
    assert "admin-operator" in data and BOT_PASSWORD not in data
    password = environment.variable("PASSWORD")
    assert password.secret and password.value == "" and password.fingerprint == "…Ty9z"
    assert seeded.credential_secrets("webshop", "LOCAL_BOT") == {"PASSWORD": BOT_PASSWORD}

    directory = credential_context_dir("webshop") / "LOCAL_BOT"
    assert directory.is_dir() and directory.stat().st_mode & 0o777 == 0o700
    assert {entry.name: entry.read_text() for entry in directory.iterdir()} == {
        "URL": "http://127.0.0.1:8791", "USERNAME": "admin-operator",
        "PASSWORD": BOT_PASSWORD}
    assert (directory / "PASSWORD").stat().st_mode & 0o777 == 0o600
    index_text = (credential_context_dir("webshop") / "index.json").read_text()
    assert BOT_PASSWORD not in index_text
    [entry] = json.loads(index_text)["credentials"]
    assert entry["variables"] == [
        {"name": "URL", "secret": False, "available": True, "value": "http://127.0.0.1:8791"},
        {"name": "USERNAME", "secret": False, "available": True, "value": "admin-operator"},
        {"name": "PASSWORD", "secret": True, "available": True}]

    # 只有 secret 变量脱敏,占位符带环境名和变量名;普通变量的值原样保留
    text = seeded.redact_credentials(f"curl -u admin-operator:{BOT_PASSWORD} http://127.0.0.1:8791")
    assert text == "curl -u admin-operator:[credential:LOCAL_BOT.PASSWORD] http://127.0.0.1:8791"


def test_environment_update_replaces_the_variable_list_and_guards_secret_values(seeded):
    save_environment(seeded, project_id="webshop", name="LOCAL_BOT", variables=BOT_VARIABLES)
    directory = credential_context_dir("webshop") / "LOCAL_BOT"

    # 不带 value = 保留原值;列表里没有的变量被删掉,文件一起消失
    updated, created = save_environment(seeded, project_id="webshop", name="LOCAL_BOT", variables=[
        {"name": "USERNAME", "secret": False, "value": "root-operator"},
        {"name": "PASSWORD", "secret": True}])
    assert not created and [item.name for item in updated.variables] == ["USERNAME", "PASSWORD"]
    assert sorted(entry.name for entry in directory.iterdir()) == ["PASSWORD", "USERNAME"]
    assert (directory / "USERNAME").read_text() == "root-operator"
    assert (directory / "PASSWORD").read_text() == BOT_PASSWORD

    # 普通变量改成 secret 可以沿用原值,之后它不再出现在元数据里并开始脱敏
    save_environment(seeded, project_id="webshop", name="LOCAL_BOT", variables=[
        {"name": "USERNAME", "secret": True}, {"name": "PASSWORD", "secret": True}])
    assert "root-operator" not in json.dumps(
        seeded.get_credential("webshop", "LOCAL_BOT").to_dict())
    assert seeded.redact_credentials("login root-operator") == \
        "login [credential:LOCAL_BOT.USERNAME]"

    # secret 改回普通变量必须重新填值,否则等于把保密值显示出来
    with pytest.raises(ValueError, match="重新填写"):
        save_environment(seeded, project_id="webshop", name="LOCAL_BOT", variables=[
            {"name": "USERNAME", "secret": True}, {"name": "PASSWORD", "secret": False}])
    for variables, message in (([], "至少"),
                               ([{"name": "bad-name", "value": "x"}], "变量名"),
                               ([{"name": "A", "value": "1"}, {"name": "A", "value": "2"}], "重复"),
                               ([{"name": "NEW_ONE", "secret": True}], "请填写"),
                               ([{"name": "BIG", "secret": False, "value": "x" * 5000}], "4 KB")):
        with pytest.raises(ValueError, match=message):
            save_environment(seeded, project_id="webshop", name="LOCAL_BOT", variables=variables)

    # GITHUB 环境的 TOKEN 是 GitHub 身份,不能存成明文变量;同一环境里的其他变量不受限
    with pytest.raises(ValueError, match="GitHub 身份"):
        save_environment(seeded, project_id="", name="GITHUB", variables=[
            {"name": "TOKEN", "secret": False, "value": GITHUB}])
    save_environment(seeded, project_id="", name="GITHUB", variables=[
        {"name": "TOKEN", "value": GITHUB},
        {"name": "API_URL", "secret": False, "value": "https://api.github.com"}])
    assert github_token(seeded, "webshop") == (GITHUB, "global")


def test_project_environment_replaces_the_global_one_as_a_whole(seeded):
    save_environment(seeded, project_id="", name="STAGING", variables=BOT_VARIABLES)
    root = credential_context_dir("webshop")
    assert sorted(entry.name for entry in (root / "STAGING").iterdir()) == [
        "PASSWORD", "URL", "USERNAME"]
    # 项目里同名的环境整份盖住全局那个:不是逐变量合并,全局有而项目没有的变量也看不到
    _secret(seeded, "webshop", "STAGING", "p" * 20, variable="PASSWORD")
    assert [entry.name for entry in (root / "STAGING").iterdir()] == ["PASSWORD"]
    assert (root / "STAGING" / "PASSWORD").read_text() == "p" * 20
    delete_credential(seeded, project_id="webshop", name="STAGING")
    assert (root / "STAGING" / "URL").read_text() == "http://127.0.0.1:8791"

    # GitHub 身份跟着同一条规则走:项目自己的 GITHUB 环境里没有 TOKEN 时,不回落到全局的
    _secret(seeded, "", "GITHUB", GITHUB)
    assert github_token(seeded, "webshop") == (GITHUB, "global")
    _secret(seeded, "webshop", "GITHUB", "https://ghe.example.com", variable="API_URL")
    assert github_token(seeded, "webshop") == ("", "")
    assert not (root / "GITHUB" / "TOKEN").exists()
    save_environment(seeded, project_id="webshop", name="GITHUB", variables=[
        {"name": "API_URL", "secret": False, "value": "https://ghe.example.com"},
        {"name": "TOKEN", "value": PROJECT_GITHUB}])
    assert github_token(seeded, "webshop") == (PROJECT_GITHUB, "project")
    assert github_token(seeded, "") == (GITHUB, "global")


def test_credential_request_with_variables_registers_an_environment(seeded):
    chat = ChatEngine(seeded, max_workers=2)
    config, call = _run(seeded, chat, "dev")
    directory = Path(config.env["MISSIONCREW_CREDENTIALS_DIR"]) / "LOCAL_BOT"

    result = call("credential.request", {
        "name": "LOCAL_BOT", "description": "登录本机 Bot 控制台",
        "variables": [{"name": "USERNAME", "secret": False, "value": "admin-operator"},
                      {"name": "PASSWORD"}]})
    assert result["credential"] == {
        "name": "LOCAL_BOT", "description": "登录本机 Bot 控制台",
        "status": "pending", "variables": [
            {"name": "USERNAME", "secret": False, "status": "available"},
            {"name": "PASSWORD", "secret": True, "status": "pending"}]}
    assert result["resource_url"] == "/resources/webshop/settings/credentials"
    receipt = seeded.list_messages("general")[-1]["content"]
    assert "请求环境 `LOCAL_BOT`" in receipt and "待填写变量 `PASSWORD`" in receipt
    pending = seeded.get_credential("webshop", "LOCAL_BOT")
    assert not pending.has_value and pending.requested_by == "role:dev"
    # Agent 自己带来的普通变量马上可用;secret 等人填,索引里标着还缺
    assert (directory / "USERNAME").read_text() == "admin-operator"
    assert not (directory / "PASSWORD").exists()
    [entry] = json.loads((directory.parent / "index.json").read_text())["credentials"]
    assert entry["variables"][1] == {"name": "PASSWORD", "secret": True, "available": False}
    assert "one file each): `LOCAL_BOT` (USERNAME)." in chat._credentials_line("webshop")

    # 人把缺的补上后环境不再待填写;Agent 再要同样的变量得到 already_exists
    save_environment(seeded, project_id="webshop", name="LOCAL_BOT", variables=[
        {"name": "USERNAME", "secret": False, "value": "admin-operator"},
        {"name": "PASSWORD", "secret": True, "value": BOT_PASSWORD}])
    filled = seeded.get_credential("webshop", "LOCAL_BOT")
    assert filled.has_value and filled.requested_by == ""
    assert (directory / "PASSWORD").read_text() == BOT_PASSWORD
    with pytest.raises(Exception) as exc:
        call("credential.request", {"name": "LOCAL_BOT", "description": "x",
                                    "variables": [{"name": "PASSWORD"}]})
    assert getattr(exc.value, "code", "") == "already_exists", exc.value

    # 给已有环境补一个变量:原有变量和它们的值不动,环境回到待填写
    call("credential.request", {"name": "LOCAL_BOT", "description": "再要一个 API key",
                                "variables": [{"name": "USERNAME", "secret": True},
                                              {"name": "API_KEY"}]})
    extended = seeded.get_credential("webshop", "LOCAL_BOT")
    assert [(item.name, item.secret, item.has_value) for item in extended.variables] == [
        ("USERNAME", False, True), ("PASSWORD", True, True), ("API_KEY", True, False)]
    assert not extended.has_value and extended.description == "登录本机 Bot 控制台"
    assert (directory / "PASSWORD").read_text() == BOT_PASSWORD

    # 补填待填写的 secret 变量(credential.request 允许带已知 secret 值)
    filled_by_agent = call("credential.request", {
        "name": "LOCAL_BOT", "description": "补填 API key",
        "variables": [{"name": "API_KEY", "value": "bot-api-secret-987654"}]})
    assert filled_by_agent["credential"]["status"] == "available"
    assert "bot-api-secret-987654" not in json.dumps(filled_by_agent, ensure_ascii=False)
    assert (directory / "API_KEY").read_text() == "bot-api-secret-987654"
    assert (directory / "PASSWORD").read_text() == BOT_PASSWORD     # 原有 secret 保留
    assert seeded.get_credential("webshop", "LOCAL_BOT").requested_by == ""

    # 新建环境时可同时带上已知的 secret 值与待人填写的 secret
    mixed = call("credential.request", {
        "name": "MIXED_ENV", "description": "部分已知的环境",
        "variables": [{"name": "TOKEN", "value": "known-secret-12345678"},
                      {"name": "ADMIN_PASS"}]})
    assert mixed["credential"]["status"] == "pending"
    assert mixed["credential"]["variables"] == [
        {"name": "TOKEN", "secret": True, "status": "available"},
        {"name": "ADMIN_PASS", "secret": True, "status": "pending"}]
    assert "known-secret-12345678" not in json.dumps(mixed, ensure_ascii=False)
    assert (directory.parent / "MIXED_ENV" / "TOKEN").read_text() == "known-secret-12345678"
    assert not (directory.parent / "MIXED_ENV" / "ADMIN_PASS").exists()

    # 继承的全局环境缺变量或空 variables 仍拒绝
    save_environment(seeded, project_id="", name="SHARED", variables=BOT_VARIABLES)
    for arguments in ({"name": "SHARED", "variables": [{"name": "API_KEY"}]},
                      {"name": "OTHER", "variables": []}):
        with pytest.raises(Exception) as exc:
            call("credential.request", {"description": "x", **arguments})
        assert getattr(exc.value, "code", "") == "invalid_arguments", (arguments, exc.value)
    with pytest.raises(Exception) as exc:      # 全局环境里已有的变量:直接用(并提示 credential.save)
        call("credential.request", {"name": "SHARED", "description": "x",
                                    "variables": [{"name": "PASSWORD"}]})
    assert getattr(exc.value, "code", "") == "already_exists", exc.value
    assert "credential.save" in str(exc.value)
    assert seeded.get_credential("webshop", "SHARED") is None


def test_credential_save_creates_fills_and_rotates_secrets(seeded):
    chat = ChatEngine(seeded, max_workers=2)
    config, call = _run(seeded, chat, "dev")
    cred_dir = Path(config.env["MISSIONCREW_CREDENTIALS_DIR"])
    token_v1 = "sntrys_" + "a1b2c3d4" * 4
    token_v2 = "sntrys_" + "Z9y8X7w6" * 4

    # 1. Agent 新建含 secret 与普通变量的环境:立即落盘 0600,返回值和频道回执均不含 secret
    created = call("credential.save", {
        "name": "SENTRY", "description": "Sentry 上报与查询",
        "variables": [{"name": "URL", "secret": False, "value": "https://sentry.example.com"},
                      {"name": "TOKEN", "value": token_v1}],
    })
    assert created["created"] is True
    assert created["updated_variables"] == ["URL", "TOKEN"]
    assert created["overrides_global"] is False
    assert created["resource_url"] == "/resources/webshop/settings/credentials"
    assert created["credential"] == {
        "name": "SENTRY", "description": "Sentry 上报与查询", "scope": "project",
        "status": "available",
        "variables": [{"name": "URL", "secret": False, "status": "available"},
                      {"name": "TOKEN", "secret": True, "status": "available"}],
    }
    assert token_v1 not in json.dumps(created, ensure_ascii=False)
    receipt = seeded.list_messages("general")[-1]["content"]
    assert "`credential.save`" in receipt and "`SENTRY`" in receipt and token_v1 not in receipt
    assert (cred_dir / "SENTRY" / "TOKEN").read_text() == token_v1
    assert (cred_dir / "SENTRY" / "TOKEN").stat().st_mode & 0o777 == 0o600
    assert (cred_dir / "SENTRY" / "URL").read_text() == "https://sentry.example.com"
    stored = seeded.get_credential("webshop", "SENTRY")
    assert stored.has_value and stored.variable("TOKEN").fingerprint == "…" + token_v1[-4:]
    assert token_v1 not in json.dumps(stored.to_dict(), ensure_ascii=False)
    assert seeded.redact_credentials(f"auth {token_v1}") == "auth [credential:SENTRY.TOKEN]"

    # 2. 轮换已有 secret:未提及的变量和原 description 保持不动,文件和指纹立即更新
    rotated = call("credential.save", {
        "name": "SENTRY",
        "variables": [{"name": "TOKEN", "value": token_v2}],
    })
    assert rotated["created"] is False and rotated["updated_variables"] == ["TOKEN"]
    assert (cred_dir / "SENTRY" / "TOKEN").read_text() == token_v2
    assert (cred_dir / "SENTRY" / "URL").read_text() == "https://sentry.example.com"
    stored = seeded.get_credential("webshop", "SENTRY")
    assert stored.description == "Sentry 上报与查询"
    assert stored.variable("TOKEN").fingerprint == "…" + token_v2[-4:]

    # 3. 更新已有普通变量时省略 secret 保持为普通变量;显式改 secret 可升降级
    call("credential.save", {
        "name": "SENTRY",
        "variables": [{"name": "URL", "value": "https://sentry2.example.com"}],
    })
    assert not seeded.get_credential("webshop", "SENTRY").variable("URL").secret
    assert seeded.get_credential("webshop", "SENTRY").variable("URL").value == \
        "https://sentry2.example.com"
    assert (cred_dir / "SENTRY" / "TOKEN").read_text() == token_v2
    call("credential.save", {
        "name": "SENTRY",
        "variables": [{"name": "URL", "secret": True, "value": "https://private-sentry.internal"}],
    })
    assert seeded.get_credential("webshop", "SENTRY").variable("URL").secret
    assert seeded.get_credential("webshop", "SENTRY").variable("URL").value == ""
    assert seeded.credential_secrets("webshop", "SENTRY")["URL"] == "https://private-sentry.internal"
    call("credential.save", {
        "name": "SENTRY",
        "variables": [{"name": "URL", "secret": False, "value": "https://public.example.com"}],
    })
    assert not seeded.get_credential("webshop", "SENTRY").variable("URL").secret
    assert "URL" not in seeded.credential_secrets("webshop", "SENTRY")

    # 4. 补填经 credential.request 登记的待填 secret:部分填完保留 requested_by,全填完清空
    call("credential.request", {
        "name": "DEPLOY", "description": "部署账号",
        "variables": [{"name": "KEY_A"}, {"name": "KEY_B"}],
    })
    part = call("credential.save", {
        "name": "DEPLOY", "variables": [{"name": "KEY_A", "value": "deploy-key-aaaa1111"}],
    })
    assert part["credential"]["status"] == "pending"
    assert seeded.get_credential("webshop", "DEPLOY").requested_by == "role:dev"
    done = call("credential.save", {
        "name": "DEPLOY", "variables": [{"name": "KEY_B", "value": "deploy-key-bbbb2222"}],
    })
    assert done["credential"]["status"] == "available"
    assert seeded.get_credential("webshop", "DEPLOY").has_value
    assert seeded.get_credential("webshop", "DEPLOY").requested_by == ""
    assert (cred_dir / "DEPLOY" / "KEY_A").read_text() == "deploy-key-aaaa1111"
    assert (cred_dir / "DEPLOY" / "KEY_B").read_text() == "deploy-key-bbbb2222"

    # 5. GITHUB/TOKEN 更新同步 gh 配置,且拒绝存为普通变量
    call("credential.save", {
        "name": "GITHUB", "description": "项目 GitHub PAT",
        "variables": [{"name": "TOKEN", "value": PROJECT_GITHUB}],
    })
    assert github_token(seeded, "webshop") == (PROJECT_GITHUB, "project")
    assert (cred_dir / "GITHUB" / "TOKEN").read_text() == PROJECT_GITHUB

    # 6. 参数校验错误
    for bad_args in (
            {"name": "SENTRY"},
            {"name": "SENTRY", "variables": []},
            {"name": "SENTRY", "variables": [{"name": "TOKEN"}]},
            {"name": "SENTRY", "variables": [{"name": "TOKEN", "value": "   "}]},
            {"name": "bad-name", "variables": [{"name": "TOKEN", "value": "x" * 12}]},
            {"name": "SENTRY", "description": 123, "variables": [{"name": "TOKEN", "value": "x"}]},
            {"name": "GITHUB", "variables": [{"name": "TOKEN", "secret": False, "value": GITHUB}]},
            {"name": "SENTRY", "variables": [{"name": "BIG", "secret": False, "value": "x" * 5000}]}):
        with pytest.raises(Exception) as exc:
            call("credential.save", bad_args)
        assert getattr(exc.value, "code", "") == "invalid_arguments", (bad_args, exc.value)


def test_credential_save_global_override_and_redaction(seeded):
    save_environment(seeded, project_id="", name="STAGING", description="全局预发",
                     variables=BOT_VARIABLES)
    _secret(seeded, "", "GITHUB", GITHUB)
    chat = ChatEngine(seeded, max_workers=2)
    config, call = _run(seeded, chat, "dev")
    cred_dir = Path(config.env["MISSIONCREW_CREDENTIALS_DIR"])
    run_id = seeded._query("SELECT id FROM chat_runs ORDER BY id DESC LIMIT 1")[0]["id"]

    # 1. 全局环境不允许只更新部分变量(避免整份覆盖丢掉其他变量)
    with pytest.raises(Exception) as exc:
        call("credential.save", {
            "name": "STAGING", "variables": [{"name": "PASSWORD", "value": "new-pass-123456"}]})
    assert getattr(exc.value, "code", "") == "invalid_arguments"
    assert seeded.get_credential("webshop", "STAGING") is None
    assert (cred_dir / "STAGING" / "PASSWORD").read_text() == BOT_PASSWORD

    # 2. 提供全局环境的全部变量即可在本项目创建覆盖,省略 secret/description 时沿用全局
    override = call("credential.save", {
        "name": "STAGING",
        "variables": [{"name": "URL", "value": "http://127.0.0.1:9999"},
                      {"name": "USERNAME", "value": "proj-admin"},
                      {"name": "PASSWORD", "value": "proj-pass-999999"}],
    })
    assert override["created"] is True and override["overrides_global"] is True
    assert "覆盖同名全局环境" in seeded.list_messages("general")[-1]["content"]
    proj_env = seeded.get_credential("webshop", "STAGING")
    assert proj_env.description == "全局预发"
    assert not proj_env.variable("URL").secret and not proj_env.variable("USERNAME").secret
    assert proj_env.variable("PASSWORD").secret
    assert (cred_dir / "STAGING" / "PASSWORD").read_text() == "proj-pass-999999"
    # 全局环境本身未被改动
    assert seeded.credential_secrets("", "STAGING") == {"PASSWORD": BOT_PASSWORD}

    # 3. 写入与已有凭据同值的 secret 不会被提前脱敏弄坏;而 description 和普通变量里的
    # 既有或新写入 secret 都会被脱敏
    fresh_secret = "fresh_secret_token_987654321"
    seeded.append_run_event(run_id, "tool", f"call credential.save {fresh_secret}")
    seeded.stream_run_event(run_id, "text", f"buffered {fresh_secret}")
    call("credential.save", {
        "name": "MIRROR",
        "description": f"mirrors {GITHUB} and {fresh_secret}",
        "variables": [{"name": "SAME_AS_GH", "secret": True, "value": GITHUB},
                      {"name": "FRESH", "secret": True, "value": fresh_secret},
                      {"name": "LEAK_TRY", "secret": False, "value": f"{GITHUB} / {fresh_secret}"}],
    })
    assert seeded.credential_secrets("webshop", "MIRROR") == {
        "SAME_AS_GH": GITHUB, "FRESH": fresh_secret}
    mirror = seeded.get_credential("webshop", "MIRROR")
    assert GITHUB not in mirror.description and fresh_secret not in mirror.description
    assert "[credential:GITHUB.TOKEN]" in mirror.description
    assert "[credential:MIRROR.FRESH]" in mirror.description
    leak_val = mirror.variable("LEAK_TRY").value
    assert GITHUB not in leak_val and fresh_secret not in leak_val
    assert "[credential:GITHUB.TOKEN]" in leak_val and "[credential:MIRROR.FRESH]" in leak_val
    # 保存前已写入/在缓冲里的 run_events 均已补脱敏
    events = seeded.run_events_page(run_id)["events"]
    joined = "\n".join(row["content"] for row in events)
    assert fresh_secret not in joined
    assert "[credential:MIRROR.FRESH]" in joined


def test_automation_can_opt_in_to_credential_save(seeded):
    chat = ChatEngine(seeded, max_workers=2)
    service = AutomationService(seeded, chat.agent_tools)
    # 默认白名单不含 credential.save
    default_auto, _ = save_automation(seeded, "webshop", id="no-cred", script="echo ok\n")
    with pytest.raises(Exception) as exc:
        chat.agent_tools.execute(
            chat.agent_tools.authenticate(
                chat.agent_tools.issue_automation_token(default_auto, 600)),
            "credential.save",
            {"name": "ROTATED", "variables": [{"name": "TOKEN", "value": "tok_1234567890"}]},
            None, "auto-deny-1")
    assert getattr(exc.value, "code", "") == "permission_denied", exc.value

    # 显式授权 credential.save 后可轮换 secret,且新 secret 在脚本输出里会被脱敏
    rotated_auto, _ = save_automation(
        seeded, "webshop", id="rotator", actions=["credential.save"],
        script="echo ok\n")
    new_token = "rot_" + "AbCdEf1234" * 3
    res = chat.agent_tools.execute(
        chat.agent_tools.authenticate(
            chat.agent_tools.issue_automation_token(rotated_auto, 600)),
        "credential.save",
        {"name": "ROTATED", "description": "自动轮换令牌",
         "variables": [{"name": "TOKEN", "value": new_token}]},
        None, "auto-ok-1")
    assert res["created"] is True
    assert (credential_context_dir("webshop") / "ROTATED" / "TOKEN").read_text() == new_token
    assert seeded.redact_credentials(f"out {new_token}") == "out [credential:ROTATED.TOKEN]"


def test_api_saves_environments_and_only_returns_plain_variable_values(seeded):
    with TestClient(create_app()) as client:
        created = client.post("/api/projects/webshop/credentials", json={
            "name": "LOCAL_BOT", "description": "本机 Bot 控制台", "variables": BOT_VARIABLES})
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["created"] is True and body["has_value"] and "kind" not in body
        listing = client.get("/api/projects/webshop/credentials")
        assert BOT_PASSWORD not in listing.text and "admin-operator" in listing.text
        [item] = listing.json()["credentials"]
        assert item["variables"][2] == {"name": "PASSWORD", "secret": True, "has_value": True,
                                        "fingerprint": "…Ty9z", "value": ""}
        # 保留 secret 原值、只改普通变量
        kept = client.post("/api/projects/webshop/credentials", json={
            "name": "LOCAL_BOT", "variables": [
                {"name": "URL", "secret": False, "value": "http://127.0.0.1:9000"},
                {"name": "PASSWORD", "secret": True}]})
        assert kept.status_code == 200, kept.text
        assert seeded.credential_secrets("webshop", "LOCAL_BOT") == {"PASSWORD": BOT_PASSWORD}
        for payload in ({"name": "LOCAL_BOT", "variables": []},
                        {"name": "LOCAL_BOT", "variables": [{"name": "TOKEN"}]}):
            assert client.post("/api/projects/webshop/credentials",
                               json=payload).status_code == 400, payload
        assert client.delete("/api/projects/webshop/credentials/LOCAL_BOT").status_code == 200
        assert not (credential_context_dir("webshop") / "LOCAL_BOT").exists()



# ---- 旧版单值凭据迁成环境 ----

def _legacy_row(store, project_id, name, value, **extra):
    """按旧版格式直接写一行单值凭据(值是原文,元数据里没有 variables)。"""
    data = {"name": name, "project_id": project_id, "description": f"{name} 的用途",
            "has_value": bool(value), "fingerprint": f"…{value[-4:]}" if value else "",
            "requested_by": "", "created_at": 1.0, "updated_at": 2.0, **extra}
    store._execute("INSERT INTO credentials(id, data, value) VALUES(?, ?, ?)",
                   (f"{project_id}:{name}" if project_id else name, json.dumps(data), value))


def test_legacy_single_value_credentials_become_environments(seeded):
    _legacy_row(seeded, "", "GITHUB_TOKEN", GITHUB)
    _legacy_row(seeded, "webshop", "GITHUB_TOKEN", PROJECT_GITHUB, kind="secret", variables=[])
    _legacy_row(seeded, "webshop", "NPM_TOKEN", NPM)
    _legacy_row(seeded, "webshop", "SENTRY_TOKEN", "", requested_by="role:dev")
    # 上一版已经是环境的行:只去掉不再使用的字段
    seeded._execute("INSERT INTO credentials(id, data, value) VALUES(?, ?, ?)", (
        "webshop:LOCAL_BOT", json.dumps({
            "name": "LOCAL_BOT", "project_id": "webshop", "description": "bot", "has_value": True,
            "fingerprint": "", "requested_by": "", "created_at": 1.0, "updated_at": 2.0,
            "kind": "environment", "variables": [
                {"name": "USERNAME", "secret": False, "has_value": True, "fingerprint": "",
                 "value": "admin"},
                {"name": "PASSWORD", "secret": True, "has_value": True, "fingerprint": "…Ty9z",
                 "value": ""}]}), json.dumps({"PASSWORD": BOT_PASSWORD})))

    migrated = Store(seeded.path)       # 打开库时迁移
    assert sorted(item.id for item in migrated.list_credentials()) == [
        "GITHUB", "webshop:GITHUB", "webshop:LOCAL_BOT", "webshop:NPM_TOKEN",
        "webshop:SENTRY_TOKEN"]
    # GitHub 身份:GITHUB_TOKEN -> GITHUB / TOKEN,项目覆盖全局的关系不变
    assert github_token(migrated, "webshop") == (PROJECT_GITHUB, "project")
    assert github_token(migrated, "") == (GITHUB, "global")
    identity = migrated.get_credential("", "GITHUB")
    assert identity.description == "GITHUB_TOKEN 的用途" and identity.created_at == 1.0
    [token] = identity.variables
    assert (token.name, token.secret, token.has_value, token.fingerprint) == (
        "TOKEN", True, True, "…" + GITHUB[-4:])
    # 其他凭据:同名环境,值在变量 VALUE 里;待填写的仍然待填写
    assert migrated.credential_secrets("webshop", "NPM_TOKEN") == {"VALUE": NPM}
    pending = migrated.get_credential("webshop", "SENTRY_TOKEN")
    assert not pending.has_value and pending.requested_by == "role:dev"
    assert [(item.name, item.has_value) for item in pending.variables] == [("VALUE", False)]
    assert migrated.credential_secrets("webshop", "LOCAL_BOT") == {"PASSWORD": BOT_PASSWORD}
    assert migrated.get_credential("webshop", "LOCAL_BOT").variable("USERNAME").value == "admin"
    raw = "".join(row["data"] for row in migrated._query("SELECT data FROM credentials"))
    assert '"kind"' not in raw and GITHUB not in raw and NPM not in raw
    assert migrated.redact_credentials(f"{NPM} {GITHUB}") == (
        "[credential:NPM_TOKEN.VALUE] [credential:GITHUB.TOKEN]")

    # 目录按新形态重写:旧版留下的同名文件被目录取代
    root = credential_context_dir("webshop")
    root.mkdir(parents=True, exist_ok=True)
    (root / "NPM_TOKEN").write_text(NPM)
    (root / "GITHUB_TOKEN").write_text(PROJECT_GITHUB)
    write_credential_context(migrated, "webshop")
    assert (root / "NPM_TOKEN" / "VALUE").read_text() == NPM
    assert (root / "GITHUB" / "TOKEN").read_text() == PROJECT_GITHUB
    assert not (root / "GITHUB_TOKEN").exists() and not (root / "SENTRY_TOKEN").exists()

    # 再打开一次不再改动
    before = [tuple(row) for row in migrated._query("SELECT id, data, value FROM credentials")]
    assert Store(seeded.path)._migrate_credentials_to_environments() == 0
    assert [tuple(row) for row in Store(seeded.path)._query(
        "SELECT id, data, value FROM credentials")] == before


def test_legacy_github_token_merges_into_an_existing_github_environment(seeded):
    # 上一版里人已经建了 GITHUB 环境(没有 TOKEN):旧凭据并进去,环境原有变量保留
    save_environment(seeded, project_id="", name="GITHUB", description="自建 GHE", variables=[
        {"name": "API_URL", "secret": False, "value": "https://ghe.example.com"}])
    # 项目里的 GITHUB 环境自己已有 TOKEN:保留它,旧凭据按普通规则迁,值不丢
    _secret(seeded, "webshop", "GITHUB", PROJECT_GITHUB)
    _legacy_row(seeded, "", "GITHUB_TOKEN", GITHUB)
    _legacy_row(seeded, "webshop", "GITHUB_TOKEN", NPM)

    migrated = Store(seeded.path)
    merged = migrated.get_credential("", "GITHUB")
    assert [item.name for item in merged.variables] == ["API_URL", "TOKEN"]
    assert merged.description == "自建 GHE" and merged.has_value
    assert github_token(migrated, "") == (GITHUB, "global")
    assert github_token(migrated, "webshop") == (PROJECT_GITHUB, "project")
    assert migrated.credential_secrets("webshop", "GITHUB_TOKEN") == {"VALUE": NPM}


WEB_JS = Path(__file__).resolve().parents[1] / "missioncrew" / "web" / "js"

# 在 node 里装载 markdown.js 与 router.js:渲染一条聊天 Markdown 链接看它挂了哪个点击
# 处理函数,再执行点击,观察是按页面跳转、按路由解析成哪个页签,还是被当成文档去打开
_SETTINGS_LINK_SCRIPT = r"""
const fs = require("fs");
const vm = require("vm");
const calls = [];
const context = {
  location: { origin: "http://localhost", pathname: "/webshop/chat", hash: "" },
  window: { addEventListener() {} },
  localStorage: { getItem: () => null },
  history: { pushState: (_, __, url) => { calls.push(["push", url]);
                                          context.location.pathname = url; } },
  toast: message => calls.push(["toast", message]),
  esc: value => String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;")
                             .replace(/"/g, "&quot;"),
  overview: { projects: [{ id: "webshop" }] },
  currentProject: "webshop",
  currentTab: "chat",
};
vm.createContext(context);
for (const name of ["markdown.js", "router.js"])
  vm.runInContext(fs.readFileSync(process.argv[1] + "/" + name, "utf8"), context);
context.applyRoute = async () => {
  const route = context.parsePath();
  calls.push(["route", route.project, route.tab, route.section]);
};
context.openMarkdownDocumentLink = (_, path) => { calls.push(["document", path]); return false; };
const results = JSON.parse(fs.readFileSync(0, "utf8")).map(href => {
  calls.length = 0;
  const html = context.markdownInline(`[link](${href})`);
  const handler = (html.match(/onclick="return (\w+)\(/) || [])[1] || "";
  const target = (html.match(/data-[a-z]+-link="([^"]*)"/) || [])[1] || "";
  const event = { preventDefault() {} };
  if (handler) context[handler](event, target);
  return { handler, calls: calls.slice() };
});
process.stdout.write(JSON.stringify(results));
"""


def test_settings_links_in_chat_open_the_settings_page_not_a_document():
    """聊天里指向项目设置的链接:资源 URL 直达凭据分区;页面地址(旧回执与地址栏复制的
    `/<项目>/proj`)也按页面打开,而不是被当成文档库路径报"找不到项目文档"。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute the browser router")
    hrefs = ["/resources/webshop/settings/credentials", "/resources/webshop/settings",
             "/webshop/proj", "/webshop/settings", "/notes/proj", "/webshop/proj/readme.md"]
    result = subprocess.run(
        [node, "-e", _SETTINGS_LINK_SCRIPT, str(WEB_JS)],
        input=json.dumps(hrefs), text=True, capture_output=True, check=True)
    section, page, legacy, global_settings, unknown_project, document = json.loads(result.stdout)

    assert section == {"handler": "openMissionCrewResourceLink", "calls": [
        ["push", "/resources/webshop/settings/credentials"],
        ["route", "webshop", "proj", "credentials"]]}
    assert page["calls"][-1] == ["route", "webshop", "proj", None]
    assert legacy == {"handler": "openMissionCrewPageLink", "calls": [
        ["push", "/webshop/proj"], ["route", "webshop", "proj", None]]}
    assert global_settings["calls"][-1] == ["route", "webshop", "settings", None]
    # 第一段不是项目,或后面还有路径:仍是文档库路径
    assert unknown_project == {"handler": "openMissionCrewPageLink",
                               "calls": [["document", "/notes/proj"]]}
    assert document == {"handler": "openMarkdownDocumentLink",
                        "calls": [["document", "/webshop/proj/readme.md"]]}


def test_credential_receipts_carry_metadata_without_secrets_for_chat_inline_cards(seeded):
    """credential.request / credential.save 回执携带供对话区卡片直接填写的元信息,绝不含 secret 原文。"""
    chat = ChatEngine(seeded, max_workers=2)
    _config, call = _run(seeded, chat, "dev")
    secret_val = "sntrys_" + "k9m8n7p6" * 4

    call("credential.request", {
        "name": "SENTRY",
        "description": "错误追踪",
        "variables": [
            {"name": "BASE_URL", "secret": False, "value": "https://sentry.local"},
            {"name": "TOKEN", "secret": True},
        ],
    })
    client = TestClient(create_app())
    messages = client.get("/api/chat/general/messages?tail=true").json()["messages"]
    req_msg = messages[-1]
    cred_meta = req_msg["context"]["agent_tool"]["credential"]
    assert cred_meta == {
        "project_id": "webshop",
        "name": "SENTRY",
        "description": "错误追踪",
        "status": "pending",
        "variables": [
            {"name": "BASE_URL", "secret": False, "status": "available"},
            {"name": "TOKEN", "secret": True, "status": "pending"},
        ],
    }

    # Agent 通过 credential.save 补填 secret 后,回执仍只含元数据,不含 secret 原文
    call("credential.save", {
        "name": "SENTRY",
        "variables": [{"name": "TOKEN", "value": secret_val}],
    })
    messages = client.get("/api/chat/general/messages?tail=true").json()["messages"]
    save_msg = messages[-1]
    assert secret_val not in json.dumps(save_msg, ensure_ascii=False)
    assert save_msg["context"]["agent_tool"]["credential"]["status"] == "available"


_CHAT_CREDENTIALS_INLINE_SCRIPT = r"""
const fs = require("fs");
const vm = require("vm");

function makeElement(tag = "div") {
  const classes = new Set();
  const attrs = {};
  const el = {
    tagName: tag.toUpperCase(),
    className: "",
    dataset: {},
    style: {},
    hidden: false,
    innerHTML: "",
    textContent: "",
    title: "",
    value: "",
    type: "text",
    checked: false,
    disabled: false,
    isConnected: true,
    children: [],
    classes,
    attrs,
    classList: {
      add: (...names) => names.forEach(n => classes.add(n)),
      remove: (...names) => names.forEach(n => classes.delete(n)),
      toggle: (name, on) => {
        if (on === undefined) { classes.has(name) ? classes.delete(name) : classes.add(name); }
        else if (on) classes.add(name); else classes.delete(name);
      },
      contains: name => classes.has(name),
    },
    setAttribute: (k, v) => { attrs[k] = String(v); },
    getAttribute: k => attrs[k] ?? null,
    getBoundingClientRect: () => ({ bottom: 42, right: 1120 }),
    contains: () => false,
    focus: () => {},
    appendChild(child) { this.children.push(child); child.parentElement = this; return child; },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel.includes(".chat-cred-card") && cur.classes.has("chat-cred-card")) return cur;
        if (sel.includes("#channel-credentials-pop") && cur.id === "channel-credentials-pop") return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) {
      if (sel === ".chat-cred-card") return this._card || null;
      if (sel === ".chat-cred-error") return this._error || null;
      if (sel === ".chat-cred-env-name") return this._envName || null;
      if (sel === ".chat-cred-env-desc") return this._envDesc || null;
      if (sel === ".chat-cred-submit") return this._submit || null;
      if (sel === ".chat-cred-var-name") return this._varName || null;
      if (sel === ".chat-cred-val") return this._val || null;
      if (sel === ".chat-cred-var-secret") return this._secret || null;
      return null;
    },
    querySelectorAll(sel) {
      if (sel === ".chat-cred-row") return this._rows || [];
      if (sel === ".chat-cred-card") return this._cards || [];
      return [];
    },
  };
  return el;
}

const credBtn = makeElement("button");
credBtn.id = "channel-credentials-btn";
const credPop = makeElement("div");
credPop.id = "channel-credentials-pop";
const pane = makeElement("div");
const cardsList = [];
const postedRequests = [];
const toasts = [];
const placed = [];

const serverState = {
  credentials: [{
    id: "webshop:SENTRY", scope: "project", name: "SENTRY",
    description: "上报错误", has_value: false, requested_by: "role:dev",
    variables: [
      { name: "BASE_URL", secret: false, has_value: true, value: "https://sentry.local" },
      { name: "TOKEN", secret: true, has_value: false, fingerprint: "" },
    ],
  }],
  inherited: [{
    id: "GITHUB", scope: "global", name: "GITHUB",
    description: "GitHub", has_value: true, overridden: false,
    variables: [{ name: "TOKEN", secret: true, has_value: true, fingerprint: "…1234" }],
  }],
};

const context = {
  document: {
    activeElement: null,
    getElementById: id => ({
      "channel-credentials-btn": credBtn,
      "channel-credentials-pop": credPop,
    })[id] || null,
    createElement: tag => {
      const el = makeElement(tag);
      Object.defineProperty(el, "innerHTML", {
        get() { return this._html || ""; },
        set(val) {
          this._html = String(val);
          if (this._html.includes("chat-cred-card") && !this._card) {
            const card = makeElement("div");
            card.classes.add("chat-cred-card");
            card.parentElement = this;
            this._card = card;
            cardsList.push(card);
          }
        },
      });
      return el;
    },
    querySelectorAll: sel => sel === ".chat-cred-card" ? cardsList : [],
  },
  currentProject: "webshop",
  currentChan: "general",
  currentTab: "chat",
  roleColor: { dev: "#2563eb" },
  esc: value => String(value ?? "").replace(/[&<>"]/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]),
  fmtMessageTime: () => "2026/12/08 09:50",
  toast: (msg, kind) => toasts.push([msg, kind]),
  placeChannelTasksPopover: (pop, btn) => placed.push([pop.id, btn.id]),
  fetch: async (url, opts) => {
    if (opts?.method === "POST") {
      const body = JSON.parse(opts.body);
      postedRequests.push({ url, body });
      const saved = {
        id: `webshop:${body.name}`, scope: "project", name: body.name,
        description: body.description, has_value: true, requested_by: "",
        variables: body.variables.map(v => v.secret
          ? { name: v.name, secret: true, has_value: true, fingerprint: "…" + String(v.value || "kept").slice(-4) }
          : { name: v.name, secret: false, has_value: true, value: v.value || "" }),
      };
      const idx = serverState.credentials.findIndex(item => item.name === saved.name);
      if (idx >= 0) serverState.credentials[idx] = saved;
      else serverState.credentials.push(saved);
      return { ok: true, status: 200, text: async () => JSON.stringify(saved) };
    }
    return {
      ok: true, status: 200,
      json: async () => JSON.parse(JSON.stringify(serverState)),
    };
  },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/settings-credentials.js", "utf8"), context);

(async () => {
  // 1. 待填写凭据:消息流识别并渲染内联填写表单,频道顶栏按钮显示"1 待填"
  vm.runInContext(`
    projectCredentialsProject = "webshop";
    projectCredentials = {
      credentials: [{
        id: "webshop:SENTRY", scope: "project", name: "SENTRY",
        description: "上报错误", has_value: false, requested_by: "role:dev",
        variables: [
          { name: "BASE_URL", secret: false, has_value: true, value: "https://sentry.local" },
          { name: "TOKEN", secret: true, has_value: false, fingerprint: "" },
        ],
      }],
      inherited: [{
        id: "GITHUB", scope: "global", name: "GITHUB",
        description: "GitHub", has_value: true, overridden: false,
        variables: [{ name: "TOKEN", secret: true, has_value: true, fingerprint: "…1234" }],
      }],
    };
  `, context);

  const reqMessage = {
    id: 101, created_at: 1796723400, author_type: "platform", kind: "agent_tool",
    content: "@dev 使用 MissionCrew Tool · `credential.request`：请求环境 `SENTRY`。",
    context: {
      agent_tool: {
        action: "credential.request", role_id: "dev", run_id: 7,
        credential: {
          project_id: "webshop", name: "SENTRY", description: "上报错误", status: "pending",
          variables: [
            { name: "BASE_URL", secret: false, status: "available" },
            { name: "TOKEN", secret: true, status: "pending" },
          ],
        },
      },
    },
  };
  const legacyReqMessage = {
    id: 102, created_at: 1796723401, author_type: "platform", kind: "agent_tool",
    content: "@dev 使用 MissionCrew Tool · `credential.request`：请求环境 `SENTRY`(旧回执)。",
    context: { agent_tool: { action: "credential.request", role_id: "dev", run_id: 7 } },
  };
  const savedMessage = {
    id: 103, created_at: 1796723402, author_type: "platform", kind: "agent_tool",
    content: "@dev 使用 MissionCrew Tool · `credential.save`：已保存环境 `DONE_ENV`。",
    context: {
      agent_tool: {
        action: "credential.save", role_id: "dev", run_id: 7,
        credential: { project_id: "webshop", name: "DONE_ENV", status: "available", variables: [] },
      },
    },
  };

  const isInlineReq = context.isInlineCredentialReceipt(reqMessage);
  const isInlineLegacy = context.isInlineCredentialReceipt(legacyReqMessage);
  const isInlineDoneSave = context.isInlineCredentialReceipt(savedMessage);

  context.appendInlineCredentialCard(reqMessage, pane, new Date(1796723400 * 1000));
  const card = cardsList[0];
  const cardHtmlBefore = card.innerHTML;
  const cardClassBefore = [...card.classes];

  // 2. 频道顶栏按钮与弹层:打开时自动展开待填凭据
  context.renderChannelCredentials();
  const btnBefore = { hidden: credBtn.hidden, html: credBtn.innerHTML, hasPending: credBtn.classes.has("has-pending") };
  context.toggleChannelCredentialsPopover({ stopPropagation() {} });
  const popOpenedHtml = credPop.innerHTML;

  // 3. 在内联卡片里直接填写 secret 并提交保存
  const form = makeElement("form");
  form.dataset = { projectId: "webshop", envName: "SENTRY", isNew: "", surface: "message" };
  form.parentElement = card;
  form._error = makeElement("div");
  form._envDesc = makeElement("input");
  form._envDesc.value = "上报错误";
  form._submit = makeElement("button");
  const rowUrl = makeElement("div");
  rowUrl._varName = Object.assign(makeElement("input"), { value: "BASE_URL" });
  rowUrl._val = Object.assign(makeElement("input"), { value: "https://sentry.local" });
  rowUrl._secret = Object.assign(makeElement("input"), { checked: false });
  const rowTok = makeElement("div");
  rowTok._varName = Object.assign(makeElement("input"), { value: "TOKEN" });
  rowTok._val = Object.assign(makeElement("input"), { value: "sntrys_super_secret_9876" });
  rowTok._secret = Object.assign(makeElement("input"), { checked: true });
  form._rows = [rowUrl, rowTok];

  await context.submitInlineCredentialForm(form, { preventDefault() {} });

  const secretClearedInDom = rowTok._val.value === "";
  const cardHtmlAfter = card.innerHTML;
  const cardClassAfter = [...card.classes];
  const btnAfter = { hidden: credBtn.hidden, html: credBtn.innerHTML, hasPending: credBtn.classes.has("has-pending") };
  const popHiddenAfter = credPop.hidden;

  process.stdout.write(JSON.stringify({
    isInlineReq, isInlineLegacy, isInlineDoneSave,
    cardClassBefore, cardHasFormBefore: cardHtmlBefore.includes('class="chat-cred-form"'),
    cardHasPasswordBefore: cardHtmlBefore.includes('type="password"'),
    btnBefore,
    popHasPendingForm: popOpenedHtml.includes('data-env-name="SENTRY"') && popOpenedHtml.includes('class="chat-cred-form"'),
    popHasInherited: popOpenedHtml.includes("GITHUB") && popOpenedHtml.includes("项目覆盖"),
    postedRequests,
    secretClearedInDom,
    cardClassAfter,
    cardHasSavedPill: cardHtmlAfter.includes("已保存") && cardHtmlAfter.includes("…9876"),
    cardHasNotifyBtn: cardHtmlAfter.includes("通知 @dev 继续"),
    cardHasFormAfter: cardHtmlAfter.includes('class="chat-cred-form"'),
    btnAfter,
    popHiddenAfter,
    toasts,
    placed,
  }));
})().catch(err => { console.error(err); process.exit(1); });
"""


def test_chat_inline_credential_card_and_popover_save_directly_in_chat():
    """对话区凭据卡片与频道顶栏弹层:直接展示待填凭据、原地填写保存、保存后清空 DOM 原文并切为已保存。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute settings-credentials.js")
    result = subprocess.run(
        [node, "-e", _CHAT_CREDENTIALS_INLINE_SCRIPT, str(WEB_JS)],
        text=True, capture_output=True, check=True)
    data = json.loads(result.stdout)

    assert data["isInlineReq"] is True
    assert data["isInlineLegacy"] is True
    assert data["isInlineDoneSave"] is False
    assert "is-pending" in data["cardClassBefore"]
    assert data["cardHasFormBefore"] and data["cardHasPasswordBefore"]
    assert not data["btnBefore"]["hidden"]
    assert data["btnBefore"]["hasPending"] and "1 待填" in data["btnBefore"]["html"]
    assert data["popHasPendingForm"] and data["popHasInherited"]

    assert len(data["postedRequests"]) == 1
    req = data["postedRequests"][0]
    assert req["url"] == "/api/projects/webshop/credentials"
    assert req["body"] == {
        "name": "SENTRY",
        "description": "上报错误",
        "variables": [
            {"name": "BASE_URL", "secret": False, "value": "https://sentry.local"},
            {"name": "TOKEN", "secret": True, "value": "sntrys_super_secret_9876"},
        ],
        "create": False,
    }
    assert data["secretClearedInDom"] is True
    assert "is-saved" in data["cardClassAfter"]
    assert data["cardHasSavedPill"] and data["cardHasNotifyBtn"]
    assert not data["cardHasFormAfter"]
    assert data["btnAfter"]["hidden"] is True
    assert not data["btnAfter"]["hasPending"]
    assert data["popHiddenAfter"] is True
    assert data["placed"] and all(
        item == ["channel-credentials-pop", "channel-credentials-btn"]
        for item in data["placed"])


_WEB_CREDENTIAL_REVEAL_SCRIPT = r"""
const fs = require("fs");
const vm = require("vm");

function makeNode(tag = "div") {
  return {
    tagName: tag.toUpperCase(),
    dataset: {},
    hidden: false,
    disabled: false,
    isConnected: true,
    type: "password",
    value: "",
    checked: true,
    textContent: "",
    innerHTML: "",
    outerHTML: "",
    closest(sel) {
      let cur = this;
      while (cur) {
        if (sel === ".env-var-chip" && cur._isChip) return cur;
        if (sel === ".env-var-row" && cur._isEnvRow) return cur;
        if (sel === ".chat-cred-row" && cur._isInlineRow) return cur;
        if (sel === "form.chat-cred-form" && cur._isInlineForm) return cur;
        if (sel === ".chat-cred-input-wrap" && cur._isInlineWrap) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector(sel) { return (this._q && this._q[sel]) || null; },
  };
}

const fetched = [];
const copied = [];
const toasts = [];
const secretStore = {
  "/api/credentials/GITHUB/secrets": { name: "GITHUB", scope: "global", secrets: { TOKEN: "ghp_global_secret_1234" } },
  "/api/projects/webshop/credentials/LOCAL_BOT/secrets": {
    name: "LOCAL_BOT", scope: "project",
    secrets: {
      PASSWORD: "bot-secret-pass-9876",
      PEM: "-----BEGIN KEY-----\nline1\n-----END KEY-----",
    },
  },
};

const context = {
  document: {
    getElementById: () => null,
    querySelectorAll: () => [],
  },
  currentProject: "webshop",
  currentChan: "general",
  currentTab: "chat",
  esc: value => String(value ?? "").replace(/[&<>"]/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]),
  toast: (msg, kind) => toasts.push([msg, kind]),
  copyTextToClipboard: async value => { copied.push(value); return true; },
  fetch: async (url, opts) => {
    fetched.push({ url, cache: opts?.cache || "" });
    const data = secretStore[url];
    if (!data) return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    return { ok: true, status: 200, text: async () => JSON.stringify(data) };
  },
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1] + "/settings-credentials.js", "utf8"), context);

(async () => {
  // 1. 列表/卡片芯片默认隐藏,点击「查看」按需读回,「复制」从内存读取,「隐藏」后清缓存
  const defaultGlobalHtml = context.environmentStateHtml({
    name: "GITHUB", scope: "global", has_value: true,
    variables: [{ name: "TOKEN", secret: true, has_value: true, fingerprint: "…1234" }],
  }, { scope: "global", projectId: "" });

  const chip = makeNode("span");
  chip._isChip = true;
  const viewBtn = makeNode("button");
  viewBtn.parentElement = chip;
  viewBtn.dataset = { scope: "global", projectId: "", envName: "GITHUB", varName: "TOKEN", fingerprint: "…1234" };

  await context.toggleCredentialChipSecret(viewBtn);
  const revealedGlobalHtml = chip.outerHTML;
  await context.copyRevealedCredentialSecret(viewBtn);
  await context.toggleCredentialChipSecret(viewBtn);
  const hiddenAgainHtml = chip.outerHTML;

  // 多行 secret 芯片渲染 <pre> 并测试 clearRevealedCredentialSecrets 按项目范围清理
  const pemChip = makeNode("span");
  pemChip._isChip = true;
  const pemBtn = makeNode("button");
  pemBtn.parentElement = pemChip;
  pemBtn.dataset = { scope: "project", projectId: "webshop", envName: "LOCAL_BOT", varName: "PEM", fingerprint: "…---" };
  await context.toggleCredentialChipSecret(viewBtn); // global 重新展开
  await context.toggleCredentialChipSecret(pemBtn);  // project 多行展开
  const revealedPemHtml = pemChip.outerHTML;
  context.clearRevealedCredentialSecrets("project", "webshop");
  const afterProjectClear = {
    globalStillCached: vm.runInContext('revealedCredentialSecrets.has("global::GITHUB:TOKEN")', context),
    projectCleared: !vm.runInContext('revealedCredentialSecrets.has("project:webshop:LOCAL_BOT:PEM")', context),
  };

  // 2. 编辑对话框里的 secret 行:读回单行 / 多行、复制、隐藏恢复为空密码框
  vm.runInContext('editingEnvironmentContext = { scope: "project", projectId: "webshop", name: "LOCAL_BOT" };', context);
  const envRow = makeNode("div");
  envRow._isEnvRow = true;
  envRow.dataset = { kept: "1", origName: "PASSWORD" };
  const envNameInput = Object.assign(makeNode("input"), { value: "PASSWORD", type: "text" });
  const envValInput = Object.assign(makeNode("input"), { value: "", type: "password" });
  const envSecretChk = Object.assign(makeNode("input"), { checked: true });
  const envRevealBtn = Object.assign(makeNode("button"), { textContent: "查看", parentElement: envRow });
  const envCopyBtn = Object.assign(makeNode("button"), { hidden: true, parentElement: envRow });
  envRow._q = {
    ".env-var-name": envNameInput,
    ".env-var-value-input": envValInput,
    ".env-var-secret input": envSecretChk,
    ".env-var-reveal-btn": envRevealBtn,
    ".env-var-copy-btn": envCopyBtn,
  };

  await context.toggleEnvironmentRowReveal(envRevealBtn);
  const rowAfterReveal = {
    value: envValInput.value,
    type: envValInput.type,
    loaded: envRow.dataset.loadedSecret,
    btnText: envRevealBtn.textContent,
    copyHidden: envCopyBtn.hidden,
  };
  await context.copyEnvironmentRowValue(envCopyBtn);
  await context.toggleEnvironmentRowReveal(envRevealBtn);
  const rowAfterHide = {
    value: envValInput.value,
    type: envValInput.type,
    loaded: envRow.dataset.loadedSecret || "",
    btnText: envRevealBtn.textContent,
    copyHidden: envCopyBtn.hidden,
  };

  // 3. 对话区表单里的 secret 行:点击「查看」按需读回,再次点击「隐藏」清空还原
  const inlineForm = makeNode("form");
  inlineForm._isInlineForm = true;
  inlineForm.dataset = { projectId: "webshop", envName: "LOCAL_BOT" };
  const inlineRow = makeNode("div");
  inlineRow._isInlineRow = true;
  inlineRow.parentElement = inlineForm;
  inlineRow.dataset = { kept: "1", origName: "PASSWORD" };
  const inlineWrap = makeNode("div");
  inlineWrap._isInlineWrap = true;
  inlineWrap.parentElement = inlineRow;
  const inlineName = Object.assign(makeNode("input"), { value: "PASSWORD" });
  const inlineSecret = Object.assign(makeNode("input"), { checked: true });
  const inlineVal = Object.assign(makeNode("input"), { value: "", type: "password" });
  const inlineEye = Object.assign(makeNode("button"), { textContent: "查看", parentElement: inlineWrap });
  const inlineCopy = Object.assign(makeNode("button"), { hidden: true, parentElement: inlineWrap });
  Object.defineProperty(inlineWrap, "innerHTML", {
    get() { return this._html || ""; },
    set(val) {
      this._html = String(val);
      inlineVal.tagName = this._html.includes("<textarea") ? "TEXTAREA" : "INPUT";
      inlineVal.type = this._html.includes('type="password"') ? "password" : "text";
    },
  });
  inlineWrap._q = { ".chat-cred-val": inlineVal, ".chat-cred-copy": inlineCopy };
  inlineRow._q = {
    ".chat-cred-input-wrap": inlineWrap,
    ".chat-cred-var-name": inlineName,
    ".chat-cred-var-secret": inlineSecret,
    ".chat-cred-val": inlineVal,
    ".chat-cred-eye": inlineEye,
    ".chat-cred-copy": inlineCopy,
  };

  await context.toggleInlineCredReveal(inlineEye);
  const inlineAfterReveal = {
    value: inlineVal.value,
    type: inlineVal.type,
    loaded: inlineRow.dataset.loadedSecret,
    btnText: inlineEye.textContent,
    copyHidden: inlineCopy.hidden,
  };
  await context.copyInlineCredValue(inlineCopy);
  await context.toggleInlineCredReveal(inlineEye);
  const inlineAfterHide = {
    value: inlineVal.value,
    type: inlineVal.type,
    loaded: inlineRow.dataset.loadedSecret || "",
    btnText: inlineEye.textContent,
    copyHidden: inlineCopy.hidden,
  };

  process.stdout.write(JSON.stringify({
    fetched,
    copied,
    toasts,
    defaultGlobalHtml,
    revealedGlobalHtml,
    hiddenAgainHtml,
    revealedPemHtml,
    afterProjectClear,
    rowAfterReveal,
    rowAfterHide,
    inlineAfterReveal,
    inlineAfterHide,
  }));
})().catch(err => { console.error(err); process.exit(1); });
"""


def test_web_credential_secret_reveal_and_copy():
    """网页按需查看与复制 secret:芯片、编辑弹窗、对话区内联表单都支持查看/复制/隐藏。"""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute settings-credentials.js")
    result = subprocess.run(
        [node, "-e", _WEB_CREDENTIAL_REVEAL_SCRIPT, str(WEB_JS)],
        text=True, capture_output=True, check=True)
    data = json.loads(result.stdout)

    assert all(req["cache"] == "no-store" for req in data["fetched"])
    assert "…1234" in data["defaultGlobalHtml"] and "查看" in data["defaultGlobalHtml"]
    assert "ghp_global_secret_1234" not in data["defaultGlobalHtml"]

    assert '<code class="env-var-secret-value">ghp_global_secret_1234</code>' in data["revealedGlobalHtml"]
    assert "复制" in data["revealedGlobalHtml"] and "隐藏" in data["revealedGlobalHtml"]
    assert 'data-secret' not in data["revealedGlobalHtml"]
    assert "ghp_global_secret_1234" not in data["hiddenAgainHtml"] and "查看" in data["hiddenAgainHtml"]

    assert '<pre class="env-var-secret-value multiline">-----BEGIN KEY-----' in data["revealedPemHtml"]
    assert data["afterProjectClear"] == {"globalStillCached": True, "projectCleared": True}

    assert data["rowAfterReveal"] == {
        "value": "bot-secret-pass-9876", "type": "text", "loaded": "1",
        "btnText": "隐藏", "copyHidden": False,
    }
    assert data["rowAfterHide"] == {
        "value": "", "type": "password", "loaded": "",
        "btnText": "查看", "copyHidden": True,
    }
    assert data["inlineAfterReveal"] == {
        "value": "bot-secret-pass-9876", "type": "text", "loaded": "1",
        "btnText": "隐藏", "copyHidden": False,
    }
    assert data["inlineAfterHide"] == {
        "value": "", "type": "password", "loaded": "",
        "btnText": "查看", "copyHidden": True,
    }
    assert data["copied"] == [
        "ghp_global_secret_1234",
        "bot-secret-pass-9876",
        "bot-secret-pass-9876",
    ]
