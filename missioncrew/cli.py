"""mc 命令行:统一任务入口的终端形态。"""
from __future__ import annotations

import json
import os
import time
import webbrowser
from pathlib import Path
from typing import Annotated, Optional

import typer
import yaml

from . import service as service_mod
from .runtime import runtime_manager
from .core import seed as seed_mod
from .collab.channels import channel_short_id
from .collab.chat import ChatEngine
from .collab.recycle_bin import recycle_task
from .collab.tasks import add_task_brief, create_task, dispatch_task
from .core.config import db_path, mc_home
from .collab.documents import library_for
from .collab.skills import (materialize_project_skills,
                            sync_all_project_skill_libraries,
                            sync_project_skill_library)
from .collab.workspace import migrate_legacy_workspace_layout
from .core.models import Backend, Channel, Project, Role, Task
from .core.store import Store

app = typer.Typer(help="MissionCrew:Channel 驱动的多 Agent 协作平台(纯本地)")
project_app = typer.Typer(help="项目中心")
backend_app = typer.Typer(help="后端与模型注册表")
task_app = typer.Typer(help="任务")
chat_app = typer.Typer(help="聊天协作")
role_app = typer.Typer(help="角色")
app.add_typer(project_app, name="project")
app.add_typer(backend_app, name="backend")
app.add_typer(task_app, name="task")
app.add_typer(chat_app, name="chat")
app.add_typer(role_app, name="role")

# 平台没有身份验证,默认只监听本机;局域网访问需显式 --host 0.0.0.0 或
# 环境变量 MISSIONCREW_HOST。
DEFAULT_SERVE_HOST = service_mod.DEFAULT_SERVE_HOST
DEFAULT_SERVE_PORT = service_mod.DEFAULT_SERVE_PORT
DEFAULT_WEBHOOK_PORT = service_mod.DEFAULT_WEBHOOK_PORT


def _store() -> Store:
    store = Store(db_path())
    runtime_manager.bind_usage_store(store)
    seed_mod.ensure_role_bindings(store)
    seed_mod.ensure_role_templates(store)
    migrated_paths = migrate_legacy_workspace_layout()
    if migrated_paths:
        store.audit("platform", "agent_workspace_layout_migrated",
                    detail=f"paths={migrated_paths}")
    sync_all_project_skill_libraries(store)
    return store


def _fmt_ts(ts: float) -> str:
    return time.strftime("%m-%d %H:%M:%S", time.localtime(ts))


def _print_task(t: Task) -> None:
    typer.echo(f"[{t.id}] {t.title}")
    typer.echo(f"  项目={t.project_id} 数据源={t.source_id} 状态={t.status}")
    typer.echo(f"  频道={', '.join(t.channel_ids)} 标签={', '.join(t.labels) or '-'}")
    typer.echo(f"  简介={t.summary or '-'}")
    if t.external_id or t.url:
        typer.echo(f"  外部条目={t.external_id or '-'} 链接={t.url or '-'}")
    if t.body:
        typer.echo(f"\n{t.body}")


# ---------------- 平台 ----------------

@app.command()
def demo(run: bool = typer.Option(True, help="是否顺带演示 Channel 派发")):
    """写入演示数据，并演示 Task 经 Channel 交给主控。"""
    store = _store()
    seed_mod.seed(store)
    typer.echo(f"演示数据已写入 {mc_home()}")
    typer.echo("后端: " + ", ".join(f"{b.id}({b.tier})" for b in store.list_backends()))
    typer.echo("角色: " + ", ".join(f"@{r.id}" for r in store.list_roles()))
    if not run:
        return

    chat = ChatEngine(store)
    task = create_task(
        store, "webshop", title="购物车优惠券叠加金额错误",
        summary="多张优惠券叠加时合计金额偏大",
        body="请复现、修复并补充覆盖叠加边界条件的测试。",
        labels=["bug"], channel_ids=[],
    )
    sent, _ = dispatch_task(store, chat, task)
    typer.echo(f"\nTask {task.id} 已发送到 Channel {sent[0]['channel_id']} 的项目主控。")
    chat.wait_idle()
    for m in store.list_messages(task.channel_ids[0]):
        who = f"@{m['author']}" if m["author_type"] == "agent" else m["author"]
        typer.echo(f"  [{who}] {m['content'].splitlines()[0]}")
    typer.echo(
        f"\n打开看板与聊天: mc serve  ->  http://<本机IP>:{DEFAULT_SERVE_PORT}"
    )
    typer.echo("接入真实本地 Agent: mc backend detect")


