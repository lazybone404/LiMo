# 关键模式（76 条）

> 从 [CLAUDE.md](../CLAUDE.md) 拆出（2026-10-06）。原文件 184KB，而这一段的起点已越过
> 64KB，等于日常根本不加载，偏偏它才是改代码时最该守的东西。拆开后按需读取，
> CLAUDE.md 原位留一条指路与触发条件。
>
> 何时读：实现中易错的关键约束，新增代码必须遵守。分三组，
> 前端 `#1`-`#8` / 后端 `#9`-`#31` / 同源与成对判据 `#32`-`#66`（最容易踩：
> 「成对逻辑必须同源」「判据必须自证有区分力」「能力存在 ≠ 该路径在用」一大类）；
> `#67` 是 CSS 宿主环境陷阱（祖先的 `backdrop-filter` 改写 `fixed` 的参照系）；
> `#68` 把同源判据延伸到文档自身（手写节号是第二真相源）；
> `#69`-`#71` 是 CSS 层的三条（计算值继承 / 暗色是屏幕概念 / 测试解析嵌套 CSS）；
> `#72` 是字节读路径（`decode` 不替你做 `read_text` 做的两件事：剥 BOM、归一换行）；
> `#73` 是状态的寿命判据（长操作的状态必须有一个组件之外的读口，判据是
> 「组件卸载以后，这份状态还能从哪里读回来？」）。
> `#74` 是新增一个长操作的完整五步（判该不该进 → 注册 kind → 提交方 → 面板 → 结果补偿），
> 是 `#73` 落到具体改动上的那张清单。
> `#75` 是提示词版本 bump 的判据（同一个输入会不会得到不同输出），
> `#76` 是改 prompt 时不要用全局写法约束，以及三条撤回的先例。
> 每条都带「为什么」与「怎么避开」，不是风格偏好。

---

以下模式是实现中易错的关键约束，新增代码必须遵守。

> 新增或修改某一条时，提交信息末尾标上编号（`fix(chat): …（模式 #51）`）。
> 这是这份文档与 git 历史之间唯一的连接：`git log --grep="模式 #51"` 能列出这条规则的
> 全部实现与修复，反过来 `git show <hash>` 也能知道那个提交碰的是哪条规则。
> ⚠️ 存量条目没有标，也不要回头改历史补标，改历史会换掉哈希，而仓库里二十多处
> 引用会静默失效（见 `CLAUDE.md` 的「两条回溯线索」）。

### 前端

1. `processingTasks` 的键格式是 `{docId}__{kind}`。查找时永远不要用裸 `docId`，因为一个文档可能同时有多个任务。`clearDocTasks` 只清 store，必须先调用 `cancelTask`，再调用 `clearDocTasks`。详见 [frontend-patterns.md](frontend-patterns.md)。

2. 取消操作分两种键。`cancelTask(docId)` 用的是裸 docId，不是完整键；导入任务固定用 `"__import__"`。`createAbort` 注册的 key 必须与 `cancelTask` 的 key 一致，否则取消信号找不到对应的请求。

3. 所有 HTTP 请求都必须走 `apiUrl()` 或 `apiFetch()`。裸写 `fetch('/api/...')` 在 Tauri 打包环境下会失败，因为那里没有 Vite 的代理。

4. 保存 API Key 时用 `(val || undefined) ?? current`。空字符串不是 nullish，直接写 `val ?? current` 会用空字符串覆盖真实 key。

5. 操作互斥靠 `lockOtherOps = retranscribing || imageProcessing`。Ctrl+G 的拦截还要检查 `generating || processingTasks > 0`，两个条件缺一不可。

6. `streamGenerate` 新增 query 参数时，必须在 `frontend/src/api/generate.ts` 里补对应的 `params.set()`。早期版本这里写的是 `client.ts`，文件拆分后物理位置就是 `api/generate.ts`。布尔和数字参数要用 `!== undefined` 判断，不能用 truthiness，否则 `false` 和 `0` 会被当成没传，后端收到默认值。此前 `dedupe_enabled`、`unit_width`、`unit_height`、`save_quality`、`frame_quality_filter` 都因为漏了序列化而从未生效。断链检查在 `frontend/src/test/genParams.test.ts`：断言新参数出现在 URL 里，不要断言「传了 options」，后者在漏 set 的实现下照样通过。

7. React 列表的 key 必须唯一。`React.Children.map` 会展平嵌套数组，如果每个子元素内部都用 `key={i}`，展平后会产生重复 key。用 `React.useId()` 给组件实例生成唯一前缀，写成 `key={`${id}-${i}`}`。markdown-components 里 `p` 和 `li` 组件的时间戳 badge 曾经踩过这个坑。

8. 视频画面理解对标 BiliNote。「AI 画面理解」只有一个开关，打开后走 VL 管线，把网格图发给 LLM。网格图不嵌入笔记，对读者没有意义。不要恢复 formatImages、imageAnalyze、imageOptimize 三级嵌套。

### 后端

9. `await guard.semaphore.acquire()` 之后要立刻进入 `try:`，否则中间抛异常会泄漏槽位。

10. `DEFAULT_CONFIG` 必须用 `copy.deepcopy()`。浅拷贝会让嵌套 dict 被后续修改污染，而默认配置是全局的。

11. 保存引擎绑定用增量合并。`null` 表示不修改，`[]` 表示清除绑定，两者不能混。

12. 适配器失败必须 `raise FatalError`，不要 `return AdapterOutput(engine="none")`，后者会让失败看起来像成功。

13. 导出 Markdown 到 HTML 时不要用 `nl2br` 扩展。GFM 的删除线、任务列表、表格前空行由 `_preprocess_gfm()` 正则预处理，Pygments 是可选依赖。详见 [export-pipeline.md](export-pipeline.md)。

14. 所有 Doc 引擎必须同时支持两种图片模式。`media_dir` 非空时写文件并引用 `![alt](img_0001.png)`，为空时内嵌 base64。不要用 `if media_dir` 守卫跳过图片提取，那会静默丢图。已经统一的有 PyPdfium2、MarkItDown、DocxEngine、PptxEngine、ExcelEngine、EpubEngine。

15. 耗时的本地引擎必须通过 `asyncio.to_thread` 调用，释放事件循环。否则 `_watch_disconnect` 协程会被卡死，无法 set cancel_event。引擎的 `execute()` 里要逐段检查 `cancel_event.is_set()`，取消时抛 `FatalError`。新增耗时本地引擎时照这个模式做。

16. `ContentPreparer.prepare()` 的 `send_to_llm` 和 `optimize_images` 参数，在双产物路径和单产物路径必须一致。单产物路径此前漏传，导致只选 notes 或只选 polished 时「AI 分析图片」静默失效。

17. `ContentPreparer` 新增图片路径时，`optimize_images` 必须同时覆盖「嵌入文本」和「发给 LLM」两个方向。VL 图片和文档 data URI 发给 LLM 时此前不走优化。

18. base64 剥离后的占位符不能用 `![alt]`，Markdown 会把它渲染成 `<img src="">`，空 src 触发浏览器重载整页。改用纯文本 `[📷 alt]`。

19. `_post_process_screenshots` 必须同时应用到 polished 和 notes。`generate_both` 此前只处理 notes，另一侧的截图没有被后处理。

20. 新增 `raise FatalError`、`AppError` 这类自定义异常时，必须确认文件顶部有对应 import。PyInstaller 打包后不会通过间接导入自动补全。document.py 缺 FatalError、model.py 缺 AppError、export.py 缺 shutil，都是这样暴露的。

21. 前端所有图片组件，包括 MarkdownImage、DocLibrary、VideoBanner，都必须用 `appUrl()`，不能直接用裸 URL。打包端没有 Vite proxy，`/api/` 和 `/static/` 要转成 `http://127.0.0.1:7413` 的绝对地址。`apiUrl()` 只用于 `/api/` 下的 fetch 请求。

22. 把同步函数改成 `async def` 之后，必须检查所有调用点有没有加 `await`。Python 不会为漏掉的 await 报编译错，只会静默返回 coroutine。video.py 三处 `_transcribe` 调用里曾有两处漏了 await。

23. Windows 下所有 `subprocess.run` 和 `Popen` 调用都必须加 `creationflags=subprocess.CREATE_NO_WINDOW`，否则 ffmpeg、yt-dlp 会弹出 CMD 黑框。当前覆盖 video.py、video_reader.py、video_helper.py、asr_cloud.py、export.py 五个文件。新增 subprocess 调用时也要带上。

24. 文件读写路径必须基于 `store.root`。打包环境下 `os.getcwd()` 指向 exe 所在目录，不是数据目录。截图、导出、临时文件都不例外。`StaticFiles` 的挂载也应在 startup event 里用 `store.root` 动态计算，不要在模块级用 `os.getcwd()` 求值。

