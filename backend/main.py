"""
LiMo — FastAPI 入口
"""

import asyncio
import logging
import os as _os
import re
import sys
import threading
import time as _time
from logging.handlers import RotatingFileHandler
from pathlib import Path

#: 启动链起点，必须排在下面那些**第三方重依赖 import 之前** —— `startup()` 用它记
#: `startup.import`（从本模块开始执行到 startup 进入，主体就是 fastapi/pydantic 那一大串
#: import）。⚠️ PyInstaller bootloader 加载 `_internal/` 下上千个 pyd 发生在**本模块执行
#: 之前**，这一段在这里量不到，只能拿进程创建时刻去减（`limo_startup.log` 的 spawn 时间戳
#: 对比后端日志的「日志初始化完成」）。两者相加才是「双击 → 日志就绪」。
_BOOT_T0 = _time.perf_counter()

# ⚠️ MCP 服务端模式（`LiMoBackend.exe --mcp`）：短路必须排在下面那段 stdout 归一化
# **之前**。windowed 打包下 `sys.stdout is None`，归一化会把它换成 devnull —— 而 MCP
# 的协议通道**就是** stdout，换掉之后所有响应写进黑洞、客户端只看到「连不上」，
# 我们这边零报错（这是本特性最容易静默失效的一处，`_proto_stream()` 的 docstring 有同名警告）。
# `__name__ == "__main__"` 保证 `uvicorn main:app`（`__name__ == "main"`）不受影响。
if __name__ == "__main__" and "--mcp" in sys.argv[1:]:
    from limo_cli.mcp_server import main as _mcp_main

    raise SystemExit(_mcp_main())

# PyInstaller console=False 时 sys.stdout / sys.stderr 为 None（桌面壳未重定向时，
# 例如用户直接双击 exe，或日志文件建不出来）。归一化必须在**最早**处：
#   - `faulthandler.enable()` 默认取 sys.stderr，为 None 时抛 RuntimeError 直接打死启动；
#   - uvicorn 的默认 logging 同样写 sys.stderr。
# 正常情况下 Tauri 把 stderr 重定向到 limo_backend_stderr.log，此时不触发。
if sys.stdout is None:
    sys.stdout = open(_os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(_os.devnull, "w")

# 编码：Windows 上 Python 的 stdout/stderr 默认用 **locale 编码**（简体中文系统 = GBK）。
# 两个后果都是静默的 ——
#   - 日志里出现 emoji / 生僻字（示例文档标题带 ✨）→ UnicodeEncodeError，
#     `logging` 把它打成 "--- Logging error ---"，**真正的消息反而不见了**；
#   - Tauri 把 stderr 重定向到 limo_backend_stderr.log，而 Rust 侧按 UTF-8 读
#     （`String::from_utf8_lossy`）→ 所有中文在「启动失败」屏上都成了 `���`。
# 故：**非 tty**（重定向到文件/管道）统一 UTF-8 —— 那是文件，不是给人眼看的终端；
# **tty 保持终端自己的编码**（老 cmd 的代码页是 936，强行 UTF-8 会满屏乱码）。
# 两种都把 errors 设成 backslashreplace：写不出的字符输出 `\u2728` 这样的转义，
# 而不是让整次日志调用炸掉（`logging` 只会吞掉它、留一行 "Logging error"）。
# UTF-8 本身能编码任何字符，所以这条**只在 tty（GBK 终端）分支真正起作用**。
for _stream in (sys.stdout, sys.stderr):
    try:
        if _stream.isatty():
            _stream.reconfigure(errors="backslashreplace")
        else:
            _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, ValueError):
        pass  # 非 TextIOWrapper（测试替身 / 被换掉的流）—— 无需处理

# PyInstaller 打包版：Python 原生崩溃（segfault/abort）时 dump 线程栈到 stderr
# （Tauri 重定向到 limo_backend_stderr.log）——否则静默退出无法定位。
if getattr(sys, "frozen", False):
    import faulthandler
    faulthandler.enable()

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import load_config
from app.core.concurrency import ExecutionGuard
from app.core import perf
from app.core.logging import request_id, init_request_id_logging, RequestIDFilter
from app.storage.store import Store

