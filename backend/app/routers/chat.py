"""
对话路由 — POST /api/chat + GET /api/chat/stream

架构参照 Pi：System Prompt 分层 → ToolRegistry 动态注册 → SessionManager 会话管理
AgentRunner 核心循环不动，前端 API 完全兼容。
"""

import json
import asyncio
import sqlite3
import uuid

from fastapi import APIRouter, Request, Query, Depends
from app.core.dependencies import (
    get_config,
    get_query_service,
    get_store,
    get_rerank_searcher,
    get_vector_searcher,
)

from app.core.disconnect import disconnect_watcher
from app.agent.web_mode import resolve_web_mode
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.llm import LLMService, AgentRunner
from app.core.errors import AppError
from app.core.origin import ensure_trusted_request
from app.core import logging as log
from app.core.chat_context import compute_budget, build_doc_context, trim_history
from app.core.provider_defaults import provider_requires_api_key
from app.core.token import estimate_tokens
from app.core.pricing import prices_for, usage_record
from app.storage import chat_usage
from app.agent.tools import search_web, fetch_url
from app.agent.tool_registry import ToolRegistry, ToolDef
from app.agent.session import SessionManager
from app.agent.compress import should_compress, compress_history
from app.agent.followup import followup_payload, generate_followups, should_attempt
from app.agent.prompts import loader as prompt_loader
from app.core.artifact_blocks import parse_blocks
from app.services.search_fuse import fused_search
from app.services.markdown_sections import find_section, outline
from app.services.query_rewrite import rewrite_queries

router = APIRouter()


@router.get("/chat/usage")
def get_chat_usage(days: int = Query(7, ge=1, le=30), store=Depends(get_store)):
    return chat_usage.summary(store.root, days)


class ChatRequest(BaseModel):
    question: str
    doc_ids: list[str] = []
    history: list[dict] = []
    mode: str = "single"
    model_id: int | None = None
    answer_mode: str = "strict"


_ANSWER_MODES = ("strict", "open", "free")

# ⚠️ **同一份枚举的第二处落点就在 `agent/prompts/__init__.py` 的 `scopes` 字典里**
# （那边决定加载哪份 `scope_*.md`）。两处必须同键集：只加一边的失效形态是
# 「模板写了但请求 400」或「请求通了、加载到的是 `None`→ValueError」，两种都不在
# 正常路径上出现，直到用户真的选那一档。反向 import（prompts → routers）会成环，
# 故在这里做模块级体检 —— 键集分叉时**导入即炸**，比留到运行时好。


def _check_scope_keys() -> None:
    """`_ANSWER_MODES` 与 prompt 层的 `scopes` 键集必须相等（对照见 test_chat_answer_mode.py）。"""
    if set(_ANSWER_MODES) != set(prompt_loader.scopes):
        raise RuntimeError(
            f"answer_mode 枚举与 prompt 层分叉：{sorted(_ANSWER_MODES)} != "
            f"{sorted(prompt_loader.scopes)} —— 改档位时两处必须一起改")


_check_scope_keys()   # 导入即体检（见上一条注释）


def _answer_mode(value: str) -> str:
    """校验「回答依据」开关的取值 —— 入口严、读回宽。

    ⚠️ **非法值不静默退化成 `strict`**：那会让「用户开了发散，产物上却看不出任何
    区别」（严格模式的回答与发散模式在前几轮可能长得一样），是**零报错**的失效。
    判据同 `normalize_reader_intent`：请求入口对非法值报错，读历史时才对 `None`/
    未知值回退默认。三档只有三个合法值，显式报错不增加任何前端负担。
    """
    if value not in _ANSWER_MODES:
        raise AppError(
            "CHAT_BAD_ANSWER_MODE",
            f"answer_mode 只接受 {' 或 '.join(_ANSWER_MODES)}",
            recoverable=False,
        )
    return value


# ── Tool 工厂函数 ──

#: `search_docs` 一次交给模型几条。**不是可调的性能旋钮**：模型每一轮都会读到全部
#: 结果，条数涨上去是拿上下文换边际收益，而 5 条已经够它判断「该用哪篇」。
#: ⚠️ 请求时传 `+1` 条，多出来的那条**只用来判 `hasMore`**（本身不进结果）。
SEARCH_DOCS_LIMIT = 5


def _title_search(store: object, query: str) -> list[dict]:
    """降级路径 —— 改造前的行为原样保留（`list_transcripts` 的**标题子串过滤**）。

    ⚠️ **它不检索**，只是「有总比没有好」。降级时模型会同时拿到 `degraded` 标记，
    所以它不会被误导成「库里确实没有」（那正是改造前那种静默的失效形态）。
    """
    results = store.list_transcripts({"query": query})
    return [{"id": r["id"], "title": r["title"], "snippet": ""} for r in results]


def _rewrite_enabled(config: object) -> bool:
    """对话侧查询改写开关（`config["search"]["rewrite_queries"]`，**默认关**）。

    抽成函数是因为两个端点都要读它。在端点里各写一次 `.get(...)` 的失效形态是
    「键名换了，另一处还在读旧的」—— 零报错，只是那个入口的改写静默失效。
    """
    return bool((config.get("search") or {}).get("rewrite_queries", False))


