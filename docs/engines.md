# 引擎系统

> 本文是 [CLAUDE.md](../CLAUDE.md) 里「引擎系统」一节的正文，2026-11-07 外移。
> 读者是要加引擎 / 改引擎绑定 / 动插件三族契约的人。
> 注册与分派细节另见 [architecture.md](architecture.md) 的 Layer 1 与 [plugins.md](plugins.md)。

`app/engines/__init__.py` → `EngineRegistry.register()`。五类引擎：
- ASR：bcut-asr（B站必剪，免费云转写）→ dashscope-asr（云端 Paraformer）→ deepseek-asr（2026-11-14，DeepSeek `POST /v1/tools/asr`，需 Key，见本节末尾）。faster-whisper 已从内置移除（本地转写需自行安装；官方模板 [faster_whisper_plugin.py](../backend/plugins/examples/faster_whisper_plugin.py)，进程外 + 一键装依赖）
- OCR：dashscope-ocr（云端，需 API Key，model_name 透传，`engine_bindings.ocr` 可绑 OCR 专用模型）→ deepseek-ocr（2026-11-14，DeepSeek `POST /v1/tools/ocr`，需 Key，见本节末尾）。OCR 名称检测（2026-08-04）：`_PROVIDER_IMAGE_RULES` dashscope 匹配 `ocr` → qwen3.5-ocr 等自动标 image（生成时「OCR 模型」可选到图片转文字小模型）；检测结果用户可手动取消/标记（updateModel capabilities）。默认绑定：未绑定时自动绑 `qwen-vl-ocr-latest`（图片转文字专用）。Tesseract 已从内置移除（2026-08-02，体积修剪 + 插件化方向），无 dashscope key 时本地 OCR 能力消失，扫描件出占位文本；需本地 OCR 请装三方插件参考模板 `backend/plugins/examples/tesseract_plugin.py`
- Doc（全 MIT/BSD，AGPL 引擎不内置）：
  - pypdfium2（BSD-3，默认）：C 引擎直读文字 + 嵌入原图，毫秒级。pdfplumber (MIT) 辅助表格提取。docling 已移除（2026-08-03，依赖 torch ~2GB 无法打包，打包版一直不可用）
  - pdf-image（2026-08-04）：整体转图片，渲染每页为 PNG 嵌入 markdown（供 OCR/多模态），绑定 `doc:pdf` 替代文字提取，对纯图片/扫描 PDF 更稳（绕开提取嵌入图的坏图问题）；document.py 跳过其重复渲染+OCR
  - markitdown（MIT）：Office/EPUB 转 Markdown
  - python-docx / python-pptx / openpyxl / epub-container（自研，2026-08-26 替代 ebooklib）：各格式专用引擎
- Embedding（2026-10-26，语义检索；阶段 1–4 全部落地，见「文档库」段的语义检索条目）：两个引擎，`dashscope-embedding`（`text-embedding-v4`，1024 维，云端，零新依赖）+ `local-bge-small`（[embedding_local.py](../backend/app/engines/embedding_local.py)，bge-small-zh-v1.5 ONNX int8，512 维，免费 / 零外发，`is_local=True`）。
  - ⚠️ 本地引擎有两种形态（2026-10-27 起）：内置 `embedding_local.py`（源码版零安装可用）+ 进程外插件版 [local_embedding_plugin.py](../backend/plugins/examples/local_embedding_plugin.py)（`EmbeddingPlugin` 基类 + 常驻子进程，打包版靠它，冻结的 exe 没 pip，内置那份补不了依赖）。两者 `name` 同名（`local-bge-small`）、`model_id` / 维度 / 默认模型目录一致 ⇒ 插件覆盖内置且向量库不必重建。
  - ⚠️ 它不是 `EnginePlugin` 而是 `EmbeddingPlugin` 子类（2026-10-27 单开）：`process(file_path)` 是「一个文件 → 一段文本」，装不下「一组文本 → 一组向量」；而「进程外每次 Popen 加载 3–5 秒撞 `QUERY_TIMEOUT = 3.0`」由常驻子进程 + NDJSON over stdio 解决（不是每次起进程）。扫描 / 门控 / 启用 / 卸载 / 一键装依赖全部复用。
  - ⚠️ 口子原则的实质（重依赖不进打包）仍由「`onnxruntime`/`tokenizers` 不在 `pyproject.toml`、模型 22.8MB 不随包」满足。
  - ⚠️ 三个可选钩子 `precheck()` / `warmup()` / `release()` 刻意不进本 Protocol（`runtime_checkable` 加成员会让云端引擎不再满足），消费方用 `getattr`，归属见「公共常量的家」表。
  - ⚠️ 与前三类性质不同，asr/ocr/doc 是「文件 → 文本」、受 `engine_bindings` 子场景管辖；embedding 吃文本吐向量，前端不渲染它（各处按具体 category 取，无「遍历所有类别」的消费方）。
  - ⚠️ 刻意不继承 `core.protocols.Engine`（那个 ABC 的 `execute()` 对本类是永不被调用的空壳）→ [`engines/embedding_base.py`](../backend/app/engines/embedding_base.py) 用 Protocol。
  - ⚠️ 三条契约（`test_embedding_engine.py` 逐条钉住）：按 `resp.data` 的 `index` 重排（端点带 index 但不保证有序，按返回顺序 append = 文本与向量错位、零报错）/ 已 L2 归一化（余弦退化成点积；归一化住协议模块，两份实现会在极小模长上分叉）/ 空输入返回空且不发起调用。
  - ⚠️ Key 的抛点在 `client` property 不在 `__init__`（无条件注册，设置页要在没 Key 时也能列出）；`max_retries=0`（重试纪律归上层）。
  - ⚠️ 阶段 1 不写 `engine_models` / `engine_bindings`，没人绑定 = 等于不存在，写进去会让末尾那次 `save_config` 判定翻转。详见 [search-retrieval.md](search-retrieval.md) §3.1 / §六