@app.command()
def serve(host: Optional[str] = None,
          port: Optional[int] = None,
          chat_workers: Optional[int] = None,
          webhook_host: Optional[str] = None,
          webhook_port: Optional[int] = None,
          open_browser: Annotated[bool, typer.Option(
              "--open", help="服务就绪后自动在默认浏览器打开页面")] = False):
    """启动 Web 服务(REST API + 看板)与专用 webhook 端口。

    平台不提供身份验证,默认只监听本机 127.0.0.1;需要局域网访问时显式传
    --host 0.0.0.0(或设置 MISSIONCREW_HOST),并只在可信网络中使用。
    --chat-workers 设定聊天执行并发上限(默认 16,亦可用环境变量
    MISSIONCREW_CHAT_MAX_WORKERS 配置);同频道同角色仍按会话串行。
    webhook 端口只接收自动化脚本的 webhook 投递(默认 8322,0 = 关闭;亦可用
    MISSIONCREW_WEBHOOK_PORT),监听地址默认同 --host(MISSIONCREW_WEBHOOK_HOST
    可单独指定)。对外暴露时只转发这个端口,不要暴露主服务端口。
    """
    import uvicorn
    try:
        opts = service_mod.resolve_serve_options(
            host=host, port=port, chat_workers=chat_workers,
            webhook_host=webhook_host, webhook_port=webhook_port,
        )
    except service_mod.ServiceError as exc:
        raise typer.BadParameter(str(exc))
    from .api import create_app
    # Runtime 总是经本机回环访问 Agent Tool API；监听地址可继续面向所有网卡。
    os.environ["MISSIONCREW_AGENT_TOOL_URL"] = (
        f"http://127.0.0.1:{opts['port']}/api/agent/v1")
    if opts["chat_workers"] is not None:
        os.environ["MISSIONCREW_CHAT_MAX_WORKERS"] = str(opts["chat_workers"])
    typer.echo(f"MissionCrew 看板: http://{opts['host']}:{opts['port']}")
    if opts["webhook_port"]:
        typer.echo(f"Webhook 入口: http://{opts['webhook_host']}:{opts['webhook_port']}"
                   "/hooks/<来源路径>")
    if open_browser:
        service_mod.open_browser_when_ready(opts["host"], opts["port"])
    uvicorn.run(
        create_app(webhook_host=opts["webhook_host"],
                   webhook_port=opts["webhook_port"]),
        host=opts["host"], port=opts["port"], log_level="warning",
    )


def _echo_service_endpoints(state: dict) -> None:
    typer.echo(f"  看板: http://{state['host']}:{state['port']}")
    if state.get("webhook_port"):
        typer.echo(f"  Webhook: http://{state['webhook_host']}:{state['webhook_port']}"
                   "/hooks/<来源路径>")
    typer.echo(f"  数据目录: {mc_home()}")
    typer.echo(f"  日志: {service_mod.log_path()}")


@app.command()
def start(host: Optional[str] = None,
          port: Optional[int] = None,
          chat_workers: Optional[int] = None,
          webhook_host: Optional[str] = None,
          webhook_port: Optional[int] = None,
          open_browser: Annotated[bool, typer.Option(
              "--open", help="就绪后自动在默认浏览器打开页面")] = False,
          timeout: Annotated[float, typer.Option(
              help="等待服务通过健康检查的秒数")] = 20.0):
    """在后台常驻启动 MissionCrew（内置轻量守护进程，主进程崩溃自动拉起，连续崩溃自动熔断）。"""
    try:
        state, already = service_mod.start_service(
            host=host, port=port, chat_workers=chat_workers,
            webhook_host=webhook_host, webhook_port=webhook_port,
            ready_timeout=timeout,
        )
    except service_mod.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if already:
        typer.echo(f"MissionCrew 已在后台运行 (pid={state['pid']})；"
                   "如需应用新参数或环境变量请执行 mc restart")
    else:
        typer.echo(f"MissionCrew 已后台启动 (pid={state['pid']})")
    _echo_service_endpoints(state)
    if open_browser:
        webbrowser.open(service_mod.browser_url(state["host"], state["port"]))