25. 五个支持取消的端点，包括 generate、ingest、retranscribe、chat、process，都使用同一套 `_watch_disconnect` 闭包加 `cancel_event`、`disconnect_task` 模式。新增支持取消的 SSE 或长时端点时复用它，保持 0.5 秒检测间隔和 `finally` 清理逻辑一致。未来可以提取成 `app/core/disconnect.py` 的公共工具。

26. 不要在函数内部重复导入模块顶部已经存在的名字。Python 解析到函数内的赋值语句后，会把这个名字当成整个函数的局部变量；如果导入在条件分支里且条件没命中，函数内其他引用会抛 `UnboundLocalError`。process.py:215 和 model.py:578 的 `EngineRegistry` 阴影导入就是这样。新增代码时，函数内只导入模块级不存在的名字，比如为了打破循环导入，并且放在函数顶部无条件执行的路径上。

27. remark 插件顺序：`remarkMath` 必须在 `remarkGfm` 之前。否则公式里的 `_`（下标）和 `<`（如 `x_{<k}`）会先被 GFM 解释成斜体或 HTML 标签，`$$` 定界符破裂，KaTeX 渲染失败。markdown-plugins.ts 已经按这个顺序改过。

28. `engine_bindings` 列表只解析第一个可用引擎，失败直接报错，不再尝试多个引擎降级。扩展名兜底，比如 pdf 到 pypdfium2，是默认行为，新用户没有绑定时必须可用。`engine_auto_fallback` 开关已经移除，用户要换引擎去设置页手动改。LLM 降级是另一回事，只有 process.py 的 LLM 到 OCR 回退保留。

29. `init_engines` 不能在每次启动时覆盖配置。引擎初始化里的 `save_config` 会把全量配置写回 config.yaml；如果每次启动都触发，一旦内存里的 config 缺少敏感字段，比如 API Key，这些字段就会永久丢失。ASR 绑定逻辑已经改成「仅空列表时初始化」，后续启动 `asr_changed=False`。只有新增引擎或绑定变更时才保存。

30. FastAPI 路由优先用 `store=Depends(get_store)`，不要写 `request.app.state.store`。`app/core/dependencies.py` 提供 `get_store`、`get_config`、`get_guard`、`get_config_lock`、`get_query_service` 五个依赖。当前 21 个路由模块里有 20 个用 `Depends`，`references.py` 两者都没用。仍在代码里读 `request.app.state` 的是 `generate.py`、`ingest.py`、`markdown_edit.py`、`search.py` 和 `plugins.py`。注意「有 app.state 残留」和「已用 Depends」不互斥，同一个文件里可能部分函数仍走 app.state，别把前者读成「这个模块没迁移」。`chat.py` 只有 docstring 提到 app.state，按 grep 计数会多算一个。新增路由一律用 Depends。写这类数字前先跑 `ls backend/app/routers/*.py` 和 `grep -l`，本条曾把 ingest 记成已迁移，2026-10-11 又因为新增 `classify.py` 整体滞后一档。

31. 客户端断连监测统一用 `app/core/disconnect.py` 的 `disconnect_watcher(request, cancel_event)`，它是 `@asynccontextmanager` 封装。它替换了 5 个路由里约 45 行重复的 `_watch_disconnect`，修掉了 process.py 的资源泄漏和 chat.py 缺 await 两个 bug。新增长时端点时复用它。

32. 适配器一请求一实例。`AdapterRegistry` 存的是类，`register(VideoAdapter)`，`route()` 命中前用 `cls()` 实例化。不要把适配器做成单例，因为单例的 `cookies` 和 `_engine_config` 含 `cancel_event`，并发导入时会互相覆盖。`accept()` 是纯输入判断，不依赖实例状态；`name` 是类属性。

33. CORS 只回显白名单 origin。本地后端禁止 `allow_origin_regex=".*"`，否则任意网页都能跨站读本地数据。白名单必须包含 Tauri v2 生产环境的 `http://tauri.localhost`，这是 Windows WebView2 实测的 origin，还要有 `https://tauri.localhost`、`tauri://localhost` 和本机 localhost 的任意端口。`_ForceCORSMiddleware` 只对白名单 origin 回显凭证。2026-08-02 曾漏掉 `http://tauri.localhost`，打包版全部接口被 CORS 拦截。

34. PreviewArea 空态的欢迎文档要跟着功能一起更新。它在 2026-08-16 改成了三产物形态：`WELCOME_NOTES` 是笔记，`WELCOME_POLISHED` 是整理版原文，用于开发者功能，`WELCOME_TRANSCRIPT` 是转录，用于更新记录；模块级常量在 `frontend/src/components/preview/PreviewArea.tsx`，用 `welcomeTab` 切三个 tab。改动影响导入、转录、生成、导出或插件任一能力时，检查这份文档，它曾因没同步而缺少插件系统和参考文件。三份内容都是模板字符串，正文里写反引号会提前终止字符串，报错发生在解析阶段，整个模块加载失败，症状和你改的那句话毫无关系。2026-09-25 在 Welcome 文案里写 `Ctrl+K` 踩过。

35. `app/core/logging.py` 的 `_emit` 用 `inspect.currentframe()` 取调用者模块名注入 logger。凡是走 `from app.core import logging as log; log.info(msg, key=value)` 的日志，name 都是来源模块，不是固定的 `app.core.logging`，配合 rid 可以精确定位。新增日志一律用 `log.` helper 的结构化 kwargs；`log.warning` 只接受一个位置参数加 kwargs。不要再新增 stdlib 的 `logging.getLogger(__name__)`，混用会让风格分裂。函数内 import 的规则见 #26。

36. `AppError` 的 `recoverable` 和 `status_code` 是两个独立的维度。`recoverable` 表示这是不是预期的业务状态，它决定日志级别，也决定前端 `isRecoverable` 是否静默；`status_code` 是 HTTP 语义。main.py 的异常处理器尊重显式 `status_code`，包括显式 400；没有显式指定时，`recoverable` 映射成 200。是否显式由 `AppError` 的 `_explicit_status` 标记判断，默认值用哨兵 `_UNSET`，不是「不等于 400」。显式的 `status_code=400 + recoverable=True`，比如 `EXPORT_NO_CONTENT`，必须返回 400，否则前端 `!r.ok` 会把 200 当成功，下载到损坏的 zip。这是 2026-08-25 评审的 H1。迁移 HTTPException 时，真正的 404 和 403 必须显式传 `status_code`，不能用 `recoverable=True` 压掉真 404；删除后 GET 必须 404，e2e 有「deleted doc -> 404」断言。前端 `isRecoverable` 已经兼容 recoverable 404。

37. React 调用 `onClick` 处理器时总会传 MouseEvent。如果 handler 的第一个参数是可选业务参数，比如 `handleSave(saveDocId?: string)`，事件对象就会被当成业务值，模板字符串拼出 `[object Object]`。实测表现是保存编辑产物发到 `PUT /api/markdown/[object Object]`，后端返回 `MD_EDIT_NOT_FOUND`。TS 不报错，`() => void` 赋给 `onClick` 属于逆变兼容，静态检查发现不了。修复要两头做：绑定处用箭头包装，写成 `onClick={() => onSave()}`；handler 内再加 `typeof x === 'string'` 守卫。新增 onClick 绑定时，只要 handler 首参是业务参数，就必须箭头包装，不要裸传标识符。2026-09-19 在 TextareaMarkdownEditor 和 UnsavedChangesDialog 修过。

    姊妹坑：`dblclick` 是独立事件，完全不受 `click` 的 handler 影响。`onClick` 里补的 `stopPropagation` 对双击零作用，那种「已经处理过」的错觉反而更危险。行内交互元素多时，DocRow 有 6 个 button 和 3 个 input，不要在子元素上逐个补 `onDoubleClick`，枚举必漏，最典型的是双击标题输入框，因为「双击选一个词」是最自然的输入动作。改在行根做一次判定，用 `closest('button,input,a,select,textarea')`。同族陷阱还有：给多密度或多分支组件补事件时，`replace_all` 会因子元素缩进不同只匹配其中一支，症状是详细模式正常、简略模式完全没反应，且零报错，必须用 `describe.each` 逐密度覆盖。

38. 可选参数入断言，等于默认不生效。`assert_layout(nodes, W, height, edges=None, labels=None, shapes=None)` 这类设计，内部调用点不传参数，断言就等于没写：代码里躺着断言，测试全绿，运行时一条都没执行。「断言存在」不等于「断言有效」。新增这类不变量时，`expand()` 内部两处调用必须传全量；还要造一个故意违规的输入直接调它，确认真的会抛错，否则分不清「检查通过」和「检查根本没跑」。2026-09-19 给图表 `assert_layout` 补三条不变量时修过。

