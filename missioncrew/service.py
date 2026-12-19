"""脱离源码仓库目录的本机服务生命周期管理。

给 `uv tool install` / `uvx` / 源码安装用户提供零额外依赖的后台常驻能力
(`mc start` / `stop` / `restart` / `status` / `logs`)与 `mc serve --open`。
后台由轻量守护进程(`python -m missioncrew.service`)托管主服务进程:主进程
意外崩溃时按退避间隔自动拉起;若短时间内连续崩溃达到上限则自动熔断停止,
避免无限重启占满资源。服务状态与日志均落在数据目录(`MISSIONCREW_HOME`,默认
`~/.missioncrew/`)的 `server.json` 与 `server.log`。
"""
from __future__ import annotations

import argparse
from collections import deque
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser

from .core.config import db_path, mc_home

DEFAULT_SERVE_HOST = "127.0.0.1"
DEFAULT_SERVE_PORT = 8321
DEFAULT_WEBHOOK_PORT = 8322

# 崩溃自动拉起与熔断参数:
# - 主进程稳定存活超过 DEFAULT_STABLE_RUN_SECONDS 后崩溃,连续崩溃计数归零;
# - 连续短命崩溃达到 DEFAULT_MAX_CONSECUTIVE_CRASHES 次则熔断停止,不再拉起。
DEFAULT_MAX_CONSECUTIVE_CRASHES = 5
DEFAULT_STABLE_RUN_SECONDS = 60.0
DEFAULT_RESTART_BACKOFFS = (2.0, 4.0, 8.0, 15.0)
DEFAULT_CHILD_STOP_TIMEOUT = 25.0


class ServiceError(RuntimeError):
    """服务启停或健康检查失败。"""


def state_path() -> Path:
    return mc_home() / "server.json"


def log_path() -> Path:
    return mc_home() / "server.log"


def loopback_host(host: str) -> str:
    """将通配监听地址转换为本机可探测地址。"""
    cleaned = (host or "").strip()
    if cleaned in ("", "0.0.0.0", "::", "localhost"):
        return "127.0.0.1"
    return cleaned


def browser_url(host: str, port: int) -> str:
    """生成适合浏览器直接打开的本机访问地址。"""
    target = loopback_host(host)
    if ":" in target and not target.startswith("["):
        return f"http://[{target}]:{port}"
    return f"http://{target}:{port}"


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    # 宿主环境可能导出 HTTP_PROXY,回环健康检查不能被代理拦截
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get_json(url: str, timeout: float = 1.5) -> dict | None:
    try:
        with _no_proxy_opener().open(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, dict) else None
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None


def is_healthy(host: str, port: int, timeout: float = 1.5) -> bool:
    """健康检查必须打会读数据库的 /api/overview,不能只看静态首页。"""
    url = f"http://{loopback_host(host)}:{port}/api/overview"
    return http_get_json(url, timeout=timeout) is not None


def is_port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((loopback_host(host), port), timeout=timeout):
            return True
    except OSError:
        return False


def open_browser_when_ready(host: str, port: int,
                            timeout: float = 12.0) -> threading.Thread:
    """后台等待服务就绪后再打开默认浏览器,避免抢先弹出连接拒绝页。"""
    url = browser_url(host, port)

    def _worker() -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if is_healthy(host, port, timeout=0.5):
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
                return
            time.sleep(0.15)

    thread = threading.Thread(target=_worker, name="mc-open-browser", daemon=True)
    thread.start()
    return thread


def _read_int_env(name: str) -> int | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ServiceError(f"环境变量 {name} 不是合法整数: {raw!r}") from exc