def _make_search_docs(store: object, svc: object = None, searcher: object = None, *,
                      llm: object = None, rewrite: bool = False,
                      cancel_event: object = None, reranker: object = None):
    """`search_docs` 工具 —— 与 `GET /api/search` 走**同一份**融合检索（2026-10-29）。

    ⚠️ **改造前它根本不走检索**：`store.list_transcripts({"query": q})` 是标题子串
    过滤，正文里逐字存在的词只要标题没有就搜不到。而界面上那个搜索框走的是
    FTS5 ∪ 向量 —— 于是「AI 说库里没有，可我用搜索框自己搜得到」，两边都不报错。
    `tests/test_chat_search_docs.py` 钉住接线（`fused_search` 必须被调用）。

    ⚠️ **降级而不是抛错**：工具里抛的异常会被 `agent.py` 的 `except` 变成
    `{"error": ...}` 喂给模型 —— 索引坏一次，对话从此一篇文档都搜不到。标题过滤
    虽弱，仍好过零结果；但**必须标 `degraded`**，否则模型会把「没搜到」说成事实。

    ⚠️ **`found` 与 `hasMore` 是两件事**：改造前 `found = len(items)` 而 `items` 已
    `results[:5]`，上限恒 5。接上真检索后 5 条几乎恒满 —— 不拆开的话「命中 200 篇」
    会被说成「找到 5 个」。多要的那一条就是为它准备的。

    ⚠️ **结果不带 `sourceType`，换成 `snippet`**（刻意的交换）：前者在 prompt 与前端
    chat 侧都**零消费方**（grep 确认），而后者让模型知道「正文里为什么匹配」——
    改造前模型只看到标题，只能凭标题猜内容。语义命中的 snippet 是空串（没有可截取的
    高亮位置），字面命中才是 FTS 给的 90 字摘要。

    ⚠️ **这条路上会花钱**（改造前是纯内存零成本）：向量检索开着时，每次调用都会发
    **一次 query embedding**（`VectorSearcher.fuse` 里那一次）。单条短文本，量级可以
    忽略；但它不再免费这件事得写在这里，否则「对话为什么开始有 embedding 账单」
    只能靠猜。向量开关默认关 ⇒ 默认仍是零成本（`searcher is None` 走字面路）。

    ⚠️ **查询改写（`rewrite=True`）在这条路上才多花一次 LLM 调用**：用户的口语问题
    先被换成 2–3 条「库里可能出现」的说法，各检索一次后与原词一起进 RRF。
    实测融合路 H@1 52.3% → 75.0%、H@5 88.6% → 97.7%（`_experiments/06-query-rewrite/`），
    代价是中位 1.06s。**默认关**（`config["search"]["rewrite_queries"]`）；
    改写拿不到结果时 `rewrite_queries` 返回 `[]`，这里就退化成纯原词检索 ——
    与「没开这个开关」逐字相同，故不需要额外的失败分支。

    ⚠️ **重排（`reranker`，默认关）也只在这一条路上**：它把候选文档的**正文**送去
    云端打分，隐私面与向量检索（只上传 query 向量）完全不同。文档库搜索框不接它
    —— 那是逐字联想，每次输入都送 50 篇正文出去又慢又贵（见 `routers/search.py`
    的 `search_rerank_toggle`）。`reranker=None` 时 `fused_search` 走的还是改造前
    那条路，逐字节相同。
    """
    async def search_docs(query: str) -> str:
        # 改写放在 `try` 之外：它自己的失败已经吞成 `[]`（见 `query_rewrite` 的
        # docstring），能穿到这里来的只有取消 —— 那个应该打断整轮对话，不该被
        # 当成「索引坏了」降级掉。
        extras = (await rewrite_queries(llm, query, cancel_event=cancel_event)
                  if rewrite and llm is not None else [])

        hits = None
        degraded = None
        if svc is not None:
            try:
                hits = (await fused_search(
                    svc, searcher, query, limit=SEARCH_DOCS_LIMIT + 1,
                    extra_queries=extras, reranker=reranker))["hits"]
            except AppError:
                # 字面索引坏 / 搜索引擎不在场。`fused_search` 刻意不吞，由这里决定
                # 怎么处置（`/api/search` 那边是 503，这边是降级）。
                degraded = "index_unavailable"
        else:
            degraded = "no_query_service"
        if hits is None:
            hits = _title_search(store, query)

        items = [
            {"id": h["id"], "title": h["title"], "snippet": h.get("snippet") or ""}
            for h in hits[:SEARCH_DOCS_LIMIT]
        ]
        return json.dumps({
            "found": len(items),
            "hasMore": len(hits) > SEARCH_DOCS_LIMIT,
            "degraded": degraded,
            "results": items,
        }, ensure_ascii=False)
    return search_docs


#: `lookup_doc` 不带 `section` 时给的正文长度 —— 与改造前逐字相同（零回归）。
DOC_HEAD_CHARS = 2000
#: `lookup_doc` 读某一节时的单次上限。超了只给该节开头，并告诉模型可以再要。
DOC_SECTION_MAX_CHARS = 4000


def _doc_parts(store: object, doc_id: str) -> list[str]:
    """这篇文档有哪些可读的份：逐字稿 + 已生成的产物。读不出来就只报逐字稿。"""
    parts = ["transcript"]
    try:
        modes = store.get_artifact_modes([doc_id]) or {}
        parts.extend(modes.get(doc_id) or [])
    except Exception:
        pass
    return parts