@app.command()
def stop(force: Annotated[bool, typer.Option(
             "-f", "--force",
             help="忽略活动中的 Agent/后台任务并强制终止")] = False,
         timeout: Annotated[float, typer.Option(
             help="等待优雅退出的秒数")] = 30.0):
    """停止由 mc start 启动的后台服务（有活动 Agent 时默认拒绝）。"""
    try:
        stopped = service_mod.stop_service(force=force, timeout=timeout)
    except service_mod.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if stopped is None:
        info = service_mod.service_status()
        if info["running"]:
            st = info["state"]
            typer.echo(
                f"未找到 mc start 托管的后台实例；但检测到 "
                f"http://{st['host']}:{st['port']} 正在运行（可能是前台 mc serve 或其他托管方式），"
                "请用对应方式停止",
                err=True,
            )
            raise typer.Exit(1)
        typer.echo("MissionCrew 未在运行")
        return
    typer.echo(f"MissionCrew 已停止 (pid={stopped['pid']})")


@app.command()
def restart(host: Optional[str] = None,
            port: Optional[int] = None,
            chat_workers: Optional[int] = None,
            webhook_host: Optional[str] = None,
            webhook_port: Optional[int] = None,
            open_browser: Annotated[bool, typer.Option(
                "--open", help="重启就绪后自动在默认浏览器打开页面")] = False,
            force: Annotated[bool, typer.Option(
                "-f", "--force",
                help="忽略活动中的 Agent/后台任务并强制重启")] = False,
            timeout: Annotated[float, typer.Option(
                help="等待旧进程优雅退出的秒数")] = 30.0):
    """重启后台服务，保留上次监听参数并继承当前终端环境变量（如更新后的 PATH）。"""
    previous = service_mod.live_state()
    try:
        if previous is not None:
            service_mod.stop_service(force=force, timeout=timeout)
        state, _ = service_mod.start_service(
            host=host, port=port, chat_workers=chat_workers,
            webhook_host=webhook_host, webhook_port=webhook_port,
            previous=previous,
        )
    except service_mod.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    typer.echo(f"MissionCrew 已重启 (pid={state['pid']})")
    _echo_service_endpoints(state)
    if open_browser:
        webbrowser.open(service_mod.browser_url(state["host"], state["port"]))


@app.command()
def status(port: Optional[int] = typer.Option(
               None, help="未托管时探测的端口（默认 8321）")):
    """查看 MissionCrew 服务运行状态与活动任务概览。"""
    try:
        info = service_mod.service_status(probe_port=port)
    except service_mod.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)
    if not info["running"]:
        typer.echo(f"MissionCrew 未运行 (数据目录: {info['home']})")
        raise typer.Exit(1)
    st = info["state"]
    active = info["active"]
    if info["managed"]:
        health = "健康" if info["healthy"] else "无响应"
        extra_bits = [f"pid={st['pid']}"]
        if st.get("child_pid"):
            extra_bits.append(f"worker={st['child_pid']}")
        if st.get("supervisor"):
            extra_bits.append(f"崩溃拉起=开启(累计重启 {st.get('restarts', 0)})")
        typer.echo(f"MissionCrew 运行中 ({'，'.join(extra_bits)}，状态: {health})")
        _echo_service_endpoints(st)
    else:
        typer.echo("MissionCrew 运行中（非 mc start 托管，可能是前台 mc serve 或外部进程）")
        typer.echo(f"  看板: http://{st['host']}:{st['port']}")
        typer.echo(f"  数据目录: {info['home']}")
    typer.echo(
        f"  活动任务: 对话运行 {active['chat_runs']} · "
        f"Runtime 运行中 {active['runtime_running']} · "
        f"后台命令 {active['background_tasks']}"
    )
    if not info["healthy"]:
        raise typer.Exit(1)