def resolve_serve_options(
    *,
    host: str | None = None,
    port: int | None = None,
    chat_workers: int | None = None,
    webhook_host: str | None = None,
    webhook_port: int | None = None,
    previous: dict | None = None,
) -> dict:
    """按「显式参数 > 环境变量 > 上次运行配置 > 默认值」解析服务监听参数。"""
    prev = previous or {}
    resolved_host = (
        host
        or os.environ.get("MISSIONCREW_HOST", "").strip()
        or prev.get("host")
        or DEFAULT_SERVE_HOST
    )
    resolved_port = (
        port
        if port is not None
        else _read_int_env("MISSIONCREW_PORT")
        if os.environ.get("MISSIONCREW_PORT", "").strip()
        else prev.get("port")
        if prev.get("port") is not None
        else DEFAULT_SERVE_PORT
    )
    resolved_workers = (
        chat_workers
        if chat_workers is not None
        else _read_int_env("MISSIONCREW_CHAT_MAX_WORKERS")
        if os.environ.get("MISSIONCREW_CHAT_MAX_WORKERS", "").strip()
        else prev.get("chat_workers")
    )
    prev_webhook_host = (
        prev.get("webhook_host")
        if prev.get("webhook_host") and prev.get("webhook_host") != prev.get("host")
        else None
    )
    resolved_webhook_host = (
        webhook_host
        or os.environ.get("MISSIONCREW_WEBHOOK_HOST", "").strip()
        or prev_webhook_host
        or resolved_host
    )
    resolved_webhook_port = (
        webhook_port
        if webhook_port is not None
        else _read_int_env("MISSIONCREW_WEBHOOK_PORT")
        if os.environ.get("MISSIONCREW_WEBHOOK_PORT", "").strip()
        else prev.get("webhook_port")
        if prev.get("webhook_port") is not None
        else DEFAULT_WEBHOOK_PORT
    )
    if resolved_webhook_port and resolved_webhook_port == resolved_port:
        raise ServiceError("webhook 端口不能与主服务端口相同")
    return {
        "host": str(resolved_host),
        "port": int(resolved_port),
        "chat_workers": int(resolved_workers) if resolved_workers is not None else None,
        "webhook_host": str(resolved_webhook_host),
        "webhook_port": int(resolved_webhook_port),
    }


