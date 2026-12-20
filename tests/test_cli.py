import json

from typer.testing import CliRunner

from missioncrew import cli


def test_chat_send_human_bracket_mention_dispatches(seeded):
    """人类 CLI 的 @[角色] 仍是显式派发语法;普通 @角色 只是正文。"""
    runner = CliRunner()
    result = runner.invoke(
        cli.app, ["chat", "send", "@[dev] 检查购物车,@reviewer 只是引用。"])
    assert result.exit_code == 0, result.output
    runs = [row["role_id"] for row in
            seeded._query("SELECT role_id FROM chat_runs")]
    assert runs == ["dev"]           # reviewer 未被普通 @ 触发
    stored = seeded.list_messages("general")[0]
    assert stored["content"].startswith("@dev ")   # 方括号归一化为可见提及
    assert [span["role_id"] for span in
            json.loads(stored["mention_spans"])] == ["dev"]


def test_serve_listens_on_loopback_by_default(monkeypatch):
    called = {}
    opened = []

    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: called.update(kwargs))
    monkeypatch.setattr(cli.service_mod, "open_browser_when_ready",
                        lambda host, port: opened.append((host, port)))
    monkeypatch.delenv("MISSIONCREW_HOST", raising=False)

    cli.serve()

    assert called["host"] == "127.0.0.1"
    assert called["port"] == 8321
    assert opened == []


def test_serve_open_browser_only_when_requested(monkeypatch):
    opened = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: None)
    monkeypatch.setattr(cli.service_mod, "open_browser_when_ready",
                        lambda host, port: opened.append((host, port)))
    monkeypatch.delenv("MISSIONCREW_HOST", raising=False)

    cli.serve(open_browser=True)
    assert opened == [("127.0.0.1", 8321)]


def test_serve_host_env_overrides_default_but_not_flag(monkeypatch):
    called = {}

    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: called.update(kwargs))
    monkeypatch.setenv("MISSIONCREW_HOST", "0.0.0.0")

    cli.serve()
    assert called["host"] == "0.0.0.0"

    cli.serve(host="127.0.0.1")
    assert called["host"] == "127.0.0.1"


def test_serve_chat_workers_flag_sets_env(monkeypatch):
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: None)
    monkeypatch.delenv("MISSIONCREW_CHAT_MAX_WORKERS", raising=False)

    cli.serve(chat_workers=9)
    assert cli.os.environ["MISSIONCREW_CHAT_MAX_WORKERS"] == "9"
    monkeypatch.delenv("MISSIONCREW_CHAT_MAX_WORKERS")

    cli.serve()
    assert "MISSIONCREW_CHAT_MAX_WORKERS" not in cli.os.environ


def test_mc_home_defaults_to_user_home(tmp_path, monkeypatch):
    """默认数据目录固定在 ~/.missioncrew,不随启动目录漂移;显式变量优先且支持 ~。"""
    from missioncrew.core.config import mc_home

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("MISSIONCREW_HOME", raising=False)
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert mc_home() == tmp_path / ".missioncrew"
    assert not (tmp_path / "elsewhere" / ".missioncrew").exists()

    monkeypatch.setenv("MISSIONCREW_HOME", "~/data-root")
    assert mc_home() == tmp_path / "data-root"


def test_project_add_yaml_peer_mentions_import_update_and_validation(seeded, tmp_path):
    """mc project add --file 支持 allow_peer_mentions,更新省略时保留现值,非法类型报参数错。"""
    runner = CliRunner()
    yaml_file = tmp_path / "peerproj.yaml"
    yaml_file.write_text(
        "id: peerproj\n"
        "name: Peer Project\n"
        "orchestrator_role_id: \"\"\n"
        "allow_peer_mentions: true\n",
        encoding="utf-8",
    )
    created = runner.invoke(cli.app, ["project", "add", "--file", str(yaml_file)])
    assert created.exit_code == 0, created.output
    project = seeded.get_project("peerproj")
    assert project is not None
    assert project.orchestrator_role_id == ""
    assert project.allow_peer_mentions is True

    # 更新已有项目时未写 orchestrator_role_id / allow_peer_mentions 应保留既有设置
    yaml_file.write_text(
        "id: peerproj\n"
        "name: Peer Project Renamed\n",
        encoding="utf-8",
    )
    updated = runner.invoke(cli.app, ["project", "add", "--file", str(yaml_file)])
    assert updated.exit_code == 0, updated.output
    project = seeded.get_project("peerproj")
    assert project.name == "Peer Project Renamed"
    assert project.orchestrator_role_id == ""
    assert project.allow_peer_mentions is True

    # 显式关闭生效
    yaml_file.write_text(
        "id: peerproj\n"
        "name: Peer Project Renamed\n"
        "allow_peer_mentions: false\n",
        encoding="utf-8",
    )
    disabled = runner.invoke(cli.app, ["project", "add", "--file", str(yaml_file)])
    assert disabled.exit_code == 0, disabled.output
    assert seeded.get_project("peerproj").allow_peer_mentions is False

    # 非布尔值以 CLI 参数错误退出,不抛未捕获异常
    yaml_file.write_text(
        "id: peerproj\n"
        "name: Peer Project Renamed\n"
        "allow_peer_mentions: \"true\"\n",
        encoding="utf-8",
    )
    bad = runner.invoke(cli.app, ["project", "add", "--file", str(yaml_file)])
    assert bad.exit_code != 0
    assert isinstance(bad.exception, SystemExit)
    assert "allow_peer_mentions" in bad.output