39. 成对余量必须同源，判据还要防「输入已被上游改坏」。`_shape_min_w` 算文字需要多宽，`_shape_inner_w` 算已有这么宽能放多少，是同一余量的两个方向，必须对同一宽度给出同值。`_fit_labels` 曾写死 `avail-32`，和后者的 `<64 → w-8` 分支脱节，窄节点按 16px 算可用宽，文字在下游判据看到它之前就被截成纯 `…`。教训有两条。新增成对常量或函数时，后来者要调用前者，不要各自重算。判据不能只看自己算出来的值是否违规，还要能识别输入已经被上游改坏的形态；本例里 `_shrink_labels` 补了前置检查，空壳测宽 11px，远小于可用宽，只看测量值的截断分支根本进不去。这是第 38 条的另一面：判据跑到了，但它看的输入已经不是它以为的那个。2026-09-19 修图表「空壳图」时总结。

40. OOXML 的 `w:pPr` 和 `w:rPr` 是 ordered sequence，不是集合。手写 `w:shd` 或 `w:pBdr` 时禁止用 `append`，必须按 ECMA-376 的序列插位，实现在 `app/services/docx_export.py` 的 `_PPR_ORDER`、`_RPR_ORDER` 和 `_ordered_insert`。python-docx 没有暴露 `_insert_shd` 和 `_insert_pBdr`，但它自己的 `get_or_add_*` 会保序，所以「用高层 API 没问题，手写 XML 才有事」这条边界很容易被忽略。失败模式只有 Word 看得见：乱序产物用 python-docx 照常读得回来，单测全绿，只有 Word 提示「文件已损坏」。这类检查必须自证：先用修复前的真实写法造出违规，确认检查抓得到，再断言产物零违规。2026-09-21 Word 导出。

41. 「保底下限」会吃掉「收敛兜底」。给截断或裁剪函数设「至少留 N 单位」的硬下限时，先问调用方会不会要求比 N 更小。参考文件压缩的总量兜底要把每份从 200 token 削到 10 token，而 `_truncate_to_tokens` 里的 `cut = max(200, len*ratio)` 让每份纹丝不动，兜底不收敛，请求照样超窗失败；只断言「压缩函数被调用过」的单测完全看不出来。同一个函数还有两个配套坑：必须幂等，反复调用不能把截断标记叠成一串；目标值要先扣掉标记自身的 token 开销，否则会出现「削到 166、实际输出 186」的假收敛。兜底链的最后一环必须用真实数字断言收敛，本例是总量不超过预算。验证「函数被调用了」等于没验证。另外，兜底要认边界：原文自身就超预算时，把参考文件削成空也救不回请求，那时不做兜底才是对的。2026-09-23 参考文件压缩，三个缺陷都由测试抓到。

42. 「按入参惰性清理」在换 id 的用法下等于不清理。`get_references(ids)` 旧实现只 pop「入参里出现过且已过期」的条目。前端一次只持有一个参考文件 id，用户换一次文件就换一个 id，旧 id 再也不会出现在任何入参里，那条记录会一直驻留到进程重启，20 分钟 TTL 形同虚设；1MB 上限把每次泄漏从 200KB 放大 5 倍。改成全表扫过期项，即 `_purge_expired_locked()`，再加条目数和总量两道闸门。写「惰性清理」前先问「触发清理的那次访问还会不会发生」；缓存淘汰里被换掉的那一半永远不会再被访问，正是最需要回收的部分。测试要断言内部条目数 `len(_store)`，不是取回的内容对不对；按入参清理时内容完全正确，只有条目数能暴露泄漏。用例还要自证有区分力：把清理函数换成 no-op，确认用例真的会失败。2026-09-23 参考文件暂存。

43. 嵌套函数里给外层变量赋值，会让这个名字在整个嵌套函数里变成局部变量。`generate_stream` 顶层的 `ref_texts`，被嵌套函数 `merged_stream` 里一句 `ref_texts = await compress_references_if_needed(...)` 拽成了后者的局部变量，上一行的 `if ref_texts` 在任何赋值之前读取它，必然抛 `UnboundLocalError`。Python 的规则是：函数体内出现对某个名字的赋值，整个函数内它都是局部变量，和赋值语句在不在前面无关。修法是嵌套函数里用局部名承接，比如 `refs = ref_texts`，不要写回外层。这是 #26 的跨作用域版本，同一根因；同一文件此前还在 `video_path` 上栽过一次，属于同作用域变体。测试测不到它：不是逻辑错，而是运行时必炸、读代码和跑单测都正常的作用域错误，而流式端点真实运行路径此前没有覆盖。后来补了 `tests/test_closure_shadowing.py`，用 AST 全库扫描，判据是外层赋值名、嵌套赋值名、嵌套内读早于写三者的交集。扫描必须按执行顺序展开读写，不能按 AST 子节点顺序：`ast.Assign._fields` 是 `('targets','value')`，但语义上 value 先求值，直接 `ast.walk` 会把 `x = x + 1` 判成先写后读，正好漏掉最该抓的一类；`AugAssign` 也是先读后写；形参算「进入即绑定」。2026-09-23 流式生成必炸修复。

44. index.json 是手工逐字段构造的，新增字段必须三处同改。每条 transcript 分别由 `_empty_index()` 负责顶层键、`_transcript_index_entry()` 负责正常读写路径、`_rebuild_index()` 负责删掉 index.json 后全盘重扫，后者是手工写的字面量。只改前两处，一切正常，直到有人删了 index.json。给 transcript 加字段时，三处都要改，并补一条「删除 index.json 后重建，断言字段仍在」的测试；只改 `_transcript_index_entry` 的实现必失败。

    2026-10-18 起还有第四处。重建时那批从磁盘重推不出来的字段，包括分类、标签、创建时间和来源，改由 `storage/doc_meta.py` 的 `DOC_FIELDS` 从 sidecar 覆写。新增这类字段时还要多问一句：它在 `DOC_FIELDS` 里吗？不在的话重建后依然会丢，而且丢得更隐蔽，别处看 sidecar 什么都有，只有这一处缺。测试模板是 `test_store_index_recovery.py::test_classification_survives_rebuild`。

45. data-uri 的体积上限约束的是 base64 之后的字符串，不是原始文件。厂商报的字节数，或 20 MiB 这类上限，作用在编码后的 payload 上，PDF 的 base64 会膨胀 4/3。按 `len("data:<mime>;base64,") + 4*ceil(N/3) ≤ LIMIT` 反解原字节上限，取整要向下留余量。贴着理论边界取，比如 15 MiB，算出来比上限多 25 字节，照样被拒。贴边的常量等于一个随机失效的开关：它不是成功率低，而是取决于文件大小的最后几个字节，测试和实测都可能恰好抽到通过的那一侧。2026-09-23 PDF 直传。

46. 同一个静默期的两个来源要用 `max()` 合并，不能互相覆盖。直传模式下，模型解析原件和思考模式是两个正交的静默期来源：前者大约 10 秒每 MB，后者随档位是 150 或 180 秒，谁更长不一定。用 `if doc_direct: return DOC_DIRECT_TIMEOUT` 覆盖档位值，哪天常量被调小，直传就会比普通档更早被判挂起，这是一个看起来更安全、实际更早失败的隐蔽回归。写 `max(base, DOC_DIRECT_TIMEOUT)`，并用测试钉住：临时把常量调到比档位小，断言取的仍是档位值。2026-09-23 PDF 直传。

47. 直传等于有两个真相源，分叉方向很坑。把原件发给模型、本地仍照跑解析时，`rawText` 是导出、搜索和预览的真相源，但不是模型所见的真相源。扫描件上模型读懂了原件，rawText 却近乎空，或者只剩 OCR 失败的占位文本，大约 50 字符。这不是可修的 bug，而是模式固有的代价，所以必须让它可见：直传成功但 rawText 过短时，在完成期给一条 warning。判据不能是「空串」，占位文本正好是看起来有内容、实际没内容，只判空串会精准漏掉这个头号场景。本地解析也必须照跑：它不花 token，跳过它等于转录空白、导出丢内容。2026-09-23 PDF 直传。

48. 实测证明不了上界，上界只写在官方文档里。超时、尺寸、限额这类常量，不能由「实测样本乘余量」推出来；实测覆盖的永远是那几档样本，它说明的是「至少能到这么大」，不是「最大就这么大」。`DOC_DIRECT_TIMEOUT` 第一版按最大实测样本 149.3 秒乘 1.6 取了 240，看着留了 60% 余量，但官方明写首包超时最长 300 秒，240 小于 300，落在该区间的正常请求会被自己的超时掐断，只表现为静默降级，日志里只有「超时」，看起来像厂商不配合。正确做法是先查官方文档取上界，再乘余量：330 等于 300 乘 1.1，不贴边是为了避开厂商超时和我们自己超时的赛跑。这是 #39 的又一形态：判据（实测数据）是真的，但它不构成对最大值的证据。配套一点：总超时要跟着乘二，不是并列，330 到 660，两者改一个不动另一个会让某一侧先到。2026-09-23 文档能力调查。