def _make_lookup_doc(store: object, svc: object = None):
    """`lookup_doc` —— 读一篇文档的某一**份**（逐字稿 / 笔记 / 整理版）或某一**节**。

    ⚠️ 改造前它只读 `rawText` 的前 2000 字。于是「对话里看不到笔记与整理版」这件事
    没有任何入口 —— 模型只能看到逐字稿，而用户问的往往是笔记里那句话。
    （2026-11-23 用户点出：「@ 的文档用户一般可能想让 agent 看全」。）

    ⚠️ **不带 `section` 时先给目录**（H2/H3 标题列表）：长产物截断后只给开头，模型
    会以为「后面没有了」；给目录它才知道有哪几节、要不要读。目录的判据与卡片骨架
    共用 `iter_headings`（围栏与标记块里的 `##` 不算标题）。

    ⚠️ **找不到那一节要显式说**，并把现有目录还给它 —— 静默返回空会让模型以为
    「这一节是空的」，而真实原因是它把标题抄错了一个字。
    """
    def lookup_doc(id: str, query: str = "", part: str = "", section: str = "",
                   offset: int = 0, limit: int = 0) -> str:
        tx = store.get_transcript(id)
        if not tx:
            return json.dumps({"error": "not found"}, ensure_ascii=False)
        part = (part or "transcript").strip()
        title = tx.get("title", "")

        if part == "transcript":
            content = tx.get("rawText", "") or ""
        elif svc is None:
            return json.dumps({"error": "产物读取不可用", "parts": _doc_parts(store, id)},
                              ensure_ascii=False)
        else:
            try:
                art = svc.resolve_latest(id, part)
            except AppError:
                art = None
            if art is None:
                return json.dumps({
                    "error": f"这篇没有「{part}」",
                    "parts": _doc_parts(store, id),
                }, ensure_ascii=False)
            content = art.content or ""

        if section.strip():
            hit = find_section(content, section)
            if hit is None:
                return json.dumps({
                    "error": "没有这一节",
                    "docId": id, "part": part,
                    "sections": [s["title"] for s in outline(content)],
                }, ensure_ascii=False)
            text = hit["text"]
            truncated = len(text) > DOC_SECTION_MAX_CHARS
            if truncated:
                text = text[:DOC_SECTION_MAX_CHARS] + "..."
            return json.dumps({
                "title": title, "docId": id, "part": part,
                "section": hit["title"], "offset": hit["offset"],
                "content": text, "totalLength": len(content),
                "truncated": truncated,
            }, ensure_ascii=False)

        # ⚠️ **按 offset 往后读**（2026-11-24，照 pi 的 `read(offset, limit)`）：
        # 逐字稿没有 H2，`section` 这条路对它不存在 —— 而长讲稿正是最初那个
        # 「说原文没提到」的场景。有 offset 才谈得上「读完这一篇」。
        if offset and offset > 0:
            window = limit if limit and limit > 0 else DOC_SECTION_MAX_CHARS
            start = min(int(offset), len(content))
            chunk = content[start:start + window]
            nxt = start + len(chunk)
            out = {"title": title, "docId": id, "part": part,
                   "offset": start, "content": chunk, "totalLength": len(content)}
            if nxt < len(content):
                out["nextOffset"] = nxt
                out["truncated"] = True
            return json.dumps(out, ensure_ascii=False)

        if query:
            lines = content.split("\n")
            matched = [l for l in lines if query.lower() in l.lower()][:10]
            return json.dumps({
                "title": title, "docId": id, "part": part,
                "matches": matched, "totalLength": len(content),
            }, ensure_ascii=False)

        head = content[:DOC_HEAD_CHARS]
        out: dict = {"title": title, "docId": id, "part": part,
                     "content": head, "totalLength": len(content)}
        if len(content) > len(head):
            out["truncated"] = True
            out["nextOffset"] = len(head)
            toc = outline(content)
            if toc:
                out["sections"] = [s["title"] for s in toc]
            out["hint"] = ("要看某一节，传 section；"
                           "要按顺序往后读，传 offset=nextOffset")
        return json.dumps(out, ensure_ascii=False)
    return lookup_doc


def _make_list_docs(store: object):
    def list_docs() -> str:
        docs = store.list_transcripts()
        items = [
            {"id": d["id"], "title": d["title"], "sourceType": d["sourceType"]}
            for d in docs
        ]
        return json.dumps(items, ensure_ascii=False)
    return list_docs


