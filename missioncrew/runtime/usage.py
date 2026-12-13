"""Claude、Kimi、Grok 与 Antigravity 的账户限额探测和统一解析。

所有凭据只在本进程内用于本机 CLI 已登录账户的限额请求；过期 Kimi OAuth
凭据会按 CLI 的锁和原子写约定刷新。API 只返回规范化的百分比、重置时间与
非敏感账户指标，不透传上游响应或异常正文。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import socket
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    import tomllib
except ImportError:  # Python 3.10 仍可使用默认 Kimi 配置路径。
    tomllib = None

from ..core.models import Backend
from .base import (RuntimeUsageMetric, RuntimeUsageSnapshot, host_isolated_environ,
                   RuntimeUsageWindow)


_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_KIMI_REFRESH_GUARD = threading.Lock()


class _UsageHttpError(RuntimeError):
    def __init__(self, status: int = 0):
        super().__init__("usage request failed")
        self.status = status


def _percent(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(100.0, number)), 2)


def _ratio_percent(used: object, limit: object,
                   remaining: object = None) -> float | None:
    try:
        total = float(limit)
        if total <= 0:
            return None
        if used is not None:
            return _percent(float(used) / total * 100)
        if remaining is not None:
            return _percent((total - float(remaining)) / total * 100)
    except (TypeError, ValueError):
        pass
    return None


def _timestamp(value: object) -> float | None:
    if isinstance(value, (int, float)):
        number = float(value)
        return number / 1000 if number > 10_000_000_000 else number
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        number = float(text)
        return number / 1000 if number > 10_000_000_000 else number
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return None


def _first(mapping: dict, *keys: str) -> object:
    for key in keys:
        if mapping.get(key) is not None:
            return mapping[key]
    return None


def _request_json(url: str, token: str, timeout: int,
                  headers: dict[str, str] | None = None) -> dict:
    request_headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "MissionCrew/0.2",
        **(headers or {}),
    }
    request = Request(url, headers=request_headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        status_code = int(exc.code)
        exc.close()
        raise _UsageHttpError(status_code) from None
    except (URLError, OSError, TimeoutError):
        raise _UsageHttpError() from None
    if len(body) > _MAX_RESPONSE_BYTES:
        raise _UsageHttpError()
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise _UsageHttpError() from None
    if not isinstance(payload, dict):
        raise _UsageHttpError()
    return payload


def _load_private_json(path: Path) -> dict | None:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _snapshot(backend: Backend, status: str, source: str, *,
              plan: str = "",
              windows: list[RuntimeUsageWindow] | None = None,
              metrics: list[RuntimeUsageMetric] | None = None,
              message: str = "",
              fetched_at: float | None = None) -> RuntimeUsageSnapshot:
    snapshot = RuntimeUsageSnapshot(
        backend_id=backend.id, backend_name=backend.name,
        adapter=backend.adapter, status=status, source=source, plan=plan,
        windows=tuple(windows or ()), metrics=tuple(metrics or ()),
        message=message,
    )
    # 被动采集的数据以采样时刻为准,不是本次读取时刻
    return replace(snapshot, fetched_at=fetched_at) if fetched_at else snapshot


def _claude_reset_timestamp(value: str, now: datetime | None = None) -> float | None:
    now = now or datetime.now(timezone.utc)
    cleaned = re.sub(r"\s+", " ", value.strip()).upper().replace("(UTC)", "UTC")
    for pattern in (
            "%b %d, %I:%M%p UTC", "%b %d %I:%M%p UTC",
            "%b %d, %I%p UTC", "%b %d %I%p UTC"):
        try:
            parsed = datetime.strptime(
                f"{cleaned} {now.year}", f"{pattern} %Y").replace(
                    tzinfo=timezone.utc)
            # 年末显示的下一次重置可能已经落在下一年。
            if parsed.timestamp() < now.timestamp() - 30 * 86400:
                parsed = parsed.replace(year=now.year + 1)
            return parsed.timestamp()
        except ValueError:
            continue
    return _timestamp(value)


def parse_claude_usage(
        backend: Backend, text: str,
        now: datetime | None = None) -> RuntimeUsageSnapshot:
    """解析 Claude Code ``/usage`` 的稳定人类可读窗口行。"""
    windows: list[RuntimeUsageWindow] = []
    line_pattern = re.compile(
        r"^(?P<label>.+?):\s*(?P<used>\d+(?:\.\d+)?)%\s+used"
        r"(?:\s*[·•]\s*resets\s+(?P<reset>.+))?$", re.IGNORECASE)
    labels = {
        "current session": ("session", "当前会话", 5 * 60),
        "current week (all models)": ("weekly", "本周 · 全部模型", 7 * 24 * 60),
    }
    for raw_line in _ANSI_RE.sub("", text).splitlines():
        match = line_pattern.match(raw_line.strip())
        if not match:
            continue
        raw_label = match.group("label").strip()
        key, label, duration = labels.get(
            raw_label.lower(),
            (re.sub(r"\W+", "-", raw_label.lower()).strip("-"),
             raw_label.replace("Current week", "本周"), 7 * 24 * 60),
        )
        used = _percent(match.group("used"))
        if used is None:
            continue
        windows.append(RuntimeUsageWindow(
            key=key or f"window-{len(windows) + 1}", label=label,
            used_percent=used,
            resets_at=_claude_reset_timestamp(match.group("reset") or "", now),
            duration_minutes=duration,
        ))
    if not windows:
        status = "auth_required" if re.search(
            r"\b(login|authenticate|sign in)\b", text, re.IGNORECASE) else "unavailable"
        if status == "auth_required":
            message = "Claude Code 尚未登录"
        elif re.search(r"^\s*(?:Total|Estimated) cost:", text, re.MULTILINE):
            # token 认证(CLAUDE_CODE_OAUTH_TOKEN)缺少账户资料权限,/usage 退化成
            # 本次会话的花费统计;首行实测 2.1.316 为 Total cost、2.1.346 为 Estimated cost
            message = "当前认证方式下 /usage 不含账户限额，Claude 角色运行后从运行事件读取"
        else:
            message = "Claude Code 未返回可识别的 /usage 限额"
        return _snapshot(
            backend, status, "claude_usage_command", message=message)
    return _snapshot(
        backend, "ok", "claude_usage_command", windows=windows)


def probe_claude_usage(
        backend: Backend, command: list[str],
        timeout: int = 15) -> RuntimeUsageSnapshot:
    # /usage 只查账户限额,用不到工具;不显式给空 MCP 配置时 Claude Code 会先按
    # $HOME 下的全局配置拉起全部 MCP 服务,探测时间翻倍(本机 4.5s → 2.5s)。
    # --bare 更快,但会让 /usage 不再被识别为内置命令,不能用。
    try:
        result = subprocess.run(
            [*command, "-p", "/usage", "--output-format", "json",
             "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}'],
            cwd=str(Path.home()), env=host_isolated_environ(),
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _snapshot(
            backend, "unavailable", "claude_usage_command",
            message="Claude Code 用量命令暂时不可用")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        payload = {}
    text = str(payload.get("result") or "") if isinstance(payload, dict) else ""
    if not text and result.returncode:
        return _snapshot(
            backend, "unavailable", "claude_usage_command",
            message="Claude Code 用量命令执行失败")
    return parse_claude_usage(backend, text)


# rate_limit_event 的窗口名 -> 与 /usage 解析一致的 key/标签/时长;角色联动按
# key/label 区分会话窗口与周窗口,两条来源必须同口径。
_CLAUDE_RATE_WINDOWS = (
    ("five_hour", "session", "当前会话", 5 * 60),
    ("seven_day", "weekly", "本周 · 全部模型", 7 * 24 * 60),
)


def parse_claude_rate_limit(
        backend: Backend, info: dict, observed_at: float,
        now: float | None = None) -> RuntimeUsageSnapshot:
    """解析 stream-json ``rate_limit_event`` 里服务端下发的订阅限额窗口。

    CLI 每次 API 响应后把 anthropic-ratelimit-unified-* 响应头转成该事件:
    ``unifiedWindows.<窗口>.utilization`` 是已用比例(通常 0~1,超出上限时可大于 1),
    ``resetsAt`` 是重置时刻(epoch 秒)。采样后窗口已重置的,旧比例作废、按 0 显示。
    """
    now = time.time() if now is None else now
    unified = info.get("unifiedWindows")
    unified = unified if isinstance(unified, dict) else {}
    windows: list[RuntimeUsageWindow] = []
    for name, key, label, duration in _CLAUDE_RATE_WINDOWS:
        window = unified.get(name)
        if not isinstance(window, dict):
            continue
        try:
            used = _percent(float(window["utilization"]) * 100)
        except (KeyError, TypeError, ValueError):
            continue
        if used is None:
            continue
        resets_at = _timestamp(window.get("resetsAt"))
        if resets_at is not None and resets_at <= now:
            used, resets_at = 0.0, None
        windows.append(RuntimeUsageWindow(
            key=key, label=label, used_percent=used,
            resets_at=resets_at, duration_minutes=duration))
    if not windows:
        return _snapshot(
            backend, "unavailable", "claude_stream_rate_limit",
            message="Claude 运行事件未携带可识别的限额窗口")
    return _snapshot(
        backend, "ok", "claude_stream_rate_limit", windows=windows,
        fetched_at=observed_at)


def parse_antigravity_usage(backend: Backend, payload: dict) -> RuntimeUsageSnapshot:
    """只解析 /usage 的 command.data,不把会话 token usage 当成账户限额。"""
    command = payload.get("command")
    command = command if isinstance(command, dict) else {}
    data = command.get("data")
    data = data if isinstance(data, dict) else {}
    groups = data.get("groups")
    windows: list[RuntimeUsageWindow] = []
    seen: set[str] = set()
    if (payload.get("status") == "SUCCESS" and command.get("name") == "usage"
            and isinstance(groups, list)):
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("buckets"), list):
                continue
            name = group.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            group_windows: list[RuntimeUsageWindow] = []
            for bucket in group["buckets"]:
                if not isinstance(bucket, dict):
                    continue
                key = bucket.get("id")
                remaining = bucket.get("remaining_fraction")
                if (not isinstance(key, str) or not key or key in seen
                        or isinstance(remaining, bool)
                        or not isinstance(remaining, (int, float))
                        or not math.isfinite(remaining) or not 0 <= remaining <= 1):
                    continue
                used = round((1 - remaining) * 100, 2)
                # 仍有余额时不能因显示舍入变成 100%,误触发角色自动停用。
                if remaining > 0:
                    used = min(used, 99.99)
                period = bucket.get("window")
                if period == "5h":
                    period_label, duration = "5 小时", 300
                elif period == "weekly":
                    period_label, duration = "本周", 10080
                else:
                    period_label, duration = "", None
                reset = _timestamp(bucket.get("reset_time"))
                if reset is not None and not math.isfinite(reset):
                    reset = None
                group_windows.append(RuntimeUsageWindow(
                    key=key, label=name.strip() + (f" · {period_label}" if period_label else ""),
                    used_percent=used, resets_at=reset,
                    duration_minutes=duration))
                seen.add(key)
            # 每个模型组内先显示短周期,不依赖 CLI 返回的桶顺序。
            windows.extend(sorted(group_windows, key=lambda window: (
                window.duration_minutes is None, window.duration_minutes or 0)))
    return _snapshot(
        backend, "ok" if windows else "unavailable", "antigravity_usage_command",
        windows=windows,
        message="" if windows else "Antigravity 未返回可识别的 /usage 限额")


def probe_antigravity_usage(backend: Backend, timeout: int = 15) -> RuntimeUsageSnapshot:
    """agy 每次都要先启动语言服务器、静默登录并拉取实验配置,正常也要 4~9 秒才
    执行到 /usage;上游一次网络抖动就会让这一轮超时或报错。这类瞬时失败换新
    进程重试一次(本机实测重跑即成功),登录失效不重试。"""
    snapshot = _probe_antigravity_usage_once(backend, timeout)
    if snapshot.status == "unavailable":
        snapshot = _probe_antigravity_usage_once(backend, timeout)
    return snapshot


def _probe_antigravity_usage_once(backend: Backend, timeout: int) -> RuntimeUsageSnapshot:
    # /usage 由 CLI 本身处理,不启动推理或 conversation;不能使用 Runtime
    # 执行模板,其中的 --disable-slash-commands 会把它当作普通模型提示词。
    try:
        with subprocess.Popen(
                [backend.binary_path or "agy", "-p", "/usage", "--output-format", "json"],
                cwd=str(Path.home()), env=host_isolated_environ(),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                encoding="utf-8", errors="replace", start_new_session=True) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                from .adapters import _kill_process_group
                _kill_process_group(proc)
                proc.communicate()
                return _snapshot(
                    backend, "unavailable", "antigravity_usage_command",
                    message="Antigravity 用量命令超时")
    except OSError:
        return _snapshot(
            backend, "unavailable", "antigravity_usage_command",
            message="Antigravity 用量命令暂时不可用")
    try:
        payload = json.loads(stdout)
    except ValueError:
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    if proc.returncode or payload.get("status") != "SUCCESS":
        auth_required = bool(re.search(
            r"authentication required|not authenticated|not logged in|\blogin\b|\bsign in\b",
            stdout + "\n" + stderr, re.IGNORECASE))
        return _snapshot(
            backend, "auth_required" if auth_required else "unavailable",
            "antigravity_usage_command",
            message="Antigravity 尚未登录" if auth_required else "Antigravity 用量命令执行失败")
    return parse_antigravity_usage(backend, payload)


def _window_label(duration: int | None, unit: str, fallback: str) -> tuple[str, int | None]:
    normalized = unit.lower().rstrip("s").rsplit("_", 1)[-1]
    multipliers = {"minute": 1, "hour": 60, "day": 1440, "week": 10080}
    minutes = duration * multipliers[normalized] if duration and normalized in multipliers else None
    if minutes == 5 * 60:
        return "5 小时", minutes
    if minutes == 7 * 24 * 60:
        return "本周", minutes
    unit_labels = {"minute": "分钟", "hour": "小时", "day": "天", "week": "周"}
    if duration and normalized in unit_labels:
        return f"{duration} {unit_labels[normalized]}", minutes
    return fallback, minutes


def parse_kimi_usage(backend: Backend, payload: dict) -> RuntimeUsageSnapshot:
    windows: list[RuntimeUsageWindow] = []
    candidates = payload.get("limits")
    if not isinstance(candidates, list):
        candidates = []
    summary = payload.get("usage")
    if isinstance(summary, dict):
        candidates = [summary, *candidates]

    seen: set[str] = set()
    for index, item in enumerate(candidates):
        if not isinstance(item, dict):
            continue
        detail = item.get("detail")
        detail = detail if isinstance(detail, dict) else item
        window = item.get("window")
        window = window if isinstance(window, dict) else {}
        duration_raw = _first(window, "duration", "value")
        try:
            duration = int(duration_raw) if duration_raw is not None else None
        except (TypeError, ValueError):
            duration = None
        unit = str(_first(window, "timeUnit", "time_unit", "unit") or "")
        is_summary = index == 0 and isinstance(summary, dict)
        fallback = "本周" if is_summary else f"限额 {index + 1}"
        label, duration_minutes = _window_label(duration, unit, fallback)
        if is_summary and duration_minutes is None:
            duration_minutes = 7 * 24 * 60
        percent = _percent(_first(
            detail, "usedPercent", "used_percent", "usagePercent",
            "usage_percent", "percentage"))
        if percent is None:
            percent = _ratio_percent(
                _first(detail, "used", "usage"),
                _first(detail, "limit", "total", "quota"),
                _first(detail, "remaining", "left"))
        if percent is None:
            continue
        key = ("weekly" if is_summary or duration_minutes == 10080 else
               "five-hour" if duration_minutes == 300 else
               str(_first(item, "id", "type", "name") or f"window-{index + 1}"))
        if key in seen:
            continue
        seen.add(key)
        windows.append(RuntimeUsageWindow(
            key=key, label=label, used_percent=percent,
            resets_at=_timestamp(_first(
                detail, "resetsAt", "resetAt", "reset_at", "resetTime",
                "reset_time", "endTime", "end_time")),
            duration_minutes=duration_minutes,
        ))

    # 与 claude/codex 展示顺序一致:短周期(5 小时)排在周限额之前。
    windows.sort(key=lambda window: (
        window.duration_minutes is None, window.duration_minutes or 0))

    metrics: list[RuntimeUsageMetric] = []
    wallet = payload.get("boosterWallet")
    if isinstance(wallet, dict):
        balance = wallet.get("balance")
        balance = balance if isinstance(balance, dict) else {}
        amount_left = _first(balance, "amountLeft", "amount_left")
        try:
            cents = round(int(amount_left) / 1_000_000)
        except (TypeError, ValueError):
            cents = 0
        if cents > 0:
            monthly = wallet.get("monthlyChargeLimit")
            monthly = monthly if isinstance(monthly, dict) else {}
            currency = str(monthly.get("currency") or "USD")
            metrics.append(RuntimeUsageMetric(
                "Booster 余额", f"{currency} {cents / 100:.2f}"))
    parallel = payload.get("parallel")
    if isinstance(parallel, dict) and parallel.get("limit") is not None:
        metrics.append(RuntimeUsageMetric("并发上限", str(parallel["limit"])))
    user = payload.get("user")
    user = user if isinstance(user, dict) else {}
    membership = user.get("membership")
    membership = membership if isinstance(membership, dict) else {}
    plan = str(membership.get("level") or payload.get("subType") or "")
    if not windows:
        return _snapshot(
            backend, "unavailable", "kimi_usage_api",
            plan=plan,
            message="Kimi 未返回可识别的限额窗口")
    return _snapshot(
        backend, "ok", "kimi_usage_api", plan=plan,
        windows=windows, metrics=metrics)


def _kimi_settings() -> tuple[Path, str, str, str]:
    home = Path(os.environ.get(
        "KIMI_CODE_HOME", str(Path.home() / ".kimi-code"))).expanduser()
    base_url = "https://api.kimi.com/coding/v1"
    oauth_host = "https://auth.kimi.com"
    oauth_key = "oauth/kimi-code"
    explicit_oauth_key = False
    config_path = home / "config.toml"
    if tomllib is not None:
        try:
            config = tomllib.loads(config_path.read_text(encoding="utf-8"))
            providers = config.get("providers") or {}
            provider = providers.get("managed:kimi-code") or {}
            if isinstance(provider, dict):
                base_url = str(provider.get("base_url") or base_url).rstrip("/")
                oauth = provider.get("oauth") or {}
                if isinstance(oauth, dict):
                    if oauth.get("key"):
                        oauth_key = str(oauth["key"])
                        explicit_oauth_key = True
                    oauth_host = str(
                        oauth.get("oauth_host") or oauth.get("oauthHost")
                        or oauth_host).rstrip("/")
        except (OSError, ValueError):
            pass
    base_url = os.environ.get("KIMI_CODE_BASE_URL", base_url).rstrip("/")
    oauth_host = os.environ.get(
        "KIMI_CODE_OAUTH_HOST",
        os.environ.get("KIMI_OAUTH_HOST", oauth_host)).rstrip("/")
    if (not explicit_oauth_key
            and (base_url != "https://api.kimi.com/coding/v1"
                 or oauth_host != "https://auth.kimi.com")):
        scope = json.dumps(
            {"oauthHost": oauth_host, "baseUrl": base_url},
            ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:16]
        oauth_key = f"oauth/kimi-code-env-{digest}"
    return home, base_url, oauth_key, oauth_host


def _kimi_token(home: Path, oauth_key: str) -> str:
    payload = _load_private_json(_kimi_credential_path(home, oauth_key))
    return str(payload.get("access_token") or "") if payload else ""


def _kimi_credential_path(home: Path, oauth_key: str) -> Path:
    return home / "credentials" / f"{oauth_key.rsplit('/', 1)[-1]}.json"


def _post_form_json(url: str, fields: dict[str, str], timeout: int,
                    headers: dict[str, str]) -> dict | None:
    body = urlencode(fields).encode("ascii")
    request = Request(
        url, data=body, method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "MissionCrew/0.2",
            **headers,
        })
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        exc.close()
        return None
    except (URLError, OSError, TimeoutError):
        return None
    if len(raw) > _MAX_RESPONSE_BYTES:
        return None
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _save_private_json(path: Path, payload: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", delete=False) as stream:
            temp_path = Path(stream.name)
            os.chmod(temp_path, 0o600)
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
        os.chmod(path, 0o600)
        return True
    except OSError:
        try:
            temp_path.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass
        return False


def _refresh_kimi_token(
        backend: Backend, home: Path, oauth_key: str,
        oauth_host: str, timeout: int) -> str:
    """按 Kimi CLI 的 OAuth 协议刷新，并复用其跨进程锁目录约定。"""
    credential_path = _kimi_credential_path(home, oauth_key)
    lock_target = home / "oauth" / oauth_key.rsplit("/", 1)[-1]
    lock_dir = Path(f"{lock_target}.lock")
    with _KIMI_REFRESH_GUARD:
        try:
            lock_target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            lock_target.touch(exist_ok=True)
        except OSError:
            return ""
        deadline = time.monotonic() + min(timeout, 10)
        while True:
            try:
                lock_dir.mkdir()
                break
            except FileExistsError:
                try:
                    if time.time() - lock_dir.stat().st_mtime > 5:
                        lock_dir.rmdir()
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    return ""
                time.sleep(0.1)
            except OSError:
                return ""
        heartbeat_stop = threading.Event()

        def heartbeat() -> None:
            while not heartbeat_stop.wait(1):
                try:
                    os.utime(lock_dir)
                except OSError:
                    return

        heartbeat_thread = threading.Thread(target=heartbeat, daemon=True)
        heartbeat_thread.start()
        try:
            credentials = _load_private_json(credential_path)
            if not credentials:
                return ""
            expires_at = _timestamp(credentials.get("expires_at")) or 0
            access_token = str(credentials.get("access_token") or "")
            if access_token and expires_at > time.time() + 30:
                return access_token
            refresh_token = str(credentials.get("refresh_token") or "")
            if not refresh_token:
                return ""
            device_id = ""
            try:
                device_id = (home / "device_id").read_text(
                    encoding="utf-8").strip()
            except OSError:
                pass
            version = backend.version or "unknown"
            payload = _post_form_json(
                f"{oauth_host}/api/oauth/token",
                {
                    "client_id": "17e5f671-d194-4dfb-9706-5516cb48c098",
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
                timeout,
                {
                    "X-Msh-Platform": "kimi_code_cli",
                    "X-Msh-Version": version,
                    "X-Msh-Device-Name": socket.gethostname(),
                    "X-Msh-Device-Model": platform.machine(),
                    "X-Msh-Os-Version": platform.release(),
                    **({"X-Msh-Device-Id": device_id} if device_id else {}),
                },
            )
            if not payload or not payload.get("access_token"):
                return ""
            try:
                expires_in = int(payload.get("expires_in") or 0)
            except (TypeError, ValueError):
                expires_in = 0
            updated = {
                **credentials,
                **payload,
                "refresh_token": payload.get("refresh_token") or refresh_token,
                "expires_at": int(time.time()) + expires_in if expires_in else 0,
            }
            return (str(updated["access_token"])
                    if _save_private_json(credential_path, updated) else "")
        finally:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=2)
            try:
                lock_dir.rmdir()
            except OSError:
                pass


def probe_kimi_usage(
        backend: Backend, timeout: int = 15) -> RuntimeUsageSnapshot:
    home, base_url, oauth_key, oauth_host = _kimi_settings()
    token = _kimi_token(home, oauth_key)
    if not token:
        return _snapshot(
            backend, "auth_required", "kimi_usage_api",
            message="未找到权限安全的 Kimi 登录凭据")
    try:
        payload = _request_json(f"{base_url}/usages", token, timeout)
    except _UsageHttpError as exc:
        if exc.status in {401, 403}:
            token = _refresh_kimi_token(
                backend, home, oauth_key, oauth_host, timeout)
            if not token:
                return _snapshot(
                    backend, "auth_required", "kimi_usage_api",
                    message="Kimi 登录已过期，请重新登录")
            try:
                payload = _request_json(f"{base_url}/usages", token, timeout)
            except _UsageHttpError as retry_exc:
                if retry_exc.status in {401, 403}:
                    return _snapshot(
                        backend, "auth_required", "kimi_usage_api",
                        message="Kimi 登录已过期，请重新登录")
                payload = None
        else:
            payload = None
    if payload is None:
        return _snapshot(
            backend, "unavailable", "kimi_usage_api",
            message="Kimi 限额服务暂时不可用")
    return parse_kimi_usage(backend, payload)


_GROK_AUTH_ERROR_RE = re.compile(
    r"authentication required|requires auth|not authenticated|not logged in|"
    r"not signed in|unauthorized|\blogin\b|\bsign in\b|\b401\b|\b403\b",
    re.IGNORECASE,
)


def parse_grok_usage(
        backend: Backend, payload: dict,
        *, source: str = "grok_acp_billing") -> RuntimeUsageSnapshot:
    config = payload.get("config")
    config = config if isinstance(config, dict) else payload
    plan_usage = _first(config, "planUsage", "plan_usage")
    if plan_usage is None and config is not payload:
        plan_usage = _first(payload, "planUsage", "plan_usage")
    plan_usage = plan_usage if isinstance(plan_usage, dict) else {}

    percent_value = _first(
        config, "creditUsagePercent", "credit_usage_percent",
        "usedPercent", "used_percent")
    if percent_value is None and plan_usage:
        percent_value = _first(
            plan_usage, "usedPercent", "used_percent",
            "creditUsagePercent", "credit_usage_percent")
    if percent_value is None and config is not payload:
        percent_value = _first(
            payload, "creditUsagePercent", "credit_usage_percent",
            "usedPercent", "used_percent")

    raw_period = config.get("currentPeriod") or payload.get("currentPeriod")
    period = raw_period if isinstance(raw_period, dict) else {}
    start = _timestamp(
        _first(period, "start", "startTime", "start_time") or
        _first(config, "billingPeriodStart", "billing_period_start") or
        _first(plan_usage, "start", "startAtMs", "start_at_ms"))
    reset = _timestamp(
        _first(period, "end", "endTime", "end_time") or
        _first(config, "billingPeriodEnd", "billing_period_end") or
        _first(plan_usage, "resetsAtMs", "resets_at_ms", "resetsAt", "resets_at") or
        _first(payload, "resetsAtMs", "resets_at_ms", "resetsAt", "resets_at"))
    raw_period_type = (
        _first(period, "type", "periodType")
        or (raw_period if isinstance(raw_period, str) else None)
        or _first(plan_usage, "period", "type", "periodType")
        or (payload.get("period") if isinstance(payload.get("period"), str) else None)
        or ""
    )
    period_type = str(raw_period_type).lower()
    duration_minutes = (
        round((reset - start) / 60) if start and reset and reset >= start else
        10080 if "weekly" in period_type else None)
    # Grok 的 protobuf JSON 会省略默认值为 0 的标量。新周期已有完整
    # start/end、但尚无用量时，creditUsagePercent 因此不会出现在响应中。
    percent = _percent(percent_value)
    if percent_value is None and start is not None and reset is not None:
        percent = 0.0
    label = (
        "本周" if "weekly" in period_type or duration_minutes == 10080 else
        "本月" if "monthly" in period_type else
        "当前周期"
    )
    windows = ([RuntimeUsageWindow(
        key="credits", label=label, used_percent=percent,
        resets_at=reset, duration_minutes=duration_minutes,
    )] if percent is not None else [])

    metrics: list[RuntimeUsageMetric] = []
    for key, metric_label in (
        ("prepaidBalance", "预付余额"),
        ("onDemandUsed", "按需已用"),
        ("onDemandCap", "按需上限"),
    ):
        value = config.get(key)
        if isinstance(value, dict):
            value = _first(value, "val", "value", "amount")
        if value is not None:
            metrics.append(RuntimeUsageMetric(metric_label, str(value)))
    pay_as_you_go = _first(config, "payAsYouGo", "pay_as_you_go")
    if pay_as_you_go is None and config is not payload:
        pay_as_you_go = _first(payload, "payAsYouGo", "pay_as_you_go")
    if isinstance(pay_as_you_go, dict):
        limited = pay_as_you_go.get("limited")
        limited = limited if isinstance(limited, dict) else pay_as_you_go
        existing_labels = {metric.label for metric in metrics}
        for key_camel, key_snake, metric_label in (
            ("usedCents", "used_cents", "按需已用"),
            ("limitCents", "limit_cents", "按需上限"),
        ):
            if metric_label in existing_labels:
                continue
            cents = _first(limited, key_camel, key_snake)
            if isinstance(cents, (int, float)) and not isinstance(cents, bool):
                metrics.append(RuntimeUsageMetric(
                    metric_label, f"${cents / 100:.2f}"))
    product_usage = config.get("productUsage")
    if not isinstance(product_usage, list) and config is not payload:
        product_usage = payload.get("productUsage")
    if isinstance(product_usage, list):
        for item in product_usage:
            if not isinstance(item, dict) or item.get("usagePercent") is None:
                continue
            usage_percent = _percent(item["usagePercent"])
            if usage_percent is None:
                continue
            metrics.append(RuntimeUsageMetric(
                str(item.get("product") or "产品用量"),
                f"{usage_percent:g}%"))
    plan = str(
        _first(config, "subscription_tier", "subscriptionTier", "planName", "plan_name") or
        _first(payload, "subscription_tier", "subscriptionTier", "planName", "plan_name") or "")
    if not windows:
        status_tag = str(_first(payload, "status", "kind", "type") or "").lower()
        message = (
            "Grok 额度由团队统一管理"
            if status_tag in {"managedbyteam", "managed_by_team", "selfmetered", "self_metered"}
            else "Grok 未返回可识别的额度周期"
        )
        return _snapshot(
            backend, "unavailable", source,
            plan=plan, metrics=metrics, message=message)
    return _snapshot(
        backend, "ok", source, plan=plan,
        windows=windows, metrics=metrics)


def _probe_grok_usage_command(
        backend: Backend, command: list[str], cwd: str,
        timeout: int) -> RuntimeUsageSnapshot:
    """Daemon/unified 路由下的 ``grok usage --json`` 兜底探测。"""
    try:
        with subprocess.Popen(
                [*command, "usage", "--json"],
                cwd=cwd, env=host_isolated_environ(),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                start_new_session=True) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                from .adapters import _kill_process_group
                _kill_process_group(proc)
                proc.communicate()
                return _snapshot(
                    backend, "unavailable", "grok_usage_command",
                    message="Grok 用量命令超时")
    except OSError:
        return _snapshot(
            backend, "unavailable", "grok_usage_command",
            message="Grok 用量命令暂时不可用")
    combined = stdout + "\n" + stderr
    if proc.returncode:
        auth_required = bool(_GROK_AUTH_ERROR_RE.search(combined))
        return _snapshot(
            backend, "auth_required" if auth_required else "unavailable",
            "grok_usage_command",
            message=("Grok 尚未登录或登录已过期，请重新登录" if auth_required
                     else "Grok 额度服务暂时不可用"))
    if "managed by your team" in stdout.lower():
        return _snapshot(
            backend, "unavailable", "grok_usage_command",
            message="Grok 额度由团队统一管理")
    try:
        payload = json.loads(stdout)
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return _snapshot(
            backend, "unavailable", "grok_usage_command",
            message="Grok 未返回可识别的额度数据")
    return parse_grok_usage(backend, payload, source="grok_usage_command")


def probe_grok_usage(
        backend: Backend, command: list[str],
        timeout: int = 15) -> RuntimeUsageSnapshot:
    """经本机 Grok CLI 自身协议读取账户额度，不直接解析 ``auth.json``。

    优先启动一次性 ACP stdio 进程调用 ``_x.ai/billing``（不建会话，由 CLI
    自行选择有效的 xAI 凭据并静默刷新，避免受 ``auth.json`` 中其他条目如
    ``cursor::session`` 干扰）。若未来客户端移除该扩展方法（JSON-RPC -32601），
    自动回退到 ``grok usage --json``。
    """
    from . import acp
    with tempfile.TemporaryDirectory(prefix="mc-grok-usage-") as workdir:
        acp_cmd = [*command, "--cwd", workdir, "agent", "--no-leader", "stdio"]
        try:
            payload = acp.call_method(
                acp_cmd, "_x.ai/billing", {},
                env=host_isolated_environ(), timeout=timeout, cwd=workdir)
        except acp.AcpError as exc:
            if exc.code == -32601 or "method not found" in str(exc).lower():
                return _probe_grok_usage_command(
                    backend, command, workdir, timeout)
            if _GROK_AUTH_ERROR_RE.search(str(exc)):
                return _snapshot(
                    backend, "auth_required", "grok_acp_billing",
                    message="Grok 尚未登录或登录已过期，请重新登录")
            return _snapshot(
                backend, "unavailable", "grok_acp_billing",
                message="Grok 额度服务暂时不可用")
    return parse_grok_usage(backend, payload, source="grok_acp_billing")
