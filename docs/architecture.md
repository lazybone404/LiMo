# 分层架构

这份文档写于 2026-07-10，2026-08-14 更新过引擎、路由、配置和错误体系。它讲每一层是什么、有哪些模块、模块之间怎么交互、关键设计决策和已知陷阱。

---

## 设计哲学

- 口子原则：核心只保留轻量、稳定、可控的能力；重依赖、有协议风险、难维护或有法律风险的能力走插件口子（`~/.limo/plugins/`）。已经落地的是 whisper、Tesseract、docling 移出核心，pymupdf4llm 改为进程外插件。详见 [CLAUDE.md](../CLAUDE.md)。
- 失败显式化：引擎绑定只取第一个，失败直接报错，没有引擎降级链；扫描件 OCR 失败时，占位文本要带原因。

---

## 总览：六层管道

```
┌──────────────────────────────────────────────────────────┐
│ Layer 0: 输入层                                           │
│ PipelineInput → Adapter.accept() → Adapter.adapt()       │
│ 6 个适配器：Video / Arxiv / Document / Image / Webpage / Text │
├──────────────────────────────────────────────────────────┤
│ Layer 1: 转录层                                           │
│ Engine.bind() → Engine.transcribe() / .process()         │
│ 内置引擎：ASR×3 / OCR×2 / Doc×7（+插件引擎）               │
├──────────────────────────────────────────────────────────┤
│ Layer 2: 存储层                                           │
│ Store — 文件系统 + JSON 索引                             │
│ Transcript / MarkdownView / ProcessResult / Conv         │
├──────────────────────────────────────────────────────────┤
│ Layer 3: 生成层                                           │
│ Generator + PromptBuilder + ContentPreparer              │
│ 双产物并行（notes + polished），SSE 流式输出               │
├──────────────────────────────────────────────────────────┤
│ Layer 4: 处理层                                           │
│ Process (图片 OCR/表格/数字化/理解)                        │
├──────────────────────────────────────────────────────────┤
│ Layer 5: 导出层                                           │
│ Markdown → HTML / MD / DOCX / PDF / ZIP / Mindmap        │
│ Pygments 高亮 + KaTeX 渲染 + GFM 预处理                    │
└──────────────────────────────────────────────────────────┘
         │
    ┌────┴────┐
    │ 横切关注 │
    │ Concurrency │ Config │ Logging │ Errors │ Security │
    └─────────┘
```

---

## Layer 0：输入层

### 6 个适配器

| 适配器 | 文件 | 输入 | accept() | adapt() | 引擎依赖 |
|--------|------|------|----------|---------|---------|
| Video | `adapters/video.py` | URL/文件(.mp4/.mkv) | URL 含视频平台 | yt-dlp 下载 → ASR | ASR |
| Arxiv | `adapters/arxiv.py` | arXiv URL | 正则匹配 abs/pdf | 换成 PDF 链接 → 委托 Document | Doc(+OCR) |
| Document | `adapters/document.py` | URL/文件(.pdf/.docx/.pptx/.xlsx/.epub) | 扩展名匹配 | 引擎提取文字 | Doc(+OCR) |
| Image | `adapters/image.py` | URL/文件(.png/.jpg) | 扩展名匹配 | 保存原图 + 元数据 | OCR |
| Webpage | `adapters/webpage.py` | URL(http/https) | HTML 内容检测 | trafilatura 提取正文 | 无 |
| Text | `adapters/text.py` | 纯文本/Markdown | 兜底，始终 accept | 直接通过 | 无 |

### 协议

```python
class PipelineAdapter(Protocol):
    def accept(self, input: PipelineInput, config: dict) -> bool: ...
    async def adapt(self, input: PipelineInput, config: dict, pg) -> AdapterOutput: ...
```

### 路由

注册顺序决定优先级：Video、Arxiv、Document、Image、Webpage、Text（兜底）。`AdapterRegistry.register()` 存的是类，`route()` 命中前实例化，一请求一实例，防止并发导入共享 `cookies`、`_engine_config` 和 `cancel_event`。2026-08-02 从单例改为存类实例化。

### 关键决策

- URL 去重：`find_by_url` 在请求到达时拦截，Store 拒绝写入重复 URL。
- 内容去重：SHA256 contentHash 在提取正文后拦截。
- 空文本防护：TextAdapter 检查 `text.strip()` 非空，避免两个空导入产生相同的 SHA256 碰撞。
- SSRF 防护：WebpageAdapter 必须调用 `validate_url()`。此前漏过，已修复。

### 陷阱

- 新增适配器必须加 SSRF 校验。
- 适配器失败要 `raise FatalError`，不要返回 `AdapterOutput(engine="none")`。video.py 的两处已修。

---

## Layer 1：转录层

### 引擎注册表

```python
EngineRegistry.register("asr", "bcut-asr", BcutASREngine(...))
EngineRegistry.register("doc", "pypdfium2", PyPdfium2Engine(...))
EngineRegistry.register("ocr", "dashscope-ocr", DashScopeOCREngine(...))
```

插件引擎用于 AGPL 隔离。`plugin_loader.py` 从 `~/.limo/plugins/` 加载 `EnginePlugin` 声明，进程外 subprocess 模式，command 指向子目录 venv，动态注册进 EngineRegistry。capabilities 的 `fileTypeMap` 会按插件的 `file_types` 自动追加。

`self.capabilities` 声明引擎能做什么：`text`、`table`、`image`、`pdf`、`office`。

### 内置引擎

| 类别 | 引擎 | 类型 | capabilities |
|------|------|------|-------------|
| ASR | bcut-asr | 免费云 | text |
| ASR | dashscope-asr | 云端 | text |
| ASR | deepseek-asr | 云端 | text |
| OCR | dashscope-ocr | 云端 | text |
| OCR | deepseek-ocr | 云端 | text |
| Doc | pypdfium2 | 本地 | text, table, image, pdf |
| Doc | markitdown | 本地 | text, table, image, office |
| Doc | python-docx | 本地 | text, table, image, office |
| Doc | python-pptx | 本地 | text, table, office |
| Doc | openpyxl | 本地 | text, table, office |
| Doc | epub-container | 本地 | text（EPUB 章节） |
| Doc | pdf-image | 本地 | image（每页渲染 PNG 嵌入 MD，供 OCR 或多模态使用） |
| Doc（插件） | pymupdf4llm | 进程外 | text, table, image, pdf |