def _build_registry(store: object, *, allow_web: bool = True,
                    svc: object = None, searcher: object = None,
                    llm: object = None, rewrite: bool = False,
                    cancel_event: object = None, reranker: object = None) -> ToolRegistry:
    """构建工具注册中心 — 参照 Pi 的扩展工具动态注册。

    `allow_web=False` 时**整组**摘掉 `search_web` / `fetch_url`（不是只摘搜索）——
    两者是同一件事（「这台机器能不能联外网」），只摘一个会造出「能抓网页但不能搜」
    这种用户无法理解、也没法配的半开状态。

    ⚠️ **必须与 prompt 层同源**：关掉时调用方要同时传 `web_search=False` 给
    `prompt_loader.build`，否则 system prompt 里还写着「可使用 search_web…」而工具表
    里已经没有它 —— 模型会调用一个不存在的工具（轻则白写一段，重则服务端 400）。
    两个开关在 `chat_stream` 里由**同一个**布尔量驱动（见该函数）。

    `svc` / `searcher` 只喂 `search_docs`（`QueryService` + 可选的 `VectorSearcher`）。
    ⚠️ **默认 `None` 是刻意的**：`test_chat_web_search.py` 用 `_build_registry(None)`
    检查工具表，那些用例不该为了一个检索依赖而全部改签名；`None` 时 `search_docs`
    走降级路径并标 `no_query_service`，与「索引坏」同样可观测。

    `llm` / `rewrite` / `cancel_event` 同样只喂 `search_docs`（查询改写，**默认关**）。
    `llm is None` 与 `rewrite=False` 等价 ⇒ 全部默认值下工具表与改造前逐字相同。

    `reranker` 是重排编排层（`app.state.rerank_search`，**默认关**）——同样**只**喂
    `search_docs`，且**只有对话侧传**（见 `get_rerank_searcher` 的文档）。
    """
    reg = ToolRegistry()
    reg.register(ToolDef(
        "search_docs", "跨所有文档搜索相关内容",
        {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}}, "required": ["query"]},
        _make_search_docs(store, svc, searcher, llm=llm, rewrite=rewrite,
                          cancel_event=cancel_event, reranker=reranker),
    ))
    reg.register(ToolDef(
        "lookup_doc",
        "查看指定文档的内容：可读逐字稿 / 笔记 / 整理版。返回里带 totalLength 与 "
        "nextOffset —— 没读完就再用 section 或 offset 接着读，不要凭开头猜全文",
        {"type": "object", "properties": {
            "id": {"type": "string", "description": "文档ID"},
            "part": {"type": "string", "enum": ["transcript", "notes", "polished"],
                     "description": "读哪一份。transcript=逐字稿（默认），notes=笔记，polished=整理版"},
            "section": {"type": "string",
                        "description": "只读这一节（给标题）。不带时返回开头与目录"},
            "offset": {"type": "integer",
                       "description": "从第几个字符往后读 —— 填上一次结果里的 nextOffset。逐字稿没有章节，用它读后面"},
            "limit": {"type": "integer", "description": "这次最多读多少字，默认 4000"},
            "query": {"type": "string", "description": "可选：在文档内搜索的关键词"},
        }, "required": ["id"]},
        _make_lookup_doc(store, svc),
    ))
    reg.register(ToolDef(
        "list_docs", "列出当前知识库中的可用文档",
        {"type": "object", "properties": {}},
        _make_list_docs(store),
    ))
    if allow_web:
        reg.register(ToolDef(
            "search_web", "搜索互联网获取最新信息，返回 JSON 结果列表。当本地文档不足以回答时使用",
            {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}}, "required": ["query"]},
            search_web,
        ))
        reg.register(ToolDef(
            "fetch_url", "抓取指定网页的正文内容，返回 Markdown。用于精读搜索结果中的网页",
            {"type": "object", "properties": {"url": {"type": "string", "description": "网页 URL"}}, "required": ["url"]},
            fetch_url,
        ))
    return reg


def _history_messages(raw_history: list[dict], server_tools: bool) -> list[dict]:
    """历史消息 → 送给模型的 `messages`。

    ⚠️ **普通请求仍只有 `{role, content}` 两个键**；服务端形态额外带回
    `server_tool_calls` / `annotations`（官方要求，否则第二轮模型不记得读过哪些页面）。
    把这两个键无条件塞进每一轮，等于给不支持它们的端点发它不认识的字段。

    抽成模块级是为了让测试直调（调用点在 `sse_stream` 的闭包里）。
    """
    out: list[dict] = []
    for m in raw_history:
        item = {"role": m["role"], "content": m["content"]}
        if server_tools and m.get("role") == "assistant":
            for key in ("server_tool_calls", "annotations"):
                if m.get(key):
                    item[key] = m[key]
        out.append(item)
    return out


def _append_refs(refs: list[dict], seen: set[str], incoming: list | None) -> None:
    """把 `incoming` 里的引用按 `docId` **保序去重**后并入 `refs`（原地修改两个容器）。

    ⚠️ **必须去重**：同一篇文档被多个工具轮次引用是常态（`search_docs` 命中 →
    `lookup_doc` 打开），`extend` 会让同一 `docId` 进两次。前端引用 chips 用 `docId`
    当 React key —— 流式路径的 `onRef` 顺手去重了，**重开会话的恢复路径没有**，于是
    「落盘数据里的重复」只在下次打开会话时炸成 React 重复 key 警告 + chips 渲染错乱。

    抽成模块级函数是为了让测试**直调真实实现**：调用点在一个嵌套的 async generator
    里（`sse_stream`），测试够不到，只能复刻表达式 —— 而复刻的表达式正是最常见的
    「改了一处、另一处还在旧假设上」的来源。
    """
    for r in incoming or []:
        rid = r.get("docId")
        if rid and rid not in seen:
            seen.add(rid)
            refs.append(r)


def _record_tool_start(tool_calls: list[dict], event: dict) -> None:
    """`tool_start` → 落盘条目（原地追加）。

    ⚠️ 这是**落盘白名单**：只存这四个字段。`args` 刻意不存（含用户输入的搜索词 / URL，
    且前端已由 `display` 表达）。加字段时别忘了前端 `chatStore.ts::toBackendMsg`
    那份成对白名单，以及 `core/types.py::ChatMessage.to_dict()`（整体透传、不校验内部）。

    `summary` / `sources` 此刻还没有（工具没跑完），由 `_record_tool_result` 回填 ——
    此前这里**只存了 `tool` 与 `display`**，于是「流式完成后落盘的气泡没有摘要」，
    而重新打开会话从 `toBackendMsg` 拿回来的却带着摘要 ⇒ 同一个东西两种状态。

    与 `_append_refs` 同因抽成模块级：调用点在嵌套的 async generator 里，测试够不到。
    """
    tool_calls.append({
        "tool": event["tool"],
        "display": event.get("display", ""),
        "summary": "",
        "sources": [],
    })