app = FastAPI(title="LiMo", version="0.5.42")

@app.middleware("http")
async def add_request_id(request, call_next):
    """每个 HTTP 请求注入唯一 request_id 到日志上下文 + 记录请求耗时/状态（P1.2 请求级日志）"""
    import time as _time
    import uuid
    token = request_id.set(request.headers.get("X-Request-ID", uuid.uuid4().hex[:16]))
    start = _time.perf_counter()
    try:
        response = await call_next(request)
        status = response.status_code
        duration_ms = (_time.perf_counter() - start) * 1000
    except Exception:
        # 响应异常（无 response 对象）：记录 500 后向上抛（ServerErrorMiddleware 兜底返回 500）
        _log_request(request, 500, (_time.perf_counter() - start) * 1000)
        request_id.reset(token)
        raise
    response.headers["X-Request-ID"] = request_id.get()
    _log_request(request, status, duration_ms, response_headers=response.headers)
    request_id.reset(token)
    return response


def _log_request(request, status: int, duration_ms: float, response_headers=None):
    """请求级日志：method/path/status/duration_ms。慢请求 WARN，SSE 长连接不判慢。

    - SSE 识别按响应头 content-type: text/event-stream（通用，非路径白名单——
      路径判断会漏新增流式端点）
    - 跳过高频噪音：health 探活 / static 静态资源 / assets 图片渲染
    - **全量打点**另走 `perf.record`（见 app/core/perf.py）：日志那条是给人看的、
      带「慢/不慢」判断；打点那条不做判断、只记录，供 `GET /api/perf` 算分位数。
    """
    from app.core import logging as log
    path = request.url.path
    if path == "/health" or path == "/api/health" or path.startswith("/static") or path.startswith("/api/assets"):
        return
    is_sse = bool(response_headers) and "text/event-stream" in response_headers.get("content-type", "")
    kw = {"method": request.method, "path": path, "status": status, "duration_ms": round(duration_ms, 1)}
    if is_sse:
        kw["stream"] = "sse"
        log.info("HTTP", **kw)  # SSE 长连接不判慢：只记录不 WARN
    elif duration_ms >= 2000:
        kw["slow"] = True
        log.warning("HTTP", **kw)
    else:
        log.info("HTTP", **kw)

    # 性能打点 —— 两条判据都写在 app/core/perf.py 的模块 docstring 里：
    # ① 用**路由模板**（`/transcripts/{tx_id}`）而不是原始 path，否则一篇文档一个
    #    统计组，`snapshot()` 会返回一张没人看得懂的表；
    # ② SSE 加 `[ttfb]` 后缀。`BaseHTTPMiddleware.call_next` 等到响应头就返回，
    #    所以这里量到的是**建连时间**而非流总时长 —— 2026-10-27 实测
    #    `/api/generate/{id}/stream` 恒在 2–14ms，而生成要跑几十秒。混在一起会把
    #    普通请求的分位数整体拉低。
    #
    # ⚠️ `route.path` 在 FastAPI 0.139 里**不含** `include_router(prefix="/api")` 的前缀：
    #    `include_router` 挂的是 `_IncludedRouter`（prefix 收进 include_context，
    #    `scope["route"]` 仍是子路由的原始对象），且 `scope["root_path"]` 是空串 ——
    #    2026-10-27 实测 `GET /api/folders` 拿到的是 `/folders`。
    #    故这里**统一剥掉 `/api`**：无论将来库变回「展开后含前缀」还是维持现状，
    #    统计口径都稳定为 `GET /transcripts/{tx_id}`，不会因为一次依赖升级
    #    把历史分位数劈成两半（`/folders` 与 `/api/folders` 各算一组）。
    route = request.scope.get("route")
    route_path = getattr(route, "path", None) or path
    if route_path == "/api":
        route_path = "/"
    elif route_path.startswith("/api/"):
        route_path = route_path[4:]
    name = f"{request.method} {route_path}"
    if is_sse:
        name += " [ttfb]"
    perf.record(name, duration_ms, status=status, sse=True if is_sse else None)