Doc 引擎源码已经拆成独立文件：`doc_types.py`、`doc_markitdown.py`、`doc_docx.py`、`doc_pptx.py`、`doc_excel.py`、`epub.py`，以及包含 PyPdfium2Engine 的 `docling.py`。pdfplumber 是 pypdfium2 的表格辅助，不单独注册。DoclingEngine 在 2026-08-03 移除，因为 torch 约 2GB，无法打包，打包版一直不可用。text_only 变体引擎也已删除。AGPL 引擎不内置，pymupdf4llm 和 tesseract 以插件形式加载。

pdf-image 是 2026-08-04 新增的引擎。它绑定 `doc:pdf`，替代文字提取，用 pypdfium2 把每页渲染成 PNG 嵌入 Markdown，供 OCR 或多模态使用。对纯图片和扫描 PDF 更稳，绕开了「提取嵌入图的坏图」问题。`document.py` 会跳过它的重复渲染和 OCR，因为图片已经内嵌。

### TranscriptResult 契约

ASR 引擎统一返回这个类型，bcut、dashscope 和 deepseek 都用它。它从已经移除的 faster-whisper 抽离而来。

```python
@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str

@dataclass
class TranscriptResult:
    language: str
    duration: float
    segments: list[TranscriptSegment]   # 时间轴（视频）
    full_text: str = ""                 # 拼接全文
```

Doc 引擎没有统一数据类，各引擎直接产出 Markdown 字符串和媒体清单，由 `_resolve_doc_engine` 分发后进入 `save_transcript`。

### 引擎绑定

通过 `engine_bindings` 配置，按子场景绑定：

```yaml
engine_bindings:
  asr: dashscope-asr
  ocr: dashscope-ocr
  doc:pdf: pypdfium2
  doc:word: python-docx
  doc:ppt: python-pptx
  doc:excel: openpyxl
  doc:epub: epub-container
```

保存用增量合并：保存 OCR 绑定不会删除 ASR 绑定。`null` 表示不修改，`[]` 表示清除绑定。

### 子场景拆分

文档类型按扩展名拆成子场景，各有独立的引擎链：

| 扩展名 | 子场景 | 引擎优先级 |
|--------|--------|-----------|
| .pdf | `doc:pdf` | 绑定链 → 扩展名兜底 pypdfium2 |
| .docx | `doc:word` | python-docx → markitdown |
| .pptx | `doc:ppt` | python-pptx → markitdown |
| .xlsx | `doc:excel` | openpyxl → markitdown |
| .epub | `doc:epub` | epub-container → markitdown |

绑定值支持三种格式：字符串，直接查注册表；整数，表示 engine_models id；列表，旧格式，取首个。`init_engines` 启动时会清理失效 key 和无效 id，回退到默认引擎。绑定只取第一个可用引擎，失败直接报错，引擎自动降级已经移除。扩展名兜底是默认行为。

### 五类文档差异

这张表合并自已经删除的 doc-transcript-design.md。它对比 Word、PPT、Excel、EPUB 的提取策略和产物差异。

| 维度 | PDF | Word | PPT | Excel | EPUB |
|------|-----|------|-----|-------|------|
| 转录引擎 | pypdfium2 | python-docx | python-pptx | openpyxl | epub-container |
| 转录产物形态 | 文字+表格+图片 MD | 文字+表格+图片 MD（文档流） | 按 Slide N 要点 MD | 按 sheet 表格 MD | 按章节 MD |
| 转录主要问题 | OCR 错字/表格错位 | 断段/标题层级不准 | 要点碎片化 | 纯数据无叙述 | 内容量巨大 |
| 内容组织 | 按 Page N | 按文档流（标题层级） | 按 Slide N | 按 sheet | 按章节 |
| 笔记风格 | IMRaD/商务/教程/会议 | 商务/会议/精要 | 商务/教程/精要 | 数据摘要/详细 | 精要/教程/精简 |
| 整理版原文重点 | 表格修正+OCR 修正+公式 | 段落还原+标题修正+表格格式化 | 要点合并+备注 | 表格规范化 | 章节保留+去噪音 |
| 特殊格式选项 | 公式集/参考文献 | toc/summary | — | — | 天然 TOC |
| 上下文超限风险 | 低 | 低 | 低 | 中（大表格） | 高 |

提取策略要点：Word 按文档流顺序组织，没有页的概念，标题层级分段，合并单元格用 `colspan` 和 `rowspan` 标注，文本框加 `[文本框]` 前缀。PPT 天然有页结构，每页标题加要点，演讲者备注是额外上下文。Excel 每个 sheet 一张 MD table，笔记本质是数据分析结果。EPUB 内容量大，需要分章处理。

### 引擎评判标准

判断引擎好坏只看职责是否兑现。每个引擎通过 `self.capabilities` 声明自己能做什么：`text` 要求按阅读顺序提取文字并保留标题层级；`table` 要求表格正确转成 MD；`image` 要求嵌入的位图全量提取；`pdf` 和 `office` 表示对应格式支持。宣称了就必须做到，做不到就从 capabilities 里移除，这是及格线。引擎实例用 `copy.copy()`，防止 api_key 串用。

### 关键决策

- 线程安全：引擎实例 `copy.copy()` 防 api_key 串用，多请求并发时各用各的。
- Tesseract 移除：本地 OCR 在 2026-08-03 从内置移除，为了修剪体积并插件化。需要本地 OCR 就走三方插件模板 `examples/tesseract_plugin.py`。
- 模糊帧过滤：`frame_quality.py` 用 Laplacian 方差、熵和边缘密度丢弃低质量帧。

---

## Layer 2：存储层

### 目录结构（v3，按文档聚合）