def _record_tool_result(tool_calls: list[dict], event: dict) -> None:
    """`tool_result` → 回填**同名且尚未填过的第一条**（原地修改）。

    agent.py 一轮内先发全部 `tool_start`、再逐个 `tool_result`（`for tc in
    msg.tool_calls` 里 await，严格顺序、非并发），故配对稳定；同一轮里同名工具被调用
    两次也能各归各位（第一条填完就轮到第二条）。

    ⚠️ **配对判据是「`summary` 尚为空」—— 它依赖另一个模块的不变量**：
    `agent.py::_tool_summary` 必须**恒返回非空串**（它的每个分支都 return 了文案，最差
    也是 `"搜索完成"`）。若哪天给它加一条「未知工具返回 `""`」的路径，这里的
    `not tc["summary"]` 就会把**同一个气泡**认成「还没填过」，于是后续的同名
    `tool_result` 反复覆盖第一条、后面的气泡永远空着 —— **零报错**。
    跨模块隐式契约，改 `_tool_summary` 的返回可能时要回来看这里。
    """
    for tc in tool_calls:
        if tc["tool"] == event["tool"] and not tc["summary"]:
            tc["summary"] = event.get("summary", "")
            tc["sources"] = event.get("sources", [])
            return


# ── 路由 ──


@router.post("/chat")
async def chat(req: ChatRequest, request: Request, store=Depends(get_store),
               config=Depends(get_config), svc=Depends(get_query_service),
               searcher=Depends(get_vector_searcher),
               reranker=Depends(get_rerank_searcher)) -> dict[str, object]:

    model_id = req.model_id
    if not model_id:
        model_id = config.get("scene_models", {}).get("chat")

    llm = LLMService(config, model_id=model_id)
    if provider_requires_api_key(llm.provider) and not llm.api_key:
        raise AppError("CHAT_NO_API_KEY", "LLM API Key 未配置，请在设置中填写", recoverable=False)

    # 上下文预算组装（C2）
    _, budget = compute_budget(config, model_id)
    cc = config.get("chat_context") or {}
    doc_text, _ = build_doc_context(store, req.doc_ids, budget, cc.get("doc_mode", "auto"))
    system = prompt_loader.build(doc_text, answer_mode=_answer_mode(req.answer_mode))
    history = trim_history(req.history or [], budget, history_limit=cc.get("history_limit", 0))

    agent = AgentRunner(llm, max_rounds=3)
    # ⚠️ **非流式端点没有联网开关**，两处都用默认值（工具表含 search_web/fetch_url、
    # system prompt 是联网层）。这是**已知的不对称**，不是漏改 —— 前端 `chatStore`
    # 只导入 `streamChat`，`api/chat.ts::chat()` 与本端点目前**都没有消费者**。
    # 但记一笔：将来 SDK / 脚本直接调它时，「关掉联网开关后 AI 不能上网」这句承诺
    # 在它上面**不成立**。真要用起来，得照 `chat_stream` 的做法把 `allow_web` 一路
    # 传给这两处（那个局部变量驱动的两处必须同时改，见 `web_search` 查询参数的注释）。
    # ⚠️ 「回答依据」是例外：它随 `ChatRequest.answer_mode` 一路传给了 `build`，
    # 故「严格 / 发散」这条承诺在本端点上**成立**（联网那条仍然不成立）。
    _build_registry(store, svc=svc, searcher=searcher, llm=llm,
                    rewrite=_rewrite_enabled(config),
                    reranker=reranker).apply_to(agent)

    log.info("Chat start", question_len=len(req.question), docs=len(req.doc_ids))
    try:
        answer = await agent.run(system, req.question, history)
        log.info("Chat done", answer_len=len(answer))
        return {"answer": answer}
    except AppError:
        raise
    except Exception as e:
        log.exception("Chat failed", error=str(e)[:200])
        raise AppError("CHAT_FAILED", f"对话失败: {str(e)[:200]}") from e
    finally:
        # 关闭 LLM 连接池（防 httpx client 常驻累积）
        try:
            await llm.aclose()
        except Exception:
            pass