# CORS Origin 白名单 — 只允许本机与 Tauri 壳来源，阻隔任意网页跨站访问本地后端。
# ⚠️ 正则住在 `app/core/origin.py`（与「有副作用的 GET」守卫**共用同一份**）：
# 两处各写一份时，改一处漏一处的表现是「CORS 放行了、守卫拦了」或反过来。
from app.core.origin import ALLOWED_ORIGIN_RE as _CORS_ALLOWED_ORIGIN_RE  # noqa: E402
from app.core.origin import ensure_trusted_request  # noqa: E402

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=_CORS_ALLOWED_ORIGIN_RE.pattern,
    allow_credentials=True,    # Tauri WebView2 需要（仅在白名单 origin 时生效）
    allow_methods=["*"],
    allow_headers=["*"],
)

# 兜底：强制 CORS 头 — CORSMiddleware 可能因版本/协议差异漏加
# 用纯 ASGI 中间件在响应外层确保 origin 回显。
# ⚠️ 仅当 Origin 命中白名单才回显凭证；非白名单 origin 不返回任何 CORS 头，
# 浏览器据此拦截跨域响应（阻断恶意网页读取本地后端）。
from starlette.types import ASGIApp, Scope, Receive, Send
class _ForceCORSMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app
    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "http":
            # 从请求中提取 origin
            req_origin = b"*"
            for k, v in scope.get("headers", []) or []:
                if k == b"origin":
                    req_origin = v
                    break
            origin_str = req_origin.decode(errors="ignore")
            allowed = bool(_CORS_ALLOWED_ORIGIN_RE.match(origin_str))
            async def _send(message):
                if message["type"] == "http.response.start" and allowed:
                    # 保留已有 header，追加/覆盖 CORS header
                    headers: list[tuple[bytes, bytes]] = []
                    has_origin = False
                    for k, v in message.get("headers", []):
                        if k == b"access-control-allow-origin":
                            has_origin = True
                            headers.append((k, req_origin))  # 覆盖为具体 origin
                        else:
                            headers.append((k, v))
                    if not has_origin:
                        headers.append((b"access-control-allow-origin", req_origin))
                    headers.append((b"access-control-allow-credentials", b"true"))
                    headers.append((b"access-control-allow-methods", b"*"))
                    headers.append((b"access-control-allow-headers", b"*"))
                    message["headers"] = headers
                await send(message)
            await self.app(scope, receive, _send)
        else:
            await self.app(scope, receive, send)

app.add_middleware(_ForceCORSMiddleware)

# 截图静态文件在 startup 中按 config data_dir 挂载


# ── 全局异常处理 — AppError → 结构化 JSON 响应 ──

from app.core.errors import AppError, http_status
from app.core import logging as log

@app.exception_handler(AppError)
async def app_error_handler(request, exc: AppError):
    """AppError 体系 → { code, message, detail, recoverable }

    recoverable=True → INFO（预期业务状态，不是异常，如 MD_NOT_FOUND "尚未生成"）
    recoverable=False → WARNING（需关注的异常，如权限拒绝、配置错误）
    """
    if not exc.recoverable:
        log.warning("AppError", code=exc.code, message=exc.message,
                    path=request.url.path)
    from fastapi.responses import JSONResponse
    # 状态码判据抽在 `errors.http_status` —— 测试要造「与生产一致」的 app，
    # 复刻一份表达式就是模式 #54 的入口（分叉不抛错，只是静默判错）。
    return JSONResponse(status_code=http_status(exc), content=exc.to_dict())


@app.exception_handler(Exception)
async def unexpected_error_handler(request, exc: Exception):
    """未预期的异常 — 统一 500 + 日志 traceback"""
    log.exception("Unexpected server error", path=request.url.path, error=str(exc)[:200])
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=500, content={
        "code": "INTERNAL_ERROR",
        "message": "服务器内部错误，请稍后重试或联系开发者",
        "detail": str(exc)[:300],
        "recoverable": True,
    })