```
data/
├── index.json                  # v3 索引（transcripts 含 dir_name + source_file_path）
├── config.yaml / config.yaml.bak
├── search.db                   # SQLite FTS5 全文索引（见下方「全文搜索」）
├── files/                      # 原始文件按 hash 存，不变
│   └── {hash12}/{filename}
├── conversations/              # AI 对话，不变
│   └── {prefix}/{id}.json
└── {title}-{6位hex}/           # ★ 一文档一目录
    ├── transcript.md           # rawText（Markdown 或 image JSON）
    ├── notes/                  # 版本归档：一版一文件、全部保留不设上限
    │   ├── v1.md               # 首行自证头是该版的持久真相（生成时间/模型/参数/版本号）
    │   └── v2.md               # 最新版 = max(N)；生成追加、编辑就地覆盖当前版
    ├── polished/               # 同上（{mode}/v{N}.md）
    ├── process/                # 图片处理结果（同 mode 覆盖，不版本化）
    │   └── {mode}.md           # extract/table/digitize/understand
    └── assets/                 # 图片资源（img_*.png / cover / original / screenshot_*）
```

### 全文搜索

`core/search.py` 的 `SearchEngine` 用 SQLite FTS5 建全文索引。表是 `transcripts_fts(id UNINDEXED, title, body UNINDEXED, toks, tokenize='unicode61')`，`search.db` 与文件系统存储互补。关键词全文搜索已经实现，语义检索见 [search-retrieval.md](search-retrieval.md)。

- 写入：摄入、重转录、生成完成、编辑保存时调用 `engine.index(tx_id, title, 索引文本)`，增量更新，先删后插。删除文档调 `delete`。启动时 `sync()` 按内容指纹对账，只重排变了的篇目，不是全量重建。理由和实测数字见 [search-retrieval.md](search-retrieval.md) §1.3。
- 中文处理：FTS5 的 `unicode61` 不处理中文分词，所以索引侧把二字组写进 `toks` 列，「机器学习」变成「机器 器学 学习」，查询侧同样拆二字组并用 `OR` 连接。用 `AND` 等于一票否决，语义型查询会归零。
- 三列分工：`title` 和 `toks` 参与匹配；`body` 是 `UNINDEXED` 的原文副本，摘要从 `body` 取。`snippet()` 只能读被索引的列，从 `toks` 取出来会是二字组串，不可读。
- 端点：`GET /api/search?q=&limit=`，实现在 `routers/search.py`，前端入口是 DocLibrary 顶栏的 `SearchBar.tsx`，与「搜意思不搜字」并列。

其他落盘约定：

- 目录命名是 `{sanitized_title}-{6位hex}`，标题变更时重命名目录，冲突时循环追加序号。
- Markdown 文件用相对路径 `assets/xxx` 引用图片，Typora 和 Obsidian 直接打开可渲染。
- 磁盘相对路径转成 API 绝对 URL，由 `rewrite_asset_urls(content, tx_id)` 统一改写，函数在 `app/storage/store.py`，所有内容类 API 返回前调用。
- 删除文档等于 `rmtree(doc_dir)`，产物自然清理。

### Store 接口

```python
class Store:
    # Transcript（rawText 在 {doc_dir}/transcript.md，元数据在 index.json）
    get_transcript(tx_id) -> dict | None
    save_transcript(tx) -> bool           # 含去重检查
    save_transcript_full(tx_data) -> bool # 覆盖 + 标题变更时重命名目录
    find_by_url(url) -> dict | None       # URL 去重
    delete_transcript(id) -> bool         # rmtree(doc_dir)

    # Markdown（版本归档：{mode}/v{N}.md，一版一文件）
    get_markdown(id) -> str | None        # 路径由该条目自己的 (mode, version) 决定
    get_markdowns_by_transcript(tx_id, mode="", version=None) -> list  # 版本降序，[0] = 最新
    save_markdown(mv, file_meta=None, *, replace_version=None, expected_hash=None) -> bool
    #   replace_version：None = 追加新版；N = 就地覆盖第 N 版
    #   expected_hash：编辑的乐观锁（上一条的 diskHash）；对不上抛 MD_EDIT_CONFLICT（409）

    # Process（{doc_dir}/process/{mode}.md）
    get_process_result(id) -> str | None
    get_process_results(tx_id) -> list
    save_process_result(result) -> str

    # Conversation（不变）
    get_conversation(conv_id) -> dict | None
    list_conversations() -> list
    save_conversation(conv) -> str
```

### 并发安全

`threading.Lock` 保护 RMW 操作。读取索引、修改、写回这一串必须是原子的。

### 关键决策

- 版本归档从 2026-10-10 起使用，前身是「两版制」。同一个 mode 的每一版独立归档到 `{mode}/v{N}.md`，全部保留，不设上限。文件头是真相，index 只是缓存，删掉 index 重建后版本序和生成时间仍然在。生成追加新版，编辑用 `replace_version` 就地覆盖当前版，不产生新版本。切换版本是纯视图操作，所以没有「当前版指针」。
- 索引重建由 `_rebuild_index` 扫描根目录里含 `transcript.md` 的目录反推。有四类字段无法从磁盘重推，它们各自有真相源，重建是去读这些源，不是事后补救：
  - 文件夹归属、标签、创建时间、来源，住在 `{doc_dir}/meta.json` 和 `{root}/folders.json`。恢复主键是 `dir_name`，不是文档 id，因为重建会用正文 sha256 重推 id，必然变化。刻意不从 `index.json.bak` 回落，那份存的是损坏原文，留它是给人抢救用的，捞不出东西。
  - 产物的版本序、生成时间、风格，读各自文件头的自证头。2026-10-10 之前，删一次 index 就会全丢。
  - 真相文件由 `_save_index` 同步，顺序是先 folders.json、后 index.json，让真相领先缓存。启动迁移 `_migrate_classification_sidecars` 负责落盘，它是幂等的，只补读不出来的那些。读入口收口在 `storage/doc_meta.py`。
- 处理结果同 mode 覆盖，不版本化，因为 OCR 是确定性的。
- 去重有两层：URL 去重和 SHA256 contentHash 去重。空文本有固定 hash，TextAdapter 层要防碰撞。

---

## Layer 3：生成层

### 调用链

```
POST /generate/{id}/stream
  → resolve_model(config, model_id)  # 唯一解析入口
  → ContentPreparer.prepare()        # VL截图 + 图片剥离 + 截断
  → PromptBuilder.build_polish/notes_prompt()  # 按 source_type 派发
  → LLMService.stream(prompt, cancel_event)    # OpenAI-compatible SSE
  → SSE → 前端逐 token 渲染
```