@router.get("/chat/stream")
async def chat_stream(
    request: Request,
    question: str = Query(...),
    doc_ids: str = Query(""),
    doc_refs: str = Query(""),
    model_id: int | None = None,
    conversation_id: str = Query(""),
    follow_up: int = Query(0),
    web_search: int = Query(1),
    answer_mode: str = Query("strict"),
    deep_web: int = Query(0),
    part: str = Query(""),
    store=Depends(get_store),
    config=Depends(get_config),
    svc=Depends(get_query_service),
    searcher=Depends(get_vector_searcher),
    reranker=Depends(get_rerank_searcher),
):
    """SSE 流式对话 — 实时推送回答 + 工具调用进度 + 自动持久化

    ⚠️ **入口先过来源守卫**（`ensure_trusted_request`）：这是个 GET 且**有副作用**
    （计费 + 会话写入），跨站 `<img src>` 就能触发。CORS 只挡读响应、不挡发出。

    `follow_up=1` = 用户开启了「追问建议」：回答结束后若模型没自己写可用的 `follow-up`
    块，由后端**补调一次** LLM 并推 `followup` 事件（见 `agent/followup.py`）。

    `web_search=0` = 用户关掉了「联网」：整组摘掉 `search_web` / `fetch_url`，并把
    system prompt 的联网层换成离线声明。**默认 1 = 改造前的现状**（联网一直可用）。
    ⚠️ 这个默认值与产物侧 `GenerateRequest.web_search`（默认 `False`）**方向相反且都是对的**
    —— 那边是**新增能力**（默认关 = 零回归），这边是**给已有能力加开关**（默认开 = 零回归）。

    `answer_mode`：`strict`（默认，只用知识库）/ `open`（知识库优先，可补充）/
    `free`（自由对话，不围绕知识库）。**默认 `strict` = 改造前的行为**（原 `rules.md` 就是
    「无来源不说话」），非法值显式报错、不静默退回 `strict`（见 `_answer_mode`）。

    `deep_web=1` = 用户开了「深度联网」：检索交给 DeepSeek 的内置服务端工具，
    本轮**一个本地工具都不注册**（官方明确不能混用，见 `llm/agent.py` 该分支）。
    **默认 0 = 改造前的行为**。模型不支持或联网开关关着时**不静默忽略** —— 推一条
    `warning` 事件并回退普通模式（前端能显示，日志里也留痕）。
    """

    ensure_trusted_request(request)
    mode = _answer_mode(answer_mode)
    # ⚠️ `allow_web` 驱动**两处**：工具表（下方 `_build_registry`）与 system prompt 的
    # 联网层（`prompt_loader.build`）。拆成两个变量就是同源漂移的入口。
    allow_web = bool(web_search)

    doc_list = [d.strip() for d in doc_ids.split(",") if d.strip()]

    # 本条消息 @ 引用的文档（JSON 数组 [{docId,title}]）→ 存 user 消息供展示
    doc_ref_list: list[dict] = []
    if doc_refs.strip():
        try:
            doc_ref_list = json.loads(doc_refs)
            if not isinstance(doc_ref_list, list):
                doc_ref_list = []
        except json.JSONDecodeError:
            doc_ref_list = []

    # ── 会话管理 ──
    sessions = SessionManager(store)
    conv = sessions.load_or_create(conversation_id, question, model_id, doc_list)
    conversation_id = conv["id"]
    # `title` 只在会话第一轮请求（后续轮次再要，等于每轮都让服务端改一次标题）
    is_first_turn = not (conv.get("messages") or [])

    # ── 模型 ──
    if not model_id:
        model_id = config.get("scene_models", {}).get("chat")

    llm = LLMService(config, model_id=model_id)
    if provider_requires_api_key(llm.provider) and not llm.api_key:
        raise AppError("CHAT_NO_API_KEY", "LLM API Key 未配置，请在设置中填写", recoverable=False)

    # ── 工具注册 + 上下文预算组装（C2：预算 = 窗口×0.7，分配 system→doc→history）──
    # 「这一轮怎么联网」只问一次（`web_mode.resolve_web_mode`），下面五处全部照它的
    # 三个布尔量做：工具表、prompt 层、历史消息、SSE warning、AgentRunner 参数。
    # 此前是 `deep_web_ok = bool(deep_web) and allow_web and supports_...` 一个三目
    # 表达式，再由各调用点各自解释 —— 加一个条件就要记得改五处。
    wm = resolve_web_mode(allow_web=allow_web, want_deep=bool(deep_web),
                          provider=llm.provider, model=llm.model)
    if wm.note:
        # 与用户所选不一致时**回退并明说**（`warning` 事件），不静默按用户没开处理。
        log.info("联网形态与所选不一致，已回退", mode=wm.key, provider=llm.provider,
                 model=llm.model, web=allow_web)
    if wm.server_tools:
        # 服务端形态**完全不读** `agent_tools.search.provider`。不记这一笔的话，
        # 「我配了 Tavily 但搜出来不是 Tavily」只能靠读代码推断。
        log.info("服务端检索形态：设置里的搜索方案本轮不生效",
                 scheme=((config.get("agent_tools") or {}).get("search") or {})
                 .get("provider"))
    safety_check = bool(((config.get("agent_tools") or {}).get("deepseek_builtin") or {})
                        .get("safety_check", False))
    # ⚠️ `cancel_event` 必须**先于工具注册**创建：`search_docs` 的查询改写要拿到它
    # （用户按了停止就别再发起一次新调用）。原先它在 `sse_stream` 前面几行才建，
    # 而注册点在它之前。上移而不是在 `search_docs` 里另建一个 —— `disconnect_watcher`
    # 要置的就是**这一个**事件，两个就分叉了。
    cancel_event = asyncio.Event()
    agent = AgentRunner(llm, max_rounds=3)
    if wm.local_tools:
        # ⚠️ 服务端形态下**刻意一个本地工具都不注册**：官方明确内置服务端工具不能与
        # 其它工具混用。用户 @ 引用的文档仍由 `build_doc_context` 注入 system 文本，
        # 所以「带文档提问」仍可用，不可用的只是模型主动检索知识库的那三个工具。
        _build_registry(store, allow_web=wm.net_tools, svc=svc, searcher=searcher,
                        llm=llm, rewrite=_rewrite_enabled(config),
                        cancel_event=cancel_event, reranker=reranker).apply_to(agent)

    window, budget = compute_budget(config, model_id)
    cc = config.get("chat_context") or {}
    log.debug("Chat 预算分配", window=window, budget=budget, doc_mode=cc.get("doc_mode", "auto"))

    # C3 历史压缩：超阈值 LLM 摘要早期消息（压缩模型不可用/失败 → 跳过，不阻塞对话）
    compressed_count = 0
    try:
        if should_compress(conv, budget):
            log.info("Chat 触发历史压缩", conversation_id=conversation_id,
                     msgs=len(conv.get("messages", [])), budget=budget)
            _new_summary, compressed_count = await compress_history(config, store, conv, model_id, budget)
    except Exception as e:
        log.warning("压缩检查异常，跳过", error=str(e)[:120])
        compressed_count = 0

    # 注入哪一份：用户在预览区看的那份（前端传 `part`），认不出就用逐字稿。
    # ⚠️ **认不出不报错**：tab 名是界面概念，写错一个不该让整轮对话失败。
    view_part = part if part in ("transcript", "notes", "polished") else ""

    def _read_part(doc_id: str, which: str) -> str:
        art = svc.resolve_latest(doc_id, which) if svc is not None else None
        return art.content if art else ""

    doc_text, _ = build_doc_context(
        store, doc_list, budget, cc.get("doc_mode", "auto"),
        query=question, part=view_part,
        reader=_read_part if svc is not None else None,
        can_read=wm.local_tools)
    log.debug("Chat 文档注入", docs=len(doc_list), chars=len(doc_text), mode=cc.get("doc_mode", "auto"))
    summary = conv.get("summary") or ""
    system_text = "\n\n".join(
        x for x in [doc_text, f"[历史摘要]\n{summary}" if summary else None] if x)
    system = prompt_loader.build(system_text, web_search=wm.allow_web, answer_mode=mode,
                                 deep_web=wm.server_tools)
    tool_defs = agent._tool_defs
    used = estimate_tokens(system) + sum(estimate_tokens(json.dumps(t, ensure_ascii=False)) for t in tool_defs)
    hist_budget = max(0, budget - used)
    # clear 点：该索引前的消息不再携带（C4 clearContext 语义）
    clear_at = conv.get("clear_context_at") or 0
    msgs = conv.get("messages", [])[clear_at:]
    raw_history = trim_history(msgs, hist_budget, history_limit=cc.get("history_limit", 0))
    history = _history_messages(raw_history, wm.server_tools)
    log.debug("Chat 历史裁剪", raw=len(msgs), kept=len(raw_history),
              hist_budget=hist_budget, limit=cc.get("history_limit", 0))

    # 模型价格（C4 费用显示；未配置则 None，前端不显示费用）
    price_in, price_out = prices_for(config, llm.provider, llm.model)

    # ── 保存用户消息（刷新不丢）──
    sessions.append_user_message(conversation_id, question, doc_refs=doc_ref_list or None)

    async def sse_stream():
        full_answer: list[str] = []
        tool_calls: list[dict] = []
        # 引用累加器：`seen_ref_ids` 与 `refs` 成对（去重判据见 `_append_refs`）
        refs: list[dict] = []
        seen_ref_ids: set[str] = set()
        thinking_parts: list[str] = []
        # 深度联网的原始协议字段（多轮连续性：下一轮要原样带回给服务端）
        server_tool_calls: list = []
        annotations: list = []
        # 追问补调的准入状态（判据见下方 `attempted`）
        saw_error = False
        cancelled = False
        recorded_usage = None
        event_id = uuid.uuid4().hex
        async with disconnect_watcher(request, cancel_event):
            try:
                if compressed_count:
                    yield f"data: {json.dumps({'type': 'compressed', 'count': compressed_count}, ensure_ascii=False)}\n\n"
                if wm.note:
                    yield f"data: {json.dumps({'type': 'warning', 'message': wm.note}, ensure_ascii=False)}\n\n"
                yield f"data: {json.dumps({'type': 'meta', 'conversation_id': conversation_id, 'context_window': window, 'budget': budget, 'price_in': price_in, 'price_out': price_out}, ensure_ascii=False)}\n\n"

                async for event in agent.stream_run(
                        system, question, history, cancel_event=cancel_event,
                        server_tools=wm.server_tools,
                        with_title=wm.server_tools and is_first_turn,
                        safety_check=safety_check):
                    if event["type"] == "text":
                        full_answer.append(event["text"])
                    elif event["type"] == "tool_start":
                        _record_tool_start(tool_calls, event)
                    elif event["type"] == "tool_result":
                        _record_tool_result(tool_calls, event)
                        _append_refs(refs, seen_ref_ids, event.get("refs"))
                    elif event["type"] == "thinking":
                        thinking_parts.append(event.get("text", ""))
                    elif event["type"] == "error":
                        saw_error = True
                    elif event["type"] == "done":
                        # `done` 有四处发出（agent.py：取消 / 错误 / CancelledError / 正常走完），
                        # 只有「正常走完且未取消」才允许补调追问。
                        cancelled = bool(event.get("cancelled"))
                        usage = event.get("usage") or {}
                        recorded_usage = usage_record(
                            usage.get("prompt_tokens"), usage.get("completion_tokens"),
                            config=config, provider=llm.provider, model=llm.model,
                        )
                        if recorded_usage:
                            recorded_usage.update(provider=llm.provider, model=llm.model)
                            for key in ("cached", "reasoning"):
                                if f"{key}_tokens" in usage:
                                    recorded_usage[key] = usage[f"{key}_tokens"]
                            try:
                                chat_usage.record(store.root, event_id, recorded_usage, price_in, price_out)
                            except sqlite3.Error as exc:
                                log.warning("对话用量写入失败", error=str(exc))
                            event["usage"] = {**usage, "record": recorded_usage}
                    elif event["type"] == "server_context":
                        # 落盘供下一轮带回（本轮的 `append_assistant_message`），**同时**
                        # 推给前端：前端不解释它，只负责在 `toBackendMsg` 重建消息时原样
                        # 带回 —— 不推的话「编辑任意一条消息」就会让这份数据从库里消失，
                        # 而界面上完全看不出来（深度联网的第二轮从此失忆）。
                        server_tool_calls = event.get("server_tool_calls") or []
                        annotations = event.get("annotations") or []
                    elif event["type"] == "title":
                        # 判据（只覆盖自动生成的标题）住在 `set_title_if_default`；
                        # 它返回 False 就**不推事件** —— 否则前端照着一个后端刚拒绝的值
                        # 改了本地会话标题，两边分叉且看不出来。
                        if not sessions.set_title_if_default(
                                conversation_id, event.get("title", ""), question):
                            continue
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

                answer = "".join(full_answer)

                # ── 追问补调（仅用户开启时）──
                # 准入判据在 `followup.should_attempt` 里（抽出去是为了让测试直调真实实现，
                # 而非在测试里复刻这五个条件）。
                attempted = should_attempt(bool(follow_up), saw_error=saw_error,
                                           cancelled=cancelled, answer=answer)
                follow_ups: list[str] | None = None
                if attempted:
                    follow_ups = await generate_followups(llm, question, answer, cancel_event=cancel_event)

                # ⚠️ **先落库、再推事件**（顺序不可颠倒）：反过来会让「写库失败」变成
                # 「前端有卡、刷新后没了」这种自相矛盾的状态；先落库则失败时两边都没有。
                sessions.append_assistant_message(
                    conversation_id,
                    answer,
                    doc_refs=refs or None,
                    tool_calls=tool_calls or None,
                    thinking="".join(thinking_parts) or None,
                    follow_ups=follow_ups,
                    server_tool_calls=server_tool_calls or None,
                    annotations=annotations or None,
                    usage=recorded_usage or None,
                )

                if attempted:
                    # ⚠️ 推在 `done` **之后**（此处）：`parseSSEStream` 读到流关闭才 break，
                    # 前端收得到；而 `done` 一到输入框就已可用，用户不必等这几秒。
                    # ⚠️ 失败也要推（`questions: []` + `error`）——「开了开关却什么都没有」
                    # 必须看得出是失败，不是静默。
                    # ⚠️ 载荷形状走 `followup_payload`（与「换一批」端点**共用一份**）：
                    # 两个消费点渲染的是同一张卡，两处各拼一遍 dict = 失败文案会分叉。
                    yield f"data: {json.dumps(followup_payload(follow_ups), ensure_ascii=False)}\n\n"

                # ⚠️ **`blocks` 是本轮唯一不靠肉眼判断的模型行为信号**：`limo-block` 卡片组 /
                # 追问建议是**模型可选**的输出，遵循率与滥用率都只能在真实流量里看。
                # 没有这一项，「模型到底用没用」就只能翻聊天记录猜。
                # ⚠️ 用 `parse_blocks` 计数而不是数子串：正文里讨论本协议时也会出现
                # `limo-block` 这个词，那不算用了它。
                blocks = [s for s in parse_blocks(answer) if s["kind"] == "block"]
                log.info("Chat SSE 完成", conversation_id=conversation_id,
                         answer_len=len(answer),
                         blocks=len(blocks),
                         block_types=",".join(sorted({s["type"] for s in blocks})) or "-",
                         followups=len(follow_ups or []),
                         tools=len(tool_calls), refs=len(refs), saved=True)
            finally:
                # 关闭 LLM 连接池（防 httpx client 常驻累积）
                try:
                    await llm.aclose()
                except Exception:
                    pass

    return StreamingResponse(
        sse_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class FollowUpRequest(BaseModel):
    """「换一批」的入参 —— **无状态**：只带生成所需的原文，不带会话 / 消息标识。"""

    question: str = ""
    answer: str
    model_id: int | None = None


@router.post("/chat/followups")
async def refresh_followups(req: FollowUpRequest, config=Depends(get_config)) -> dict[str, object]:
    """为一条已有回答**重新生成**一批追问建议（前端「换一批」按钮）。

    ⚠️ **刻意做成无状态**（入参就是生成所需的原文，端点本身不碰 `SessionManager`）。
    按消息定位需要的标识在两处都不成立：① **客户端与服务端的消息 id 不同源** ——
    前端 `ChatMsg.id` 由 `nextMsgId()` 生成，服务端 `SessionManager.append_*` 生成的是
    `msg_…`，一次会话进行中两者**必然不同**；② 改用**下标**定位则多一层「前端数组与
    服务端数组是否同步」的隐含前提，而 `editMessage` / `deleteMessage` / `regenerate`
    三个动作都在改它（那正是这层前提会静默失效的地方）。
    代价是**落库由前端承担**（`chatStore.refreshFollowUps` 拿到新一批后调
    `rebuildConversationMessages`，与上述三个写动作同款）—— 没有「刷新后变回旧的一批」
    这种静默不一致。

    ⚠️ 与生成结束时的补调**共用同一份编排**：`generate_followups`（准入、超时、抽项）
    + `followup_payload`（形状与失败文案）。另写一份的话，两条路径产出的同一张卡会在
    「什么算失败、失败说什么」上分叉。

    ⚠️ 失败**不吞**（与 SSE 侧「失败也推事件」同一条纪律，但形态相反）：这里没有
    「已推送的流」可挂错误，且入参非法属**调用方错误**（空 answer 前端根本不会发）。
    真正生成不出问题（模型超时 / 抽不出项）走**成功响应 + `error` 字段**，
    由前端决定怎么显示 —— 那是可预期的业务结果，不是请求失败。
    """
    if not req.answer.strip():
        raise AppError("CHAT_FOLLOWUP_NO_ANSWER", "没有可用于生成追问的回答内容", recoverable=False)

    model_id = req.model_id or config.get("scene_models", {}).get("chat")
    llm = LLMService(config, model_id=model_id)
    if provider_requires_api_key(llm.provider) and not llm.api_key:
        raise AppError("CHAT_NO_API_KEY", "LLM API Key 未配置，请在设置中填写", recoverable=False)

    try:
        # ⚠️ 不传 `cancel_event`：本请求的生命周期就是这次调用，客户端断开由 ASGI 层
        # 取消任务承担；SSE 侧那个 `cancel_event` 属于**对话流**，这里根本没有它。
        questions = await generate_followups(llm, req.question, req.answer)
        return followup_payload(questions)
    finally:
        # 本端点**自己新建**了 llm，故必须关（与 `_run_followup_llm` 那条
        # 「复用调用方的实例、绝不 aclose」的纪律不冲突：那条说的是别关**别人的**）。
        try:
            await llm.aclose()
        except Exception:
            pass