- Rerank（2026-10-29，检索重排；默认关，四臂实验已裁决「不采纳」，见 [search-retrieval.md](search-retrieval.md) §九 / §9.9）：两个引擎，`dashscope-rerank`（`gte-rerank-v2`，云端，按 token 计费，零新依赖）+ `local-bge-reranker`（只有插件模板 [rerank_plugin.py](../backend/plugins/examples/rerank_plugin.py)，需自装）。
  - ⚠️ 它解决的不是「召回不够」而是「排第一那篇不对」：RRF 之后 H@50 已是 100%（好东西全在池里），H@1 却与字面并列最低，重排只在已取到的候选里重排，所以 H@50 必须逐字不变（这是实验的第一条自证不变式）。
  - ⚠️ 与「加权 RRF `0.8/1.2`」是两个不同的东西：加权改的是候选分布（H@1 +11.3pp 而 H@5 掉 4.5pp），重排不动候选，两者必须分臂测，只看「A0 → rerank」会把加权那 11.3pp 算成 rerank 的收益。
  - ⚠️ 本族是 `RerankPlugin` 子类不是 `EnginePlugin`：`process(file_path)` 装不下「一个查询 + 一组候选 → 一组 `[下标, 分数]`」；常驻子进程的理由同 embedding（544MB 权重冷读几十秒，撞 `RERANK_TIMEOUT = 5.0`）。
  - ⚠️ 三条契约（`test_plugin_rerank.py` 逐条钉住）：`results` 的第一个数是「入参下标」不是「结果里的新位置」（搞反 = 整张排名表错位，而每行看起来都合法 ⇒ 越界/重复必须显式抛）/ 空输入返回 `[]` 且连子进程都不拉起 / 允许只返回前 k 条（`top_n` 语义，尾部由调用方按原序补齐，不许补假分数凑满）。
  - ⚠️ `max_documents = 500` 是实测的服务端硬上限（500 条 200 / 501 与 800 条 400），不是调优旋钮。
  - ⚠️ 必须用 `AioTextReRank`：同步版走 `requests`，在事件循环里调它会把 SSE 心跳与 worker 的 await 一起阻塞。
  - ⚠️ 只挂对话侧（`/api/search` 是 250ms 防抖逐字联想，接了 = 打四个字发四次计费请求），判据与 `rewrite_queries` 逐字相同 ⇒ `rerank_enabled` 的语义是「对话侧检索重排」。
  - ⚠️ 隐私面与向量检索完全不同：向量只上 query 的向量，重排把候选文档正文发到云端并计费（最多 50 × 480 字），设置页文案必须写这一条。
  - ⚠️ 候选文本用 `bodies()` + `rerank_window(width=480)` 二字组密度选窗，绝不能复用 `_make_snippet`（中文无空格查询下它恒返回正文开头，后果不是报错而是系统性压低实测收益，最坏让实验得出假阴性）。
  - ⚠️ 不落盘 ⇒ 没有向量那种身份四元组，换模型不必重建；`RerankPlugin` 也刻意不覆写 `_verify_ready_locked`（口径不符不会静默污染数据）。
  - ⚠️ `fused_search` 的 `rerank` 是顶层键不塞进 `semantic`（否则「向量路失败」与「重排失败」共用同一个 `error`）。
  - ⚠️ 实验结论（15 题方向性）：`B+W` 的 H@1 比 `W` 低 20pp、MRR 低 13.8pp，`B` 也不如 `A0` ⇒ 净损害。同轮查出并修掉一个真缺陷：库 93% 文档 `rawText` 是字幕 JSON，被直接切窗喂 cross-encoder（修复让 H@5 从 73.3% 拉回 86.7%，但不足以反转结论）。
  - ⚠️ `H@5` 会变、只有 `H@50` 必然不变，「不动候选」说的是池子里成员没变，不是前五名还是那五篇