@app.command()
def logs(lines: int = typer.Option(50, "-n", "--lines", help="显示末尾行数"),
         follow: bool = typer.Option(False, "-f", "--follow", help="持续跟踪新增日志")):
    """查看服务日志文件（默认 ~/.missioncrew/server.log）。"""
    try:
        if follow:
            service_mod.follow_log(lines=lines)
        else:
            output = service_mod.read_log_tail(lines=lines)
            if output:
                typer.echo(output, nl=False)
    except service_mod.ServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1)


@app.command()
def audit(task_id: Optional[str] = typer.Argument(None), limit: int = 50):
    """查看审计日志(平台每个决策都可追溯)。"""
    for row in reversed(_store().list_audit(task_id, limit)):
        typer.echo(f"{_fmt_ts(row['ts'])} [{row['actor']}] {row['action']} "
                   f"{row['task_id']} {row['detail']}")


# ---------------- 项目 ----------------

@project_app.command("add")
def project_add(file: Path = typer.Option(..., help="项目定义 YAML 文件")):
    """从 YAML 导入/更新项目（含项目准则）。"""
    data = yaml.safe_load(file.read_text())
    if not isinstance(data, dict):
        raise typer.BadParameter("项目定义 YAML 必须是键值映射")
    try:
        p = Project.from_dict(data)
    except (TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc))
    store = _store()
    existing = store.get_project(p.id)
    is_new = existing is None
    global_roles = None
    if is_new:
        try:
            global_roles = seed_mod.validate_global_roles(store)
        except RuntimeError as exc:
            raise typer.BadParameter(str(exc))
        # YAML 未写该键时默认无主控(所有角色地位平等);显式写角色 id 则指定主控
        p.orchestrator_role_id = (str(data.get("orchestrator_role_id") or "").strip()
                                  if "orchestrator_role_id" in data
                                  else "")
    else:
        p.orchestrator_role_id = (str(data.get("orchestrator_role_id") or "").strip()
                                  if "orchestrator_role_id" in data
                                  else existing.orchestrator_role_id)
        if "allow_peer_mentions" not in data:
            p.allow_peer_mentions = existing.allow_peer_mentions
    if (not is_new and p.orchestrator_role_id
            and store.get_role(p.id, p.orchestrator_role_id) is None):
        raise typer.BadParameter(f"主控角色不属于当前项目: @{p.orchestrator_role_id}")
    if (is_new and p.orchestrator_role_id
            and p.orchestrator_role_id not in {role.id for role in global_roles}):
        raise typer.BadParameter(f"主控角色不属于全局角色: @{p.orchestrator_role_id}")
    store.put_project(p)
    materialize_project_skills(p, overwrite=True)
    sync_project_skill_library(store, p)
    if is_new:
        seed_mod.init_project(store, p.id)
        library_for(p.id)
    typer.echo(f"项目已保存: {p.id}")


@project_app.command("list")
def project_list():
    for p in _store().list_projects():
        typer.echo(f"{p.id:<16} {p.name}  准则 {len(p.guidelines)} 篇")


@project_app.command("show")
def project_show(project_id: str):
    p = _store().get_project(project_id)
    if p is None:
        raise typer.Exit(1)
    typer.echo(json.dumps(p.to_dict(), ensure_ascii=False, indent=2))


# ---------------- 后端 ----------------

@backend_app.command("add")
def backend_add(file: Path = typer.Option(..., help="后端定义 YAML(单个或列表)")):
    data = yaml.safe_load(file.read_text())
    items = data if isinstance(data, list) else [data]
    store = _store()
    for d in items:
        b = Backend(**d)
        store.put_backend(b)
        typer.echo(f"后端已保存: {b.id}")
    seed_mod.ensure_role_templates(store)


@backend_app.command("list")
def backend_list():
    for b in _store().list_backends():
        quota = "∞" if b.quota is None else f"{b.quota:g}"
        typer.echo(f"{b.id:<10} {b.name:<12} adapter={b.adapter:<12} tier={b.tier:<8} "
                   f"密级={b.security_level} 成本={b.cost_per_run:g} 配额={quota} "
                   f"能力=[{','.join(b.capabilities)}]")