49. WebView 里失败请求的报错无法在 JS 层抑制，唯一解法是让那条请求别发出去。`fetch` 打到未监听端口产生的 `ERR_CONNECTION_REFUSED` 由浏览器或 WebView 自动打印，`catch` 掉、降成 `console.debug` 一样照出。所以冷启动时后端还没起这类必然失败的时刻，正确做法是静默期一条请求都不发，由 Rust 侧的就绪事件唤醒。Rust 的探测在独立进程里用裸 `TcpStream` 手写 HTTP，不碰网络栈，零日志。配套有两个易错点。第一，store 或 `useState` 的初值在 render 时生效，effect 在 render 之后才跑；「未就绪」标记初值给 `true`，会在首渲染就挂载业务组件，GenPanel 一挂载就拉 `/api/models` 和 `/api/providers`，后面那句 `setBackendReady(false)` 拦不住第一次渲染；初值必须同步按环境判定。第二，与 Rust 探测重复的前端轮询要删掉，不要留作双保险，一侧零成本，另一侧每条失败都留痕，代价极不对等。回归后功能完全正常，只表现为控制台红字和加载屏闪一下，而 `backendReady: true` 恰恰是更直观的写法，所以必须用测试钉住：`vi.resetModules()` 加动态 import 改环境重取初值，并做对照实验确认改回 `true` 时真的会变红。2026-09-23 冷启动报错修复。

50. 「集合非空」不等于「有内容」，分组渲染下前者恒真。DocList 的骨架判据曾是 `docsLoading && !rendered.length && !groups?.length`，而分组模式下 `groups` 永远非空，按文件夹分组至少有一个 0 篇的「未分类」组。这条判据在默认排列下一次都没命中过：冷启动不显示骨架，显示的是「未分类 0」加空列表，正是 #19 要杀的假空态。判据要写语义，比如 `rendered.length > 0 || groups.some(g => g.docs.length > 0)`。同一根因的另一处：`groups` 非空就照画分组头，会得到「还没有文档」旁边杵着「未分类 0」，空态下必须连分组头一起跳过，即 `!emptyText`。教训是：容器里有元素是结构事实，用户能看到东西是语义事实；一旦引入可以合法为空的中间层，比如分组、分区或 bucket，两者就分家了。写这类判据前先问一句：这个集合可能含 0 个有效项吗。2026-09-25 简略模式 IDE 树。

51. 「能力存在」不等于「该路径在用它」，核实一条链要一路核到调用点。`resolve_context_window()` 确实是四层解析，依次是用户自定义、预设、provider 表、32k，函数本身没问题；但生成路径从头到尾没调用它，全仓只有 `chat_context.py` 和 `reference_compressor.py` 两个调用点，生成走的 `resolve_llm_config()` 只查第一层，第二层预设从不流入，实际落到 provider 兜底表。dashscope 和 qwen3.8-max 预设是 131,072，兜底表是 1,000,000，同一请求两个预算差 7.6 倍，而两处代码看起来都对。这个错误我自己犯过两次：设计文档里我曾写「本项目早已是四层解析、按 model_id 优先」，只核了函数是不是四层，没核该路径调的是不是它。所以「去核实一下」的正确粒度是打开调用点，看它用的是哪个函数、传的是哪个变量，不是打开函数看它写得对不对。这是 #38 和 #39 的跨模块版本：那条是断言写了但没跑到，这条是函数写了但没人调，两者都是代码看着完美、行为完全不符。同批还查出第二处：single 预算预留 `max_tokens` 写 16384，真实发出去的是 65536，相差 49152，两处注释都没提，128k 窗口下现有单文档路径本身就可能超窗。2026-10-01 多篇合成与上下文窗口。

52. 「成对操作」漏掉任一半，结果和「完全没做」一模一样。资产搬运要「复制文件」和「改写正文引用」两半；只做前一半，文件整齐躺在 `d1_chart_1.png`，正文仍写着 `chart_1.png`，裂图依旧，而日志全绿：复制成功、无异常、文件数正确。这种白做比做错更难发现，因为没有任何异常信号。写法上，测试必须断言两半的对应关系，逐条比对「新文件名 ↔ 正文引用」，而不是分别断言「文件复制了」和「正文里有 assets/」。同族还有 #14 和 #17 的双模式覆盖、#19 的双产物对称：凡是 A 改了 B 也得跟着改的地方，测试要断的是 A 与 B 的一致性，不是各自的存在性。2026-10-01 合成资产搬运。

53. 用户可见的信息要么能驱动行动，要么别出现。两条判据是同一精神的两面：提示的触发集只该包含用户真该做个动作的情形；降级标签的粒度按用户能采取的行动划分，不按实现里哪行代码失败划分。合成本轮各踩了一次。`chunked` 是总量超窗但单篇都不超，属于设计认可的终态，明说用户无需行动，却被列进「换大窗口模型吧」的 banner 触发集，于是一条设计说不用换的路径每次都会弹，不断劝人换。超窗、超时、模型抽风三种失败共用 `truncated` 一个标签，而三种该做的事完全不同：换模型、重试、检查 Key，用户看哪个标签都无从下手。判据要写语义而不是结构，「存在某状态的篇」是结构事实，就像 #50 的「容器里有元素」，「用户看到它该做什么」才是判据；答不上来就不该出现，或者该拆细。对照 #51，本条是它的消费端版本：能力要被用上，而且用在该用的地方。2026-10-02 合成预览。

54. 「有几处同源」只能由全仓搜索回答，不能由注释回答；写错数量的注释比没有注释更糟。`routers/model.py` 里那条注释白纸黑字写着「启发式拼接，本文件两处同源：test_connection 与 fetch_models，改一处必须改另一处」，实际 grep 出三处，第三处在 `routers/config.py` 的 `POST /llm/models`。危险不在于漏了第三处，而在于那条注释给出了确定感：下一位读者看到「两处、已标注」，会认为覆盖已经完整，于是连搜都不搜。这是 #39 的另一面：#39 讲成对逻辑的语义必须一致，本条讲数量本身被记错，同源关系被当成了记忆题，而它是搜索题。写下「N 处同源」时，就已经欠了一次全仓验证，grep 判据要覆盖全部相关形态，不能只搜你记得的那个函数名；改到第三处时抽公共函数，本项目「同一逻辑出现三次即抽」，并加一条 AST 源码守卫防第四份长出来。两个配套细节：守卫必须走 AST 而不是 grep，`url_utils.api_root` 的 docstring 里刻意引用了旧写法当反例，grep 会把讲代码的文字判成违规；守卫必须自证，造一个真违规样本和一个注释样本，确认前者命中、后者不命中，否则「零命中」和「扫描器没工作」无法区分，见 #38。第三处即使是死代码也要改：`/llm/models` 端点当前前端零调用，但死代码若被复活，不该带着一份不一致的判据回来。2026-10-02 Google 链路。

55. 「业务失败走 SSE 事件」是端点契约，把清洗和校验写在响应构造之前就会把它废掉。`POST /api/synthesis/stream` 的纪律写在文件顶部：业务失败必须走 SSE 的 `error` 事件，不能是 HTTP 错误，因为前端拿 `fetch` 加 reader 解这条流，中途换成 HTTP JSON 只会表现为连接中断。而入参清洗块原写在路由函数体里，在 `StreamingResponse` 构造之前，`normalize_reader_intent` 和 `normalize_source_mode` 在非法值上显式抛错，一抛就逃出流式通道，FastAPI 转成 500，用户看不到「不支持的读者意图：nope，可选 understand 等」这种可行动的文案。`source_mode` 比意图早上线，这条路径在 API 层一直是 500，而直调测试直接调 `synthesize()`，覆盖得漂漂亮亮，因为它测的就是不经路由的那一层。这是 #51 的又一形态：错误码定义齐全、文案写得很好，用户拿到的却是连接中断。同族还有 #26 和 #43 的作用域、#36 的 `AppError.status_code`：判据要落在用户真正经过的那条路径上。凡是「业务失败要可见」的端点，清洗、校验和闸门一律放进事件生成器或 runner 的 `try` 之内；新增这类端点时第一件事是确认失败路径真的走了流，并由 API 层测试钉住，`test_synthesis_api.py` 的 §8.3 和 §8.3b 各一条。2026-10-04 合成产物形态重做。

