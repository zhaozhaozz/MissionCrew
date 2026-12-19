"""频道附件端点:输入框上传或粘贴的文件存进项目文档库并回传文档路径。

上传走原始字节流(与文档库上传同一模式,不引入 multipart 依赖);文件经
collab.documents.save_chat_upload 落到文档库 ``upload/<YYYY-MM>/``,每个附件是一个
文档版本。消息里写文档资源链接:角色按文档库内路径读取,人点开即文档页预览。
早期版本把附件存在 collab.workspace.channel_uploads_dir,回读端点保留给这些旧消息。
"""
from __future__ import annotations

import mimetypes
from pathlib import PurePosixPath
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request

from ..collab.documents import document_resource_url, save_chat_upload
from ..collab.workspace import channel_uploads_dir
from .context import ApiContext, etag_bytes_response

MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
# 以“文档”身份内联打开会执行脚本的类型,交给 CSP sandbox 隔离(同文档库口径)
_SANDBOXED_INLINE_TYPES = {"text/html", "application/xhtml+xml", "image/svg+xml"}


def register(app: FastAPI, ctx: ApiContext) -> None:
    store = ctx.store

    def must_channel(channel_id: str):
        channel = store.get_channel(channel_id)
        if channel is None:
            raise HTTPException(404, f"频道不存在: {channel_id}")
        return channel

    @app.post("/api/chat/{channel_id}/uploads")
    async def upload_attachment(channel_id: str, request: Request,
                                filename: str = ""):
        """接收单个文件原始字节;多文件由前端逐个调用。"""
        channel = must_channel(channel_id)
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > MAX_ATTACHMENT_BYTES:
                    raise HTTPException(413, "单个附件不能超过 50 MB")
            except ValueError:
                raise HTTPException(400, "Content-Length 不合法")
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_ATTACHMENT_BYTES:
                raise HTTPException(413, "单个附件不能超过 50 MB")
            content.extend(chunk)
        if not content:
            raise HTTPException(400, "附件内容为空")
        if not channel.project_id:
            raise HTTPException(400, "频道不属于任何项目，无法保存附件")
        try:
            path = save_chat_upload(channel.project_id, filename, bytes(content))
        except (ValueError, FileExistsError) as exc:
            raise HTTPException(400, str(exc)) from exc
        name = PurePosixPath(path).name
        media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        store.audit("human", "chat_attachment_uploaded",
                    detail=f"channel={channel.id} path={path} size={len(content)}")
        project = quote(channel.project_id, safe="")
        return {"name": name, "path": path, "size": len(content),
                "is_image": media_type.startswith("image/"),
                # url 供消息内图片预览;resource_url 是消息里给人点开、给角色定位的文档链接
                "url": f"/api/projects/{project}/documents/download/{quote(path)}?inline=true",
                "resource_url": document_resource_url(channel.project_id, path)}

    @app.get("/api/chat/{channel_id}/uploads/{name}")
    def download_attachment(channel_id: str, name: str, request: Request):
        """回读早期版本存在频道目录里的附件,供历史消息的图片预览与人工下载。"""
        channel = must_channel(channel_id)
        directory = channel_uploads_dir(channel.project_id or "", channel.id)
        target = (directory / name).resolve()
        if target.parent != directory or not target.is_file():
            raise HTTPException(404, "附件不存在")
        media_type = (mimetypes.guess_type(target.name)[0]
                      or "application/octet-stream")
        headers = {
            "Content-Disposition": (
                f"inline; filename*=UTF-8''{quote(target.name, safe='')}"),
            "X-Content-Type-Options": "nosniff",
        }
        if media_type in _SANDBOXED_INLINE_TYPES:
            headers["Content-Security-Policy"] = (
                "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox")
        return etag_bytes_response(request, target.read_bytes(), media_type, headers)