### 模块

| 模块 | 文件 | 职责 |
|------|------|------|
| `resolve_model` | `core/model_resolver.py` | 唯一模型解析入口，多模态能力自动检测 |
| `ContentPreparer` | `generation/content_preparer.py` | VL 截图、图片剥离、文本截断 |
| `PromptBuilder` | `generation/prompt_builder.py` | 按 source_type 构建 prompt |
| `Generator` | `generation/generator.py` | 调度双产物并行生成 |

### 双产物并行

```python
polished_mv, notes_mv = await gen.generate_both(
    raw_text, title, style, source_type, formats, vl_config, ...
)
# 内部 asyncio.gather 并行跑 polished + notes
```

### 参考文件

生成笔记时可以注入参考资料，比如评论区观点。流式 GET 传不了大 JSON，所以先用 `POST /api/references` 把内容暂存到内存，TTL 20 分钟，返回一个短 id。生成时传 `reference_ids`，路由层的 `_resolve_reference_texts` 把它转回内容，只注入 notes 的 `<reference_texts>` section，位置在 user_request 之前。标签清单见 [`generation/prompts/common.py`](../backend/app/generation/prompts/common.py) 的模块文档。

暂存实现在 `core/reference_store.py`，是进程内存里的 dict。过期项要全表清理，不能按入参惰性清理：前端一次只持有一个 id，换一次文件就换一个 id，旧 id 再也不会出现在查询里。再加条目数和总量两道闸门，分别是 32 条和 32MB。重启即清空，不落盘。

超上下文时先压缩，实现在 `generation/reference_compressor.py`，2026-09-23 加入。单文件上限 1MB，约 35 万 token，塞进 128k 窗口的模型必然超窗。判据是 `原文 + 参考 > 窗口 × 0.7`，与对话预算同源；超了才用当前生成模型逐份摘要，失败降级为截断，装得下就原样返回，零成本。压缩只在 notes 侧做，参考本来就不注入 polished。流式路径会先推 `stage` SSE 事件，因为压缩可能耗时数十秒，静默等待会被误认为卡死。摘要带独立超时 180 秒；压缩在生成总超时之外，不设它的话，模型挂起要干等 SDK 的 330 秒。

### Prompt 派发

| source_type | notes prompt | polished prompt |
|-------------|-------------|-----------------|
| video/webpage | 通用 prompt | 通用 prompt |
| pdf/document | 文档 prompt（表格修正、OCR 修正、公式 LaTeX 化） | 文档 prompt |
| excel | 分析报告 prompt | 数据摘要 prompt |

### 续写

`finish=length` 时自动续写 3 轮，temperature 从 0.7 递减到 0.5、0.3。

### 取消

`cancel_event = asyncio.Event()` 传给 `llm.stream()`。SSE 流式端点用 `_watch_disconnect()` 轮询客户端断连，间隔 0.5 秒。

### 关键决策

- 模型解析唯一入口是 `resolve_model()`，generate、chat、process 统一调用。
- 流式加取消：`cancel_event` 能真正中断 token 消耗，取消时保存 partial，可以续写。

### 多篇合成

`POST /api/synthesis/stream` 把 N 篇已入库文档合成一份跨文档对比综述，落库为 `sourceType="composite"` 的普通文档。

```
transcript × N ──→ synthesis ──→ 新的 composite transcript ──→ 现成 /generate/{id}/stream
```

设计有三条主线。合成产物就是普通文档，文档库、搜索、标签、文件夹、导出、对话引用和版本管理全部免费获得。流程分两步：合成只建文档，生成复用现成端点，生成域不引入批量概念。真相源只有一个：合成文档的 rawText 就是模型输入。

- Step 0 在 `generation/synthesis.py` 分叉。`Σ token ≤ multi 预算` 时走 Stuff，N 篇原样组装，零 LLM 调用；超出时走 Map-Reduce，先发现维度，再逐篇按固定维度做结构化抽取。「篇数越多越慢」只在超窗时成立。
- 预算在 `generation/budget.py`：`multi = min(int(cw×0.5), cw−65536−2000)`。`cw` 由调用方从 `resolve_context_window()` 取。生成路径此前根本没调它，实际落到 provider 兜底表，与预设差 7.6 倍，已修。窗口小于 `102,536` 时显式拒绝。
- 出处头在 `core/transcript_meta.py`，形如 `<!-- limo-meta {json} -->`，写在 `transcript.md` 第一行。删掉 `index.json` 重建时 id 会重推，`sourceType` 会被写死成空串，只有正文自身扛得住。头不剥离，与正文、id 三位一体；`parse_meta` 只认第一行；无头不等于损坏。
- 降级要落进产物：被压缩或截断的篇，在「## 来源文档」里逐条标 `✓` 或 `⚠`。SSE 提示是一次性的，不能只靠它。
- 从 2026-11-10 起跑在后端任务队列里。`/synthesis/stream` 只做「提交、轮询、翻译成原事件形状」，管线本体是 `generation/synthesis.py::run_synthesis`，由 `job_handlers.py` 的 `synthesis` 处理器调起并占云端槽位。由此三处语义变了，都不是等价重构：断开连接不再取消合成，要停请点任务面板的取消；同批文档、同原料模式、同读者意图再点一次，会挂在同一条任务上，幂等键是 `SynthesisParams.idempotency_key`；进程崩溃后标 `failed`「进程中断」，不自动重跑，因为一次计费调用重跑等于让用户为一次崩溃付两次钱。
- 详见 [CHANGELOG](CHANGELOG.md) 2026-10-01 和 [pipelines.md](pipelines.md) 的「合成管道」。

---

## Layer 4：处理层

### 图片处理

`POST /process/{id}` 支持四种模式：extract、table、digitize、understand。

OCR 预处理在 `generation/ocr_preprocessor.py`，文档图片生成前可选。它先用廉价的 OCR 模型，即 dashscope 的 `scene_models.image_process`，提取图片文字塞回原文，再用文本 LLM 生成。它和「AI 分析图片」是两条独立路径，后者是 VL 多模态整图理解。

调度优先级是：`model_id`、`scene_models.image_process`、`scene_models.generate`、Engine 回退。也就是说，LLM 优先，多模态 VL 不可用时降级到引擎 OCR。