56. 路由 prefix 只在一处写，双前缀的失败模式是「两侧测试全绿，用户一直 404」。`routers/search.py` 曾自带 `prefix="/api"`，而 `main.py` 统一 `include_router(..., prefix="/api")`，实际路径变成 `/api/api/search`，前端打的是 `/api/search`，存活了四个月。两侧测试都测不到：前端测试 mock 掉了 `api/search` 模块，被 mock 的调用不会因为路径错而变红；后端 `test_search.py` 测的是 `SearchEngine`，不是 HTTP 路径，属于 #51 的「能力存在不等于该路径在用它」；e2e 冒烟从未覆盖搜索。发现它的是新写的契约测试 `tests/test_query_contract.py`，逐字段比对 HTTP 响应和 `QueryService` 输出，路径本身第一次被断言。全仓 17 个 router 里另外 16 个都是裸 `APIRouter()`，同层同构的一致性检查比逐条读代码更容易抓到这类错。同族事故 2026-07-10 在前端侧发生过一次，6 处 `/api/api/`。2026-10-04 共享查询层。

57. 派生视图必须剥自证头，而清洗正则常常按第一个 `>` 断句。思维导图的 `_build_mindmap_html` 清洗规则含 `r'<[^>]+>'`，用来去 HTML 标签，它按第一个 `>` 断句。自证头里只要某个值含 `>`，比如用户自定义维度「成本 > 收益」或意图文本「A > B」，注释就被截半，JSON 残片直接进导出物的 JS 模板字面量。两个判据陷阱。第一，必须用「值含 `>`」那一例；值不含 `>` 时该正则恰好匹配到注释结尾、整行删净，只测含注释会通过并给出假绿灯，实测确认只测这一例时撤掉修复也不红。第二，判据词必须只可能来自 meta；`"type"` 出现在 markmap 的 JS 里，`["url","type","lang"]`，`cost` 出现在 base64 字体数据里，拿它们当判据是假红，本判据第一版就跑错了。根因是「派生视图不承载自证头」这条语义没落地：剥头动作要收口在生成派生视图的函数里，不能指望清洗正则碰巧删掉它。2026-10-04 共享查询层。

58. 验证脚本必须自证隔离。「我设了环境变量」是直觉，「当前进程的 `os.environ` 里确实有」才是事实。一次性验证脚本里 `env = dict(os.environ, LIMO_CONFIG=tmp, LIMO_SECRETS=tmp)` 这种写法看起来把路径钉到了临时目录，但那个 `env` 只有 subprocess 之类显式接收它的调用才会用，当前进程里的 `config_io.save_config()` 读的是真实的 `os.environ`，缺失时按 `Path.home()` 兜底，于是脚本把用户的真实密钥库写了。症状是验证全绿，代价是污染了用户数据目录，而它不会被任何测试发现，测试只跑自己的断言。纪律有三条：隔离路径必须同时设进当前进程，即 `os.environ[...] = ...`，不是只塞进传给子进程的 dict；跑完断言「未污染真实位置」；万一真写脏了，清理前先判断用户是否已迁移，「用户从未迁移，YAML 无 `secrets_ref` 且旧字段非空，那个密钥库必然是我刚创建的」是唯一能安全删掉它的推理。这是 #38 的邻居：那条问判据会不会红，这条问判据会不会伤到不该动的东西，两者都在问「你凭什么是安全的」，答案都只能来自断言。2026-10-04 密钥卫生。

59. 同一份契约写在两处时，被覆盖的那一处不会报错，只表现为行为退化。`limo --json list` 的 stdout 里混进了人类可读输出。根因是 argparse 把子命令的结果写进同一个 namespace，子命令侧 `--json` 带 `default=False`，会覆盖主 parser 刚设好的 `True`，`| jq` 于是直接炸。修法是子命令侧用 `default=argparse.SUPPRESS`，没给这个参数就什么都不写。同一个坑的第二个形态：`--base-url` 和 `--timeout` 只注册在主 parser 上时，`limo status --base-url X` 得到 `unrecognized arguments`，把「位置放错了」说成「参数不存在」，用户会以为这个选项根本不支持，于是放弃那条本就该存在的用法。判据是：凡是同一参数要在多处可用、同一开关由两层定义，就加一条两处都试的门禁。本项由 `check-cli` 第 3 项抓到：它对着不可达端口跑 `status --base-url`，参数解析错误会以 exit 2 而不是 4 暴露。2026-10-04 CLI。

60. 同一类坏输入，因为字符集不同得到两种退出码，而错的那一种是无声的。`limo get ../../etc/passwd` 报 exit 3，表示未找到；`limo get 'bad id!'` 报 exit 5，表示数据异常。同样是坏输入，只因含 `/` 就走了另一条路：`/` 被 URL 编码成 `%2F`，又被 Starlette 解码回 `/` 用于路由匹配，于是落到「没有这条路由」，FastAPI 默认 404，CLI 说未找到。exit 3 会诱导调用方换个 ID 重试，而它已经重试了五次；exit 5 才说出「这个输入本身就是坏的」。修法是 `require_ident()` 在客户端用与后端同源的 `is_valid_resource_id` 预校验，HTTP 和 `LocalSource` 两条路径都调用。本地路径不校验时，同一个坏 part 会走到查不到，变成 exit 3，和 HTTP 路径的 exit 5 分叉。判据：凡是「要当路径段用」的输入，校验不能只发生在服务端，因为客户端拼完 URL 之后它的形态已经变了。同源判据，也就是用同一个函数，不是洁癖，是这类分叉的唯一防线。2026-10-04 CLI。

61. 两个传输层对同一件事的表达不同源时，错的那一侧会静默退化。`--all` 在 `LocalSource` 里是 `limit=None`，这是 `QueryService` 的语义；在 `HttpSource` 里必须是 `all=true` 且不传 `limit`，因为后端默认值是 50，不是全部。归一成 `limit=None` 之后，HTTP 路径少拿了 26 篇，返回的却是一个完全正常的成功：无警告、结构正确、不抛错。这是 #54 的镜像：#54 是同源的数量被记错，写「两处」实为三处的注释给了确定感；本条是看似同源的语义其实不同源。纪律是：写下「这两处做同一件事」之前，先各自读一遍它们到底怎么表达那件事。门禁要断并集等于全集，只断「返回了一个列表」必过，少给 26 篇也满足。配套陷阱是门禁本身「永远跳过」等价于没有：`list --all` 那条曾是 15/16，唯一失败项就是它。埋点必须有能力失败。2026-10-04 CLI。

62. 「延后提交」的 pending 必须有人消费。不改变 `currentDocId` 的操作如果进了 pending，就永远没人管。文档标签页用「意图先进 `pending*`、真正跑 `loadDocContent` 时才提交」换来「取消天然等于什么都没发生」，免去了快照回滚。但 `pendingClose` 只在 `commitTabChange` 里被消费，而后者只在 `loadDocContent` 跑时才调用。一个不改 `currentDocId` 的关闭操作，典型是关一个非激活标签，如果也进 pending，就永远关不掉，且零报错。判据统一为「该操作是否改变 `currentDocId`」，三个 close 动作各分两支：改变就进 pending，不变就立即执行。凡是「先记意图、稍后提交」的设计，都要问一句「这个意图一定会遇到提交点吗」。把不需要等待的操作也塞进等待队列，它们等的那个时刻永远不会来。测试要断「组立即变化，且 `pendingClose` 仍为 null」，只断「最终能关掉」会同时放过两支。2026-10-05 文档标签页。

63. React 的 `onWheel` 是 passive 的，`preventDefault()` 在里面无效，要拦就得挂原生监听。React 把 `wheel`、`touchstart`、`touchmove` 按 passive 注册在 root 上，处理器里调 `e.preventDefault()` 只得到一条控制台警告，拦不住浏览器或 WebView2 的默认缩放。症状是正文字号变了，整个应用也变了，形成双份缩放。要阻止默认行为，必须 `el.addEventListener('wheel', h, { passive: false })` 挂原生监听，并返回清理函数；监听挂在目标容器上，不要挂 window，既落实作用域，也避免鼠标在别处滚动时误触。这条单测测不出来，因为 jsdom 不派发真实合成事件，也不做默认行为，只能靠人工验收「整个界面没跟着变」。键盘路径同理：`Ctrl+=`、`-`、`0` 的 `preventDefault()` 能否拦住，取决于 WebView2 的宿主级加速键开关 `AreBrowserAcceleratorKeysEnabled`，不能从代码推出来。2026-10-05 正文字号缩放。