def _init_logging(config: dict) -> None:
    """统一日志初始化 — 控制台 + 滚动文件 + 内存环形缓冲，尊重 config.yaml 的 log_level"""
    level_name = config.get("log_level", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    # root logger — 控制所有 logger.getLogger(__name__) 的输出
    root = logging.getLogger()
    root.setLevel(level)

    # 控制台格式：HH:MM:SS LEVEL    module  message
    # PyInstaller console=False 时 stdout/stderr 可能为 None
    _out = sys.stdout or open(_os.devnull, "w")
    console = logging.StreamHandler(_out)
    console.setLevel(level)
    console.addFilter(RequestIDFilter())
    console.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)-7s [rid=%(request_id)s] %(name)-30s %(message)s",
        datefmt="%H:%M:%S",
    ))
    root.addHandler(console)

    # 内存环形缓冲区 — 供前端日志面板调用 GET /api/logs
    from collections import deque
    _log_buffer: deque[dict] = deque(maxlen=1000)
    app.state.log_buffer = _log_buffer

    class BufferHandler(logging.Handler):
        def emit(self, record):
            _log_buffer.append({
                "ts": record.created,
                "level": record.levelname.lower(),
                "name": record.name,
                "msg": self.format(record),
            })

    buf_handler = BufferHandler()
    buf_handler.setLevel(logging.DEBUG)
    buf_handler.addFilter(RequestIDFilter())
    buf_handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)-5s [rid=%(request_id)s] %(name)-25s %(message)s",
        datefmt="%H:%M:%S",
    ))
    root.addHandler(buf_handler)

    # 全量应用日志 — 滚动 5 × 2MB，路径 data_dir/app.log
    # 打包端用户无法看终端，所有日志写入文件供排查
    try:
        log_dir = Path(config.get("data_dir", "data"))
        log_dir.mkdir(parents=True, exist_ok=True)
        app_log = RotatingFileHandler(
            log_dir / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8",
        )
        app_log.setLevel(logging.INFO)
        app_log.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-5s [rid=%(request_id)s] %(name)s:%(lineno)d  %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        root.addHandler(app_log)
    except OSError:
        pass  # 写文件失败不阻塞启动

    # 抑制 uvicorn access 日志的重复输出（它自己已经打印了简要信息）
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    root.info("日志初始化完成 level=%s dir=%s", level_name, config.get("data_dir", "data"))