AI 审核（fact_check）已经随 2026-08-16 的方案移除，转入历史。

### 对话管道

- 端点：`POST /api/chat` 和 `GET /api/chat/stream`。SSE 有八个事件：meta、compressed、agent_status、tool_start、tool_result、thinking、text、done 或 error。引用不独立成事件，随 `tool_result.refs` 携带。完整协议见 [对话协议.md](对话协议.md)。
- Agent 循环在 `llm/agent.py` 的 `stream_run`。五个工具经 `tool_registry.py` 的 `ToolDef` 注册，注册入口是 `routers/chat.py::_build_registry`。`search_docs`、`lookup_doc`、`list_docs` 的实现就在该文件内，用闭包工厂，因为需要 store；`search_web` 和 `fetch_url` 来自 `agent/tools.py`。
- 会话管理在 `agent/session.py` 的 `SessionManager`，负责会话 CRUD、`append_user_message`、`append_assistant_message` 和上下文边界（clear-context）。
- 上下文预算在 `core/chat_context.py`，包含 `compute_budget`、`trim_history`、`build_doc_context`；`agent/compress.py` 在超过阈值时用 LLM 摘要早期消息。

上下文预算有三条必须遵守的规则：

- 被截断的文档必须在注入文本里写明，比如「这一篇共 N 字，以上只注入了开头 M 字」。只给省略号时，模型会把节选当成全文，据此断言「原文没提到」，而用户明知原文有。2026-11-24 借鉴了 pi 的 `truncate.ts`。闸门装在注入层，不指望模型自觉。
- 装不下时给「开头加目录加与问题相关的片段」。目录告诉它有哪些节，片段告诉它答案可能在哪，末尾写明怎么续读，比如「传 section」或「传 offset=N」，N 取开头那段末尾，照 pi 的 `read(offset)`。不给数，模型只能自己猜。服务端检索那一轮没有本地工具，说明要改成「本轮没有读取工具」。
- `lookup_doc` 的 `offset` 是逐字稿唯一的续读方式，因为逐字稿没有 H2，`section` 对它不存在，而长讲稿正是最初「说原文没提到」的场景。
- 注入哪一份跟着预览 tab 走。`part` 取 `notes`、`polished` 或 `transcript`，由前端 `lib/tabRegistry.ts::VIEW_PART` 映射。笔记 tab 的 key 是 `summary`，与产物名不同。

全部长时端点，包括 generate、ingest、retranscribe、chat、process，都复用 `disconnect_watcher` 和 `cancel_event`，实现在 `app/core/disconnect.py`。

---

## Layer 5：导出层

详见 [export-pipeline.md](export-pipeline.md)。

---

## 横切关注

### 并发控制

`ExecutionGuard` 提供双层信号量：

```python
class ExecutionGuard:
    cloud_semaphore = Semaphore(5)   # generate/process/cloud engines
    local_semaphore = Semaphore(2)   # local CPU engines (doc etc.)
```

设计意图是让本地慢操作，比如 CPU 密集的文档解析，不抢占云端快操作的槽位。

| 操作 | 端点 | 使用信号量 |
|------|------|-----------|
| Generate | `/generate/{id}` + `/stream` | cloud |
| Process | `/process/{id}` | cloud |
| Retranscribe | `/transcripts/{id}/retranscribe` | local（曾错误使用 cloud，已修复） |
| Synthesis | `/synthesis/stream` | cloud（一次合成占 1/5 池子，持续 N+2 次调用，所以有 900 秒整体超时，明显紧于 `N×单篇超时` 的最坏值。槽位由任务队列的 handler 持有，不是这条 SSE 连接） |

陷阱：`acquire()` 之后必须紧跟 `try`，否则异常会泄漏信号量。generate.py 的 stream 已修。

### 配置系统

- 存储位置是 `~/.limo/config.yaml`，绝对路径，目录自动创建。
- 读入口是 `core/config.py` 的 `load_config()`；写入口是 `core/config_io.py` 的 `save_config()`。它是唯一写入口，业务模块禁止直接 `yaml.dump`。
- 原子写入：先写 `tmp_path`，再 `os.replace(tmp_path, config_path)`。
- 启动时 `config.py` 还有两项同步：`_sync_missing_providers` 补齐 providers 里缺失的内置模型，保证 `llm.api_key` 和 provider 从旧配置自动迁移；`_migrate_legacy_dir` 负责旧数据目录迁移。

四个陷阱：

1. `DEFAULT_CONFIG.copy()` 是浅拷贝，必须用 `copy.deepcopy()`，已修。
2. `merge_sensitive` 保护 `***`，不把它当真实值覆盖。
3. 保存失败时，内存状态和文件会不一致，这是极端情况。
4. `init_engines` 不能每次启动都覆盖配置。引擎初始化里的 `save_config` 只在引擎绑定为空这类变更时触发；否则启动会写全量配置，缺失的敏感字段比如 API Key 会永久丢失。2026-08-04 已修。

### 启动时序

```
启动 → 加载配置（load_config）→ 代理注入（HTTP_PROXY/HTTPS_PROXY）
     → SSL 证书（certifi.where() → SSL_CERT_FILE/REQUESTS_CA_BUNDLE，PyInstaller 打包必需）
     → init_engines()（引擎注册 + 绑定清理，仅变更时保存配置）
     → sample_doc（无文档时生成首启示例）
     → SearchEngine.sync()（按内容指纹对账 FTS5 索引，只重排变了的篇目）
     → StaticFiles 挂载（store.root 动态路径）
     → uvicorn :7413
```

启动耗时打点：`GET /api/perf` 看进程内分位数，趋势读 `{data_dir}/perf.log`。后端有四段，分别是 `startup.import`、`startup.engines`、`startup.search_index` 和每请求一条。最后一段「`/health` 200 到首屏可点」只有前端量得到，由 `frontend/src/lib/bootTiming.ts` 在命中测试通过后 `POST /api/perf/client`。打点名走白名单 `_CLIENT_PERF_NAMES`，白名单外一律 400；放任自由名字会占满 `_MAX_GROUPS`，此后后端自己的打点会被静默丢弃。判据是「活动栏按钮中心点命中它自己」，不是 `DOMContentLoaded`，因为加载屏和首次向导都是全屏遮罩，`DOMContentLoaded` 之后很久界面仍然点不动。

