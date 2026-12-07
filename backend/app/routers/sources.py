"""清单来源 —— 插件列表、抓取（SSE）与已存清单的读写。

来源插件契约见 `engines/plugin_loader.py::SourcePlugin`；落盘见
`services/source_lists.py`。本文件只做三件事：把插件事件转成 SSE、给每条 item
补「已导入」、把清单存下来。

⚠️ **抓取不在事件循环里跑**：插件是子进程 + 阻塞读，必须 `asyncio.to_thread`。
事件通过 `call_soon_threadsafe` 回送到 asyncio.Queue，与 `ingest_stream` 同款。

⚠️ **取消的落点只有 `stop_event`**：生成器 `finally` 置位 → 适配器的监视线程写
cancel_file → 宽限 3 秒 → kill。不要在这里 `await task` —— 线程里的阻塞读不会
因为 asyncio 任务取消而结束，等它等于挂住请求。
"""
from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import threading
import time
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core import logging as log
from app.core.dependencies import get_store
from app.core.errors import AppError
from app.core.types import AdapterOutput, InputType, PipelineInput, RawMetadata
from app.engines.plugin_loader import SOURCE_REGISTRY, enumerate_sources
from app.services import source_lists

router = APIRouter(tags=["sources"])

MAX_INPUT_CHARS = 4000
MAX_LIMIT = 10000
WRITE_EVERY_ITEMS = 50
#: 一次快速入库最多多少条。清单一次导几百条很常见；500 条在本机落库是秒级。
MAX_IMPORT_ITEMS = 500


class SourceListRequest(BaseModel):
    input: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)
    limit: int = 0
    resume: Optional[dict[str, Any]] = None
    refresh: bool = False


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _enrich(store, event: dict) -> dict:
    """给 item 补 `imported`。判据只有 `store.find_by_url` 一处，前端不自建 URL 索引。"""
    if event.get("type") != "item":
        return event
    url = str(event.get("url") or "")
    return {**event, "imported": bool(store.find_by_url(url)) if url else False}


@router.get("/sources")
async def list_sources() -> dict:
    """已加载的来源插件（与 capabilities 的 `sourcePlugins` 同一份数据）。"""
    return {"sources": enumerate_sources()}


@router.get("/sources/lists")
async def list_saved(store=Depends(get_store)) -> dict:
    """最近清单：只返回元信息，不加载 items。"""
    return {"lists": source_lists.list_summaries(store.root)}


@router.get("/sources/lists/{list_id}")
async def open_saved(list_id: str, store=Depends(get_store)) -> dict:
    data = source_lists.read(store.root, list_id)
    if data is None:
        raise AppError("SOURCE_LIST_NOT_FOUND", "清单不存在或已被清理", status_code=404)
    items = [
        {**it, "imported": bool(store.find_by_url(str(it.get("url") or "")))}
        for it in (data.get("items") or []) if isinstance(it, dict)
    ]
    saved_at = str(data.get("savedAt") or "")
    return {
        "id": list_id,
        "source": data.get("source") or "",
        "input": data.get("input") or "",
        "meta": data.get("meta") or {},
        "cursor": data.get("cursor") or "",
        "savedAt": saved_at,
        "complete": bool(data.get("complete")),
        "stale": source_lists.is_stale(saved_at),
        "items": items,
    }


@router.delete("/sources/lists/{list_id}")
async def delete_saved(list_id: str, store=Depends(get_store)) -> dict:
    if not source_lists.delete(store.root, list_id):
        raise AppError("SOURCE_LIST_NOT_FOUND", "清单不存在或已被清理", status_code=404)
    return {"status": "ok"}