@backend_app.command("detect")
def backend_detect(register: bool = typer.Option(True, help="检测到后立即注册")):
    """扫描本机已安装的 Agent CLI 工具(仿 Multica Runtime:工具+版本+状态)。"""
    report = runtime_manager.detect_report()
    for item in report:
        if item["installed"]:
            typer.echo(f"  ✓ {item['binary']:<14} {item['version'] or '?':<12} {item['path']}")
        else:
            typer.echo(f"  - {item['binary']:<14} 未安装")
    found = runtime_manager.detect_backends(report)
    if not found:
        raise typer.Exit(1)
    if register:
        store = _store()
        added: list[str] = []
        for b in found:
            existing = store.get_backend(b.id)
            if existing is None:
                store.put_backend(b)
                added.append(b.id)
            else:  # 刷新检测信息与工具自带模型清单,保留用户的启停/配额调整
                existing.binary_path, existing.version = b.binary_path, b.version
                existing.models = b.models
                store.put_backend(existing)
        seed_mod.ensure_role_templates(store)
        seed_mod.ensure_detected_role_templates(store, added)
        seed_mod.ensure_default_project(store)  # 平台至少要有一个项目
        seed_mod.ensure_role_bindings(store)
        typer.echo("工具已注册/刷新;默认项目(含角色与 general 频道)就绪。mc serve 打开页面。")


# ---------------- 聊天 ----------------

def _resolve_channel(store: Store, channel: str, project: Optional[str]) -> str:
    """频道解析:精确 id 优先;给了项目则用 '<project>:<name>';否则按名唯一匹配。"""
    if store.get_channel(channel):
        return channel
    if project and store.get_channel(f"{project}:{channel}"):
        return f"{project}:{channel}"
    hits = [c.id for c in store.list_channels(project)
            if c.name == channel or c.id.endswith(f":{channel}")]
    if len(hits) == 1:
        return hits[0]
    raise typer.BadParameter(
        f"无法唯一定位频道 '{channel}'"
        + (f"(项目 {project})" if project else ",可加 --project 限定")
        + f";候选: {hits or [c.id for c in store.list_channels(project)]}")


@chat_app.command("send")
def chat_send(content: str = typer.Argument(..., help="消息内容；@[角色] 显式触发执行(人类 CLI 专用语法)"),
              channel: str = typer.Option("general", "-c", "--channel"),
              project: Optional[str] = typer.Option(None, "-p", "--project"),
              author: str = typer.Option("human", "--author"),
              wait: bool = typer.Option(True, help="等待所有触发的执行(含级联)结束")):
    """向频道发消息；@[角色] 会执行工作，普通 @角色 只是正文。

    方括号语法仅对人类 CLI 消息有效;Agent 派发一律走 message.publish 显式命令。
    """
    store = _store()
    cid = _resolve_channel(store, channel, project)
    chat = ChatEngine(store)
    msgs = store.list_messages(cid)
    before = msgs[-1]["id"] if msgs else 0
    try:
        chat.post(cid, author, content)
    except ValueError as exc:
        raise typer.BadParameter(str(exc))
    if wait:
        chat.wait_idle()
    for m in store.list_messages(cid, after_id=before):
        who = f"@{m['author']}" if m["author_type"] == "agent" else m["author"]
        typer.echo(f"[{who}] {m['content']}")


@chat_app.command("log")
def chat_log(channel: str = typer.Argument("general"),
             project: Optional[str] = typer.Option(None, "-p", "--project"),
             limit: int = 50):
    """查看频道聊天记录(含主控调度与执行角色回传)。"""
    store = _store()
    cid = _resolve_channel(store, channel, project)
    for m in store.recent_messages(cid, limit):
        who = f"@{m['author']}" if m["author_type"] == "agent" else m["author"]
        typer.echo(f"{_fmt_ts(m['created_at'])} [{who}] {m['content']}")