@app.on_event("startup")
async def startup():
    from datetime import datetime
    app.state.started_at = datetime.now().isoformat()

    config = load_config()
    app.state.config = config

    # PyInstaller 打包后 SSL 证书路径丢失，显式设置
    # ⚠️ 不要在这里写 `import os as _os` —— 模块顶部第 6 行已有，函数内重复 import
    # 是上一个改名事故的温床（见下方 SearchEngine 段的注释）。
    try:
        import certifi
        _os.environ["SSL_CERT_FILE"] = certifi.where()
        _os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()
    except Exception:
        pass

    # 注入全局代理 → dashscope SDK / openai / yt-dlp 统一走 proxy。
    # 豁免表（回环地址 + 直连域名）与合成逻辑都在 app/core/net.py::configure_proxy。
    # ⚠️ **无条件调用**：`proxy` 为空时也要跑，否则「用户只改了直连域名」不会生效
    #    （模块级规则由它写入；环境变量那半在空代理下本就是 no-op）。
    # 用 `configure_proxy_from_config` 而不是在这里拆 fetch 字段：开发期脚本
    # （probe-models / check-models）也要同一条规则，拆两处必然有一处忘调。
    from app.core.net import configure_proxy_from_config
    configure_proxy_from_config(config)

    _init_logging(config)
    init_request_id_logging()  # 注入 RequestID 过滤器

    # 性能打点落盘 —— 必须排在 `Store(...)` **之前**：启动加载是启动路径上最慢的
    # 一步（索引一旦不可用就是全库扫描重建），恰恰是最该留下数据的地方。
    perf.setup(config.get("data_dir", "data"))

    # 「导入链花了多久」——从 `_BOOT_T0`（第三方 import 之前）到这里。与
    # `limo_startup.log` 的 spawn 时间戳相减，剩下的就是 PyInstaller bootloader。
    perf.record("startup.import", (_time.perf_counter() - _BOOT_T0) * 1000)

    # 凭据卫生自检 —— 位置有意义：配置已载（知道 data_dir 与 secrets_ref）、logger 就绪
    # （报得出来）、**早于任何业务写盘**（不会先写出明文再报警）。
    # ⚠️ 只报告、不阻断：明文凭据是**卫生问题**不是功能故障，为它拒绝启动等于让用户
    #    「升级后应用打不开」，而他从错误信息里也学不到该做什么。
    from app.core.config_io import startup_check as _startup_check
    _secret_problems = _startup_check(config)
    if _secret_problems:
        _secret_log = logging.getLogger(__name__)
        for _p in _secret_problems:
            _secret_log.warning("凭据自检：%s", _p)
        _secret_log.warning(
            "凭据自检：打开设置页点一次「保存」即可把明文凭据迁移到 DPAPI 加密存储"
            "（开发环境可先跑 scripts/migrate-secrets.py --check 看会改什么）")

    # 存储（这一步含索引加载 + 四类一次性迁移，慢的时候就是全库扫描 —— 计时留着）
    with perf.timer("startup.store"):
        app.state.store = Store(config.get("data_dir", "data"))

    # 适配器 + 引擎 + 插件（三步一起计时：2026-11-10 实测这一整段 0.7s，
    # 拆成三组只会让 perf.log 里的组数变多而看不出更多东西）
    with perf.timer("startup.engines"):
        from app.adapters import init_adapters
        init_adapters()
        app.state.adapters_ready = True

        # 引擎
        from app.engines import init_engines
        init_engines(config)
        # 加载用户插件（在 init_engines 之后，允许插件覆盖内置引擎）
        from app.engines.plugin_loader import init_plugins
        init_plugins(config)
        app.state.engines_ready = True

    # 预置示例文档（首次启动创建一次，用户删除后不再复活；置于引擎初始化之后，
    # 避免引擎初始化失败时 marker 已写导致示例文档永不创建）
    from app.core.sample_doc import seed_sample_doc
    seed_sample_doc(app.state.store)

    # Config 写入锁 — 防止并发 RMW 损坏 config.yaml
    app.state.config_lock = threading.Lock()

    # 全局并发控制 — 限制 LLM/引擎并发数，超限自动排队
    app.state.guard = ExecutionGuard(cloud_max=5, local_max=2)

    # 全文搜索引擎 — 从已有转录对齐索引（阻塞启动，所以「启动即可搜」仍然成立）
    from app.core.search import SearchEngine
    from app.generation.doc_text import search_index_text
    _search_engine = SearchEngine(config.get("data_dir", "data"))
    app.state.search_engine = _search_engine
    try:
        with perf.timer("startup.search_index"):
            # 结构升级（2026-10-26：单字 → 二字组）会丢弃旧索引，故**只在这里做** ——
            # `limo_cli --local` 也构造 SearchEngine，但它是只读工具，不能顺手 DROP 用户库。
            # 迁移后紧接着的 `sync` 就是数据来源，两步必须成对。
            _search_engine.migrate_schema()
            _transcripts = app.state.store.list_transcripts()
            def _get_content(tx_id: str) -> str:
                # 索引文本 = rawText + 最新版笔记，判据只有 `search_index_text` 一处
                # （与摄入 / 生成完成 / 编辑保存三个增量写点同源）。
                return search_index_text(app.state.store, tx_id)
            # ⚠️ `sync` 而不是 `rebuild`（2026-11-10）：全量重排每次启动都要把全库正文
            # 重新分词入库，185 篇的真库实测 3.4s（打包版 4.9s），占启动总时长的六成，
            # 而其中几乎没有一篇真的变了。对账的判据是每篇的内容指纹 —— 与 `index()`
            # 写入的是同一个函数、同一份入参，不会分叉。⚠️ `sync` 同样**阻塞**启动：
            # 挪到后台会改变「启动即可搜」这个既有语义，不是纯优化。
            _search_engine.sync(_transcripts, _get_content)
        # ⚠️ **不要在这里写 `import logging`**（2026-10-21 事故）：函数体内任意位置的
        # `import logging` 会让 `logging` 成为 `startup` 的**局部变量**，于是本函数里
        # 更早的那次读取（凭据自检分支，`logging.getLogger(__name__)`）抛
        # `UnboundLocalError` —— 后端启动即退，且**只在「配置里有明文凭据」的机器上触发**
        # （其余机器根本不进那个分支，本地永远复现不出来）。模块顶部第 5 行已有 import。
        logging.getLogger(__name__).info("Search index ready (%d docs)", len(_transcripts))
    except Exception as e:
        # ⚠️ 光打一行 warning 不够：`app.state.search_engine` 已在 try **之外**赋值，
        # 后续每次写入都会往这个半坏的库走，而用户侧看到的只是「搜不到东西」。
        # `note_error` 把原因记进引擎状态 → `GET /api/search/status` 能读到 →
        # 设置页能显示「索引不可用 + 原因 + 重建按钮」，而不是一句「没搜到」。
        _search_engine.note_error(f"启动重建失败：{e}")
        logging.getLogger(__name__).warning("Search index rebuild failed: %s", e)

    # 向量索引库（`vec.db`）— 与 `search.db` **异库**，理由见 `core/vector_store` 模块文档。
    # 这里**只构造，不建向量**：一次 embedding 往返会卡住启动，且用户没打开语义检索时
    # 我们不该花任何钱。构造失败不抛（VectorStore 内部接住），坏掉的 `vec.db` 不该让
    # 应用起不来。
    from app.core.vector_store import VectorStore
    app.state.vector_store = VectorStore(config.get("data_dir", "data"))

    # 向量子系统的启停（后台 worker + 查询融合层）**只有一处** ——
    # `services/vector_runtime.py`。⚠️ 刻意不在 startup 里内联判断：
    # 设置页的开关在运行时也要启停同一对东西，两处各写一遍迟早分叉
    # （最典型的是漏存 `vector_task` → 关掉开关后 worker 还在花钱）。
    from app.services.vector_runtime import sync_vector_runtime
    _runtime = await sync_vector_runtime(app)
    if _runtime["reason"]:
        logging.getLogger(__name__).warning("语义检索未启用：%s", _runtime["reason"])
    elif _runtime["enabled"]:
        logging.getLogger(__name__).info("向量索引 worker 已启动")

    # 对话侧检索重排（默认关）。与向量同款：**启停判据只有一处** ——
    # `services/rerank_runtime.py`，设置页的开关也调它。两处各写一遍的失效形态是
    # 「配置写着开着、`app.state.rerank_search` 是 None」，对话检索里一次都不重排，
    # 而界面上看不出任何异常。
    # ⚠️ 没有 `await`：它不起后台任务（理由见该模块文档）。
    from app.services.rerank_runtime import sync_rerank_runtime
    _rerank = sync_rerank_runtime(app)
    if _rerank["reason"]:
        logging.getLogger(__name__).warning("重排未启用：%s", _rerank["reason"])
    elif _rerank["enabled"]:
        logging.getLogger(__name__).info("对话侧检索重排已启用")

    # ── 任务队列（长操作托管）──
    # `{data_dir}/jobs.db` 是**独立文件**：`search.db` 有损坏自愈（删库重建），
    # 并进去的话一次自愈会连带清掉「上次那个安装到底成了没有」的唯一记录。
    #
    # ⚠️ 启动失败**不让应用起不来**（同 VectorStore 的取舍）：任务队列是增强，
    # 一条坏的 jobs.db 不该把整个知识库挡在门外。但也不静默 —— 报 error，且
    # `app.state.job_queue` 保持未设置，`/api/jobs` 会直接 500 而不是伪造空列表。
    try:
        from app.services.job_handlers import register_builtin_handlers
        from app.services.job_queue import JobQueue
        from app.services.job_store import JobStore

        _queue = JobQueue(JobStore(config.get("data_dir", "data")))
        # ⚠️ `config_getter` 传的是**函数**不是启动时的快照：任务可能在用户改完
        # 模型配置之后才排到（一次合成可以排在队列里十几分钟）。现状是 `/api/config`
        # 原地修改同一个 dict，快照也能用；传函数是让「哪天改成整体替换
        # `app.state.config`」不会静默变成「任务用着一份不存在的配置」。
        register_builtin_handlers(
            _queue,
            store=app.state.store,
            config_getter=lambda: app.state.config,
            guard=app.state.guard,
        )
        _recovered = await _queue.start()
        app.state.job_queue = _queue
        if _recovered["requeued"] or _recovered["failed"]:
            logging.getLogger(__name__).info(
                "任务队列恢复：重排队 %d 条，标记失败 %d 条",
                _recovered["requeued"], _recovered["failed"],
            )
    except Exception as e:  # noqa: BLE001 —— 见上方注释
        logging.getLogger(__name__).error("任务队列启动失败：%s", e)