64. 同一维度出现多个倍率时，「乘的是哪一个」要有唯一真相源。正文字号同时受三样东西影响：`fontScale` 是字号倍率；`fontSizeScale[contentWidth]` 是宽度档的「档感」，挂在外层 `.preview-content` 的内联 `fontSize: …em`；vendor 还在 `.markdown-body` 写死了 `font-size:16px`。新字号必须写 px。写 em 会和外层那份 em 相乘，比如 1.06 乘 1.25 等于 1.32，字号会随宽度档漂移。版宽换算必须乘 `fontScale`，绝不能乘 `fontSizeScale`。漏乘前者的症状是方向反的：放大后「限制每行 40 字」算出 640px，实际每行只放得下 25 字，越放大越挤；多乘后者会让版宽跟着宽度模式变，正是当初要避免的方向。把换算抽成纯函数 `measurePxOf(measure, fontScale)`，让同源从肉眼核对变成可断言。旁路进来的第二个倍率哪怕名字很像，比如 `fontScale` 和 `fontSizeScale`，也是坑；字号的真相源只能有一个。2026-10-05 正文字号缩放。

65. 同一条约束写在两种语言里时，必须由机器核对，因为失效的那一半只在特定运行形态下暴露。应用快捷键的清单写在两处：`App.tsx::handleAppKeyDown` 的 `switch (e.key)` 真正干活，`lib.rs::webview_keys::is_app_shortcut` 负责在打包版里把这些键从 WebView2 加速键手里放行到网页，否则 `preventDefault()` 根本不触发。后者的失效方式是本项目最难自查的一类：Rust 侧漏一个键，开发模式一切正常，打包版那个键没反应，零报错零日志，而开发模式恰恰是日常改代码时唯一在用的形态。根因不是谁写错了，而是同一集合的两半分别住在前端和 Rust 里，没有任何编译器或测试天然覆盖两者的一致性，不像 TS 里两处 import 同一个常量。修法是把两边都当数据解析出来做集合相等断言，`appShortcutKeys.test.ts` 读两份源码各自提取键集合；同时让 `matches!` 里每个 `VK_*` 名字都能在同文件的 `const` 表里查到，引用未定义的常量名等于静默少放行一个键。这是 #39、#52、#54 那组成对逻辑的跨语言版本。#54 说同源是搜索题不是记忆题，本条补上：当搜索跨不出语言边界时，只能靠源码级守卫。2026-10-05 打包版加速键放行。

66. 往产物正文里加一个协议元素，等于同时改 N 个消费点，而「零回归」的判据是「没有协议元素时逐字节相同」，不是「有元素时正确」。`limo-block` 落地时，同一条正文要流经 7 个消费点：HTML 导出转换成 `<div class="md-block">`；Word 导出转换成单单元格表格；思维导图剥离；md 和纯文本导出剥离；合成管道剥离，否则标记进 prompt 还计 token；字数统计 `chars` 剥离；H2 切分跳过块内的 `##`。两种处置，转换和剥离，不是不一致，而是消费点性质不同：有视觉层的地方跟随预览，没有的地方要干净。漏掉任一个都不报错，症状分别是导出物里躺着一行 `<!-- limo-block:v1 … -->`、合成产物把标记当输入、字数虚高，都是只有对照实机才看得见的静默失效。「留口子」的具体形态就是这张消费点表：本轮只做了 `limo-block` 一个类型，但表已按「图表和 OCR 失败占位也要走同一套」设计好，下一批接入不用重新论证架构，只需往表上加行。两条配套纪律。第一，零残留降级：未闭合、未知 `type`、嵌套，一律只剥标记行，块内文字一字不丢，剥完与「从未写过标记」逐字相同。这是「无标记等于正常文章」的机器可验证形式。第二，零回归靠结构不靠自觉：默认态不写属性，`data-marker-decor` 缺失即默认；CSS 规则全带前缀选择器；`render_blocks_html` 在无标记时逐字返回原渲染结果。三条合起来，才能把「无标记产物的导出 HTML 与改造前逐字节相同」写成一条断言。这套守卫抓出过一个真实缺陷：`_CARD_TOKENS_CSS` 是导出页唯一的 `--tk-*` 提供者，导出主题一个都不提供，它原先只在 `skeleton == "card"` 时注入，于是 `paper` 且有标记时，`blocks.css` 的 `border-left: var(--tk-accent)` 整条声明作废，导出 HTML 里强调块一点样式都没有，而应用内预览完全正常，零报错。这又是 #39 和 #51 的「断言全过、肉眼等于没有」。判据只写「有标记时结构对不对」是不够的，无标记时那个字节有没有多出来，才是零回归的真正边界。2026-10-10 产物语义标记。

67. 祖先的 `backdrop-filter`、`transform`、`filter` 会创建包含块，`position: fixed` 的后代不再相对视口定位。DocLibrary 的分类对话框写的是 `fixed inset-0`，但它挂在带 `backdrop-blur-[20px]` 的 `<aside>` 里，遮罩只覆盖那块面板，用户原话是「这一个界面还是卡在那一个文档栏里面」。同一形态在项目里一次查出 6 处，包括文档库的分类、合成、删除确认，以及对话浮窗的重命名、删除、消息编辑。这说明它不是偶发笔误，而是模式化陷阱：`fixed` 读起来就是「相对视口」的保证，读代码时没有任何线索提示它被祖先改写了参照系，而症状完全不像定位问题，用户会描述成「卡在某个面板里」，像布局 bug。修法是该面板内的浮层一律 `createPortal(…, document.body)`，先例是 `ui/ContextMenu.tsx`，并在面板根元素上留一条常驻注释声明这条纪律。根因在祖先的样式上，不在浮层自己身上，不写下来下一个人只会再犯一次。判据是「这个面板的根元素有没有 `backdrop-blur`、`transform` 或 `filter`」。GenPanel 也有 `backdrop-blur`，但内部没有 `fixed` 元素，所以不需要改；blur 本身不是错，它只是把面板变成了后代的定位参照系。PreviewArea 根无 blur，同理。测试的连带影响：Portal 之后 `container.querySelector('[data-…]')` 恒为 null，`fireEvent.click(null)` 报的是「provide a DOM element」，看起来像测试写坏了，实际是组件换了挂载位置，查询必须从 `document.body` 走。批量替换时别把 helper 的定义体也换掉：`(sel) => document.body.querySelectorAll(sel)` 被替换成 `allInDialog(sel)` 会造成无限递归，同源替换会命中定义自身。2026-10-11 智能分类两阶段。

    例外：`absolute` 锚在某个元素上的下拉不能 Portal，2026-10-11 补。「一律 Portal」这句话会把人带沟里。`FilterPopover` 的筛选浮层和对话 `ChatInput` 的 @ 浮层都是 `absolute right-0 top-full` 挂在触发按钮上的下拉，Portal 到 body 就失去定位基准，落到初始包含块，也就是视口左上角。这两处正确的修法是更小的动作：删掉透明遮罩，改为在 `document` 上监听 `mousedown`，用 `rootRef.contains(e.target)` 划内外界。原注释担心的「点按钮本身也算外部」正是由 `contains` 解决。判据细化为：先看这个浮层是「对话框」，整块 `fixed`，还是「下拉」，锚在元素上；前者 Portal，后者监听 document。两处的遮罩此前看着在工作，面板内点击确实能关，失效面只在「点面板外」，而用户几乎总是往面板外点，所以实测很容易发现，静态读代码却看不出来。2026-10-11 代码审查修复。

68. 文档里的「别处状态」是手写的第二真相源，节号必须机器校验，因为它和 import 路径是同一类东西。一份主题恰恰是「文档与代码漂移」的报告，自己 16 处「第 N 节」里有 13 处指向不存在的章节，而外部审查者只发现了 1 处，剩下 12 处是人工核对时漏掉的。根因很干净：节号手写在正文里，不是从标题生成的，而章节结构在成稿过程中重排过，于是一个编号有了两个真相源，标题的实际顺序和正文手写的数字，而没有任何东西会在两者不一致时报警。为什么长期没被当回事：文档散文读起来像叙述，不像引用，所以没人觉得它需要机器管，可它与 import 路径在语义上完全是同一件事，一处改名、多处失效。判据是：本文档的编号标题集合，必须覆盖本文档所有「第 N 节」里的 N。项目里「第 N 节」一律指本文档内章节，跨文件引用会写明文件名，所以校验不需要解析任何链接。落地是 `scripts/check-doc-refs.py` 加 `docs` 门禁，约 0.2 秒。三个必须的取舍。第一，准入判据是「有 h2 整数编号标题」，不是「有编号标题」；CHANGELOG 用 `### 1. 修复：…` 表示同一天做了哪几件事，拿它当章节编号会让整篇被纳入，而它里面的「新增第 8 节」指的是测试文件里的节，实测误报 2 处。第二，代码块，包括围栏和行内反引号，一律视为字面文本；这同时给出了一条零成本豁免通道：勘误表要记录「旧版这里写的是 `第 3.1 节`」时，包进反引号即可。第三，判据必须自证有区分力：`--selftest` 有 9 条合成样本，每条对应一处真实取舍，外加一次性探针文件做端到端对照，LF 和 CRLF 两种行尾都验过。同批修掉的另一形态是规模数字：提交数、行数、测试文件数整张表停在旧时点，还出现 `204 ≠ 140+63+5` 这种自相矛盾，那个 204 是三个分量之和算错的。这个没有机器判据，因为「哪些数字算该同步的」本身是判断，也没有第二个真相源可比对，只能靠纪律：写数字时标明它取自哪条命令、哪个时点。这是 #54 的文档侧延伸：#54 说同源是搜索题不是记忆题，本条补上：当被同源的东西是散文里的数字时，连搜索都救不了你，只能上机器校验。反面教材也值得一提：评审者自己的报告也犯了这个错，它只拿到报告正文，没有仓库源码和 diff，于是把「13 处失效」读成了 1 处，还对第一节数字的陈旧程度做了过重的推断。2026-10-11 待评审文档勘误。

