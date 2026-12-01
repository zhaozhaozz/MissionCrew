"""Antigravity headless stream-json;每轮新进程,按 conversation_id 续接。"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from collections import deque
from dataclasses import replace
from pathlib import Path

from ..core.models import Backend, ExecutionConfig, RunResult
from . import adapters
from .base import RuntimeCapabilities, RuntimeExecutionInfo, RuntimeProvider, RuntimeUsageSnapshot
from .clis.antigravity import EFFORT_LEVELS, discover_models, embedded_effort
from .native import (OutputAssembler, build_plan, build_usage, emit_json,
                     safe_emit, usage_section)
from .usage import probe_antigravity_usage

_USAGE_FIELDS = {
    "input": "input_tokens", "output": "output_tokens",
    "reasoning": "thinking_tokens", "cache_read": "cache_read_tokens",
    "total": "total_tokens",
}
_BG_WAIT_RE = re.compile(r"waiting\b.*?\bfor\s+(\d+)\s+background task", re.IGNORECASE)


def _clip(text: object, limit: int = 80) -> str:
    line = " ".join(str(text or "").strip().splitlines()[:1]).strip()
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _short_path(path: object) -> str:
    raw = str(path or "").strip().rstrip("/")
    if not raw:
        return ""
    parts = [p for p in raw.replace("\\", "/").split("/") if p]
    return "/".join(parts[-2:]) if len(parts) > 2 else raw


def _format_tool_summary(tool_name: str, params: dict) -> str:
    """把 Antigravity 工具参数压缩成一句可读进度摘要,避免前端硬编码工具私有字段。"""
    if not tool_name or not isinstance(params, dict):
        return ""
    if tool_name == "run_command":
        summary = _clip(params.get("toolSummary"), 72)
        if summary:
            return f"执行命令：{summary}"
        cmd = _clip(params.get("CommandLine"), 72)
        return f"执行命令：{cmd}" if cmd else "执行命令"
    if tool_name in ("read_file", "view_file"):
        target = _short_path(params.get("Path") or params.get("AbsolutePath"))
        return f"读取文件：{target}" if target else "读取文件"
    if tool_name in ("edit_file", "replace_file_content", "multi_replace_file_content", "sed_file"):
        target = _short_path(params.get("Path") or params.get("TargetFile"))
        return f"编辑文件：{target}" if target else "编辑文件"
    if tool_name in ("write_file", "write_to_file"):
        target = _short_path(params.get("Path") or params.get("TargetFile"))
        return f"写入文件：{target}" if target else "写入文件"
    if tool_name == "grep_search":
        q = _clip(params.get("Query"), 60)
        return f"搜索代码：{q}" if q else "搜索代码"
    if tool_name == "find_by_name":
        pat = _clip(params.get("Pattern"), 60)
        return f"查找文件：{pat}" if pat else "查找文件"
    if tool_name == "search_web":
        q = _clip(params.get("query"), 60)
        return f"网页搜索：{q}" if q else "网页搜索"
    if tool_name == "read_url_content":
        u = _clip(params.get("Url") or params.get("url"), 70)
        return f"读取网页：{u}" if u else "读取网页"
    if tool_name == "list_dir":
        target = _short_path(params.get("DirectoryPath") or params.get("Path"))
        return f"查看目录：{target}" if target else "查看目录"
    if tool_name == "invoke_subagent":
        role = _clip(params.get("Role") or params.get("TypeName"), 60)
        return f"调用子 Agent：{role}" if role else "调用子 Agent"
    if tool_name == "run_workflow":
        desc = _clip(params.get("Description"), 64)
        return f"执行工作流：{desc}" if desc else "执行工作流"
    if tool_name == "schedule":
        dur = params.get("DurationSeconds")
        cron = params.get("CronExpression")
        when = f" ({dur}s)" if dur else (f" ({cron})" if cron else "")
        prompt = _clip(params.get("Prompt"), 56)
        return f"定时任务{when}：{prompt}" if prompt else f"定时任务{when}"
    if tool_name == "manage_task":
        action = str(params.get("Action") or "").strip()
        tid = _clip(params.get("TaskId"), 40)
        suffix = f" ({action})" if action else ""
        return f"检查后台任务{suffix}" + (f"：{tid}" if tid else "")
    return ""


class _Turn:
    def __init__(self, config: ExecutionConfig):
        self.config = config
        self.session_id = ""
        self.output = OutputAssembler()
        self.result: dict | None = None
        self.error = ""
        self.step_usage: dict[int, dict] = {}
        self.last_context_used: float = 0
        self.tools: set[int] = set()
        self.plan_steps: set[int] = set()
        self.last_response_step: int | None = None

    def _turn_usage_totals(self) -> dict:
        turn: dict = {}
        for section in self.step_usage.values():
            for name, count in section.items():
                turn[name] = turn.get(name, 0) + count
        return turn

    def handle(self, message: dict) -> None:
        event = message.get("event")
        payload = message.get(event) if isinstance(event, str) else None
        if not isinstance(payload, dict):
            return
        session_id = message.get("conversation_id") or payload.get("conversation_id")
        if isinstance(session_id, str) and session_id:
            expected = self.session_id or self.config.session_id
            if expected and expected != session_id:
                # agy 可能找不到旧会话后静默新建;不能把缺失公共上下文的轮次交付。
                self.error = "Antigravity 未恢复指定 conversation;请重试以重新注入上下文。"
                adapters._clear_session(self.config)
                return
            if not self.session_id:
                self.session_id = session_id
                if self.config.session_key:
                    adapters._save_session(self.config, session_id)
        if event == "step_update":
            index = payload.get("step_index")
            if payload.get("step_type") == "agent_response":
                if isinstance(index, int) and index != self.last_response_step:
                    self.output.finish_message()
                    self.last_response_step = index
                delta = payload.get("text_delta")
                if isinstance(delta, str):
                    safe_emit(self.config.emit, "text", self.output.append(delta))
                if payload.get("state") == "DONE":
                    self.output.finish_message()
            elif payload.get("step_type") == "tool":
                self.output.finish_message()
                info = payload.get("tool_info")
                if not isinstance(info, dict):
                    info = {}
                tool_name = str(payload.get("tool_name") or info.get("name") or "")
                params = info.get("parameters")
                if not isinstance(params, dict):
                    params = {}
                state = payload.get("state")
                if tool_name == "update_steps":
                    plan = build_plan(params.get("steps"))
                    if plan and (not isinstance(index, int) or index not in self.plan_steps):
                        if isinstance(index, int):
                            self.plan_steps.add(index)
                        emit_json(self.config.emit, "plan", plan)
                    if state == "ERROR":
                        emit_json(self.config.emit, "tool_result", {
                            "name": tool_name,
                            "output": info.get("output", ""),
                            **({"error": info["error"]} if "error" in info else {}),
                        })
                    elif state == "DONE" and not plan and (not isinstance(index, int) or index not in self.plan_steps):
                        emit_json(self.config.emit, "tool", {"name": tool_name, "input": params})
                        emit_json(self.config.emit, "tool_result", {
                            "name": tool_name, "output": info.get("output", ""),
                        })
                else:
                    call_id = str(index) if isinstance(index, int) else ""
                    if isinstance(index, int) and index not in self.tools:
                        self.tools.add(index)
                        summary = _format_tool_summary(tool_name, params)
                        emit_json(self.config.emit, "tool", {
                            "name": tool_name or None,
                            "input": params,
                            **({"call_id": call_id} if call_id else {}),
                            **({"summary": summary} if summary else {}),
                        })
                    if state in ("DONE", "ERROR"):
                        emit_json(self.config.emit, "tool_result", {
                            "name": tool_name or None,
                            "output": info.get("output", ""),
                            **({"call_id": call_id} if call_id else {}),
                            **({"error": info["error"]} if "error" in info else {}),
                        })
            if payload.get("state") == "DONE" and isinstance(index, int):
                step = usage_section(payload.get("usage"), _USAGE_FIELDS)
                if step:
                    self.step_usage[index] = step
                    # 单次模型请求的输入(未命中缓存 + 缓存命中)即当前上下文占用
                    ctx_used = (step.get("input") or 0) + (step.get("cache_read") or 0)
                    if ctx_used > 0:
                        self.last_context_used = ctx_used
                    live_usage = build_usage(
                        {"step_index": index, "usage": payload.get("usage")},
                        turn=self._turn_usage_totals(),
                        context_used=self.last_context_used or None)
                    if live_usage:
                        emit_json(self.config.emit, "usage", live_usage)
        elif event == "result":
            self.result = payload
            turn = self._turn_usage_totals()
            duration = payload.get("duration_seconds")
            # result.usage 是会话累计值,不能标成本轮用量。
            usage = build_usage(
                {"usage": payload.get("usage"), "duration_seconds": duration},
                turn=turn, total=usage_section(payload.get("usage"), _USAGE_FIELDS),
                context_used=self.last_context_used or None,
                duration_ms=duration * 1000 if isinstance(duration, (int, float)) else None)
            if usage:
                emit_json(self.config.emit, "usage", usage)


class AntigravityRuntimeProvider(RuntimeProvider):
    def capabilities(self, backend: Backend) -> RuntimeCapabilities:
        return RuntimeCapabilities(session_reuse=True, structured_events=True,
                                   permission_control=False, user_interaction=False,
                                   account_usage=True)

    def account_usage(self, backend: Backend, timeout: int = 15) -> RuntimeUsageSnapshot:
        return probe_antigravity_usage(backend, timeout)

    def effort_catalog(self) -> dict[str, list[str]]:
        return {"antigravity": list(EFFORT_LEVELS)}

    def list_models(self, backend: Backend, timeout: int = 25) -> list[str]:
        return discover_models(backend, timeout)[0]

    def list_model_catalog(
            self, backend: Backend,
            timeout: int = 25) -> tuple[list[str], dict[str, list[str]]]:
        return discover_models(backend, timeout)

    def execution_info(self, config: ExecutionConfig) -> RuntimeExecutionInfo:
        return RuntimeExecutionInfo(mode="one_shot", transport="antigravity-stream-json")

    def instances(self, backend: Backend):
        return [replace(item, transport="antigravity-stream-json")
                for item in adapters.active_execution_instances(backend.id)
                if item.adapter == "antigravity"]

    def stop(self, backend: Backend, session_key: str = "") -> int:
        return adapters.stop_active_executions(backend.id, session_key)

    def shutdown(self) -> None:
        for item in adapters.active_execution_instances():
            if item.adapter == "antigravity":
                adapters.stop_active_executions(item.backend_id, item.session_key)

    def _command(self, config: ExecutionConfig, prompt: str) -> list[str]:
        permissions = config.runtime_policy.permissions
        # Headless 没有逐工具审批协议;plan 只是提示词,也不是只读沙箱。
        if permissions.approval != "auto":
            raise ValueError("Antigravity headless 不支持 prompt/deny 审批;请使用 auto 或支持权限交互的 Runtime。")
        if permissions.filesystem == "read-only":
            raise ValueError("Antigravity headless 不支持强制 read-only 文件系统。")
        if permissions.network == "deny":
            raise ValueError("Antigravity headless 不支持覆盖本机配置以强制 network=deny。")
        # agy 的 0s 会立即返回部分结果,并非禁用超时。None 使用接近 Go
        # duration 上限的值,由平台停止按钮管理生命周期,避免默认 5 分钟截断。
        timeout = f"{config.timeout:.9f}s" if config.timeout is not None else "2562047h"
        cmd = [config.backend.binary_path or "agy", "--output-format", "stream-json",
               "--dangerously-skip-permissions", "--disable-slash-commands",
               "--print-timeout", timeout]
        if permissions.filesystem == "workspace-write":
            cmd.append("--sandbox")
        else:
            cmd.append("--sandbox=false")
        if config.backend.model:
            cmd += ["--model", config.backend.model]
        # agy 的多数模型 slug 已内嵌力度后缀(如 gemini-4-neon-xhigh),再传
        # 不同的 --effort 会报 conflicts with --effort;此类模型不再重复传该参数。
        if config.effort and not embedded_effort(config.backend.model):
            cmd += ["--effort", config.effort]
        # cwd 不足以让 agy 的语言服务选中工作区;主目录也必须显式注册。
        workdir = str(Path(config.workdir).expanduser().resolve())
        for directory in [workdir, *adapters._additional_allowed_dirs(workdir, config.allowed_dirs)]:
            cmd += ["--add-dir", directory]
        if config.session_id:
            cmd += ["--conversation", config.session_id]
        return [*cmd, "-p", prompt]

    def start(self, config: ExecutionConfig) -> RunResult:
        if config.session_key:
            with adapters._named_session_lock(config.session_key):
                adapters._refresh_session(config)
                return self._run(config)
        return self._run(config)

    def _run(self, config: ExecutionConfig) -> RunResult:
        if config.cancellation_requested():
            return RunResult(False, "执行已停止")
        prompt, mode = adapters._session_input(config, recovery=not bool(config.session_id))
        try:
            command = self._command(config, prompt)
        except ValueError as exc:
            return RunResult(False, str(exc))
        adapters._emit_execution_start(config.emit, [*command[:-1], "<输入>"], prompt)
        turn = _Turn(config)
        logs: deque[str] = deque(maxlen=400)
        errors: deque[str] = deque(maxlen=100)
        try:
            proc = subprocess.Popen(
                command, cwd=str(Path(config.workdir).expanduser().resolve()),
                env=adapters._runtime_env(config, "antigravity"),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding="utf-8", errors="replace", start_new_session=True, bufsize=1)
        except OSError as exc:
            return RunResult(False, f"Antigravity 启动失败: {exc}")
        adapters._track_process(config, proc, command)
        progress = adapters._ReadProgress()

        def read_stdout():
            for line in proc.stdout:
                progress.tick()
                logs.append(line.rstrip())
                try:
                    message = json.loads(line)
                except ValueError:
                    safe_emit(config.emit, "stdout", line)
                    continue
                if isinstance(message, dict):
                    try:
                        turn.handle(message)
                    except Exception as exc:
                        turn.error = f"Antigravity 协议解析失败: {exc}"
                    if turn.error:
                        adapters._kill_process_group(proc)
                        return

        def read_stderr():
            for line in proc.stderr:
                progress.tick()
                errors.append(line.rstrip())
                safe_emit(config.emit, "stderr", line)
                bg_match = _BG_WAIT_RE.search(line)
                if bg_match:
                    safe_emit(config.emit, "status",
                              f"等待后台任务完成（{bg_match.group(1)} 个后台任务）\n")

        def guarded(read):
            def run():
                try:
                    read()
                except (ValueError, OSError):
                    pass   # 管道被握住读不到 EOF 时由下方关闭,读线程随之结束
            return run

        readers = [threading.Thread(target=guarded(read_stdout), daemon=True),
                   threading.Thread(target=guarded(read_stderr), daemon=True)]
        for reader in readers:
            reader.start()
        failure = ""
        try:
            if config.cancellation_requested():
                failure = "执行已停止"
                adapters._kill_process_group(proc)
            proc.wait(timeout=config.timeout)
        except subprocess.TimeoutExpired:
            failure = f"执行超时({config.timeout}s)"
        finally:
            # 一轮一个进程;连同继承 stdout 的子进程一起回收,避免管道永不 EOF。
            # result 事件是 stdout 的最后一行,必须读到 EOF 才能判定本轮结果。
            adapters._kill_process_group(proc)
            drained = adapters._await_pipe_readers(readers, progress)
            adapters._untrack_process(proc)
            for pipe in (proc.stdout, proc.stderr):
                pipe.close()
            try:
                adapters._diagnostic_log_path(config, "antigravity").write_text(
                    "\n".join(logs) + "\n--- stderr ---\n" + "\n".join(errors))
            except OSError:
                pass
        result = turn.result or {}
        raw_response = result.get("response")
        output = turn.output.finalize(
            raw_response if isinstance(raw_response, str) else "")
        failure = failure or turn.error
        # result.status/error 是会话存储状态:续接的会话会原样带回上一轮失败留下
        # 的 ERROR 与文案,本轮成功也不清除(agy 1.2.4 实测)。本轮成败只看 CLI 的
        # 本轮信号:stderr 的 error: 行、退出码、有无 result 与 response。
        turn_error = next((line[len("error:"):].strip() for line in errors
                           if line.startswith("error:")), "")
        if not failure and any("print timeout" in line.lower() for line in errors):
            failure = "Antigravity print timeout;本轮仅返回部分输出。"
        if not failure and (turn_error or proc.returncode != 0 or turn.result is None):
            failure = str(result.get("error") or turn_error or "")
            if not failure:
                # 没有明确错误时先写清本轮缺了什么。stderr 里常是"root agent idle;
                # waiting ... for background task(s)"这类过程提示,只能附作上下文。
                missing = "未返回 result 事件" if turn.result is None else "异常退出"
                unread = "" if drained else ",stdout 未读完"
                failure = f"Antigravity {missing}(exit={proc.returncode}{unread})"
                if errors:
                    failure += "\nstderr:\n" + "\n".join(list(errors)[-5:])
        if not failure and result.get("denied_actions"):
            failure = "Antigravity 有工具操作被拒绝: " + json.dumps(result["denied_actions"], ensure_ascii=False)
        if not failure and not output:
            failure = "Antigravity 未产生可回传输出。"
        if config.session_id and adapters._session_missing(failure + "\n" + "\n".join(errors)):
            adapters._clear_session(config)
        if failure:
            return RunResult(False, failure, output="\n\n".join(part for part in (failure, output) if part))
        if config.session_key and turn.session_id:
            adapters._save_session(config, turn.session_id, mode, adapters._turn_bytes(prompt, output))
        return RunResult(True, output[-300:], output=output)