@app.on_event("shutdown")
async def shutdown():
    """停止检索引擎与任务队列。

    具体的停法（`set()` 与 `cancel()` **两个都要**、以及为什么）住在
    `vector_runtime._stop_worker` 与 `JobQueue.stop`。
    """
    from app.services.rerank_runtime import shutdown_rerank_runtime
    from app.services.vector_runtime import stop_vector_runtime
    await shutdown_rerank_runtime(app)
    await stop_vector_runtime(app)
    queue = getattr(app.state, "job_queue", None)
    if queue is not None:
        await queue.stop()


@app.get("/health")
@app.get("/api/health")
async def health():
    return {"status": "ok", "version": "0.5.42", "started_at": app.state.started_at}


# 路由（files 在 ingest 之前——/files/{id}/original 比 /files/{id}/{name} 更具体，必须先匹配）
from app.routers import ingest, generate, config as config_router, capabilities, chat, model, process, files, export, conversations, plugins, references, epub, markdown_edit, folders, synthesis, classify, jobs, sources
app.include_router(jobs.router, prefix="/api")
app.include_router(folders.router, prefix="/api")
# 自动分类（preview 只建议不写、commit 一次写盘）——紧邻 synthesis，同属「文档库批量动作」
app.include_router(classify.router, prefix="/api")
app.include_router(markdown_edit.router, prefix="/api")
app.include_router(references.router, prefix="/api")
app.include_router(epub.router, prefix="/api")
app.include_router(synthesis.router, prefix="/api")
app.include_router(plugins.router, prefix="/api")
app.include_router(sources.router, prefix="/api")
app.include_router(files.router, prefix="/api")
app.include_router(ingest.router, prefix="/api")
app.include_router(generate.router, prefix="/api")
app.include_router(config_router.router, prefix="/api")
app.include_router(capabilities.router, prefix="/api")
app.include_router(chat.router, prefix="/api")
app.include_router(model.router, prefix="/api")
app.include_router(process.router, prefix="/api")
app.include_router(export.router, prefix="/api")
app.include_router(conversations.router, prefix="/api")
from app.routers import search
app.include_router(search.router, prefix="/api")
# CLI 只读接口（`limo` 命令行消费）——底层同一个 QueryService，形状是 Page/Artifact 契约
from app.routers import cli as cli_router
app.include_router(cli_router.router, prefix="/api")