69. CSS 自定义属性继承的是计算值，不是指定值，所以派生必须在每一个可能被设属性的元素上自己重跑一次。主题层把 26 套配色的色相、饱和、亮度收成原语，比如 `--accent-hue`，`--tk-accent` 由它们派生。规范的 `Computed value: specified value with variables substituted` 意味着 `var()` 替换发生在继承之前：`:root { --tk-accent: hsl(var(--accent-hue), calc(var(--accent-sat) * 1%), var(--accent-lit)) }` 在 `<html>` 上算完就固化了，此后在子元素上写 `data-accent="rouge"`，它只改了 `--accent-hue`，不会改变那个已经是具体颜色的 `--tk-accent`。同一形态在直接声明的轴上不成立：`[data-base]`、`[data-texture]`、`[data-font]` 直接在色卡元素上声明 `--tk-surface`、`--texture-bg-color`、`--font-reading`，子元素自己就是声明者，从一开始就是对的。「三条轴都正常，只有 accent 坏」这个反直觉的分布，根因就是它走了派生，这也可以用来判断一条轴属于哪类。修法是补一条 `:root, [data-accent] { --tk-accent: …; --tk-secondary: …; }`。改前全仓只有两处 `--tk-accent:` 声明，都在 `:root` 系上，没有任何规则在 `[data-accent]` 下重新派生。`:root` 那一半同样必需：首帧 JS 未执行，以及调用方根本没设该属性时，只写 `[data-accent]` 会让主色整条消失。暗色下应重设参数，不是重设派生结果：`[data-theme="dark"]` 只覆盖 `--accent-lit: 62%` 即可，`var()` 替换用的是该元素上 cascaded 后的参数，与规则先后无关，结果正确。这也正是把该块里四行重复的 `--tk-accent` 和 `--tk-secondary` 删掉所保证的；留着就退回顺序裁决，两种机制并存会让后人不知道哪个在起作用。判据：加一条派生型轴时先问「除了 `:root`，还有谁会被设这个属性」，答案非空，就必须把那批选择器一起写进派生规则。2026-10-16 主题层抽出。

70. `@media (prefers-color-scheme: dark)` 与 `@media print` 不互斥，暗色是屏幕概念，纸永远是浅的。导出页原先是「先铺暗色段，再写一段 `@media print` 还原成浅色」，靠源顺序裁决，媒体查询不加特异性，同特异性后者胜。这条链的脆弱之处不在写法，而在它需要被记住：暗色段和还原段的先后没有编译器管，挪一下就静默失效，症状只在「用暗色偏好打开导出文件并且打印」这一个组合下出现。更深一层，那份「暗色到浅色」的还原表是同一份主题数据的第二份副本，而且不跟随用户配色，选「胭脂」的暗色用户打印出来是默认蓝。改法是把暗色块整个包进 `@media screen`，写成 `@media screen and (prefers-color-scheme: dark)`，或者 `@media screen { [data-theme="dark"] { … } }`。打印时它根本不匹配，落下来的是该配色自己的浅色档。一处改动让三个宿主同时正确：应用内、导出屏幕、导出打印，而且不再需要维护任何还原表。`html:not([data-theme])` 这个前缀是给「跟随系统」那一档用的：应用内和跟随导出时 `<html>` 上有 `data-theme`，它不匹配，零影响。代价如实记录：对应用本身 Ctrl+P 也会打印成浅色，可以接受，那套样式本来就没适配过，而且方向是更可读。判断媒体查询是否互斥只需一个动作：把它们写在一起，看会不会同时命中。`prefers-color-scheme: dark` 描述的是读者环境的偏好，与「这是纸还是屏幕」正交。2026-10-16 导出跟随主题。

71. 测试里用正则解析 CSS 文本时，`@media` 嵌套会把内层选择器吃进声明体，判据恒为 -1 且不报错。拿 `([^{}]+)\{([^}]*)\}` 提取「所有定义了某个自定义属性的规则」是常见写法，致命处在 `[^}]` 排除了 `}` 却包含 `{`。遇到 `@media screen { [data-theme="dark"] { --tk-surface: … } }` 时，`([^}]*)` 会一路吃到内层的 `}`，于是选择器被算成 `@media screen`，真正的 `[data-theme="dark"]` 掉进了声明体。症状正是本项目最警惕的一类：`findIndex(s => s.includes('[data-theme="dark"]'))` 返回 -1，于是「dark 必须排在全部基调之后」这类比较断言要么恒真要么恒假，测试不红，只是从此不再测任何东西，见 #38。触发条件还特别隐蔽：主题层一直就有 `@media` 块，只是给暗色块包上 `@media screen` 的那一刻，原本正常的解析器才开始看不懂它。修法是解析前先做一次「剥掉 `@media … { … }` 外层包装」，用括号配对删除，让内部规则平铺；而且必须剥注释之后再做，注释里往往逐字写着 `@media …` 当说明，本项目的注释尤其爱这么写。写「从 CSS 源文本里提取规则」的工具时，先问这份文件里有没有嵌套块，有就先把嵌套解掉，别指望一个平铺正则同时处理两者。2026-10-16 导出跟随主题。

72. `Path.read_text()` 的 universal newlines 与 `bytes.decode()` 不等价，换成后者时，产物自证头会静默丢失。给编辑保存加「外部改动检测」时，把读产物改成「读原始字节，要算哈希，再 `decode` 一次」，看起来只是省了一次 I/O。但 `read_text()` 走的是 universal newlines，会把 `\r\n` 归一成 `\n`，`decode()` 不会，而 Windows 上 `atomic_write_text` 写出的就是 CRLF。于是磁盘上每一行都带 `\r`，`parse_artifact_meta` 的首行判据整条失效，`startswith("<!-- limo-meta")` 和 `endswith("-->")` 都不成立，有头被读成无头，当成历史产物。`source`、`promptVersion`、`edited` 一起消失，`edited` 从 `true` 变 `false`，零报错。本轮实测就是被 `test_markdown_edit` 的第 1 条断言抓到的。同一个函数还要用 `utf-8-sig`，不是 `utf-8`：外部编辑器另存的「UTF-8 带 BOM」会在首字符多一个 `﻿`，症状一模一样，而 BOM 更坏一层，不剥掉的话它会被当成正文留在文件里，再保存一次就写进正文。纪律：凡是「从字节自己解码」的读路径，必须补齐 `read_text` 悄悄做过的那两件事，剥 BOM 和归一换行，并把它们收进一个函数，本项目是 `store.read_artifact_file`。三处读产物的调用点各写一遍，漏掉的那处不会报错，只会在「这次的产物带 BOM 或是 CRLF」时少几个字段。配套的第二半：哈希要算原始字节，不是解码后的文本，否则「另一个编辑器只改了换行或只加了个 BOM」这类改写检测不到。检测的目的正是「文件被动过」，不是「文字变了」。2026-11-08 产物编辑乐观锁。

