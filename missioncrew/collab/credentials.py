"""凭据:人类或 Agent 保存、Agent 按文件读取的密钥与配置,以环境为单位,分全局共享
与项目独有两层。

一个环境是一组配套使用的变量(地址 + 用户名 + 密码,或只有一个 token),每个变量
各自标记是否 secret。项目可用的环境 = 全局环境 + 本项目环境,同名时项目的整份覆盖
全局。secret 变量的值只出现在两处:数据库 credentials 表的 value 列,以及每个项目
的凭据目录 ``projects/<id>/runtime-context/credentials/<环境>/<变量>``(目录 0700、
文件 0600)。Agent 工作区的 ``credentials/`` 链接到这个目录,自动化脚本经
``MISSIONCREW_CREDENTIALS_DIR`` 拿到它;secret 的值从不进入 Prompt、Agent Tool 结果
或任何 JSON 接口,落库文本里出现时会被脱敏。普通变量的值不保密,页面和
``index.json`` 里都直接可见,也不参与脱敏。环境变化时立即重写受影响项目的目录,
长驻会话下一条命令就能读到新值,不用重启。

环境 ``GITHUB`` 的变量 ``TOKEN`` 同时是项目的 GitHub 身份(见 github.py),它必须是
secret。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Optional

from ..core.config import projects_dir
from ..core.models import (GITHUB_ENVIRONMENT, GITHUB_TOKEN_VARIABLE, Credential,
                           CredentialVariable, credential_fingerprint)
from ..core.redaction import redact_text, redaction_pairs
from ..core.store import Store
from .github import remove_github_cli_config, sync_github_cli_config

INDEX_FILE = "index.json"        # 凭据目录里的索引:环境、用途、作用域与变量,不含保密值
MAX_VALUE_BYTES = 64 * 1024
MAX_PLAIN_VALUE_BYTES = 4 * 1024     # 普通变量的值进元数据和 index.json,不放大段内容
MAX_VARIABLES = 50
_CONTEXT_LOCK = threading.Lock()


def credential_context_dir(project_id: str) -> Path:
    return (projects_dir() / project_id / "runtime-context" / "credentials").resolve()


def effective_credentials(store: Store, project_id: str) -> list[Credential]:
    """项目可见的环境(含待填写的),同名时项目的整份覆盖全局,按名字排序。"""
    merged = {item.name: item for item in store.list_credentials("")}
    if project_id:
        merged.update({item.name: item for item in store.list_credentials(project_id)})
    return [merged[name] for name in sorted(merged)]


def _normalize_value(value: str, *, label: str = "凭据值", plain: bool = False) -> str:
    """去掉粘贴时带上的首尾空白;多行值(如 PEM 私钥)写文件时再补回结尾换行。"""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是字符串")
    value = value.strip()
    if not value:
        raise ValueError(f"{label}不能为空")
    if plain and len(value.encode("utf-8")) > MAX_PLAIN_VALUE_BYTES:
        raise ValueError(f"{label}不能超过 4 KB;更长的内容请设为 secret")
    if len(value.encode("utf-8")) > MAX_VALUE_BYTES:
        raise ValueError(f"{label}不能超过 64 KB")
    return value


def _check_scope(store: Store, project_id: str) -> None:
    if project_id and store.get_project(project_id) is None:
        raise LookupError(f"项目不存在: {project_id}")


def _check_github_token_secret(environment: str, variable: str, secret: bool) -> None:
    # 这个变量是 GitHub 身份:平台拿它登录 gh、git 并写进 gh 配置,不能当明文配置存
    if (environment, variable) == (GITHUB_ENVIRONMENT, GITHUB_TOKEN_VARIABLE) and not secret:
        raise ValueError(
            f"{GITHUB_ENVIRONMENT} 环境的 {GITHUB_TOKEN_VARIABLE} 是 GitHub 身份,必须是 secret")


def _variable_specs(environment: str, variables) -> list[dict]:
    """校验一组变量声明,返回 [{name, secret, secret_explicit, value}];value 为 None 表示没给。"""
    if not isinstance(variables, list) or not variables:
        raise ValueError("环境至少要有一个变量")
    if len(variables) > MAX_VARIABLES:
        raise ValueError(f"一个环境最多 {MAX_VARIABLES} 个变量")
    specs: list[dict] = []
    for item in variables:
        if not isinstance(item, dict):
            raise ValueError("variables 的每一项是 {name, secret, value} 对象")
        name = str(item.get("name") or "").strip()
        secret_explicit = "secret" in item
        secret = item.get("secret", True)
        if not isinstance(secret, bool):
            raise ValueError(f"变量 {name} 的 secret 只能是 true 或 false")
        CredentialVariable(name=name, secret=secret)      # 借它校验变量名
        if any(spec["name"] == name for spec in specs):
            raise ValueError(f"变量 {name} 重复")
        value = item.get("value")
        if value is not None and not isinstance(value, str):
            raise ValueError(f"变量 {name} 的值必须是字符串")
        if value is not None and not value.strip():
            value = None
        if secret_explicit:
            _check_github_token_secret(environment, name, secret)
        specs.append({
            "name": name, "secret": secret, "secret_explicit": secret_explicit,
            "value": value,
        })
    return specs


def _redact_plain_value(store: Store, text: str, extra_pairs: list[tuple[str, str]]) -> str:
    """脱敏非 secret 字段(description、普通变量值):同时覆盖既有 secret 和本轮刚写入的 secret。"""
    if not text:
        return text
    cleaned = store.redact_credentials(text)
    return redact_text(cleaned, extra_pairs) if extra_pairs else cleaned


def save_environment(store: Store, *, project_id: str, name: str,
                     description: Optional[str] = None, variables: list,
                     create: bool = False,
                     actor: str = "human") -> tuple[Credential, bool]:
    """新建或更新环境,返回 (环境, 是否新建)。variables 是保存后的完整变量列表,
    不在其中的旧变量被删除;某个变量不带 value 表示保留原值。create=True 表示
    调用方以为自己在新建:同名环境已存在时抛 FileExistsError,不整份覆盖它。

    人保存的环境每个变量都要有值。secret 改成普通变量时必须重新填值:保留原值
    等于把保密值显示到页面上。"""
    _check_scope(store, project_id)
    name = str(name or "").strip()
    existing = store.get_credential(project_id, name)
    if existing is not None and create:
        raise FileExistsError(name)
    created = existing is None
    credential = existing or Credential(name=name, project_id=project_id)
    if description is not None:
        credential.description = str(description).strip()
    old_secrets = store.credential_secrets(project_id, name) if existing else {}
    saved: list[CredentialVariable] = []
    secrets: dict[str, str] = {}
    for spec in _variable_specs(name, variables):
        key, secret, value = spec["name"], spec["secret"], spec["value"]
        _check_github_token_secret(name, key, secret)
        old = credential.variable(key)
        if value is not None:
            value = _normalize_value(value, label=f"变量 {key} 的值", plain=not secret)
        else:
            kept = "" if old is None or not old.has_value else (
                old_secrets.get(key, "") if old.secret else old.value)
            if not kept:
                raise ValueError(f"请填写变量 {key} 的值")
            if old.secret and not secret:
                raise ValueError(f"变量 {key} 从 secret 改为普通变量时要重新填写值")
            value = _normalize_value(kept, label=f"变量 {key} 的值", plain=not secret)
        if secret:
            secrets[key] = value
            saved.append(CredentialVariable(name=key, secret=True, has_value=True,
                                            fingerprint=credential_fingerprint(value)))
        else:
            saved.append(CredentialVariable(name=key, secret=False, has_value=True,
                                            value=value))
    credential.variables = saved
    credential.has_value = True
    credential.requested_by = ""
    store.put_credential(credential, secrets)
    store.audit(actor, "credential_saved",
                detail=(f"scope={credential.scope} project={project_id} name={name} "
                        f"variables={len(saved)}"))
    refresh_credential_contexts(store, project_id)
    return credential, created


def upsert_environment(store: Store, *, project_id: str, name: str,
                       variables: list, description: Optional[str] = None,
                       actor: str) -> tuple[Credential, bool, list[str]]:
    """Agent 创建环境或按变量合并更新已有项目环境,返回 (环境, 是否新建, 本次写入的变量名)。

    与人用的 save_environment 不同:只更新本次传入的变量,不删除未提及的旧变量;
    每个传入的变量都必须带非空值(secret 与普通变量均可)。未显式指定 secret 时,
    已有变量沿用原 secret 标记(新建变量默认 True)。全局环境不会被改动:若项目
    尚无同名环境但存在同名全局环境,必须给出全局环境的全部变量才能在本项目创建
    整份覆盖,避免遗漏全局原有变量。"""
    _check_scope(store, project_id)
    name = str(name or "").strip()
    Credential(name=name, project_id=project_id)    # 先校验环境名
    specs = _variable_specs(name, variables)
    for spec in specs:
        if spec["value"] is None:
            raise ValueError(
                f"请填写变量 {spec['name']} 的值;需要由人填写的变量请使用 credential.request")
    existing = store.get_credential(project_id, name)
    inherited = store.get_credential("", name) if (project_id and existing is None) else None
    if inherited is not None:
        global_names = [item.name for item in inherited.variables]
        given_names = {spec["name"] for spec in specs}
        missing_global = [item for item in global_names if item not in given_names]
        if missing_global:
            raise ValueError(
                f"{name} 是全局环境(包含变量 {'、'.join(global_names)})。"
                "项目同名环境会整份覆盖全局环境,不能只更新部分变量;"
                f"请同时提供 {'、'.join(missing_global)} 以在本项目整份覆盖,"
                "或换一个环境名,或请人在全局设置里修改")
    created = existing is None
    credential = existing or Credential(name=name, project_id=project_id)
    secrets = store.credential_secrets(project_id, name) if existing else {}
    by_name = {item.name: idx for idx, item in enumerate(credential.variables)}
    merged = list(credential.variables)
    new_secret_items: list[tuple[str, str]] = []
    touched_plain_indices: list[int] = []
    updated_names: list[str] = []
    for spec in specs:
        key = spec["name"]
        idx = by_name.get(key)
        old = merged[idx] if idx is not None else None
        if spec["secret_explicit"]:
            secret = spec["secret"]
        elif old is not None:
            secret = old.secret
        elif inherited is not None and inherited.variable(key) is not None:
            secret = inherited.variable(key).secret
        else:
            secret = True
        _check_github_token_secret(name, key, secret)
        value = _normalize_value(spec["value"], label=f"变量 {key} 的值", plain=not secret)
        if secret:
            secrets[key] = value
            new_secret_items.append((f"{name}.{key}", value))
            entry = CredentialVariable(name=key, secret=True, has_value=True,
                                       fingerprint=credential_fingerprint(value))
        else:
            secrets.pop(key, None)
            entry = CredentialVariable(name=key, secret=False, has_value=True, value=value)
        if idx is not None:
            merged[idx] = entry
            target_idx = idx
        else:
            target_idx = len(merged)
            by_name[key] = target_idx
            merged.append(entry)
        if not secret:
            touched_plain_indices.append(target_idx)
        updated_names.append(key)
    if len(merged) > MAX_VARIABLES:
        raise ValueError(f"一个环境最多 {MAX_VARIABLES} 个变量")
    extra_pairs = redaction_pairs(new_secret_items)
    for target_idx in touched_plain_indices:
        merged[target_idx].value = _redact_plain_value(
            store, merged[target_idx].value, extra_pairs)
    if description is not None and str(description).strip():
        credential.description = _redact_plain_value(
            store, str(description).strip(), extra_pairs)
    elif created and inherited is not None and inherited.description:
        credential.description = inherited.description
    credential.variables = merged
    credential.has_value = all(item.has_value for item in credential.variables)
    if credential.has_value:
        credential.requested_by = ""
    store.put_credential(credential, secrets)
    store.audit(actor, "credential_saved",
                detail=(f"scope={credential.scope} project={project_id} name={name} "
                        f"updated={','.join(updated_names)}"))
    refresh_credential_contexts(store, project_id)
    return credential, created, updated_names


def request_environment(store: Store, *, project_id: str, name: str,
                        description: str, variables: list,
                        actor: str) -> tuple[Credential, bool]:
    """Agent 登记一个环境,或给本项目已有的环境补登记/补填待填变量,返回 (环境, 是否新登记)。

    已知值的变量(普通变量或 secret 均可)可以直接带 value 立即生效,未知的留给人填;
    已有且已可用变量的值和是否 secret 都不动(更新已有变量请用 upsert_environment)。
    要的变量都已有值时抛 FileExistsError。继承来的全局环境不能由项目补变量(项目同名
    环境会整份盖住全局那份),抛 ValueError 让 Agent 换名字或请人处理。"""
    _check_scope(store, project_id)
    name = str(name or "").strip()
    Credential(name=name, project_id=project_id)    # 先校验环境名
    specs = _variable_specs(name, variables)
    current = next((item for item in effective_credentials(store, project_id)
                    if item.name == name), None)
    missing = [spec["name"] for spec in specs
               if current is None or not getattr(current.variable(spec["name"]),
                                                 "has_value", False)]
    if current is not None and not missing:
        raise FileExistsError(name)
    if current is not None and current.project_id != project_id:
        raise ValueError(
            f"{name} 是全局环境,其中没有变量 {'、'.join(missing)};"
            "请换一个环境名,或请人在全局设置里补上")
    created = current is None
    credential = current or Credential(name=name, project_id=project_id)
    secrets = store.credential_secrets(project_id, name) if not created else {}
    by_name = {item.name: idx for idx, item in enumerate(credential.variables)}
    merged = list(credential.variables)
    new_secret_items: list[tuple[str, str]] = []
    touched_plain_indices: list[int] = []
    for spec in specs:
        key = spec["name"]
        idx = by_name.get(key)
        existing_var = merged[idx] if idx is not None else None
        if existing_var is not None:
            # 已有且已可用的变量不动;仅对仍待填写的变量允许补填已知值
            if existing_var.has_value or spec["value"] is None:
                continue
            secret = spec["secret"] if spec["secret_explicit"] else existing_var.secret
            _check_github_token_secret(name, key, secret)
            value = _normalize_value(spec["value"], label=f"变量 {key} 的值", plain=not secret)
            if secret:
                secrets[key] = value
                new_secret_items.append((f"{name}.{key}", value))
                merged[idx] = CredentialVariable(
                    name=key, secret=True, has_value=True,
                    fingerprint=credential_fingerprint(value))
            else:
                secrets.pop(key, None)
                merged[idx] = CredentialVariable(
                    name=key, secret=False, has_value=True, value=value)
                touched_plain_indices.append(idx)
            continue
        secret = spec["secret"]
        _check_github_token_secret(name, key, secret)
        value = spec["value"]
        if value is not None:
            value = _normalize_value(value, label=f"变量 {key} 的值", plain=not secret)
            if secret:
                secrets[key] = value
                new_secret_items.append((f"{name}.{key}", value))
                entry = CredentialVariable(name=key, secret=True, has_value=True,
                                           fingerprint=credential_fingerprint(value))
            else:
                entry = CredentialVariable(name=key, secret=False, has_value=True, value=value)
        else:
            entry = CredentialVariable(name=key, secret=secret, has_value=False)
        target_idx = len(merged)
        by_name[key] = target_idx
        merged.append(entry)
        if not secret and value is not None:
            touched_plain_indices.append(target_idx)
    if len(merged) > MAX_VARIABLES:
        raise ValueError(f"一个环境最多 {MAX_VARIABLES} 个变量")
    extra_pairs = redaction_pairs(new_secret_items)
    for target_idx in touched_plain_indices:
        merged[target_idx].value = _redact_plain_value(
            store, merged[target_idx].value, extra_pairs)
    # 已有环境的用途说明可能是人写的,补登记变量时不覆盖
    if description and not credential.description:
        credential.description = _redact_plain_value(
            store, str(description).strip(), extra_pairs)
    credential.variables = merged
    credential.has_value = all(item.has_value for item in credential.variables)
    if credential.has_value:
        credential.requested_by = ""
    else:
        credential.requested_by = actor
    store.put_credential(credential, secrets)
    store.audit(actor, "credential_requested",
                detail=(f"project={project_id} name={name} new={created} "
                        f"missing={','.join(missing)}"))
    # Agent 带来的已知值(普通变量或 secret)已经可用,连同"哪些变量还缺"一起写进凭据目录
    refresh_credential_contexts(store, project_id)
    return credential, created


def delete_credential(store: Store, *, project_id: str, name: str,
                      actor: str = "human") -> Credential:
    credential = store.get_credential(project_id, name)
    if credential is None:
        raise LookupError(f"环境不存在: {name}")
    store.delete_credential(credential.id)
    store.audit(actor, "credential_deleted",
                detail=f"scope={credential.scope} project={project_id} name={name}")
    refresh_credential_contexts(store, project_id)
    return credential


def refresh_credential_contexts(store: Store, project_id: str) -> None:
    """全局环境变化影响所有项目,项目环境只影响本项目。"""
    targets = [project_id] if project_id else [item.id for item in store.list_projects()]
    for target in targets:
        write_credential_context(store, target)


def _file_content(value: str) -> str:
    # 单行 token 不带换行,方便 --password-file 一类按原样读取的工具;
    # 多行值(PEM 私钥等)保留结尾换行,ssh 等工具缺了它会拒绝加载
    return value + "\n" if "\n" in value else value


def write_private_file(path: Path, content: str) -> None:
    """原子写入 0600 文件(mkstemp 建的临时文件本就是 0600);内容未变不重写。"""
    try:
        if path.read_text(encoding="utf-8") == content:
            path.chmod(0o600)
            return
    except (FileNotFoundError, UnicodeError):
        pass
    temporary: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
            handle.write(content)
            temporary = Path(handle.name)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_credential_context(store: Store, project_id: str) -> Path:
    """按项目当前可用的环境重写凭据目录:每个环境一个子目录,每个有值的变量一个
    文件,外加索引。索引不含保密值,普通变量的值直接写在里面。"""
    directory = credential_context_dir(project_id)
    with _CONTEXT_LOCK:
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o700)
        groups: dict[str, dict[str, str]] = {}        # 环境 -> {变量 -> 值}
        index = []
        for credential in effective_credentials(store, project_id):
            secrets = store.credential_secrets(credential.project_id, credential.name)
            values: dict[str, str] = {}
            listed = []
            for variable in credential.variables:
                value = (secrets.get(variable.name, "") if variable.secret
                         else variable.value) if variable.has_value else ""
                item = {"name": variable.name, "secret": variable.secret,
                        "available": bool(value)}
                if value:
                    values[variable.name] = value
                    if not variable.secret:
                        item["value"] = value
                listed.append(item)
            if not values:
                continue
            groups[credential.name] = values
            index.append({"name": credential.name, "description": credential.description,
                          "scope": credential.scope, "variables": listed})
        for entry in directory.iterdir():
            is_directory = entry.is_dir() and not entry.is_symlink()
            if entry.name == INDEX_FILE or (entry.name in groups and is_directory):
                continue
            # 不再存在的环境,以及旧版单值凭据留下的同名文件
            if is_directory:
                shutil.rmtree(entry)
            else:
                entry.unlink()
        for name, values in groups.items():
            group = directory / name
            group.mkdir(exist_ok=True)
            group.chmod(0o700)
            for entry in group.iterdir():
                if entry.name in values and entry.is_file() and not entry.is_symlink():
                    continue
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
            for variable, value in values.items():
                write_private_file(group / variable, _file_content(value))
        write_private_file(
            directory / INDEX_FILE,
            json.dumps({"credentials": index}, ensure_ascii=False, indent=2) + "\n")
        # GITHUB 环境的 TOKEN 同时是项目的 GitHub 身份:gh 配置与凭据文件在同一把锁里
        # 一起更新
        sync_github_cli_config(
            project_id, groups.get(GITHUB_ENVIRONMENT, {}).get(GITHUB_TOKEN_VARIABLE, ""),
            write_private_file)
    return directory


def remove_credential_context(project_id: str) -> None:
    """项目删除后清掉它的凭据目录(其中也有继承来的全局环境的文件)。"""
    with _CONTEXT_LOCK:
        shutil.rmtree(credential_context_dir(project_id), ignore_errors=True)
        remove_github_cli_config(project_id)
