"""凭据端点:全局环境与项目环境的维护,只由人在设置页或对话区操作。

凭据以环境为单位:一个环境是一组变量,每个变量各自标记是否 secret。列表与保存响应
不返回 secret 值(只返回末 4 位指纹),网页按需查看 secret 时经专用的 /secrets 端点
读取(带 Cache-Control: no-store 与审计);普通变量的值不保密,随列表返回。项目列表
同时带上继承来的全局环境,并标出被项目同名覆盖的。
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from ..collab.credentials import delete_credential, save_environment
from ..core.models import Credential
from .context import ApiContext
from .schemas import CredentialInput


def credential_data(credential: Credential, **extra) -> dict:
    return {**credential.to_dict(), "id": credential.id, "scope": credential.scope, **extra}


def register(app: FastAPI, ctx: ApiContext) -> None:
    store = ctx.store

    def _save(project_id: str, body: CredentialInput) -> dict:
        try:
            credential, created = save_environment(
                store, project_id=project_id, name=body.name,
                description=body.description,
                variables=[item.model_dump() for item in body.variables],
                create=body.create)
        except FileExistsError as exc:
            raise HTTPException(
                409, f"环境 {body.name} 已存在,请在列表里编辑它,或换一个名字") from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return credential_data(credential, created=created)

    def _delete(project_id: str, name: str) -> dict:
        try:
            delete_credential(store, project_id=project_id, name=name)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"deleted": True}

    def _must_project(project_id: str) -> None:
        if store.get_project(project_id) is None:
            raise HTTPException(404, "项目不存在")

    def _reveal_secrets(project_id: str, name: str) -> JSONResponse:
        credential = store.get_credential(project_id, name)
        if credential is None:
            raise HTTPException(404, f"环境不存在: {name}")
        raw = store.credential_secrets(project_id, name)
        secrets = {
            var.name: raw[var.name]
            for var in credential.variables
            if var.secret and var.has_value and var.name in raw
        }
        store.audit(
            "human", "credential_secrets_viewed",
            detail=(f"scope={credential.scope} project={project_id} "
                    f"name={credential.name}"))
        return JSONResponse(
            {"name": credential.name, "scope": credential.scope, "secrets": secrets},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/credentials")
    def list_global():
        return {"credentials": [credential_data(item)
                                for item in store.list_credentials("")]}

    @app.get("/api/credentials/{name}/secrets")
    def global_secrets(name: str):
        return _reveal_secrets("", name)

    @app.post("/api/credentials")
    def save_global(body: CredentialInput):
        return _save("", body)

    @app.delete("/api/credentials/{name}")
    def delete_global(name: str):
        return _delete("", name)

    @app.get("/api/projects/{project_id}/credentials")
    def list_project(project_id: str):
        _must_project(project_id)
        own = store.list_credentials(project_id)
        overridden = {item.name for item in own}
        return {
            "credentials": [credential_data(item) for item in own],
            # 继承的全局环境:overridden = 本项目有同名环境,Agent 读到的是项目那个
            "inherited": [credential_data(item, overridden=item.name in overridden)
                          for item in store.list_credentials("")],
        }

    @app.get("/api/projects/{project_id}/credentials/{name}/secrets")
    def project_secrets(project_id: str, name: str):
        _must_project(project_id)
        return _reveal_secrets(project_id, name)

    @app.post("/api/projects/{project_id}/credentials")
    def save_project(project_id: str, body: CredentialInput):
        _must_project(project_id)
        return _save(project_id, body)

    @app.delete("/api/projects/{project_id}/credentials/{name}")
    def delete_project(project_id: str, name: str):
        _must_project(project_id)
        return _delete(project_id, name)
