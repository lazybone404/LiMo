"""清单快速入库：跳过探测、直接建 pending 文档，并按 URL 去重。

判据：
1. 一次请求入库成功，文档的 `transcribeState` 是 `pending`，标题来自清单；
2. 第二次同 URL 返回 `duplicate_url` 且指向同一个 id；
3. 非法链接只影响那一条，不拖累整批。
"""
import shutil
import tempfile

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from app.core.dependencies import get_store
from app.core.errors import AppError, http_status
from app.routers import sources
from app.storage.store import Store


def _client() -> tuple[TestClient, Store, str]:
    d = tempfile.mkdtemp(prefix="limo_quick_import_")
    store = Store(d)
    app = FastAPI()
    app.include_router(sources.router, prefix="/api")
    app.dependency_overrides[get_store] = lambda: store
    app.state.store = store

    @app.exception_handler(AppError)
    async def _err(request, exc: AppError):
        return JSONResponse(status_code=http_status(exc), content=exc.to_dict())

    return TestClient(app), store, d


def _url(bv: str) -> str:
    return f"https://www.bilibili.com/video/{bv}"


def test_quick_import_creates_pending_and_dedups():
    client, store, d = _client()
    try:
        r = client.post("/api/sources/import", json={"items": [
            {"url": _url("BV1aa"), "title": "第一篇", "duration": 125},
            {"url": _url("BV1bb"), "title": "第二篇", "duration": 60},
        ]})
        assert r.status_code == 200
        data = r.json()
        assert data["done"] == 2
        entry = store.find_by_url(_url("BV1aa"))
        assert entry is not None
        assert entry["title"] == "第一篇"
        assert entry["transcribeState"] == "pending"

        again = client.post("/api/sources/import", json={"items": [
            {"url": _url("BV1aa"), "title": "第一篇"},
        ]}).json()
        assert again["done"] == 0
        assert again["duplicate"] == 1
        assert again["results"][0]["id"] == entry["id"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_invalid_url_only_fails_that_item():
    client, store, d = _client()
    try:
        data = client.post("/api/sources/import", json={"items": [
            {"url": "不是链接", "title": "坏的"},
            {"url": _url("BV1cc"), "title": "好的"},
        ]}).json()
        assert data["failed"] == 1
        assert data["done"] == 1
        assert store.find_by_url(_url("BV1cc")) is not None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_quick_import_keeps_remote_cover_without_download():
    client, store, d = _client()
    try:
        data = client.post("/api/sources/import", json={"items": [
            {"url": _url("BV1cover"), "title": "带封面", "cover": "https://i0.hdslb.com/bfs/a.jpg"},
        ]}).json()
        assert data["done"] == 1
        entry = store.find_by_url(_url("BV1cover"))
        # 只存远程 URL；前端 img 用 no-referrer 加载，快速入库不下载图片
        assert entry["coverUrl"] == "https://i0.hdslb.com/bfs/a.jpg"
    finally:
        shutil.rmtree(d, ignore_errors=True)