73. 长操作的状态必须有一个组件之外的读口，判据是「组件卸载以后，这份状态还能从哪里读回来」。前端状态有三层寿命，它们看起来是同一种东西，都是 React 里读得到的一个值，失效时的症状也一模一样：界面显示什么都没在跑，后台在跑。三层分别是：

    ① 组件 `useState`：组件卸载即丢，连在同一页面里切走再切回来都捡不回来。
    ② 前端 store，Zustand slice：跨组件共享，撑得过切页，撑不过 F5 和应用重启。
    ③ 后端进程或 Rust 进程内存：撑得过刷新，进程重启后的去留由持久化那一侧决定，`jobs.db` 撑得过重启，`static PREPARED` 刻意不撑。

    判断这份状态该住哪一层时，不要按「谁在用」猜，只回答一句话：它描述的是一次操作，还是用户眼前的一个视图？操作必须住第 ③ 层，并且可以被读回。本轮迁移了两处：插件依赖安装住 `jobs.db` 加 `GET /api/jobs`，更新下载住 `static SNAPSHOT` 加 `get_update_state`。视图可以住 ①②，但前提是它没有副作用。`ExportPanel` 的导出选项、分类预览的勾选，丢了就丢了，用户重新点一次，成本几秒。

    还有一类容易误判：结果就是这条连接本身，比如批量导出的文件从这个请求里流出去。它属于第 ① 层，关掉面板等于放弃，这是语义不是缺陷，别给它补读口。它和「导出选项」是同一张面板上的两件事，处置却相反：选项可以丢，导出这次操作丢了对。

    仓库里已经有三处，分属三种形态，可以直接对照：

    - `SearchIndexCard` 的重新索引：状态住后端 `VectorWorker`，卡片卸载完全不影响它，重挂载读 `/api/search/index-status` 就回来了。这是一直都对的那一份，判据本身早就成立，只是此前没人把它写成规则。
    - `UpdateCard` 的下载安装：2026-11-10 补的读口。下载跑在 Rust 里，进度回调走的是发起 `invoke` 的那个页面上的 `Channel`，刷新即断，而下载照常推进，下完还会把进程换成新版本。不补 `get_update_state` 的话，界面显示「已是最新版本」，用户完全不知道刚才那次「什么都没发生」是一次更新。
    - `ExportPanel` 和分类预览：刻意留在组件里。写下来是为了让下一个人别再顺手统一，把无副作用的视图搬到 store 只是多一份要清的状态。

    测试的形状只有一种：挂载，启动，卸载，重挂载，断言状态还在。注意不能只断言「重新挂载后能渲染」，那在实现是「重挂载就重新发一次请求」时也通过；要断言的是同一次操作的那份状态，包括进度、已下字节和失败原因，原样回来。同一个错法还有第二面：入口会有多个，状态必须只有一份。更新流程有卡片、任务面板、顶栏三个视图，它们全部读写 `updateSlice` 的同一份 `update`；插件安装的「正在装」不是组件自己的 `installing` 布尔，而是从 `jobs` 里按 `kind + payload.name` 查出来的。任何一处各存一份，卸载或刷新后就只有那一处会坏。2026-11-10 长操作托底。

74. 新增一个长操作等于五步，缺哪一步都是「看得到、接不回来」。#73 回答「这种状态该住哪一层」，这条回答「照着改哪几处」。三步做完能让任务跑起来并显示在面板上，但结果接不回来，而那只在用户切走或刷新页面时才出现，日常点一遍是绿的。五步依次是：

    ① 判该不该进。见 [job_handlers.py](../backend/app/services/job_handlers.py) 模块文档的「哪些东西该迁到这里」。主判据：组件卸载之后，这个操作的结果从哪读回来，答案必须指向一个具体的端点或文件。两条排除项：结果只活在这条连接上，比如批量导出，关掉面板等于放弃，那是模态语义；已有等价读口，比如重新索引住 `VectorWorker`，导入、转录、生成住 `processingTasks`。时长不是判据：队列是单消费者串行的，30 毫秒的写盘排在十几分钟的合成后面，等于点了没反应，分类提交正是因为这一点不进队列。

    ② 注册 kind：`queue.register(kind, handler, label=…, retry_on_restart=…, timeout=…)`，写在 `register_builtin_handlers` 里。
三件事各有判据。
`label` 是给人看的中文名，前端经 `GET /api/jobs/kinds` 取，不抄第二份。
`retry_on_restart` 问「重跑会不会再花钱、能不能容忍半程副作用」：`synthesis` 标 `False`，一次计费的重跑等于让用户为一次崩溃付两次钱；`epub.interpret` 标 `True`，它自己有检查点。
`timeout` 是兜底上限，管线自己的超时应当先到并给出可行动的文案，`SYNTH_JOB_TIMEOUT` 大于 `SYNTH_TOTAL_TIMEOUT` 就是这个意思。
handler 是 `async (job, ctx)`，与外界只经 `ctx.report(progress, message)`、`ctx.check_cancel()` 和 `ctx.watch_cancel(event)` 交互；失败抛 `JobFailed(message, detail=, code=)`，取消抛 `JobCancelled`，不要自己 try/except 吞成一条 done 任务。
可续跑的操作，进度的真相源是管线自己的文件，比如 `{doc}/epub_task.json`，任务行只回答「在不在跑」，两处都存进度就必然对不上。

    ③ 提交方：`queue.submit(kind, payload, idempotency_key=…)` 返回 `(job, created)`。接口统一返回 `{"job": job_json(job, queue), "created": created}`。`job_json` 住在 [routers/jobs.py](../backend/app/routers/jobs.py)，别的路由也用它，别自己序列化一份。`created=False` 是正常语义，表示同键的上一条还在跑，不是错误；提交方要把它翻译成「已接到那条任务上」，不要弹报错。幂等键只在「进行中」时占位，上一条结束后同键会建新的。不要再加文档专属的取消端点：`POST /api/epub/cancel/{id}` 已在 2026-11-10 删除，取消只有 `/api/jobs/{id}/cancel` 一处。两个入口的下场是有一处忘记处理 `cancel_requested`。

    ④ 面板：[TaskPanel.tsx](../frontend/src/components/ui/TaskPanel.tsx) 的 `JOB_META` 加一项 `{ Icon, color, bg }`，图标颜色走 Tailwind token，不写裸 hex；目标行按 `payload` 挑一个给人看的值，缺了会退化成显示 kind 名。组件侧只订阅 `jobs` 里那条记录，即 `Object.values(s.jobs).find(j => j.kind === … && isJobActive(j))`，不要自己起 `useState` 布尔或定时器，否则就退回 #73 的第①层。

    ⑤ 结果补偿：[jobsSlice.ts](../frontend/src/store/jobsSlice.ts) 的 `settleVanished` 加一个 kind 分支。默认任务列表只带「进行中 + 未忽略的失败」，结束在前端只表现为那行消失了，所以必须在这里取回终态、把结果接回界面：`adoptFinishedSynthesis` 拉文档列表，`adoptFinishedEpub` 读 notes 和 polished 进预览。然后给 `frontend/src/test/jobsSlice.test.ts` 补两条用例：没开着这篇时只刷新列表并提示，正开着这篇时产物进预览。这一步也别挪进 SSE 回调，SSE 只在有人正在看时存在，而这里要解决的正是没人在看。

    三条已落地实例正好覆盖不同情况：`plugin.install` 的结果是一个 `.venv`，回到设置页重新拉列表就看见；`synthesis` 的结果是一篇新文档；`epub.interpret` 的结果是当前文档的两个产物加一份可续跑的检查点。2026-11-10 长操作托管收尾。

75. 提示词版本要不要 bump，判据只有一条：同一个输入会不会得到不同的输出。`PROMPT_VERSION` 写进产物自证头，回答「这份产物凭哪版提示词生成」，它本身不改变任何一次调用。会改变输出的都要 bump：`generation/prompt.py` 的模板串、`prompts/notes_styles.py` 的风格文本、`get_chart_format()` 与 `get_markdown_block_format()` 的措辞、合成管道与参考文件摘要的 prompt、`IMAGE_PROMPTS`。不 bump 的有三类：对话侧 `agent/prompts/*.md`（不产生产物，没有自证头可标）、temperature / 超时 / max_tokens 这类参数（进 `generated.params`，是另一个维度）、只改代码逻辑不改发给模型的文本。

    手抄版本号漏过一次：`1ef7e23` 加了关键词规范却没 bump，于是 `"23"` 同时对应两种 prompt。现在 `PROMPT_FINGERPRINT` 用 AST 扫同一批文本的字面量，测试断言声明值等于现算值。它不判断该不该 bump，只让忘记同步变成一次响亮的失败。改完 prompt 先看指纹测试红不红，再回上面的判据决定是 bump 还是只更新指纹。⚠️ 指纹常量不能写成函数调用 `PROMPT_FINGERPRINT = prompt_fingerprint()`，那样「声明值等于现算值」恒真，守卫等于没有。

76. 不要用「每一节都要怎么写」这类全局写法约束去改 prompt。试过三次，都撤回了：要求每节标题下第一段先说清这一节确立了什么；要求每一节都按固定的五条结构写；把关键词加粗规范按正文长度门控。前两条要求模型改变默认写法，而同一份 prompt 里还有几十条规范在争注意力，压过其中一条是必然的，而且从单个产物上看不出来，要拿同一篇的新旧两版对照才发现。第三条不是写法问题，是把「加粗服务于折叠视图」当成了「加粗只属于折叠视图」。

    判据是：改 prompt 时说明这个标记是什么、谁在读它，不要规定全局怎么写；下游有一个消费者，不等于这个标记只为它存在。还有一条可操作的检验：改完能不能用产物里的一个量数出效果。能数就可以做；只能靠代理判据时，测出「没变化」分不清是规范没用还是判据不灵。2026-11-08 提示词规范撤回。