@chat_app.command("channels")
def chat_channels(create: Optional[str] = typer.Option(None, help="创建频道名"),
                  project: Optional[str] = typer.Option(None, "-p", "--project",
                                                        help="所属项目(创建时必填)"),
                  workdir: Optional[list[str]] = typer.Option(
                      None, help="执行工作目录(可重复指定多个)")):
    store = _store()
    if create:
        if not project or store.get_project(project) is None:
            raise typer.BadParameter("创建频道必须用 --project 指定已存在的项目")
        cid = f"{project}:{channel_short_id(create)}"
        store.put_channel(Channel(id=cid, name=create, project_id=project,
                                  workdirs=workdir or []))
        typer.echo(f"频道已创建: {cid}")
        return
    for c in store.list_channels(project):
        extra = [f"项目={c.project_id}"]
        bound = c.all_workdirs()
        if len(bound) > 1:
            extra.append(f"工作目录={','.join(bound)}")
        elif bound:
            extra.append(f"工作目录={bound[0]}")
        typer.echo(f"# {c.id:<20} {c.name}  {' '.join(extra)}")


# ---------------- 角色 ----------------

@role_app.command("list")
def role_list(project: Optional[str] = typer.Option(None, "-p", "--project")):
    store = _store()
    global_ids = {r.id for r in store.list_role_templates()}
    explicit_keys = {(r.project_id, r.id) for r in store.list_project_roles()}
    for r in store.list_roles(project):
        model = r.model or "(CLI 默认)"
        fixed = f" runtime={r.runtime_id or '(未配置)'}/{model}"
        if r.effort:
            fixed += f"/effort={r.effort}"
        state = " 状态=启用" if r.enabled else " 状态=停用"
        if r.id in global_ids:
            state += " [覆盖全局]" if (r.project_id, r.id) in explicit_keys else " [继承全局]"
        if r.manual_only:
            state += " 仅人工点名"
        if r.max_concurrency:
            state += f" 并发上限={r.max_concurrency}"
        traits = f" 偏好={r.preference}" if r.preference else ""
        caps = f" 能力=[{','.join(r.capabilities)}]" if r.capabilities else ""
        typer.echo(
            f"[{r.project_id}] @{r.id:<10} {r.name:<6}{state}{traits}{caps}"
            f"{fixed}  {r.description}"
        )


@role_app.command("add")
def role_add(file: Path = typer.Option(..., help="角色定义 YAML(单个或列表)"),
             project: Optional[str] = typer.Option(None, "-p", "--project",
                                                   help="覆盖/补充 YAML 中的 project_id")):
    data = yaml.safe_load(file.read_text())
    items = data if isinstance(data, list) else [data]
    store = _store()
    for d in items:
        if project:
            d["project_id"] = project
        r = Role.from_dict(d)   # 经迁移入口,示例 YAML 的旧版 traits 等字段可直接用
        project_config = store.get_project(r.project_id) if r.project_id else None
        if project_config is None:
            raise typer.BadParameter(f"@{r.id} 缺少有效的 project_id(角色按项目隔离)")
        if not r.enabled and project_config.orchestrator_role_id == r.id:
            raise typer.BadParameter("不能停用项目主控角色；请先为项目选择其他已启用主控")
        if r.manual_only and project_config.orchestrator_role_id == r.id:
            raise typer.BadParameter(
                f"主控角色 @{r.id} 不能设为仅人工点名；请先为项目选择其他主控")
        if not isinstance(r.max_concurrency, int) or r.max_concurrency < 0:
            raise typer.BadParameter(f"@{r.id} 的 max_concurrency 必须是非负整数(0 = 不限)")
        backend = store.get_backend(r.runtime_id)
        if backend is None:
            raise typer.BadParameter(f"@{r.id} 缺少有效的 runtime_id")
        known_models = set(backend.models)
        if known_models and r.model not in known_models:
            raise typer.BadParameter(f"@{r.id} 的模型不属于 runtime {r.runtime_id}")
        if r.effort:
            # 与 API 保持同一口径:工具能自报按模型档位就按模型校验(这里没有
            # API 那层缓存,只在确实配了 effort 时才探测 runtime)。
            _, model_efforts = runtime_manager.list_model_catalog(backend)
            allowed = runtime_manager.effort_options(backend, r.model, model_efforts)
            if r.effort not in allowed:
                raise typer.BadParameter(
                    f"@{r.id} 的 effort={r.effort} 不受 runtime {r.runtime_id} "
                    f"的模型 {r.model or '(CLI 默认)'} 支持"
                    + (f"(可选: {'/'.join(allowed)})" if allowed else ""))
        store.put_role(r)
        typer.echo(f"角色已保存: [{r.project_id}] @{r.id}")