### Cookie 解析

平台认证 Cookie 的注入在 `core/cookie_parser.py`。它解析 Netscape 格式、JSON 和 header 字符串三种输入，B 站提取 5 个字段，YouTube 提取 7 个字段，结果放进 `_engine_config.cookies`，供下载器和适配器使用。

### 错误体系

```python
class AppError(Exception):
    code: str
    detail: str
    status_code: int = 400
    recoverable: bool = True

class FatalError(AppError): ...     # 不可恢复
class RetryableError(AppError): ...  # 可重试
class TranscribeError(AppError): ... # 转录特定
class GenerateError(AppError): ...   # 生成特定
```

前端 `apiFetch` 会自动把非 2xx 响应解析成 `ApiErrorException`。

迁移状态：全部路由模块已经统一到 AppError 体系。2026-12-09 复核，`grep -l "HTTPException" backend/app/routers/*.py` 没有结果。新增代码统一用 AppError；真正的 404 和 403 必须显式传 `status_code`，见 CLAUDE.md 的关键模式 #36。

### 安全

| 机制 | 实现位置 | 说明 |
|------|---------|------|
| SSRF 防护 | `utils/url_security.py` | 14 个内网和保留 IP 段黑名单，加 DNS 二次校验 |
| 路径遍历 | `_safe_filename()` + `resolve().relative_to()` | 双重校验 |
| 敏感信息 | `mask_sensitive` / `merge_sensitive` | LLM Key、Cookie、Tavily Key 脱敏 |
| XSS | `markdown-components.tsx` 的 `<a>` 组件 | 拒绝 `javascript:` 和 `data:` 协议 |
| SSL（PyInstaller） | `main.py` 启动时 | `certifi.where()` 写入 `SSL_CERT_FILE` |
| 代理注入 | `main.py` 启动时 | `config.fetch.proxy` 写入 `HTTP_PROXY` 和 `HTTPS_PROXY` |

### 日志

- 用 `contextvars.ContextVar` 注入 `request_id`，做全链路追踪。
- `MemoryHandler` 缓存最近 1000 条，前端 LogPanel 轮询 `GET /api/logs`。
- `log.warning(msg, **kwargs)` 只接受一个位置参数，多参数用 f-string。

### 性能打点

性能打点在 `core/perf.py`，2026-10-27 加入。它只记录，不判断，没有「慢」阈值，也没有采样率。改造前 `_log_request` 是「至少 2000ms 才 WARN」，于是 1900ms 的退化和 12ms 的正常请求在数据上长得一模一样。阈值该由看数据的人按分位数定。那条 WARN 保留着，它是给人看的日志判断；perf 是另一条数据轨，两者不冲突。

- 横切优先：HTTP 那一层由 `main.py::_log_request` 每请求记一条，不给端点各加 timer。只有没有请求边界的三处才手动 `with perf.timer(...)`，分别是 `startup.store`、`Store._save_index`、`vector.worker_round`。
- 双轨：进程内分位数，`GET /api/perf`，每组 500 个样本、组数上限 200，重启清零；全量留档写 `{data_dir}/perf.log`，JSON Lines，按天滚动保留 14 天。
- 独立文件：`limo.perf` 的 `propagate = False`，不进 app.log，也不进 `GET /api/logs` 的 1000 条环形缓冲。
- 失败显式化：落盘挂不上时，`snapshot()["logFile"]` 是 `null`，前端如实写「落盘不可用」。
- 两个口径坑：key 要用路由模板，否则几千篇文档就是几千个统计组；SSE 量到的是 TTFB，不是流总时长，因为 `BaseHTTPMiddleware.call_next` 在 `response.start` 就返回，所以 key 加 ` [ttfb]` 后缀。

---

## 前端分层

### 组件树

```
App
├── GenPanel            # 导入 + 生成选项（唯一导入入口）
│   ├── ImportSection   # URL/文本/文件输入
│   ├── EngineSelect    # 引擎绑定
│   ├── GenerateOptions # 模型/格式/风格/产物
│   ├── EpubInterpretPanel # EPUB 一键解读（三态：进度条/继续上次/一键解读，epub 专属替代生成区；状态来自后端任务队列，组件卸载不影响，见模式 #73）
│   └── ImageModeCards  # 图片处理模式选择
├── DocLibrary          # 文档列表/搜索/筛选
│   └── SearchBar        # FTS5 关键词全文搜索（GET /api/search）
├── PreviewArea         # 预览 + 多 tab（按 sourceType 分派）
│   ├── DocTabBar       # 文档多标签页（VS Code 双标签：单击=预览可替换 / 双击=钉住）
│   ├── TranscriptView  # 时间轴/转录（epub 内嵌 EpubChapterView 章节浏览）
│   └── MindmapView     # 思维导图
├── FloatingAI          # AI 对话浮窗（唯一形态，2026-08-04 移除插槽面板）
│   └── ChatCore        # 对话核心（会话列表/消息/输入，内部栏可拖拽调宽）
├── TaskPanel           # 浮动任务管理
├── ExportMenu          # 快捷导出按钮
├── ExportPanel         # 自定义导出面板
├── LogPanel            # 日志查看
├── OnboardingWizard    # 首次启动向导（三屏：氛围 → 组件检测 → AI 配置）
└── SettingsPage        # 设置（overlay）
    └── ProviderSettings # LLM/引擎配置
```

### 状态管理

详见 [frontend-patterns.md](frontend-patterns.md)。

关键点：

- Zustand store 按域拆成 9 个 slice，另有独立的 `chatStore` 和 `streamBuffers.ts`。`streamBuffers.ts` 是模块级 Map，不是 slice。`store/index.ts` 只剩组合层，类型在 `store/types.ts`，`Store` 是各 slice 的交集。
- `processingTasks` 用 `${docId}__${kind}` 键格式，`setProcessing(key, null)` 做前缀树形删除。
- 持久化是手写的 localStorage，`mbw_*` 共 16 个 key，没有 persist 中间件。LLM 和引擎配置在后端 `config.yaml`，前端不持久化。
- `frontend/src/api/` 按域拆成 21 个文件。`core.ts` 提供 `apiUrl()`、`appUrl()`、`apiFetch`；`client.ts` 是 barrel。内容源统一走 `lib/contentSources.ts`，由 `TabDef.contentSource` 驱动。