def is_missioncrew_pid_alive(pid: int) -> bool:
    """判断 PID 是否仍为存活的 MissionCrew 进程(避免重启后 PID 复用误杀)。"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    proc_dir = Path(f"/proc/{pid}")
    if proc_dir.is_dir():
        try:
            stat = (proc_dir / "stat").read_text(encoding="utf-8", errors="ignore")
            rparen = stat.rfind(")")
            if rparen != -1:
                fields = stat[rparen + 2:].split()
                if fields and fields[0] == "Z":
                    return False
        except OSError:
            return False
        try:
            cmdline = (proc_dir / "cmdline").read_bytes().lower()
            if cmdline and b"missioncrew" not in cmdline and b"\x00mc\x00" not in b"\x00" + cmdline + b"\x00":
                return False
        except OSError:
            return False
    return True


def read_state() -> dict | None:
    path = state_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_state(data: dict) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=".server.json.", suffix=".tmp", delete=False,
        ) as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            tmp = Path(handle.name)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def clear_state(*, expected_pid: int | None = None) -> None:
    if expected_pid is not None:
        current = read_state()
        if current and current.get("pid") != expected_pid:
            return
    state_path().unlink(missing_ok=True)


def _supervisor_log(message: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    sys.stderr.write(f"[{ts}] [missioncrew-daemon] {message}\n")
    sys.stderr.flush()


def _serve_child_command(
    *,
    host: str,
    port: int,
    webhook_host: str,
    webhook_port: int,
    chat_workers: int | None = None,
) -> list[str]:
    cmd = [
        sys.executable, "-m", "missioncrew.cli", "serve",
        "--host", host,
        "--port", str(port),
        "--webhook-host", webhook_host,
        "--webhook-port", str(webhook_port),
    ]
    if chat_workers is not None:
        cmd.extend(["--chat-workers", str(chat_workers)])
    return cmd


def _terminate_child(child: subprocess.Popen, timeout: float) -> None:
    if child.poll() is not None:
        return
    try:
        child.terminate()
    except OSError:
        return
    deadline = time.monotonic() + max(0.2, timeout)
    while time.monotonic() < deadline:
        if child.poll() is not None:
            return
        time.sleep(0.1)
    try:
        child.kill()
        child.wait(timeout=3.0)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_supervisor(
    *,
    host: str,
    port: int,
    webhook_host: str,
    webhook_port: int,
    chat_workers: int | None = None,
    max_crashes: int = DEFAULT_MAX_CONSECUTIVE_CRASHES,
    stable_seconds: float = DEFAULT_STABLE_RUN_SECONDS,
    backoffs: tuple[float, ...] = DEFAULT_RESTART_BACKOFFS,
    child_stop_timeout: float = DEFAULT_CHILD_STOP_TIMEOUT,
    child_cmd: list[str] | None = None,
) -> int:
    """轻量守护循环:拉起主服务并在意外崩溃后按退避重启,连续崩溃达上限后熔断退出。"""
    command = list(child_cmd) if child_cmd else _serve_child_command(
        host=host, port=port,
        webhook_host=webhook_host, webhook_port=webhook_port,
        chat_workers=chat_workers,
    )
    max_crashes = max(1, int(max_crashes))
    stable_seconds = max(0.0, float(stable_seconds))
    backoff_seq = tuple(max(0.0, float(x)) for x in backoffs) or (2.0,)

    stop_event = threading.Event()
    active_child: list[subprocess.Popen | None] = [None]
    supervisor_pid = os.getpid()
    started_at = time.time()
    restarts = 0
    consecutive_crashes = 0
    last_exit_code: int | None = None
    last_crash_at = 0.0

    def _on_stop_signal(_signum, _frame) -> None:
        stop_event.set()
        child = active_child[0]
        if child is not None and child.poll() is None:
            try:
                os.kill(child.pid, signal.SIGTERM)
            except OSError:
                pass

    signal.signal(signal.SIGTERM, _on_stop_signal)
    signal.signal(signal.SIGINT, _on_stop_signal)

    def _save_state(child_pid: int | None, child_started_at: float) -> None:
        write_state({
            "pid": supervisor_pid,
            "child_pid": child_pid,
            "supervisor": True,
            "host": host,
            "port": port,
            "webhook_host": webhook_host,
            "webhook_port": webhook_port,
            "chat_workers": chat_workers,
            "started_at": started_at,
            "child_started_at": child_started_at,
            "restarts": restarts,
            "consecutive_crashes": consecutive_crashes,
            "max_crashes": max_crashes,
            "last_exit_code": last_exit_code,
            "last_crash_at": last_crash_at,
            "python": sys.executable,
        })

    exit_code = 0
    try:
        while not stop_event.is_set():
            child_started_at = time.time()
            child_started_mono = time.monotonic()
            child = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
            active_child[0] = child
            _save_state(child.pid, child_started_at)
            if restarts == 0:
                _supervisor_log(
                    f"已启动服务守护 (daemon_pid={supervisor_pid}, worker_pid={child.pid})")
            else:
                _supervisor_log(
                    f"已自动拉起主进程 (worker_pid={child.pid}, 累计重启={restarts})")

            while child.poll() is None:
                if stop_event.is_set():
                    _terminate_child(child, child_stop_timeout)
                    break
                try:
                    child.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    continue

            active_child[0] = None
            rc = child.returncode
            if stop_event.is_set():
                _supervisor_log(f"收到停止信号，主进程已退出 (code={rc})")
                exit_code = 0
                break
            if rc == 0:
                _supervisor_log("主进程正常退出 (code=0)，守护进程随之退出")
                exit_code = 0
                break

            uptime = time.monotonic() - child_started_mono
            last_exit_code = rc
            last_crash_at = time.time()
            if uptime >= stable_seconds:
                consecutive_crashes = 0
            consecutive_crashes += 1
            if consecutive_crashes >= max_crashes:
                _supervisor_log(
                    f"主进程异常退出 (code={rc}, 存活 {uptime:.1f}s)；"
                    f"连续崩溃 {consecutive_crashes}/{max_crashes} 次"
                    f"（稳定阈值 {stable_seconds:g}s），已熔断停止自动拉起以避免资源占用"
                )
                exit_code = 1
                break

            delay = backoff_seq[min(consecutive_crashes - 1, len(backoff_seq) - 1)]
            _supervisor_log(
                f"主进程异常退出 (code={rc}, 存活 {uptime:.1f}s)，"
                f"{delay:g}s 后自动拉起（连续崩溃 {consecutive_crashes}/{max_crashes}）"
            )
            _save_state(None, child_started_at)
            if stop_event.wait(delay):
                _supervisor_log("退避等待期间收到停止信号，取消重启")
                exit_code = 0
                break
            restarts += 1
    finally:
        child = active_child[0]
        if child is not None and child.poll() is None:
            _terminate_child(child, child_stop_timeout)
        clear_state(expected_pid=supervisor_pid)
    return exit_code


def live_state() -> dict | None:
    """返回存活的托管服务状态;若 PID 已失效则自动清理陈旧状态文件。"""
    state = read_state()
    if not state:
        return None
    pid = state.get("pid")
    if isinstance(pid, int) and is_missioncrew_pid_alive(pid):
        return state
    clear_state()
    return None


def active_work_summary(host: str, port: int) -> dict:
    """检查数据库未结束运行与内存中的活跃 Agent / 后台任务。"""
    chat_runs = 0
    database = db_path()
    if database.is_file():
        try:
            conn = sqlite3.connect(str(database), timeout=2.0)
            try:
                row = conn.execute(
                    "SELECT COUNT(*) FROM chat_runs "
                    "WHERE status IN ('queued','running','waiting_user')"
                ).fetchone()
                chat_runs = int(row[0]) if row else 0
            finally:
                conn.close()
        except sqlite3.Error:
            chat_runs = 0

    runtime_running = 0
    background_tasks = 0
    status = http_get_json(
        f"http://{loopback_host(host)}:{port}/api/runtime/status",
        timeout=1.5,
    )
    if status:
        summary = status.get("summary") or {}
        runtime_running = int(summary.get("running") or 0)
        for inst in status.get("instances") or []:
            if isinstance(inst, dict):
                background_tasks += int(inst.get("background_tasks") or 0)

    return {
        "chat_runs": chat_runs,
        "runtime_running": runtime_running,
        "background_tasks": background_tasks,
    }


def read_log_tail(lines: int = 50) -> str:
    path = log_path()
    if not path.is_file():
        raise ServiceError(f"尚无日志文件: {path}")
    limit = max(1, int(lines))
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        return "".join(deque(handle, maxlen=limit))


def follow_log(lines: int = 50, write=None) -> None:
    """输出日志尾部并持续跟踪新增内容,Ctrl-C 正常退出。"""
    writer = write or (lambda text: (sys.stdout.write(text), sys.stdout.flush()))
    path = log_path()
    if not path.is_file():
        raise ServiceError(f"尚无日志文件: {path}")
    tail = read_log_tail(lines)
    if tail:
        writer(tail)
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        handle.seek(0, os.SEEK_END)
        try:
            while True:
                chunk = handle.read()
                if chunk:
                    writer(chunk)
                else:
                    try:
                        size = path.stat().st_size
                        if size < handle.tell():
                            handle.seek(0)
                    except OSError:
                        pass
                    time.sleep(0.25)
        except KeyboardInterrupt:
            return


def start_service(
    *,
    host: str | None = None,
    port: int | None = None,
    chat_workers: int | None = None,
    webhook_host: str | None = None,
    webhook_port: int | None = None,
    previous: dict | None = None,
    ready_timeout: float = 20.0,
) -> tuple[dict, bool]:
    """在后台启动 MissionCrew 服务并等待 /api/overview 就绪。

    返回 (state, already_running)。
    """
    existing = live_state()
    if existing is not None:
        return existing, True

    opts = resolve_serve_options(
        host=host,
        port=port,
        chat_workers=chat_workers,
        webhook_host=webhook_host,
        webhook_port=webhook_port,
        previous=previous,
    )
    if is_port_open(opts["host"], opts["port"]):
        raise ServiceError(
            f"端口 {opts['port']} 已被占用（可能已有前台 mc serve 或其他进程在运行）"
        )

    cmd = [
        sys.executable, "-m", "missioncrew.service",
        "--host", opts["host"],
        "--port", str(opts["port"]),
        "--webhook-host", opts["webhook_host"],
        "--webhook-port", str(opts["webhook_port"]),
    ]
    if opts["chat_workers"] is not None:
        cmd.extend(["--chat-workers", str(opts["chat_workers"])])

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["MISSIONCREW_HOME"] = str(mc_home())

    log_file = log_path()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as handle:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=env,
            close_fds=True,
        )

    fallback_state = {
        "pid": proc.pid,
        "supervisor": True,
        **opts,
        "started_at": time.time(),
        "restarts": 0,
        "consecutive_crashes": 0,
        "python": sys.executable,
    }

    deadline = time.monotonic() + ready_timeout
    while time.monotonic() < deadline:
        code = proc.poll()
        if code is not None:
            clear_state(expected_pid=proc.pid)
            tail = ""
            try:
                tail = read_log_tail(20).strip()
            except ServiceError:
                pass
            detail = f"\n最近日志:\n{tail}" if tail else ""
            raise ServiceError(f"服务启动失败（退出码 {code}）{detail}")
        if is_healthy(opts["host"], opts["port"], timeout=0.6):
            state = read_state()
            if not state or state.get("pid") != proc.pid:
                state = fallback_state
            return state, False
        time.sleep(0.15)

    # 启动阶段超时未就绪:终止守护进程,避免留下空转重启的孤儿 daemon
    _terminate_child(proc, 5.0)
    clear_state(expected_pid=proc.pid)
    raise ServiceError(
        f"服务进程已启动 (pid={proc.pid})，但在 {ready_timeout:g}s 内未通过 "
        f"/api/overview 健康检查；请执行 mc logs 查看日志"
    )


def stop_service(*, force: bool = False, timeout: float = 30.0) -> dict | None:
    """优雅停止后台托管的 MissionCrew 服务。

    存在排队/执行中的聊天运行、活跃 Runtime 实例或后台任务时默认拒绝停止,
    需等其结束或显式传入 force=True。返回被停止的旧状态;未运行时返回 None。
    """
    state = live_state()
    if state is None:
        return None

    if not force:
        active = active_work_summary(state["host"], state["port"])
        busy = [
            f"{label} {count}"
            for label, count in (
                ("未结束对话运行", active["chat_runs"]),
                ("运行中 Runtime 实例", active["runtime_running"]),
                ("后台命令任务", active["background_tasks"]),
            )
            if count > 0
        ]
        if busy:
            raise ServiceError(
                f"当前存在活动任务（{'、'.join(busy)}），为避免中断已取消停止；"
                "请等待完成或加 --force 强制停止"
            )

    pid = int(state["pid"])
    child_pid = state.get("child_pid")

    def _still_alive() -> bool:
        if is_missioncrew_pid_alive(pid):
            return True
        if isinstance(child_pid, int) and child_pid != pid and is_missioncrew_pid_alive(child_pid):
            return True
        return False

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        clear_state(expected_pid=pid)
        return state

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _still_alive():
            clear_state(expected_pid=pid)
            return state
        time.sleep(0.15)

    if force:
        latest = read_state() or state
        latest_child = latest.get("child_pid")
        for target in (latest_child, child_pid, pid):
            if isinstance(target, int) and target > 0:
                try:
                    os.kill(target, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        kill_deadline = time.monotonic() + 5.0
        while time.monotonic() < kill_deadline:
            if not _still_alive():
                clear_state(expected_pid=pid)
                return state
            time.sleep(0.1)

    raise ServiceError(
        f"等待进程 {pid} 退出超时（{timeout:g}s）；如需强制终止请加 --force"
    )


def service_status(probe_port: int | None = None) -> dict:
    """返回服务状态摘要,同时兼容检测前台 mc serve 等非托管实例。"""
    state = live_state()
    if state is not None:
        healthy = is_healthy(state["host"], state["port"])
        active = active_work_summary(state["host"], state["port"]) if healthy else {
            "chat_runs": 0, "runtime_running": 0, "background_tasks": 0,
        }
        return {
            "running": True,
            "managed": True,
            "healthy": healthy,
            "state": state,
            "active": active,
            "home": str(mc_home()),
            "log": str(log_path()),
        }

    port = (
        probe_port
        if probe_port is not None
        else _read_int_env("MISSIONCREW_PORT") or DEFAULT_SERVE_PORT
    )
    host = os.environ.get("MISSIONCREW_HOST", "").strip() or DEFAULT_SERVE_HOST
    if is_healthy(host, port, timeout=1.0):
        return {
            "running": True,
            "managed": False,
            "healthy": True,
            "state": {"host": host, "port": port},
            "active": active_work_summary(host, port),
            "home": str(mc_home()),
            "log": str(log_path()),
        }

    return {
        "running": False,
        "managed": False,
        "healthy": False,
        "state": None,
        "active": {"chat_runs": 0, "runtime_running": 0, "background_tasks": 0},
        "home": str(mc_home()),
        "log": str(log_path()),
    }


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MissionCrew 后台服务守护进程")
    parser.add_argument("--host", default=DEFAULT_SERVE_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_SERVE_PORT)
    parser.add_argument("--webhook-host", default=DEFAULT_SERVE_HOST)
    parser.add_argument("--webhook-port", type=int, default=DEFAULT_WEBHOOK_PORT)
    parser.add_argument("--chat-workers", type=int, default=None)
    parser.add_argument("--max-crashes", type=int, default=DEFAULT_MAX_CONSECUTIVE_CRASHES)
    parser.add_argument("--stable-seconds", type=float, default=DEFAULT_STABLE_RUN_SECONDS)
    parser.add_argument("--backoff", default="")
    parser.add_argument("--child-stop-timeout", type=float, default=DEFAULT_CHILD_STOP_TIMEOUT)
    parser.add_argument("--child-cmd-json", default="")
    args = parser.parse_args(argv)
    backoffs = (
        tuple(float(item.strip()) for item in args.backoff.split(",") if item.strip())
        if args.backoff.strip() else DEFAULT_RESTART_BACKOFFS
    )
    child_cmd = json.loads(args.child_cmd_json) if args.child_cmd_json else None
    return run_supervisor(
        host=args.host,
        port=args.port,
        webhook_host=args.webhook_host,
        webhook_port=args.webhook_port,
        chat_workers=args.chat_workers,
        max_crashes=args.max_crashes,
        stable_seconds=args.stable_seconds,
        backoffs=backoffs,
        child_stop_timeout=args.child_stop_timeout,
        child_cmd=child_cmd,
    )


if __name__ == "__main__":
    raise SystemExit(_main())