# ── 日志查看端点 ──

from fastapi.responses import JSONResponse as _JSONResponse

@app.get("/api/perf")
async def view_perf():
    """进程内性能打点 —— 打开看一眼用的，重启清零。

    只读端点，不加 `X-LiMo-Client` 守卫（那条守卫是给**有副作用**的 GET 用的）。
    跨会话的趋势看 `{data_dir}/perf.log`（JSON Lines，按天滚动保留 14 天）。
    """
    data = perf.snapshot()
    data["startedAt"] = getattr(app.state, "started_at", None)
    return data


#: 前端可以回报的打点名 —— **白名单，不是自由字段**。
#:
#: 为什么要有白名单：`POST /api/perf/client` 是唯一一个由浏览器决定打点名与数值的
#: 入口。自由字段等于把 perf.log 的分组键交给调用方 —— 一个写错的循环就能把
#: `_MAX_GROUPS`（200）占满，此后后端自己的启动打点全部**静默丢弃**（`record` 在
#: 组数超限时直接 return，不报错）。加新点名时改这里，不要放开成任意字符串。
_CLIENT_PERF_NAMES = {"startup.frontend_interactive"}


@app.post("/api/perf/client")
async def record_client_perf(request: Request):
    """前端回报一个打点（目前只有「首屏可交互」），落进**同一份** perf.log。

    为什么要这个端点：`/health` 200 之后到用户能点界面之间还有一段，那段只存在于
    前端（React 挂载、布局、后端就绪后的首屏渲染），后端量不到。判据与测量方式见
    `frontend/src/lib/bootTiming.ts`（**不是** `DOMContentLoaded` —— 那时界面还
    可能被加载屏盖着、按钮点了没反应）。

    落盘统一走 `perf.record`：与后端那几段（`startup.import` / `startup.engines` /
    `startup.search_index`）住同一份 JSONL，看趋势时不必另开一个文件对时间。
    ⚠️ 附带 `backendUpMs`（后端自己从 boot 到收到这条回报的时长）：两边的时钟
    不同源，这个字段是核对「前端那条数是不是与后端同一次启动」的锚点。
    """
    ensure_trusted_request(request)
    try:
        body = await request.json()
    except Exception:
        raise AppError("BAD_PERF_BODY", "打点请求体不是合法 JSON", status_code=400)
    if not isinstance(body, dict):
        raise AppError("BAD_PERF_BODY", "打点请求体必须是对象", status_code=400)

    name = str(body.get("name") or "")
    if name not in _CLIENT_PERF_NAMES:
        # 不回显调用方给的名字 —— 那会把任意字符串写进日志
        raise AppError("BAD_PERF_NAME", "未知的打点名", status_code=400)
    try:
        ms = float(body.get("ms"))
    except (TypeError, ValueError):
        raise AppError("BAD_PERF_MS", "ms 必须是数字", status_code=400)
    # 负值只可能是前端时钟接错；上限 10 分钟 —— 再慢也不是「首屏」了，是用户没关过页面
    if not (0 <= ms <= 600_000):
        raise AppError("BAD_PERF_MS", "ms 超出合理范围", status_code=400)

    perf.record(name, round(ms, 1), source="frontend",
                backendUpMs=round((_time.perf_counter() - _BOOT_T0) * 1000, 1))
    return {"ok": True}


@app.get("/api/logs")
async def view_logs(request: Request):
    """返回内存中的日志缓冲区（最近 N 条），供前端日志面板调用

    支持 level（error/warning/info/debug/all）与 search（msg 关键字/request_id 子串）过滤。
    search 在切片前过滤——对全量 1000 条 buffer 搜索，而非最近 N 条。
    """
    try:
        lines = int(request.query_params.get("lines", 200))
    except ValueError:
        lines = 200  # 非数字参数防御（此前裸 int() 抛 ValueError → 500）
    level = request.query_params.get("level", "all")
    search = request.query_params.get("search", "").strip().lower()
    buf = getattr(request.app.state, 'log_buffer', [])
    entries = list(buf)
    if level != "all":
        entries = [e for e in entries if e["level"] == level]
    if search:
        entries = [e for e in entries if search in e["msg"].lower()]
    entries = entries[-lines:]
    return _JSONResponse({"logs": entries, "total": len(buf), "returned": len(entries)})


if __name__ == "__main__":
    # sys.stdout / sys.stderr 的 None 兜底已在模块顶部完成（faulthandler 之前）——
    # 这里不再重复，避免同一判据两处实现。
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=7413)