class SourceImportItem(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    title: str = ""
    duration: int = 0
    #: 平台封面 URL。**只存远程地址，不下载** —— 前端 `<img>` 带 no-referrer 直接加载，
    #: 快速入库的速度不被几百张图片拖垮。
    cover: str = ""


class SourceImportRequest(BaseModel):
    items: list[SourceImportItem] = Field(default_factory=list, max_length=MAX_IMPORT_ITEMS)


@router.post("/sources/import")
async def import_source_items(
    request: Request, req: SourceImportRequest, store=Depends(get_store),
) -> dict:
    """清单快速入库：只用清单里的 url/title/duration 建「待转录」占位文档。

    为什么另开一条路：普通 `/ingest` 每篇要用 yt-dlp 拉一次视频页元数据（2–5 秒）
    再下载封面，一条一条跑时 20 篇要一分多钟；而清单里已经带了标题与时长。
    这里跳过探测与封面，只做「URL 去重 → 写占位正文 → 落库 → 写全文索引」。

    ⚠️ 复用 `_persist_ingest_result` 而不是另写一份写盘逻辑：占位正文、
    `transcribeState=pending`、索引闸门（`status == "done"`）都在那里。
    只传 `cover_url=""`，所以没有封面下载这一步。
    """
    from app.routers.ingest import (
        _index_if_persisted, _pending_placeholder, _persist_ingest_result,
    )

    if len(req.items) > MAX_IMPORT_ITEMS:
        raise AppError(
            "SOURCE_IMPORT_TOO_MANY",
            f"一次最多快速入库 {MAX_IMPORT_ITEMS} 条",
            recoverable=True,
        )

    media_dir = tempfile.mkdtemp(prefix="limo_quick_")
    results: list[dict] = []
    try:
        for item in req.items:
            url = item.url.strip()
            if not (url.startswith("http://") or url.startswith("https://")):
                results.append({"status": "error", "id": "", "title": item.title,
                                "message": "不是链接"})
                continue
            existing = store.find_by_url(url)
            if existing:
                results.append({
                    "status": "duplicate_url", "id": existing["id"],
                    "title": existing.get("title", ""),
                    "message": f"已导入过《{existing.get('title', '')}》",
                })
                continue

            tx_id = f"tr_{uuid.uuid4().hex[:12]}"
            output = AdapterOutput(
                raw_text=_pending_placeholder(tx_id),
                metadata=RawMetadata(
                    source_title=(item.title or url)[:200],
                    duration=max(0, int(item.duration or 0)),
                    cover_url=item.cover[:2048],
                ),
                engine="pending",
            )
            inp = PipelineInput(type=InputType.URL, url=url)
            try:
                result = await _persist_ingest_result(
                    store, output, "video", inp, media_dir, tx_id=tx_id,
                    persist_cover=False,
                )
                _index_if_persisted(request, result)
                results.append(result)
            except Exception as e:  # noqa: BLE001 —— 单条失败不拖累整批
                log.warning("清单快速入库单条失败", url=url[:200], err=str(e)[:200])
                results.append({"status": "error", "id": "", "title": item.title,
                                "message": str(e)[:200]})
    finally:
        shutil.rmtree(media_dir, ignore_errors=True)

    done = sum(1 for r in results if r.get("status") == "done")
    duplicate = sum(1 for r in results if str(r.get("status", "")).startswith("duplicate"))
    return {"results": results, "done": done, "duplicate": duplicate,
            "failed": len(results) - done - duplicate}


@router.post("/sources/{name}/list")
async def stream_source_list(
    name: str, req: SourceListRequest, store=Depends(get_store),
):
    adapter = SOURCE_REGISTRY.get(name)
    if adapter is None:
        raise AppError(
            "SOURCE_NOT_FOUND",
            f"来源插件未加载：{name}（检查是否已安装、启用并重启后端）",
            status_code=404,
        )

    input_text = req.input.strip()
    if not input_text:
        raise AppError("SOURCE_INPUT_EMPTY", "请输入链接、UID 或文本", recoverable=True)

    limit = min(max(int(req.limit or 0), 0), MAX_LIMIT)
    list_id = source_lists.make_id(name, input_text)
    cached = None if req.refresh else source_lists.read(store.root, list_id)

    # 只有 `complete` 的清单才回放。**不完整但已有条目的缓存必须续跑**：
    # 用户中途停止 / 插件报错后，下一次点「抓取」若回放这份截断清单，前端收到
    # done 会标成「已完成」，游标之后的条目永远看不到，而「最近清单」那边还写着
    # 「未完成」—— 两处状态打架，且没有任何报错。
    if cached is not None and not req.resume and cached.get("complete"):
        return StreamingResponse(
            _replay_cache(store, cached),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # 不完整缓存自动从它的 cursor 续跑；`_stream_plugin` 在 `resume and cached` 时
    # 会把已取条目接回来再追加，不会用「游标之后的部分」覆盖掉前半段。
    auto_resume = req.resume
    if cached is not None and not auto_resume and cached.get("items"):
        auto_resume = {"cursor": str(cached.get("cursor") or "")}

    return StreamingResponse(
        _stream_plugin(store, name, adapter, list_id, input_text, limit, auto_resume, cached,
                       emit_cached=bool(auto_resume and not req.resume)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _replay_cache(store, data: dict):
    """已存清单按 SSE 回放 —— 前端只有一套解析路径，不为缓存另开 JSON 分支。"""
    meta = data.get("meta") or {}
    yield _sse({"type": "meta", "cached": True, **meta})
    for item in data.get("items") or []:
        if isinstance(item, dict):
            yield _sse(_enrich(store, {"type": "item", **item}))
    items = data.get("items") or []
    yield _sse({
        "type": "progress", "fetched": len(items), "total": len(items),
        "cursor": data.get("cursor") or "", "cached": True,
    })
    yield _sse({"type": "done", "cached": True})


async def _stream_plugin(
    store, source: str, adapter, list_id: str,
    input_text: str, limit: int, resume: Optional[dict], cached: Optional[dict],
    *, emit_cached: bool = False,
):
    queue: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()
    loop = asyncio.get_running_loop()

    saved_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    meta: dict[str, Any] = {}
    cursor = str((resume or {}).get("cursor") or "")
    items: list[dict] = []
    seen: set[str] = set()

    # 续跑：把已存条目接回来再追加。插件只返回「游标之后」的部分，若从空列表开始
    # 写盘，前一次抓到的条目会被整份覆盖 —— 用户看到的清单突然变短，且没有任何报错。
    if resume and cached:
        items = [it for it in (cached.get("items") or []) if isinstance(it, dict)]
        seen = {str(it.get("url") or "") for it in items if it.get("url")}
        meta = dict(cached.get("meta") or {})
        cursor = str(cached.get("cursor") or cursor)
        saved_at = str(cached.get("savedAt") or saved_at)

    # 续跑先把**已取到的条目回放一遍**：用户主动续跑时前端可能已用本地列表做种子，
    # 但「不完整缓存自动续跑」是后端自己发起的，前端没有种子 —— 不回放会只看到
    # 游标之后的新条目，前半段凭空消失（而落盘里其实还在）。前端按 URL 去重，
    # 主动续跑路径重复发也不会出双份。
    if emit_cached and resume and cached:
        for it in items:
            yield _sse(_enrich(store, {"type": "item", **it}))

    last_write_count = 0
    terminal = False

    def snapshot(complete: bool) -> dict:
        return {
            "savedAt": saved_at,
            "complete": complete,
            "source": source,
            "input": input_text,
            "meta": meta,
            "cursor": cursor,
            "items": items,
        }

    def write(complete: bool) -> None:
        nonlocal last_write_count
        try:
            source_lists.write(store.root, list_id, snapshot(complete))
            last_write_count = len(items)
        except OSError as e:
            # 清单存不下来不该中断抓取：用户还在看着逐条出现的列表
            log.warning("清单落盘失败（继续抓取）", list_id=list_id, err=str(e)[:200])

    def emit(evt: Optional[dict]) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, evt)
        except RuntimeError:  # 事件循环已关闭（进程收尾）
            pass

    def run_plugin() -> None:
        try:
            for evt in adapter.stream(
                input_text, limit=limit, resume=resume, stop_event=stop,
            ):
                emit(evt)
        except Exception as e:  # noqa: BLE001 —— 插件是第三方代码
            log.warning("来源插件抓取失败", source=source, err=str(e)[:300])
            emit({"type": "error", "code": "failed", "message": str(e)[:400] or "插件执行失败"})
        finally:
            emit(None)

    asyncio.create_task(asyncio.to_thread(run_plugin))

    try:
        while True:
            evt = await queue.get()
            if evt is None:
                break
            kind = evt.get("type")

            if kind == "meta":
                meta = {k: evt[k] for k in ("title", "folder") if evt.get(k)}
            elif kind == "item":
                item = evt
                url = str(item.get("url") or "")
                # 续跑时插件可能重发上一页的边界条目；同一个 URL 只留一条
                if url and url in seen:
                    continue
                if url:
                    seen.add(url)
                items.append({k: item[k] for k in ("url", "title", "extra") if k in item})
                if len(items) - last_write_count >= WRITE_EVERY_ITEMS:
                    write(complete=False)
                yield _sse(_enrich(store, item))
                continue
            elif kind == "progress":
                cursor = str(evt.get("cursor") or cursor)
                write(complete=False)
            elif kind in ("done", "error"):
                terminal = True
                write(complete=(kind == "done"))

            yield _sse(evt)
            if terminal:
                break
    finally:
        # 客户端断开 / 用户停止：只在**正常结束**时保留 complete=true
        stop.set()
        if not terminal:
            write(complete=False)
        log.info("清单抓取结束", source=source, items=len(items), complete=terminal)