- 插件引擎：AGPL 引擎（pymupdf4llm）以插件形式进程外加载（`~/.limo/plugins/`，command 指向子目录 venv 隔离依赖），`plugin_loader.py` 动态注册进 EngineRegistry，capabilities 的 fileTypeMap 自动追加。向量化插件（`EmbeddingPlugin` 子类 → `_PluginEmbeddingAdapter`，2026-10-27）同样注册进 EngineRegistry，但 `category=embedding` 不进 fileTypeMap，它出现在 设置 → 通用 → 检索索引 的引擎下拉（`_embedding_models` 只读 `display_name`/`model_id`/`dimension`/`is_local`/`precheck()` ⇒ 前端零改动）。重排插件（`RerankPlugin` → `_PluginRerankAdapter`，2026-10-29）同款，`_rerank_models` 少读一个 `dimension`。
  - ⚠️ 适配器分派表是 `_RESIDENT_ADAPTERS = {"embedding": …, "rerank": …}`（`plugin_loader.py`），不在表里的 category 一律落 `_PluginEngineAdapter`（doc 契约），这正是「加一个族必须同时改 `ENGINE_CATEGORIES` 和这张表」的原因：漏了后者时插件会被静默注册成功，形状合法、零报错，而每次调用都在要求一个它永远收不到的文件路径

引擎绑定通过 `engine_bindings` 动态 key 分配，doc 拆为子场景（`doc:pdf` / `doc:word` / `doc:ppt` / `doc:excel` / `doc:epub`，text 变体引擎已删除无意义），设置页可独立配置。绑定值支持字符串/数字/列表三种格式，`init_engines` 启动时清理失效 key 与无效 id。

## DeepSeek 两台引擎（2026-11-14）

源码 [ocr_deepseek.py](../backend/app/engines/ocr_deepseek.py) 与 [asr_deepseek.py](../backend/app/engines/asr_deepseek.py)，厂商条目 `engine_providers[id="deepseek"]`（`builtin_models` 两条：`deepseek-ocr` / `deepseek-asr`）。

注册名必须等于 `model_name`。两个解析器（`adapters/document.py::_resolve_ocr_engine`、`adapters/video.py::_resolve_asr_engine`）只对 dashscope / bcut 改写引擎名，其余厂商直接 `EngineRegistry.get(category, model_name)`。名字不一致时引擎已注册却永远解析不到，日志里只有一句「绑定链为空」。

OCR：`purpose` 固定 `text_recognition`。另一个取值 `rich_layout_recognition` 多返回的是版面坐标，文本内容不变；把「表格模式」映射过去等于赋予接口一个不存在的语义。`supported_modes` 因此只有 `extract` / `table` / `digitize`，没有 `understand`，这个接口不产出描述。响应 `pages[].text` 按 `index` 排序后拼接，`<｜ref｜>` / `<｜box｜>` 标记整体摘掉（坐标没有消费方，留着会进生成稿、导出与全文索引）。`finish_reason == "length"` 记 warning，不往正文插占位。

ASR：接口只收 16-bit PCM WAV / Ogg Opus、单段 ≤120 秒 / ≤8MiB，而适配器交给引擎的是 16k 单声道 MP3。
⚠️ 这个「交给引擎的一律是 16k 单声道 MP3」是 2026-11-18 定下的统一约定：此前有「源文件已经是 mp3/m4a/aac/opus 就跳过 ffmpeg」的捷径，等于把源格式当成引擎能吃的格式，而三家引擎的白名单各不相同。现在本地音频与下载音频都无条件转码（`adapters/video.py::_extract_audio`），判据回到「ffmpeg 能解就能收」，加引擎不必再改格式表。转码与切段用一条 ffmpeg 命令（`-f segment -segment_time 110`），110 秒而不是 120 秒是给两条限制都留余量（110 秒 16k WAV 约 3.5MB）。时间轴按每段响应的 `duration_ms` 累加，缺了按 WAV 体积估算；一律按 110 秒加会让越靠后的段偏得越多。超过 110 秒的素材会产生多次请求，按音频时长计费。单段失败整体抛错，不跳段，跳段会产出中间缺一截的转录，界面上看不出来。

Key 在调用时注入，不在注册时定死。引擎在 `init_engines(config)` 里注册成单例、Key 是那一刻读的，所以用户后填的 Key 只有靠 [credentials.py](../backend/app/engines/credentials.py) 在调用前补到副本上才生效。三个消费点（`adapters/document.py` 扫描件 OCR、`adapters/video.py` ASR、`routers/process.py` 手动 OCR）必须同时用它。Key 的解析顺序（显式 → `agent_tools.search` → `providers` → `engine_providers`）住在 [core/deepseek_api.py](../backend/app/core/deepseek_api.py)，与联网搜索共用同一份。