# ---------------- 任务 ----------------

@task_app.command("create")
def task_create(project: str = typer.Option(..., "-p", "--project"),
                title: str = typer.Option(..., "--title"),
                summary: str = typer.Option("", "-s", "--summary"),
                body: str = typer.Option("", "-b", "--body"),
                label: list[str] = typer.Option([], "-l", "--label"),
                channel: list[str] = typer.Option([], "-c", "--channel"),
                status: Optional[str] = typer.Option(
                    None, help="状态文本,如 待处理/处理中/已阻塞/已完成;缺省为数据源第一个状态"),
                source: Optional[str] = typer.Option(
                    None, help="数据源短 id;缺省为内置源 built-in"),
                url: Optional[str] = typer.Option(None, help="外部条目链接"),
                meta: list[str] = typer.Option([], help="看板卡片附注,可重复"),
                external_id: Optional[str] = typer.Option(
                    None, help="外部条目 id,同源唯一;自定义源的整体同步按它匹配"),
                process: bool = typer.Option(False, help="创建后发送给首个绑定 Channel 的主控")):
    store = _store()
    try:
        task = create_task(
            store, project, title=title, summary=summary, body=body,
            labels=list(label), channel_ids=list(channel), status=status,
            source=source, url=url, meta=list(meta), external_id=external_id,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"任务已创建: {task.id}")
    if process:
        sent, _ = dispatch_task(store, ChatEngine(store), task)
        typer.echo(f"已派发到 Channel {sent[0]['channel_id']}")
    _print_task(task)


@task_app.command("process")
def task_process(task_id: str,
                 message: str = typer.Option("", "-m", "--message"),
                 channel: str = typer.Option(
                     "", "-c", "--channel", help="接收频道,缺省为首个绑定频道")):
    """在一个 Channel 中通知项目主控处理 Task。"""
    store = _store()
    task = store.get_task(task_id)
    if task is None:
        raise typer.BadParameter("任务不存在")
    try:
        sent, _ = dispatch_task(store, ChatEngine(store), task,
                                message=message, channel_id=channel)
    except ValueError as exc:
        raise typer.BadParameter(str(exc))
    typer.echo(f"已派发到 Channel {sent[0]['channel_id']}")


@task_app.command("brief")
def task_brief(task_id: str, content: str = typer.Option(..., "-m", "--message"),
               status: Optional[str] = typer.Option(None)):
    """追加状态简报，并可同时更新 Task 状态。"""
    store = _store()
    task = store.get_task(task_id)
    if task is None:
        raise typer.BadParameter("任务不存在")
    add_task_brief(store, task, content=content, status=status)
    typer.echo("状态简报已追加")


@task_app.command("delete")
def task_delete(
        task_id: str,
        yes: bool = typer.Option(False, "-y", "--yes", help="跳过删除确认")):
    """把 Task 及其状态简报移入项目回收站。"""
    store = _store()
    task = store.get_task(task_id)
    if task is None:
        raise typer.BadParameter("任务不存在")
    project = store.get_project(task.project_id)
    if project is None:
        raise typer.BadParameter("项目不存在")
    if not yes and not typer.confirm(f"将 Task「{task.title}」移入项目回收站？"):
        typer.echo("已取消")
        return
    item = recycle_task(store, project, task, actor="human")
    typer.echo(f"Task 已移入回收站: {item['id']}")


@task_app.command("list")
def task_list():
    for t in _store().list_tasks():
        typer.echo(f"{t.id:<12} [{t.status:^12}] {t.title}  "
                   f"channels={','.join(t.channel_ids)}")


@task_app.command("show")
def task_show(task_id: str):
    store = _store()
    t = store.get_task(task_id)
    if t is None:
        raise typer.Exit(1)
    _print_task(t)
    typer.echo("\n状态简报:")
    for brief in reversed(store.list_task_briefs(task_id)):
        typer.echo(f"  {_fmt_ts(brief['created_at'])} [{brief['status']}] "
                   f"{brief['author']}: {brief['content']}")


if __name__ == "__main__":
    app()