### Slot 插槽注册表

三栏插槽引擎在 `lib/slotRegistry.ts`。`SlotDef` 定义位置（left、right、center）、渲染组件和折叠行为，注册之后就能得到可拖拽面板。

- `slotRegistry.ts` 是 SlotDef 注册表，提供 `registerSlot()` 和 `getSlotDef()`。新增插槽面板只需注册一个 SlotDef，不用改布局组件。
- `SlotLayout.tsx` 是布局引擎，支持拖拽 resize，范围 50 到 600px，小于 80px 自动折叠成 PanelStrip。宽度状态由 `uiSlice.slots` 驱动。
- 它和 AI 浮窗正交。FloatingAI 是覆盖式的唯一形态，插槽管内容面板，浮窗管对话。

### 设计决策

- GenPanel 做类型门控：5 种 sourceType 乘 5 个子标签，每种类型只显示相关选项。
- PreviewArea 按 sourceType 分派 tab：视频 3 个、文档 3 个、图片 5 个。
- 设置页用 overlay，`fixed inset-0 z-[10000]` 覆盖而不替换 render tree，避免 GenPanel 卸载丢失任务状态。
- 操作互斥靠 `lockOtherOps = retranscribing || imageProcessing`，防止并发操作冲突。
- Ctrl+G 有保护：操作进行中会拦截快捷键并弹 Toast。

## 数据流与持久化

这一节 2026-11-07 从 [CLAUDE.md](../CLAUDE.md) 外移，是跨层的：数据怎么落盘、真相住在哪、哪些操作会让它不可逆。

### 索引重建不再有损

`index.json` 一直是缓存，但此前它是文件夹归属、标签、创建时间、来源的唯一存放处。`_rebuild_index` 在 index 缺失、损坏或旧格式时自动触发，一次断电就够，而它只能清空这些字段。现在真相住进 sidecar：文档级在 `{doc_dir}/meta.json`，库级在 `{root}/folders.json`，实现在 `storage/doc_meta.py`。index 仍保留这些字段当运行时缓存，因为 `folderId` 和 `tags` 参与过滤计数，每次列 N 篇都读文件太慢；只有重建时才回落到 sidecar。

- 恢复主键是 `dir_name`，不是文档 id。重建会用正文 sha256 重推 id，必然变化，这也是 sidecar 必须住在目录里的原因。
- `_save_index` 的顺序固定：先 folders.json，后 index.json。两者不一致时，让真相领先缓存。空库不凭空造文件。
- `_migrate_classification_sidecars()` 在启动时、`_load_index` 之后运行，把老库 index 里的分类补写成 sidecar。它只写 sidecar，一个字节都不碰 index.json，幂等判据是「读得出来吗」，不是「文件在不在」，损坏的 sidecar 同样会自愈。
- 刻意不从 `index.json.bak` 回落。那份存的是损坏原文，拷它是为了给人抢救，不是给代码读；写一条「有兜底」的分支只会让人以为这条路径有救。
- 已知边界：升级到本版本之前索引就坏了的老库，那部分分类确实回不来。
- 六个写点都要调 `_persist_doc_meta`，分别是 `save_transcript`、`save_transcript_full`、`set_transcripts_folder`、`update_transcripts_tags`、`apply_classifications`、`delete_folder`。批量操作是「收集命中项、逐篇 persist、最后一次性写 index」。

### 文档 id 唯一不变量

`id` 是主键，前端 React 的 `key`、`get_transcript` 和 `delete_transcript` 的 `find` 都靠它定位。重复 id 的真实危害是第二条永远删不掉，前端那句 `Encountered two children with the same key` 只是它唯一的可见征兆。

有两条防线。`_rebuild_index` 的 id 派生走 `_unique_tx_id(seed, taken)`，按 `transcript.md` 内容派生；首次尝试与改造前逐字相同，所以绝大多数库零回归，撞了才加盐，16 次仍撞就退化为随机 id。`_dedupe_transcript_ids()` 在启动时定点修已有脏索引，幂等，只改 `id` 一个键，不重扫磁盘，不碰 tags、folderId 和来源。第 3 轮审计的 P0「启动迁移整库重建抹掉分类」就是这里的教训。重复的来源是磁盘上两份内容相同的目录，不要改成「输出前静默去重」，那违反失败显式化，也掩盖了「磁盘上真有两份」。验证其中一道防线时，必须把另一道按住，否则对照实验全绿而结论是错的，见 `test_store_index_recovery.py`。

### 回收站

删除不再物理销毁。从 2026-11-03 起，`delete_transcript` 把文档目录整体 `move` 到 `{root}/trash/{tx_id}/doc/`，旁边放一份 `trash-meta.json`，内容是 `{id, deletedAt, dirName, entry: 原 index 条目全量}`。保留 `TRASH_RETENTION_DAYS = 7` 天后，由 `_purge_expired_trash()` 按 `deletedAt` 清掉，函数挂在 `Store.__init__` 末尾。

四条约束：

- 恢复靠 meta 原样写回 index，绝不能走 `_rebuild_index`。那里 `tx_id` 由正文 sha256 重推，id 必然变化，前端引用、标签和文件夹归属都会错位。
- `trash-meta.json` 住在目录里，index 不加键。理由同 `doc_meta.py`：index 是缓存，不是真相。
- `"trash"` 必须留在 `_rebuild_index` 的跳过名单里。一层扫描今天碰不到它，这是防御：哪天有人改成递归扫描，已删文档会被当成正常文档重建回来，而且零报错。
- 过期清理不碰 `index.json`，它是纯文件操作。

两种残局由 mtime 兜底：`move` 失败时回退物理删除；meta 写失败且搬不回去时，index 照常摘除。所以 `_purge_expired_trash` 必须覆盖没有 meta 的目录，读不到 meta 就用目录的 `st_mtime`，否则它们永不过期、永不显示、永不清理。回收站只收文档目录，不收 `{root}/files/` 里的上传原始文件，这是既有行为，属于另一轮。恢复会重新编码向量，因为删除时 `delete_doc` 已经清了块；不重编码就是「恢复了但语义搜不到」。端点在 `routers/ingest.py`，与删除放在一起，复用 `_index_for_search` 和 `_drop_vectors`。

