"""uv 分发打包契约、platform-docs wheel 回退与 mc 后台服务管理测试。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib

import pytest
from typer.testing import CliRunner

from missioncrew import service as service_mod
from missioncrew.cli import app
from missioncrew.collab import platform_docs as platform_docs_mod
from missioncrew.core.config import db_path

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_pyproject_exposes_missioncrew_script_and_packages_platform_docs():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["mc"] == "missioncrew.cli:app"
    assert scripts["missioncrew"] == "missioncrew.cli:app"
    assert scripts["missioncrew-tool"] == "missioncrew.agent_tool:main"
    force_include = data["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert force_include["docs/en"] == "missioncrew/_platform_docs"


def test_platform_docs_falls_back_to_packaged_dir_when_repo_docs_missing(
        tmp_path, monkeypatch):
    """wheel 安装后仓库外没有 docs/en/,sync_platform_docs 应回退到包内 _platform_docs。"""
    home = tmp_path / "home"
    packaged = tmp_path / "pkg_docs"
    packaged.mkdir()
    (packaged / "README.md").write_text("# Index\n", encoding="utf-8")
    (packaged / "cli.md").write_text("# CLI\n", encoding="utf-8")

    monkeypatch.setenv("MISSIONCREW_HOME", str(home))
    monkeypatch.setattr(platform_docs_mod, "SOURCE_DIR", tmp_path / "missing-docs-en")
    monkeypatch.setattr(platform_docs_mod, "PACKAGED_DIR", packaged)

    target = platform_docs_mod.sync_platform_docs()
    assert sorted(p.name for p in target.iterdir()) == ["README.md", "cli.md"]
    assert (target / "cli.md").read_text(encoding="utf-8") == "# CLI\n"


def test_resolve_serve_options_priority_and_validation(monkeypatch):
    for key in ("MISSIONCREW_HOST", "MISSIONCREW_PORT",
                "MISSIONCREW_CHAT_MAX_WORKERS",
                "MISSIONCREW_WEBHOOK_HOST", "MISSIONCREW_WEBHOOK_PORT"):
        monkeypatch.delenv(key, raising=False)

    # 重启时未传 --host 保留上次值;显式传新 --host 时默认跟随更新 webhook_host
    prev = {
        "host": "127.0.0.1", "port": 9000, "chat_workers": 8,
        "webhook_host": "127.0.0.1", "webhook_port": 0,
    }
    kept = service_mod.resolve_serve_options(previous=prev)
    assert kept == prev

    switched = service_mod.resolve_serve_options(host="0.0.0.0", previous=prev)
    assert switched["host"] == "0.0.0.0"
    assert switched["webhook_host"] == "0.0.0.0"
    assert switched["port"] == 9000
    assert switched["webhook_port"] == 0

    # 上次单独设过不同 webhook_host 时应保留
    distinct_prev = {**prev, "webhook_host": "10.0.0.2", "webhook_port": 9001}
    kept_distinct = service_mod.resolve_serve_options(previous=distinct_prev)
    assert kept_distinct["webhook_host"] == "10.0.0.2"

    # 环境变量优先于 previous,命令行参数优先于环境变量
    monkeypatch.setenv("MISSIONCREW_HOST", "0.0.0.0")
    monkeypatch.setenv("MISSIONCREW_PORT", "9100")
    from_env = service_mod.resolve_serve_options(previous=prev)
    assert from_env["host"] == "0.0.0.0" and from_env["port"] == 9100
    from_cli = service_mod.resolve_serve_options(
        host="127.0.0.1", port=9200, previous=prev)
    assert from_cli["host"] == "127.0.0.1" and from_cli["port"] == 9200

    with pytest.raises(service_mod.ServiceError, match="不能与主服务端口相同"):
        service_mod.resolve_serve_options(port=8321, webhook_port=8321)

    assert service_mod.browser_url("0.0.0.0", 8321) == "http://127.0.0.1:8321"
    assert service_mod.browser_url("::", 8321) == "http://127.0.0.1:8321"
    assert service_mod.browser_url("127.0.0.1", 9000) == "http://127.0.0.1:9000"


def test_live_state_cleans_stale_pid_file(tmp_path, monkeypatch):
    monkeypatch.setenv("MISSIONCREW_HOME", str(tmp_path))
    service_mod.write_state({"pid": 999999999, "host": "127.0.0.1", "port": 8321})
    assert service_mod.state_path().is_file()
    assert service_mod.live_state() is None
    assert not service_mod.state_path().exists()


def test_cli_start_status_logs_gate_restart_stop(tmp_path, monkeypatch):
    """端到端验证 mc start/status/logs/restart/stop 与活动任务门控保护。"""
    monkeypatch.setenv("MISSIONCREW_HOME", str(tmp_path))
    for key in ("MISSIONCREW_HOST", "MISSIONCREW_PORT",
                "MISSIONCREW_WEBHOOK_HOST", "MISSIONCREW_WEBHOOK_PORT"):
        monkeypatch.delenv(key, raising=False)
    port = _free_port()

    try:
        # 1. 启动后台服务并等待 /api/overview 就绪
        res = runner.invoke(
            app, ["start", "--port", str(port), "--webhook-port", "0"])
        assert res.exit_code == 0, res.output
        assert "MissionCrew 已后台启动" in res.output
        state = service_mod.live_state()
        assert state is not None and state["port"] == port
        first_pid = state["pid"]

        # 2. 重复 start 幂等返回,不启动第二个实例
        again = runner.invoke(
            app, ["start", "--port", str(port), "--webhook-port", "0"])
        assert again.exit_code == 0, again.output
        assert "已在后台运行" in again.output
        assert service_mod.live_state()["pid"] == first_pid

        # 3. status 健康检查通过,显示守护与主进程 PID,logs 输出启动日志
        st = runner.invoke(app, ["status"])
        assert st.exit_code == 0, st.output
        assert "健康" in st.output and str(first_pid) in st.output
        assert state.get("supervisor") is True
        assert isinstance(state.get("child_pid"), int) and state["child_pid"] != first_pid
        assert f"worker={state['child_pid']}" in st.output

        logs = runner.invoke(app, ["logs", "-n", "20"])
        assert logs.exit_code == 0, logs.output
        assert f"http://127.0.0.1:{port}" in logs.output

        # 4. 数据库存在 running 状态的 chat_runs 时,mc stop 默认拒绝
        conn = sqlite3.connect(str(db_path()))
        try:
            conn.execute(
                "INSERT INTO chat_runs(channel, role_id, backend_id, trigger_message_id, "
                "root_id, status, created_at) VALUES ('g', 'dev', 'b', 1, 1, 'running', 1.0)"
            )
            conn.commit()
        finally:
            conn.close()

        blocked = runner.invoke(app, ["stop"])
        assert blocked.exit_code == 1
        assert "未结束对话运行 1" in blocked.output
        assert service_mod.live_state()["pid"] == first_pid

        # 清除活动运行后,mc restart 保留端口/配置并拉起新进程
        conn = sqlite3.connect(str(db_path()))
        try:
            conn.execute("UPDATE chat_runs SET status='done'")
            conn.commit()
        finally:
            conn.close()

        restarted = runner.invoke(app, ["restart"])
        assert restarted.exit_code == 0, restarted.output
        assert "MissionCrew 已重启" in restarted.output
        new_state = service_mod.live_state()
        assert new_state is not None
        assert new_state["pid"] != first_pid
        assert new_state["port"] == port
        assert new_state["webhook_port"] == 0

        # 5. mc stop 优雅停止并清理 server.json,随后 status 返回非零
        stopped = runner.invoke(app, ["stop"])
        assert stopped.exit_code == 0, stopped.output
        assert "MissionCrew 已停止" in stopped.output
        assert not service_mod.state_path().exists()

        after = runner.invoke(app, ["status", "--port", str(port)])
        assert after.exit_code == 1
        assert "未运行" in after.output
    finally:
        if service_mod.live_state() is not None:
            try:
                service_mod.stop_service(force=True, timeout=5.0)
            except Exception:
                pass


def _spawn_supervisor_for_test(
    home: Path,
    child_script: Path,
    *,
    max_crashes: int = 3,
    stable_seconds: float = 60.0,
    backoff: str = "0.05",
) -> subprocess.Popen:
    env = os.environ.copy()
    env["MISSIONCREW_HOME"] = str(home)
    env["PYTHONUNBUFFERED"] = "1"
    return subprocess.Popen(
        [
            sys.executable, "-m", "missioncrew.service",
            "--port", str(_free_port()),
            "--webhook-port", "0",
            "--max-crashes", str(max_crashes),
            "--stable-seconds", str(stable_seconds),
            "--backoff", backoff,
            "--child-stop-timeout", "3",
            "--child-cmd-json", json.dumps([sys.executable, str(child_script)]),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )


def test_supervisor_auto_restarts_after_crash_and_stops_cleanly(tmp_path, monkeypatch):
    """主进程意外崩溃后守护进程自动拉起,stop_service 能优雅清理守护与子进程。"""
    home = tmp_path / "home"
    monkeypatch.setenv("MISSIONCREW_HOME", str(home))
    counter_file = tmp_path / "runs.txt"
    child_script = tmp_path / "flaky.py"
    child_script.write_text(
        "import os, signal, sys, time\n"
        f"p = {str(counter_file)!r}\n"
        "n = int(open(p).read()) if os.path.exists(p) else 0\n"
        "open(p, 'w').write(str(n + 1))\n"
        "if n == 0:\n"
        "    sys.exit(1)\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "while True:\n"
        "    time.sleep(0.1)\n",
        encoding="utf-8",
    )

    sup = _spawn_supervisor_for_test(home, child_script, max_crashes=3, backoff="0.05")
    try:
        deadline = time.monotonic() + 8.0
        restarted_state = None
        while time.monotonic() < deadline:
            st = service_mod.read_state()
            if st and st.get("restarts", 0) >= 1 and st.get("child_pid"):
                restarted_state = st
                break
            time.sleep(0.05)
        assert restarted_state is not None
        assert restarted_state["pid"] == sup.pid
        assert restarted_state["restarts"] == 1
        assert int(counter_file.read_text()) == 2

        stopped = service_mod.stop_service(force=True, timeout=5.0)
        assert stopped is not None and stopped["pid"] == sup.pid
        assert sup.wait(timeout=5.0) == 0
        assert not service_mod.state_path().exists()
    finally:
        if sup.poll() is None:
            sup.kill()
            sup.wait(timeout=3.0)


def test_supervisor_circuit_breaker_stops_after_consecutive_crashes(tmp_path, monkeypatch):
    """连续短命崩溃达到上限后熔断退出,避免无限重启占资源。"""
    home = tmp_path / "home"
    monkeypatch.setenv("MISSIONCREW_HOME", str(home))
    counter_file = tmp_path / "crashes.txt"
    child_script = tmp_path / "always_crash.py"
    child_script.write_text(
        "import os, sys\n"
        f"p = {str(counter_file)!r}\n"
        "n = int(open(p).read()) if os.path.exists(p) else 0\n"
        "open(p, 'w').write(str(n + 1))\n"
        "sys.exit(2)\n",
        encoding="utf-8",
    )

    sup = _spawn_supervisor_for_test(home, child_script, max_crashes=3, backoff="0.05")
    out, _ = sup.communicate(timeout=10.0)
    assert sup.returncode == 1
    assert int(counter_file.read_text()) == 3
    assert "已熔断停止自动拉起" in out
    assert not service_mod.state_path().exists()


def test_supervisor_resets_crash_counter_after_stable_run(tmp_path, monkeypatch):
    """主进程稳定运行超过阈值后崩溃,连续崩溃计数归零,不误触熔断。"""
    home = tmp_path / "home"
    monkeypatch.setenv("MISSIONCREW_HOME", str(home))
    counter_file = tmp_path / "steps.txt"
    child_script = tmp_path / "stable_then_crash.py"
    child_script.write_text(
        "import os, sys, time\n"
        f"p = {str(counter_file)!r}\n"
        "n = int(open(p).read()) if os.path.exists(p) else 0\n"
        "open(p, 'w').write(str(n + 1))\n"
        "if n == 0:\n"
        "    sys.exit(1)\n"
        "if n == 1:\n"
        "    time.sleep(0.35)\n"
        "    sys.exit(1)\n"
        "if n == 2:\n"
        "    sys.exit(1)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )

    # max_crashes=3: 若第 2 次稳定存活后未清零计数,第 3 次崩溃就会熔断而到不了第 4 次
    sup = _spawn_supervisor_for_test(
        home, child_script, max_crashes=3, stable_seconds=0.2, backoff="0.05")
    out, _ = sup.communicate(timeout=10.0)
    assert sup.returncode == 0
    assert int(counter_file.read_text()) == 4
    assert "正常退出" in out
    assert not service_mod.state_path().exists()


def test_supervisor_does_not_restart_on_clean_exit(tmp_path, monkeypatch):
    """主进程以退出码 0 正常退出时,守护进程不重启。"""
    home = tmp_path / "home"
    monkeypatch.setenv("MISSIONCREW_HOME", str(home))
    counter_file = tmp_path / "clean.txt"
    child_script = tmp_path / "clean_exit.py"
    child_script.write_text(
        "import os, sys\n"
        f"p = {str(counter_file)!r}\n"
        "n = int(open(p).read()) if os.path.exists(p) else 0\n"
        "open(p, 'w').write(str(n + 1))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )

    sup = _spawn_supervisor_for_test(home, child_script, max_crashes=3, backoff="0.05")
    out, _ = sup.communicate(timeout=10.0)
    assert sup.returncode == 0
    assert int(counter_file.read_text()) == 1
    assert "正常退出" in out
    assert not service_mod.state_path().exists()