### 配置与凭据

配置的唯一入口是 `app/core/config_io.py` 的 `save_config()`，业务模块禁止直接 `yaml.dump`。

凭据不落在 `config.yaml`，2026-10-04 二期起如此。值送进 `core/secrets.py` 的 DPAPI 密钥库，用 ctypes 直调 `crypt32.dll`，零新依赖，落盘在 `%LOCALAPPDATA%\LiMo\secrets.bin`，刻意不放 `~/.limo/`，因为那是会被同步、备份和打包分享的目录。YAML 只留 `secrets_ref: dpapi:limo`。

四张成对表是唯一真相源：`SECRET_SCALARS` 和 `SECRET_LISTS` 负责抽取与填回；`DERIVED_AUTH_SUFFIX` 负责剥离与重算；`fold_to_providers` 负责下沉与跳过；`_EMPTY_CONTAINERS` 绑定键名与类型。每张表的两侧对不上时都不会抛错，症状分别是 Key 消失、明文回盘、启动即崩。

- 失败显式抛 `SecretsUnavailable`，不静默退回明文。静默退回等于二期白做，而且 YAML 上看不出异常。
- 定位是卫生，不是安全边界。它挡的是「配置文件被复制走」的被动泄漏，挡不住同账户的主动恶意进程。
- `save_config` 有一个隐藏前提：`elif disk.get(SECRETS_REF_KEY)` 分支，也就是删库并撤 ref 时，要求入参是回填过的内存配置。拿磁盘 YAML 直接调用，密钥库会被无声删除。新增调用点前先问一句：这个 cfg 是 load 过的吗？

密钥和凭据自检：`main.py` 启动时调用 `config_io.startup_check(cfg)`，检查 DPAPI 可用性和磁盘上 `config.yaml`、`.bak` 有无非空敏感字段。它必须读磁盘。入参是 `load_config` 回填过的内存 cfg，处处非空，拿它判断等于恒绿，见 #39「判据看的输入不是它以为的那个」。全量内容扫描走 `scripts/check-secrets.py`，分工不是重复：启动路径上跑全量会让冷启动等一次目录遍历，而结论每天都一样。`.bak` 同生同灭，`load_config` 每次启动 `copy2` 的都是磁盘文件本身，主文件干净它就干净，所以照查即可。

配置落盘形态有守卫：`_EMPTY_CONTAINERS` 绑定「键名与类型」，比如 `llm_models` 是 dict 不是 list，写错的表现是下次启动 `AttributeError`，不是保存报错。测试钉住「表里的类型等于 `DEFAULT_CONFIG` 的真实类型」。

### 三个唯一入口

- 模型解析：`app/core/model_resolver.py` 的 `resolve_model()`，generate、chat、process 统一调用。
- 引擎映射：`_resolve_doc_engine` 用 `model_name` 查找，不是 `provider_id`，支持字符串、数字和列表三种绑定格式。
- 读路径：`app/services/query.py` 的 `QueryService`，2026-10-04 起。分页、ID 解析、版本编排、meta 装配和截断标记全部收口在这里，HTTP 与将来的 CLI 用同一份实现，不是「写法相似」。`app/services/*.py` 零 FastAPI import，分层照抄 `services/epub_pipeline.py`：`routers/epub.py` 薄，`services/epub_pipeline.py` 厚；router 留在 `routers/`，`services/` 不放 router。惰性构造在 `core/dependencies.py::get_query_service`，因为 `main.py` 先建 `Store`、后建 `SearchEngine`，提前构造会拿到 `None`，结果是静默空结果。

### 产物自证头

`notes`、`polished`、`process` 落盘时，首行写 `<!-- limo-meta {json} -->`，记录四条信息：从哪来、怎么来的、是什么、可信度边界。其中「怎么来的」里的 `generated.usage` 从 2026-11-13 起记录本次生成的 token 和折算金额，单价取自 `enabled_models` 的 `price_in` 和 `price_out`，收口在 `core/pricing.py`。

编解码收口在 `core/transcript_meta.py`。`_parse_envelope` 只认「第一行、HTML 注释、JSON、dict、有 `v`」；`parse_meta` 针对 composite，`parse_artifact_meta` 针对产物，各自在 envelope 上做自己的 schema 校验。装配用 `generation/provenance.py::artifact_meta()` 和 `PROMPT_VERSION`。逐档记录以 `generation/prompts/__init__.py` 的版本注释为准，这一行曾经长期停在旧版本号。

- 普通 `transcript.md` 刻意不加头，因为它会进模型 Prompt，加头等于改生成输入。
- 无头不等于损坏；编辑保存必须带回原头；派生视图，比如思维导图，必须剥头。
- 读盘统一走 `store.read_artifact_file`，用 `utf-8-sig` 剥 BOM 并归一换行。`bytes.decode()` 不会替你做 `read_text()` 悄悄做过的这两件事，而判据在首行上，少一步就会「有头读成无头」，见模式 #72。
- 渲染层有一条统一规则，2026-10-11 加入：正文里的 HTML 注释一律不显示。前端在 `markdown-plugins.ts::rehypeStripComments`，后端在 `docx_export.py` 里剥 bs4 的 `Comment` 节点。但 `.md` 和 `.html` 导出刻意保留自证头，`_pick_artifact` 用 `raw_content`。两者不矛盾：注释是文本源里的元信息，docx 是纯渲染格式，没有源码可留。

### 其他成对约定

- 引擎绑定保存用合并，不是替换。`set_engine_bindings` 从 `cfg["engine_bindings"] = stored` 改成 `existing.update(stored)`，所以保存 OCR 绑定不会删除 ASR 绑定。
- LLM Key 双向同步：`update_provider` 自动同步到 `llm.api_key`；generate 路由在 `llm.api_key` 为空时，从 providers 回退。
- 引擎前后端驱动：`GET /api/capabilities` 返回 `fileTypeMap`、`scenarioLabels`、`engineLabels`、`styleLabels` 等完整元数据，前端 `constants.ts` 不再硬编码引擎名和文件类型。新增引擎只需后端注册，并在 `config.py` 的 `builtin_models` 加一行 desc，前端会自动发现。
