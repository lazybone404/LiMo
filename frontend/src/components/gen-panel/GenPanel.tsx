import { useState, useEffect, useRef, useCallback, useMemo } from 'react'
import { useStore } from '../../store'
import { submitTask, pendingCount, MAX_CONCURRENT, cancelQueued } from '../../lib/task-queue'
import { streamGenerate, getMarkdown, listEnabledModels, listProviders, ingestURL, ingestText, ingestFile, processImage, saveEngineBindings, ensureFolderPath, listFolders, getErrorMessage, type EnabledModel, type Provider, type IngestErrorInfo } from '../../api/client'
import { registerAbort, unregisterAbort } from '../../api/taskManager'
import { cancelTask } from '../../api/taskManager'
import { isJobActive } from '../../store/jobsSlice'
import { getStreamBuffer, appendStreamBuffer, setStreamBuffer, deleteStreamBuffer, scheduleFlush, flushImmediate } from '../../store/streamBuffers'
import { onConfigChanged } from '../../lib/configEvents'
import { PanelLeftClose, XCircle, Plus, X } from 'lucide-react'
import { loadGenPrefs, saveGenPrefs, type GenPrefs } from './genPrefs'
import { buildGenOptions, pickFormats, supportsCapability } from './genOptions'
import { EngineSelect, type EngineOption } from './EngineSelect'
import { ImportSection, type ImportError } from './ImportSection'
import { BatchImportDialog } from './BatchImportDialog'
import { SourceListDialog, type ListImportOptions } from './SourceListDialog'
import { useBatchImport } from './useBatchImport'
import { planBatchUrls } from './batchImport'
import { useSourceRun } from '../../lib/source-list-runner'
import { batchTranscripts } from '../../api/transcripts'
import { importSourceItems, type SourceItem } from '../../api/sources'
import { GenerateOptions } from './GenerateOptions'
import { ImageModeCards } from './ImageModeCards'
import { EpubInterpretPanel } from '../preview/EpubInterpretPanel'
import { EXT_TO_SUBTYPE, getSubScenario, getTypeMeta, pickStyleKeys, reconcileStyle, styleOptions } from './constants'
import { imageModeLabel } from '../../lib/imageModes'
import { detectImportUrl } from '../../lib/url-detect'
import { toMarkdownMeta } from '../../lib/markdownMeta'
import { optimisticDoc } from '../../lib/docEntry'
import { useIngestPrefs } from '../../lib/ingest-prefs'
import { useTaskRunner } from '../../hooks/useTaskRunner'
import { useStartTranscription } from '../../hooks/useStartTranscription'

// 会话级标记：参考文件意图缺失提醒只弹一次（无论确认/取消，用户已理解机制）
// 模块级变量 → 刷新页面清空（与 refFile 仅会话内不持久化一致）
let refNoNotesPrompted = false

const _EMPTY_OBJ: Record<string, any> = {}

/**
 * 生成/处理失败的结构化形状（面板内直接渲染，故不跨文件）。
 *
 * ⚠️ `message` 之外全部**可选且缺省**：纯前端校验（「请先选择文档」）只填 message，
 * 后端信封里没有 hint 的错误也只填 message —— 与改造前逐个字段一致。
 *
 * ⚠️ **`retry` 是「这条错误有没有一个可重试的动作」，不是「能不能重试」的方向** ——
 * 这个红框同时服务**生成**与**图片处理**两条链路（两处都往同一个 `error` 里写）。
 * 若按钮固定调 `handleGenerate`，图片处理失败时点它会在背后开始生成一篇笔记，
 * 而界面上只是红框消失、任务栏多一条「生成中」—— 用户点的是「重试」，拿到的是别的事。
 * 故**显式把重试动作挂在这条错误上**；没有 `retry` 的错误不渲染按钮。
 * `recoverable === false`（后端明确说不可恢复 / 纯前端校验）同样不渲染。
 */
interface GenError {
  message: string
  hint?: string
  detail?: string
  recoverable?: boolean
  /** 点「重试」要做的那件事。缺省 = 这条错误没有可重试的动作 */
  retry?: () => void
}

export function GenPanel() {
  const caps = useStore(s => s.capabilities)
  const currentDocId = useStore(s => s.currentDocId)
  const processingTasks = useStore(s => s.processingTasks)
  const setCurrentContent = useStore(s => s.setCurrentContent)
  const setCurrentPolishedContent = useStore(s => s.setCurrentPolishedContent)
  const setMarkdownMeta = useStore(s => s.setMarkdownMeta)
  const markdownVersions = useStore(s => s.markdownVersions)
  const setMarkdownVersions = useStore(s => s.setMarkdownVersions)
  const bumpStreamTick = useStore(s => s.bumpStreamTick)
  const clearDocTasks = useStore(s => s.clearDocTasks)
  const imageResults = useStore(s => s.imageResults)
  const setImageResult = useStore(s => s.setImageResult)
  const setActiveView = useStore(s => s.setActiveView)
  const setProcessing = useStore(s => s.setProcessing)
  const failTask = useStore(s => s.failTask)
  const addToast = useStore(s => s.addToast)
  const docs = useStore(s => s.docs)
  const currentDoc = docs.find(d => d.id === currentDocId)
  const isEpub = currentDoc?.sourceType === 'epub'

  // ── 从 localStorage 恢复 ──
  const saved = loadGenPrefs()
  const [style, setStyle] = useState(saved.style)
  const [selectedCore, setSelectedCore] = useState<string[]>(
    saved.selectedCore?.length ? saved.selectedCore : ['notes', 'polished']
  )
  const [formatToc, setFormatToc] = useState(saved.formatToc)
  const [formatLink, setFormatLink] = useState(saved.formatLink)
  const [formatSummary, setFormatSummary] = useState(saved.formatSummary)
  const [screenshotCard, setScreenshotCard] = useState(saved.screenshotCard ?? false)
  const [videoMode, setVideoMode] = useState<"interval" | "keyframes">(saved.videoMode ?? "interval")
  const [formatScreenshot, setFormatScreenshot] = useState(saved.formatScreenshot)
  const [formatChart, setFormatChart] = useState(saved.formatChart ?? false)
  const [formatFollowUp, setFormatFollowUp] = useState(saved.formatFollowUp ?? false)
  const [formatFormulas, setFormatFormulas] = useState(saved.formatFormulas ?? false)
  const [formatReferences, setFormatReferences] = useState(saved.formatReferences ?? false)
  const [formatImages, setFormatImages] = useState(saved.formatImages ?? false)
  const [imageAnalyze, setImageAnalyze] = useState(saved.imageAnalyze ?? false)
  const [imageOptimize, setImageOptimize] = useState(saved.imageOptimize ?? true)
  const [ocrEnabled, setOcrEnabled] = useState(saved.ocrEnabled ?? false)
  const [ocrModelId, setOcrModelId] = useState<number | null>(saved.ocrModelId ?? null)
  const [selectedModelId, setSelectedModelId] = useState<number | null>(saved.selectedModelId)
  const [videoUnderstanding, setVideoUnderstanding] = useState(saved.videoUnderstanding)
  const [videoDirect, setVideoDirect] = useState(saved.videoDirect)
  const [docDirect, setDocDirect] = useState(saved.docDirect ?? false)
  // 联网检索（与「参考文件」同性质：**产生一份参考资料**，只注 notes）。
  // ⚠️ 与 docDirect 不同，它**不依赖模型能力位** —— 走的是 LLM 抽词 + 搜索工具，
  //    任何能生成的模型都能用（抽词那次调用的思考档位由后端按能力位决定）。
  const [webSearch, setWebSearch] = useState(saved.webSearch ?? false)
  const [reasoningEffort, setReasoningEffort] = useState<'low' | 'high' | 'max'>(saved.reasoningEffort ?? 'high')
  const [videoInterval, setVideoInterval] = useState(saved.videoInterval)
  const [gridCols, setGridCols] = useState(saved.gridCols)
  const [gridRows, setGridRows] = useState(saved.gridRows)
  const [dedupeEnabled, setDedupeEnabled] = useState(saved.dedupeEnabled)
  const [unitWidth, setUnitWidth] = useState(saved.unitWidth)
  const [unitHeight, setUnitHeight] = useState(saved.unitHeight)
  const [saveQuality, setSaveQuality] = useState(saved.saveQuality)
  const [frameQualityFilter, setFrameQualityFilter] = useState(saved.frameQualityFilter)
  const [userNotes, setUserNotes] = useState(saved.userNotes)
  const [notesExpanded, setNotesExpanded] = useState(saved.notesExpanded ?? false)
  // 参考文件（仅会话内，不持久化；内容已暂存后端，前端只持 id + 元信息）
  const [refFile, setRefFile] = useState<{ id: string; name: string; size: number } | null>(null)
  const [streamDisplay, setStreamDisplay] = useState(saved.streamDisplay ?? true)
  const [imageMode, setImageMode] = useState<'extract' | 'table' | 'digitize' | 'understand'>(
    (['extract', 'table', 'digitize', 'understand'].includes(saved.imageMode) ? saved.imageMode : null) || 'extract'
  )
  // 生成/处理失败 —— **结构化**而非 string：与 `ImportError` 同款，一句话装不下
  // 「发生了什么 + 下一步」（hint）+「能不能重试」（recoverable）。
  // 纯前端文案（「请先选择文档」）只填 message，其余字段天然缺省。
  const [error, setError] = useState<GenError | null>(null)

  // ── 从 processingTasks 推导当前文档的**仍在跑**的任务（per-doc，支持多任务并发）──
  //
  // ⚠️ 必须滤掉 `status === 'failed'`：`failTask` 只把状态改成 failed、**条目保留 5 秒**
  // （`tasksSlice.ts::failTask`）且 `kind` 不变。只按 kind 判定的那四个布尔量会在此后
  // 5 秒里继续说「正在生成」，而第 3 条的重试按钮最可能的用法正是**失败后立刻点** ——
  // 那一下会被 `handleGenerate` 首行的 `if (isGenerating) return` **静默拦下**
  // （连 toast 都没有），用户看到的是「点了没反应」。与导入侧 `activeImports` /
  // `sameSourceRunning` 同一处修法（`handleImport` 里那段注释）。
  const docTasks = useMemo(() => {
    if (!currentDocId) return []
    return Object.entries(processingTasks)
      .filter(([k]) => k.startsWith(currentDocId + '__'))
      .map(([, v]) => v)
      // ⚠️ 排队中的也算「这篇在忙」：否则同一篇能被排进两个生成任务（`submitTask`
      // 不按文档去重，而 `docTasks` 只数 running 时看不到 queued 那条）。两个都出队
      // 时各起一次同篇生成：界面流式交错、后端产出两份、双倍计费。
      .filter(t => t.status !== 'failed')
  }, [currentDocId, processingTasks])
  const isGenerating = docTasks.some(t => t.kind === 'generate')
  const isRetranscribing = docTasks.some(t => t.kind === 'retranscribe')
  const isImageProcessing = docTasks.some(t => t.kind === 'process')
  // ⚠️ 导入键是 `__import__N__import` / `__queued__import__N`，**从不以 currentDocId
  // 开头** —— 复用 per-doc 的 `docTasks` 会让它恒为 false（导入按钮不禁用、不清进度、
  // 顶部取消不出现）。这里按 kind 跨文档扫。
  const isImporting = Object.values(processingTasks)
    .some(t => t.kind === 'import' && t.status !== 'failed')

  // 导入
  const addDoc = useStore(s => s.addDoc)
  const selectDoc = useStore(s => s.selectDoc)
  // 「导入与转录分开」的两档偏好（设置页改完这里立刻生效 —— 走订阅，不是挂载时读一次）
  const ingestPrefs = useIngestPrefs()
  // 传的是「只收纳吗」：后端默认 视频只收纳 / 文档一键，故 media 传 `!auto`、doc 同理。
  // ⚠️ 写成一个对象常量，三处调用点共用 —— 各写一遍的话，将来第三档出现时漏一处
  // 就是「某个入口按旧行为跑」而界面上看不出来。
  const probeOpts = {
    mediaProbeOnly: !ingestPrefs.autoTranscribeMedia,
    docProbeOnly: !ingestPrefs.autoTranscribeDoc,
  }
  const [importInput, setImportInput] = useState('')
  // 结构化（不是 string）—— 见 `ImportError`：一句话装不下「发生了什么 + 下一步 + 能不能重试」
  const [importError, setImportError] = useState<ImportError | null>(null)
  const [importProgress, setImportProgress] = useState('')
  const [importPercent, setImportPercent] = useState<number | null>(null)
  const activeImportKeyRef = useRef<string | null>(null)  // 当前显示的导入 key
  const [inputType, setInputType] = useState<'link' | 'video' | 'text' | 'file' | 'image'>('link')
  const [fileObj, setFileObj] = useState<File | null>(null)
  const [fileSubType, setFileSubType] = useState('pdf')
  const [preOcr, setPreOcr] = useState(false)  // 导入图片时同时提取文字

  // 批量导入：`start()` 只识别文件并打开确认对话框，用户按「开始导入」后才逐个发请求。
  const batchImport = useBatchImport({ probeOpts, preOcr })
  const [listDialogOpen, setListDialogOpen] = useState(false)
  const sourceRun = useSourceRun()

  // ── 引擎配置 ──
  const setCapabilities = useStore(s => s.setCapabilities)
  const engineOptions: Record<string, EngineOption[]> = caps?.engineOptions || {}
  const engineBindings: Record<string, number | null> = caps?.engineBindings || {}
  const handleEngineChange = async (category: string, modelId: number | null) => {
    await saveEngineBindings({ [category]: modelId ?? [] })
    const updated = { ...engineBindings, [category]: modelId }
    if (caps) setCapabilities({ ...caps, engineBindings: updated })
  }

  // ── 文档引擎过滤 ──
  const effectiveFileSubType = (() => {
    if (!currentDoc) return fileSubType
    const name = currentDoc?.sourceFileName || ''
    const ext = '.' + (name.split('.').pop() || '').toLowerCase()
    return EXT_TO_SUBTYPE[ext] || 'pdf'
  })()
  const filteredDocEngines = (() => {
    const all = engineOptions.doc || []
    const names = caps?.fileTypeMap?.[effectiveFileSubType] || []
    return names.length ? all.filter(e => names.includes(e.name)) : all
  })()

  // ── 计算属性 ──
  const effectiveType = currentDoc?.sourceType || inputType
  const typeMeta = getTypeMeta(effectiveType, caps?.genOptions)

  // 风格表只有 caps 一个来源（三路选择与兜底见 `pickStyleKeys` / `styleOptions`，
  // 刻意不在此处兜固定表——理由写在那两个函数的 docstring 里）。
  const styleKeys = pickStyleKeys(caps, typeMeta.isExcel ? 'excel' : typeMeta.isDoc ? 'doc' : 'media')
  const styleKeysWithNone = styleOptions(styleKeys)

  // ── OCR 引擎模式 ──
  const ocrEngines = caps?.engines?.ocr || _EMPTY_OBJ
  const ocrSupportedModes = useMemo(
    () => new Set<string>(Object.values(ocrEngines).flatMap((e: { supported_modes: string[] }) => e.supported_modes)),
    [ocrEngines]
  )
  const ocrModesReady = Object.keys(ocrEngines).length > 0

  // ── Effects ──

  useEffect(() => {
    if (!ocrModesReady) return
    if (!ocrSupportedModes.has(imageMode)) {
      const first = (['extract', 'table', 'digitize', 'understand'] as const).find(m => ocrSupportedModes.has(m))
      if (first) setImageMode(first)
    }
  }, [ocrModesReady, ocrSupportedModes, imageMode])

  // 切换文档类型时，确保 selectedCore 匹配当前类型可用的产物
  useEffect(() => {
    const validNames = new Set(typeMeta.coreProducts.map(p => p.name))
    if (validNames.size === 0) return  // 图片类型无产物
    // 当前选中产物不属于此类型的可选列表 → 重置为全部可选
    if (!selectedCore.some(n => validNames.has(n))) {
      setSelectedCore(typeMeta.coreProducts.map(p => p.name))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [typeMeta.coreProducts])

  // 切换文档类型时，确保 style 仍是当前类型的合法档位
  useEffect(() => {
    // ⚠️ caps 未到位时**不动 style**：此时唯一可判的是兜底表（只有默认档），
    // 拿它判非法会把用户存的 `imrad` / `life` 这类档改成 `plain`，而后端起来、
    // 真表到位后 effect 不会再复原（值已经变了）——「后端慢一点启动 = 我的风格没了」。
    if (!styleKeys?.length) return
    // ⚠️ **条件重置**（照上方 selectedCore 的语义）：仅当当前选中的档不在新类型的可用集里
    // 才重置。写成「切类型就无条件重置」会冲掉用户在两类之间**共享的合法档**
    // （`plain`/`academic`/`business` 在视频与文档两套里都有），
    // 症状是「我只是换了个文档，选的风格没了」——而那是用户自己的选择。
    //
    // 修的是：style 此前从 localStorage 恢复后**再不随类型变化**，于是「PDF 选 IMRaD
    // → 切到视频」会带着一个视频风格表里不存在的 key 去生成。后端拿不到风格文本，
    // 静默无风格（`prompt.py` 的 `lookup.get(style, "")`）——两侧都零报错。
    const next = reconcileStyle(style, styleKeys)
    if (next !== style) setStyle(next)
    // ⚠️ 依赖用 `styleKeys.join(',')` 而非数组本身：styleKeys 每次 render 都是新数组，
    // 直接进依赖会每帧触发（effect 内又 setState → 死循环）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [styleKeys?.join(',') ?? '', style])

  useEffect(() => {
    if (!fileObj) return
    const ext = '.' + (fileObj.name.split('.').pop() || '').toLowerCase()
    const matched = EXT_TO_SUBTYPE[ext]
    if (matched === 'pdf' || matched === 'word' || matched === 'ppt' || matched === 'excel' || matched === 'epub') {
      setFileSubType(matched)
    }
  }, [fileObj])

  // 引擎默认绑定：页面加载时自动填充空绑定，用户无需手动选择
  useEffect(() => {
    if (!caps?.engineBindings || !caps?.engineOptions) return
    const bindings = { ...caps.engineBindings }
    let changed = false
    const docOptions = caps.engineOptions['doc'] || []
    // 所有需要检查的 key：已有的 + doc 子场景（即使后端还没返回）
    const allKeys = new Set(Object.keys(bindings))
    for (const sk of Object.keys(caps?.scenarioLabels || {})) {
      allKeys.add(sk)
    }
    for (const cat of allKeys) {
      if (bindings[cat] != null) continue
      if (cat === 'asr' || cat === 'ocr' || cat === 'doc') {
        const opts = caps.engineOptions[cat]
        if (opts?.length) { bindings[cat] = opts[0].id; changed = true }
      } else if (cat.startsWith('doc:') && docOptions.length) {
        bindings[cat] = docOptions[0].id; changed = true
      }
    }
    if (changed) {
      setCapabilities({ ...caps, engineBindings: bindings })
      saveEngineBindings(bindings).catch(() => {})
    }
  }, [caps?.engineBindings, caps?.engineOptions])

  // `formatTranslate` 是已废弃字段，面板里没有对应控件；原样从存档带过来，
  // 免得一次保存就把它从 localStorage 里抹掉。只读一次（`saved` 每帧都是新对象）。
  const legacyFormatTranslate = useRef(saved.formatTranslate).current

  /**
   * 全部持久化字段的一处汇总：既是 `saveGenPrefs` 的入参，也是批量生成
   * `loadGenPrefs()` 读回来的那个形状。
   *
   * ⚠️ 它必须包含 `GenPrefs` 的**每一个**字段。此前这段是逐字段手写在 effect 里，
   * 依赖数组有 `ocrEnabled` / `ocrModelId` 而入参对象里没有 —— 结果是 OCR 开关
   * 刷新页面就丢，批量生成读存档永远拿到 `false` / `null`，两处都不报错。
   */
  const livePrefs = useMemo<GenPrefs>(() => ({
    style, selectedCore,
    formatToc, formatLink, formatSummary, formatScreenshot, formatChart, formatFollowUp,
    formatTranslate: legacyFormatTranslate,
    formatFormulas, formatReferences, formatImages,
    imageAnalyze, imageOptimize,
    ocrEnabled, ocrModelId,
    selectedModelId,
    videoUnderstanding, videoDirect, videoInterval, videoMode, screenshotCard,
    docDirect, webSearch, reasoningEffort,
    gridCols, gridRows, dedupeEnabled, unitWidth, unitHeight, saveQuality, frameQualityFilter,
    imageMode, userNotes, notesExpanded, streamDisplay,
  }), [style, selectedCore, formatToc, formatLink, formatSummary, formatScreenshot, formatChart,
    formatFollowUp, legacyFormatTranslate, formatFormulas, formatReferences, formatImages,
    imageAnalyze, imageOptimize, ocrEnabled, ocrModelId, selectedModelId,
    videoUnderstanding, videoDirect, videoInterval, videoMode, screenshotCard, docDirect, webSearch, reasoningEffort,
    gridCols, gridRows, dedupeEnabled, unitWidth, unitHeight, saveQuality, frameQualityFilter,
    imageMode, userNotes, notesExpanded, streamDisplay])

  useEffect(() => {
    saveGenPrefs(livePrefs)
    // 批量生成的队列在 `DocLibrary` 里读同一份存档（`loadGenPrefs()`）——
    // 它不重挂载，靠这次写盘拿到面板上的最新选项。
  }, [livePrefs])

  const [enabledModels, setEnabledModels] = useState<EnabledModel[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const reloadModelLists = useCallback(() => {
    listEnabledModels().then(models => {
      setEnabledModels(models)
      if (saved.selectedModelId && !models.some(m => m.id === saved.selectedModelId)) {
        setSelectedModelId(null)
      }
    }).catch(e => addToast(getErrorMessage(e), 'error'))
    listProviders().then(setProviders).catch(e => addToast(getErrorMessage(e), 'error'))
  }, [saved.selectedModelId])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    reloadModelLists()
    // 设置页保存配置后自动刷新（无需手动刷新页面）
    return onConfigChanged(reloadModelLists)
    // 仅在挂载时订阅一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const providerName = (pid: string) => providers.find(p => p.id === pid)?.name || pid
  // 四个能力位共用一条判据（`genOptions.ts::supportsCapability`），批量生成也调它。
  const hasImageModel = supportsCapability(enabledModels, selectedModelId, 'image')
  const hasVideoModel = supportsCapability(enabledModels, selectedModelId, 'video')
  // 思考强度：能力位由**模型**标注（不按 provider 判断）。
  // 未选中模型（走「场景默认」）时看任一启用模型是否支持，避免默认模型是 deepseek 却看不到档位。
  const reasoningSupported = supportsCapability(enabledModels, selectedModelId, 'reasoning')
  // PDF 直传：能力位由模型标注（不按 provider 判断）。
  // ⚠️ 刻意不复用 image 位——它 gate 着「AI 分析图片」「OCR 模型选择」等入口，
  // 拿它代指 file 块会把这些入口一起错误放开（后端 supports_document 同此约定）。
  const hasDocumentModel = supportsCapability(enabledModels, selectedModelId, 'document')

  // ── 导入进度辅助 ──
  const updateImportProgress = (ev: { phase?: string; status?: string; percent?: number; message?: string }) => {
    setImportProgress(ev.message || ev.phase || '')
    if (ev.percent != null) setImportPercent(ev.percent)
  }

  // ── C2: AbortController 管理（按完整 task key 注册，支持逐任务取消）──
  const importSeqRef = useRef(0)  // 导入计数器，确保每次导入用独立 key
  // 产物级进度计数：per-taskKey Map（并发生成时互不干扰——单 useRef + 每次生成重置会互踩）
  const productChars = useRef<Map<string, { notes: number; polished: number }>>(new Map())
  // 并行双产物取消去重：两路各自发 cancelled 事件，只处理第一次。
  // ⚠️ **按 taskKey 分桶**：生成允许两篇并发（MAX_CONCURRENT=2），单例布尔会让
  // 先到的那篇把另一篇的 onCancelled 也吞掉 —— 后者不清 processingTasks，永久
  // 停在「生成中」。与 productChars/reasoningBuf 同一条理由。
  const cancelledHandled = useRef<Set<string>>(new Set())
  // 生成结果状态：error（onError 已报过，onDone 不重复报）/ partial（部分失败，
  // onDone 报"部分失败"而非"生成完成"）/ ok（全部成功）。同样按 taskKey 分桶。
  const genOutcomeRef = useRef<Map<string, 'ok' | 'error' | 'partial'>>(new Map())
  // 本轮追问建议（勾了「追问卡片」才有）。**它只为一件事存在：和 `done` 触发的
  // `refreshSaved` 抢顺序** —— 追问事件推在 `done` **之后**，而那次 `getMarkdown`
  // 可能在事件之后才 resolve，把刚写进去的 `followUps` 覆盖回 `undefined`（真实竞态）。
  // ref 是两边共享的真相：先到先写、后到的读它补上，两个顺序收敛到同一结果。
  // 每次生成开始时重置为 `null`（上一轮的追问不该粘到这一轮）。
  const followUpsRef = useRef<Map<string, string[]>>(new Map())
  // 思考链累积：per-taskKey Map（双文档并发生成互不干扰——单 ref + 每次生成重置会
  // 清掉另一文档的思考链，且节流判断产生负数冻结更新）
  const reasoningBuf = useRef<Map<string, { notes: string; polished: string }>>(new Map())

  const createAbort = useCallback((taskKey: string) => {
    const ctrl = new AbortController()
    registerAbort(taskKey, ctrl)
    return ctrl.signal
  }, [])

  const cancelOp = () => {
    const { processingTasks } = useStore.getState()
    // 批量导入：中断当前文件，剩余项标为已取消。确认阶段的对话框有自己的「取消」按钮，
    // 那里的取消是关门，不是中断，故只在跑的时候调。
    if (batchImport.phase === 'running') batchImport.cancel()
    // 取消导入任务 — P2-7：只取消当前 active 那条（并发导入各自独立，不误伤其他）
    if (Object.keys(processingTasks).some(k => k.startsWith('__import__')) && activeImportKeyRef.current) {
      cancelTask(activeImportKeyRef.current)
    }
    // 排队中的任务**没有 AbortController**，`cancelTask` 对它们无效；必须从模块队列
    // 里摘掉，否则轮到时照样 `job.run()` —— 用户看到「已取消」几秒后它又自己开始。
    for (const key of Object.keys(processingTasks)) {
      const t = processingTasks[key]
      if (t.status !== 'queued') continue
      if (key.startsWith('__queued__import') || key === `${currentDocId}__generate`) {
        if (cancelQueued(key)) useStore.getState().setProcessing(key, null)
      }
    }
    // 取消当前文档的所有操作 — abort 网络请求 + 清除 state
    if (currentDocId) {
      cancelTask(currentDocId)
      clearDocTasks(currentDocId)
    }
    // epub 一键解读：任务跑在后端队列里（不走 processingTasks/abort），
    // 所以这里要按 `kind + payload.doc_id` 找到任务面板里那一条再取消 ——
    // 它已经不再有「文档专属的取消端点」了（取消的唯一入口是 `/api/jobs/{id}/cancel`）。
    if (isEpub && currentDocId) {
      const st = useStore.getState()
      const job = Object.values(st.jobs).find(
        j => j.kind === 'epub.interpret'
          && (j.payload.doc_id as string | undefined) === currentDocId
          && isJobActive(j),
      )
      if (job) void st.cancelJobById(job.id)
    }
    setImportProgress(''); setImportPercent(null); setImportError(null); setError(null)
    addToast('已取消', 'info')
  }

  // ── C1: 防切文档串数据 —— stale-check 辅助函数 ──
  const isSameDoc = (capturedId: string | null) => capturedId === useStore.getState().currentDocId

  // ── C3: 任务执行公共骨架（retranscribe/process 复用，见 hooks/useTaskRunner.ts）──
  const { runTask } = useTaskRunner()

  // 「转录 + 回填正文 + 复位 `transcribeState`」与预览区的「待转录」卡片共用一份实现。
  // 这里只传面板特有的产物重载，别把那段逻辑抄回来（抄一份 = 两处徽章状态会分叉）。
  const { start: startTranscription } = useStartTranscription()

  // ── Handlers ──
  const handleRetranscribe = () => {
    if (!currentDocId) return
    // 同 `handleProcessImage`：失败红框的「重试」绕过主按钮的 disabled
    if (isRetranscribing) return
    const capturedId = currentDocId
    // ⚠️ 「转录成功之后做什么」只有一份实现（`hooks/useStartTranscription`）——
    // 预览区那张「待转录」卡片走的是同一个 hook。这里只保留**面板特有**的部分：
    // 清红框、把错误放进红框、以及重载笔记产物之后切到哪个视图。
    void startTranscription(capturedId, {
      onStart: () => { setError(null); setImportError(null) },
      onProducts: async (id) => {
        // 重新加载已有的笔记产物（重新转录不影响已生成的 markdown）
        const [notes, polished] = await Promise.all([
          getMarkdown(id),
          getMarkdown(id, 'polished'),
        ])
        if (!isSameDoc(id)) return
        if (notes) {
          setCurrentContent(notes.content)
          setMarkdownMeta(toMarkdownMeta(notes))
          setMarkdownVersions([...(notes.versions || []), ...(polished?.versions || [])])
        } else {
          setCurrentContent(null)
          setMarkdownMeta(null)
          setMarkdownVersions(polished?.versions || [])
        }
        if (polished && polished.content) {
          setCurrentPolishedContent(polished.content)
        } else {
          setCurrentPolishedContent(null)
        }
        // 有产物就显示笔记，没有就显示转录
        setActiveView(notes ? 'summary' : 'transcript')
      },
      onError: (msg) => {
        setError({ message: msg, retry: handleRetranscribe })
        addToast(`${msg}（可在生成面板重试）`, 'error')
      },
      successToast: '重新转录完成',
    })
  }

    /**
   * 清单导入的执行体：整批占一个导入槽（`submitTask('import', …)`），逐条 ingestURL，
   * 收尾再建夹 / 移动 / 打标签。后两步失败**不改变导入结论**，只弹 warning。
   */
  const handleListImport = (items: SourceItem[], opts: ListImportOptions) => {
    setListDialogOpen(false)
    const batchTitle = `清单导入：${items.length} 篇`
    const run = async () => {
      const taskKey = `__import__list${importSeqRef.current++}__import`
      const ctrl = new AbortController()
      registerAbort(taskKey, ctrl)
      activeImportKeyRef.current = taskKey
      setProcessing(taskKey, { kind: 'import', title: batchTitle })
      const newIds: string[] = []
      const dupIds: string[] = []
      let failed = 0
      try {
        // 快速入库：只把清单里的 url / title / duration 发给后端，跳过 yt-dlp
        // 探测与封面下载。普通逐条 ingest 每篇 2–5 秒，这里一批 100 条秒级完成。
        // 已导入条目由后端 `find_by_url` 判重，不需要前端先过滤。
        const CHUNK = 100
        for (let start = 0; start < items.length; start += CHUNK) {
          if (ctrl.signal.aborted) break
          const chunk = items.slice(start, start + CHUNK)
          setProcessing(taskKey, {
            kind: 'import',
            title: `清单导入 ${Math.min(start + chunk.length, items.length)}/${items.length}`,
          })
          try {
            const res = await importSourceItems(chunk, ctrl.signal)
            for (const row of res.results) {
              if (row.status === 'done') {
                newIds.push(row.id)
                if (!useStore.getState().docs.find(d => d.id === row.id)) {
                  addDoc(optimisticDoc(row as never, row.sourceType || 'video'))
                }
              } else if (row.status.startsWith('duplicate')) {
                dupIds.push(row.id)
              } else {
                failed++
              }
            }
          } catch (e) {
            if (ctrl.signal.aborted) break
            failed += chunk.length
            addToast(`快速入库失败：${getErrorMessage(e)}`, 'error')
          }
        }

        const folderPath = opts.folder.trim()
        if (folderPath && (newIds.length > 0 || (opts.moveExisting && dupIds.length > 0))) {
          try {
            const folder = await ensureFolderPath(folderPath)
            const moveIds = opts.moveExisting ? [...newIds, ...dupIds] : newIds
            if (moveIds.length) {
              const r = await batchTranscripts({ action: 'move', ids: moveIds, folderId: folder.id })
              if (r.failed?.length) addToast(`${r.failed.length} 篇移动到文件夹失败`, 'info')
            }
          } catch (e) {
            addToast(`建文件夹或移动失败：${getErrorMessage(e)}`, 'info')
          }
        }
        if (opts.tags.length && newIds.length) {
          try {
            const r = await batchTranscripts({ action: 'tag', ids: newIds, tags: opts.tags, tagMode: 'add' })
            if (r.failed?.length) addToast(`${r.failed.length} 篇打标签失败`, 'info')
          } catch (e) {
            addToast(`打标签失败：${getErrorMessage(e)}`, 'info')
          }
        }

        // ⚠️ 移动 / 打标签只改了服务端；本地 `docs` 里还是导入时那条乐观条目
        // （`folderId` 为空、`tags` 为空），文件夹树也没有新建的夹。不刷新的话
        // 界面上看起来「根本没进文件夹 / 没打标签」，而服务端其实已经写好了。
        if (newIds.length || dupIds.length) {
          try {
            const folders = await listFolders()
            if (Array.isArray(folders)) useStore.getState().setFolders(folders)
            await useStore.getState().refreshDocsFromServer()
          } catch {
            // 刷新失败不回滚导入结论：下次切到文档库会重新拉取
          }
        }

        const parts = [`成功 ${newIds.length} 篇`]
        if (dupIds.length) parts.push(`已存在 ${dupIds.length} 篇`)
        if (failed) parts.push(`失败 ${failed} 篇`)
        addToast(`清单导入完成：${parts.join('，')}`, failed ? 'error' : 'success')
      } finally {
        unregisterAbort(taskKey)
        setProcessing(taskKey, null)
        if (activeImportKeyRef.current === taskKey) activeImportKeyRef.current = null
      }
    }
    submitTask('import', batchTitle, () => { void run() })
  }


  const handleImport = () => {
    // 多行链接 → 批量确认对话框（零请求）。判据是「非空行 ≥ 2」，恰好一行时
    // 继续走原来的单条导入，行为逐字不变。
    if ((inputType === 'link' || inputType === 'video') && !fileObj) {
      const plan = planBatchUrls(importInput)
      if (plan.candidates.length >= 2) { batchImport.startUrls(importInput); return }
    }
    const importTitle = fileObj?.name || importInput.trim().slice(0, 40) || '导入'

    // P1-20：同源防重入——同一来源（文件名/URL/文本）已有导入任务在跑则忽略，
    // 防连按 Enter/连点按钮产生重复任务。这一段**留在提交时刻**，不进闭包：
    // 排队后再执行时如果还判一次，会因为「前一个已经跑完」而失去防连点的意义。
    //
    // ⚠️ 判据必须含 `status === 'running'`：`failTask` 把条目标成 failed 后还**保留 5 秒**
    // （`tasksSlice.ts::failTask`），只判 kind/title 的话，用户看到错误卡片立刻点「重试」会被
    // 当成「该内容正在导入中」拦掉 —— 什么都不会发生，只弹一条**恰好相反**的 toast。
    // ⚠️ `status !== 'failed'`：排队中的同源导入同样算「已在处理」，不然连点两下
    // 会排进两个（排队条目的标题就是这里比的这个），出队时同一份内容导两遍。
    const sameSourceRunning = Object.values(useStore.getState().processingTasks)
      .some(t => t.kind === 'import' && t.title === importTitle && t.status !== 'failed')
    if (sameSourceRunning) {
      addToast('该内容正在导入中，请稍候', 'info')
      return
    }

    // 从这一行起才真正发请求。包成闭包是为了排队：出队时用的仍是提交那一刻的文件与
    // 选项，不受用户中途换文件影响（存参数再重读状态会导入成别的东西）。
    const startImport = () => {
    if (inputType === 'file' || inputType === 'image' || inputType === 'video') {
      const url = importInput.trim()
      if (!fileObj && !url) return
      setImportError(null); setError(null)
      const importKey = `__import__${importSeqRef.current++}`
      const taskKey = importKey + '__import'
      activeImportKeyRef.current = importKey
      setProcessing(taskKey, { kind: 'import', title: importTitle })
      const onDone = async (doc: any) => {
        // 导入任务的 key 带自增序号，不释放就会在 taskManager 里永久留一条死条目。
        unregisterAbort(taskKey)
        const isDup = doc.status === 'duplicate_url' || doc.status === 'duplicate_content'
        const existing = useStore.getState().docs.find(d => d.id === doc.id)
        if (isDup) {
          if (existing) { selectDoc(doc.id) }
          else { addDoc(optimisticDoc(doc, inputType)); selectDoc(doc.id) }
          // P2-2：去重提示改 toast——3s 静默小字不可见，toast 明确告知已选中
          addToast(`该内容已导入，已为你选中 · ${doc.title}`, 'info')
          setImportProgress('')
        } else if (!existing) {
          addDoc(optimisticDoc(doc, inputType))
          selectDoc(doc.id)
          // 「导入与转录分开」：只收纳的那一批 `transcribeState === 'pending'`，
          // 切到 transcript 看到的还是占位文本。预览区那张「待转录」卡片是抢在
          // `case 'transcript'` 之前的，所以**停在当前视图**即可，不改 `activeView` 语义。
          const isPending = doc.transcribeState === 'pending'
          if (inputType !== 'image' && !isPending) setActiveView('transcript')
          addToast(
            isPending ? '已收纳，正文待转录'
              : inputType === 'image' ? '导入完成'
              : '导入完成，点击左侧「生成」按钮生成笔记',
            isPending ? 'info' : 'success',
          )
        } else {
          // M10: 已存在但非重复标记 → 直接选中
          selectDoc(doc.id)
          addToast('已存在，已帮你选中')
        }
        /* importing derived from processingTasks */; setFileObj(null)
        if (!isDup) setImportProgress('')
        setProcessing(taskKey, null)
        if (!isDup && preOcr && inputType === 'image' && doc.id) {
          setProcessing(doc.id + '__process', { kind: 'process', mode: 'extract' })
          try {
            const result = await processImage(doc.id, 'extract')
            if (!('error' in result)) {
              setImageResult(doc.id, 'extract', { text: result.text, engine: result.engine || '', id: result.result_id || '' })
              setActiveView('extract')
            }
          } catch { addToast('导入完成，但文字提取失败，可稍后在左侧手动处理', 'error') }
            finally { setProcessing(doc.id + '__process', null) }
        }
      }
      // C3: 移除误吞错误守卫，始终重置状态
      const onError = (err: string, info?: IngestErrorInfo) => {
        unregisterAbort(taskKey)
        setImportError({ message: err, ...info }); setImportProgress(''); failTask(taskKey, err)
      }
      if (fileObj) {
        const signal = createAbort(taskKey)
        setImportProgress(inputType === 'video' ? '语音转写中...' : inputType === 'image' ? '导入中...' : '文档解析中...')
        ingestFile(fileObj, ev => updateImportProgress(ev), onDone, onError, signal, probeOpts)
      } else {
        const signal = createAbort(taskKey)
        setImportProgress('下载中...')
        ingestURL(url, ev => updateImportProgress(ev), onDone, onError, signal, probeOpts)
      }
      return
    }
    if (!importInput.trim()) return
    setImportError(null); setError(null)
    const text = importInput.trim()
    const importKey = `__import__${importSeqRef.current++}`
    const taskKey = importKey + '__import'
    activeImportKeyRef.current = importKey
    setProcessing(taskKey, { kind: 'import', title: text.slice(0, 40) })
    const signal = createAbort(taskKey)
    // 认得出就按 URL 走（含分享文案里夹的链接、丢了协议的裸域名），认不出才是纯文本。
    // ⚠️ 必须用返回的 `url` 而不是 `text` —— 分享文案里 URL 之外还有标题，
    // 把整段发去下载会得到一个 404，而界面上只显示「下载中…」。
    const url = detectImportUrl(text)
    const onDone = (doc: any) => {
      unregisterAbort(taskKey)
      const isDup = doc.status === 'duplicate_url' || doc.status === 'duplicate_content'
      const existing = useStore.getState().docs.find(d => d.id === doc.id)
      if (isDup) {
        if (existing) { selectDoc(doc.id) }
        else { addDoc(optimisticDoc(doc, 'webpage')); selectDoc(doc.id) }
        setImportProgress(`已导入过，帮你选中了 · ${doc.title}`)
        setTimeout(() => setImportProgress(''), 3000)
      } else if (!existing) {
        addDoc(optimisticDoc(doc, 'webpage'))
        selectDoc(doc.id)
        // 同文件导入那支：只收纳时停在当前视图，预览区会显示「待转录」卡片
        const isPending = doc.transcribeState === 'pending'
        if (!isPending) setActiveView('transcript')
        addToast(isPending ? '已收纳，正文待转录' : '导入完成', isPending ? 'info' : 'success')
      } else {
        // M10
        selectDoc(doc.id)
        addToast('已存在，已帮你选中')
      }
      /* importing derived from processingTasks */; setImportInput('')
      if (!isDup) setImportProgress('')
      setProcessing(taskKey, null)
    }
    // C3: 移除误吞错误守卫
    const onError = (err: string, info?: IngestErrorInfo) => {
      unregisterAbort(taskKey)
      setImportError({ message: err, ...info }); setImportProgress(''); failTask(taskKey, err)
    }
    if (url) { setImportProgress('下载中...'); ingestURL(url, ev => updateImportProgress(ev), onDone, onError, signal, probeOpts) }
    else { setImportProgress('导入中...'); ingestText(text, ev => updateImportProgress(ev), onDone, onError, signal, probeOpts) }
  }

    // 有空位直接跑，没有就挂起排队（2026-11-23 用户要求：不要提示上限，自动排队）
    const queued = submitTask('import', importTitle, startImport)
    if (queued) {
      addToast(`已有 ${MAX_CONCURRENT.import} 个导入在跑，「${importTitle}」已排队（前面还有 ${pendingCount('import') - 1} 个）`, 'info')
    }
  }

  const handleProcessImage = () => {
    if (!currentDocId) return
    // 与 `handleGenerate` 的 `if (isGenerating) return` 对称：失败红框的「重试」不受
    // 主按钮的 `disabled` 约束，事件路径上的防重入只能写在这里
    if (isImageProcessing) return
    const capturedId = currentDocId
    void runTask({
      taskKey: capturedId + '__process',
      taskInfo: { kind: 'process', mode: imageMode },
      prepareAbort: createAbort,
      onStart: () => { setError(null); setImportError(null) },
      run: (signal) => processImage(capturedId, imageMode, selectedModelId ?? undefined, signal),
      onSuccess: (result) => {
        if ('error' in result) {
          setError({ message: result.error, retry: handleProcessImage })
          addToast(`${result.error}（可在生成面板重试）`, 'error')
          return
        }
        setImageResult(capturedId, imageMode, { text: result.text, engine: result.engine || caps?.engineOptions?.ocr?.[0]?.name || 'ocr', id: result.result_id || '' })
        setActiveView(imageMode)
        // 降级提醒
        if (result.degraded?.length) {
          result.degraded.forEach(note => addToast(`${note}`, 'success'))
        }
        addToast('处理完成')
      },
      onFail: (msg) => {
        setError({ message: msg, retry: handleProcessImage })
        addToast(`${msg}（可在生成面板重试）`, 'error')
      },
    })
  }

  // P2-1：continueFrom='partial' → 续写最新残缺产物（后端 continue_from=partial 加载 partial
  // 版本作为 assistant 已有输出从断点续写，完成后合并标记 complete）
  const handleGenerate = (continueFrom: '' | 'partial' = '') => {
    // P1-20：防重入（按钮 disabled 之外的事件路径——快捷键/双击兜底）
    if (isGenerating) return
    // `recoverable: false` —— 原地重试必然同样失败（要先选文档），不给假出口
    if (!currentDocId) { setError({ message: '请先选择文档', recoverable: false }); return }

    // ── 参考文件意图缺失提醒（会话内只弹一次；确认 → 降级为背景材料）──
    if (refFile && !userNotes.trim() && !refNoNotesPrompted) {
      refNoNotesPrompted = true  // 先标记再弹——无论确认/取消，本次会话不再重复打扰
      const ok = window.confirm(
        '已选择参考文件但未填写备注。建议在备注中说明用途（如：请参考其中的观点），否则参考文件将作为背景材料处理。是否继续？',
      )
      if (!ok) {
        setNotesExpanded(true)
        addToast('请在备注中说明参考文件来源与用途', 'info')
        return
      }
    }

    // ── 编辑中未保存 × 重新生成拦截（评审遗留①）：产物编辑中未保存就重新生成，
    // 产物被覆盖后编辑框还开着旧值，保存会把旧编辑写回新产物——比「覆盖确认」更危险
    // （覆盖确认至少是显式的，此路径旧值静默污染新产物）。轻量桥：PreviewArea 将
    // 编辑态暴露为 dirtyEditingDocId（仅文档 id，不提升编辑态到 store），确认放弃 →
    // 清标记，PreviewArea effect 自关闭编辑态。优先于下方 markdownEdited 覆盖保护。
    const dirtyEditingDocId = useStore.getState().dirtyEditingDocId
    if (dirtyEditingDocId && dirtyEditingDocId === currentDocId) {
      if (!window.confirm('当前文档正在编辑且未保存，重新生成将丢失未保存的修改。确定放弃编辑并重新生成？（可先保存后再生成）')) return
      useStore.getState().setDirtyEditingDocId(null)
    }

    // ── 覆盖保护：重新生成会覆盖已手动编辑的产物 → 两态 confirm（方案 5.2；生成完成后标记自动清除）──
    const editedState = useStore.getState().markdownEdited
    if ((selectedCore.includes('notes') && editedState.notes) ||
        (selectedCore.includes('polished') && editedState.polished)) {
      if (!window.confirm('重新生成将覆盖你手动编辑的内容（生成版自动保留为上一版可回退），继续？')) return
    }


    // ── 操作冲突检查（per-doc）──
    if (isRetranscribing) { addToast('当前文档正在转录中，请等待完成后再生成', 'info'); return }
    if (isImageProcessing) { addToast('当前文档正在图片处理中，请等待完成后再生成', 'info'); return }

    // ── 「只收纳」的文档不许生成 ──
    // ⚠️ 下面那条 `!rawText` 判据**拦不住它** —— pending 文档的正文是**非空的占位
    // Markdown**（`<!-- limo-pending:… -->` + 一句说明），既非空也不匹配那三个失败前缀
    // ⇒ 放行后模型会拿「这篇文档已收纳，正文还没有转录」当素材生成一篇笔记，
    // 产物看起来完全正常。所以判据只能读 `transcribeState`。
    if (currentDoc?.transcribeState === 'pending') {
      setError({
        message: '这篇还没有转录，请先点「开始转录」',
        recoverable: false,
      })
      return
    }

    const rawText = useStore.getState().currentRawText
    if (!rawText || rawText.startsWith('[转录失败') || rawText === '[转录结果为空]' || rawText === '[无可用转录引擎，请在设置中配置文档引擎]') {
      // 同上：重试这条路不可能自己变好（要用「重新转录」那条）
      setError({
        message: '当前文档无有效转录内容，请先导入或重新转录后再生成',
        recoverable: false,
      })
      return
    }
    // ⚠️ 从这一行起才是「真正开跑」。包成闭包是为了排队：出队时用的仍是**提交那一刻**
    // 捕获的文档与选项，不受用户中途切换文档影响（存参数再重读状态会跑到别的文档上）。
  const startGenerate = () => {
    const capturedId = currentDocId
    const taskKey = capturedId + '__generate'
    const signal = createAbort(taskKey)
    setError(null); setImportError(null)
    productChars.current.set(taskKey, { notes: 0, polished: 0 })  // 新生成从 0 开始计数
    reasoningBuf.current.set(taskKey, { notes: '', polished: '' })  // 思考链清零（per-taskKey）
    cancelledHandled.current.delete(taskKey)  // 并行双产物两路 cancelled 事件去重
    genOutcomeRef.current.set(taskKey, 'ok')   // 生成结果状态重置
    followUpsRef.current.delete(taskKey)       // 上一轮的追问不能粘到这一轮
    const doc = useStore.getState().docs.find(d => d.id === capturedId)
    setProcessing(taskKey, { kind: 'generate', title: doc?.title || '' })

    // 初始化流式缓冲区（按产物隔离）
    const notesKey = taskKey + '_notes'
    const polishedKey = taskKey + '_polished'
    setStreamBuffer(notesKey, '')
    setStreamBuffer(polishedKey, '')

    const { dropped } = pickFormats(livePrefs, typeMeta)

    // genPrefs 跨类型持久化会让「另一类型勾过的格式」跟着进来（如 PDF 勾过「保留文档图片」
    // → 切到文本）。它们不在本类型的能力表里，`pickFormats` 已清掉，此处只留一条
    // 开发者日志（不是给用户看的：该类型本就无处可勾，用户没有可采取的动作）。
    // ⚠️ 此前这里还有一条面向用户的 toast（「当前内容类型不支持：…」）——**已删**，不是
    // 丢了功能：它的触发条件是「UI 可见 **且** 不在能力表里」，而自 P0-01 起格式项的
    // UI 可见性直接由能力表派生（`constants.isFormatVisible`），两者互为充要 → 交集恒空。
    if (dropped.length > 0) console.warn('[GenPanel] 生成格式被当前类型过滤:', dropped, 'sourceType=', typeMeta.sourceType)

    const isBoth = selectedCore.includes('notes') && selectedCore.includes('polished')
    const isPolishedOnly = selectedCore.includes('polished') && !selectedCore.includes('notes')
    // ⚠️ 排队任务出队时用户可能已经切走：这时**不能**改预览区的全局状态
    // （`setActiveView` 会把正在读的 B 切到 A 的 tab，`setCurrentContent(null)`
    // 直接清空 B 的正文）。流式内容仍写该文档自己的 buffer，切回去照样能看到。
    if (capturedId === useStore.getState().currentDocId) {
      // 跳转到能实时看到流式的 tab：polished-only → 整理版 tab；否则 → 笔记 tab
      // （此前强制跳 summary——polished-only 用户看不到整理版流式，误以为"一直在加载"）
      setActiveView(isPolishedOnly ? 'polished' : 'summary')

      // 双产物新写：清空两个 tab（chunk 直接 append 到 current）
      if (!isBoth) {
        // 单产物新写：清空对应 tab
        if (isPolishedOnly) setCurrentPolishedContent(null)
        else setCurrentContent(null)
      } else {
        setCurrentContent(null)
        setCurrentPolishedContent(null)
      }
    }

    streamGenerate(capturedId, buildGenOptions(livePrefs, {
      typeMeta,
      reasoningSupported,
      hasDocumentModel,
      referenceIds: refFile ? [refFile.id] : undefined,
      continueFrom,
    }), {
      onChunk(text, mode) {
        // 1. 无条件写 buffer（key 按 docId 隔离——切走期间流式内容不丢，切回显示完整）
        if (mode === 'polished') appendStreamBuffer(polishedKey, text)
        else if (mode === 'notes') appendStreamBuffer(notesKey, text)
        else appendStreamBuffer(isPolishedOnly ? polishedKey : notesKey, text)
        // 2. 无条件累加进度（节流 ~300 字符更新一次）——保留 `if (cur && ...)` 守卫，
        //    防止已取消任务（task=null）被迟到的 chunk 用 setProcessing 复活
        //    ProcessingPlaceholder 显示「正在生成整理版原文...（已生成 N 字符）」
        if (mode === 'polished' || mode === 'notes') {
          const pc = productChars.current.get(taskKey) || { notes: 0, polished: 0 }
          pc[mode] = (pc[mode] || 0) + (text?.length || 0)
          productChars.current.set(taskKey, pc)
          const cur = useStore.getState().processingTasks[taskKey]
          const curChars = cur?.progress?.[mode] || 0
          if (cur && (cur.mode !== mode || pc[mode] - curChars >= 300)) {
            setProcessing(taskKey, {
              kind: 'generate', mode, title: doc?.title || '',
              progress: { notes: pc.notes || 0, polished: pc.polished || 0 },
              reasoning: reasoningBuf.current.get(taskKey),  // 完整 {notes,polished}（全量替换语义）
            })
          }
        }
        // 3. 仅当前文档才写 store（驱动预览显示）+ flush
        if (!isSameDoc(capturedId)) return
        if (mode === 'polished') {
          if (streamDisplay) setCurrentPolishedContent(getStreamBuffer(polishedKey))
        } else if (mode === 'notes') {
          if (streamDisplay) setCurrentContent(getStreamBuffer(notesKey))
        } else if (streamDisplay) {
          if (isPolishedOnly) setCurrentPolishedContent(getStreamBuffer(polishedKey))
          else setCurrentContent(getStreamBuffer(notesKey))
        }
        // 节流 flush 到 store（驱动 PreviewArea 重读 Map）
        scheduleFlush(() => bumpStreamTick())
      },
      onReasoning(text, mode) {
        // 思考链（deepseek-v4 reasoning_content）——临时展示打消等待焦虑，
        // 正式 content 一开始流式，ProcessingPlaceholder 自动被正式内容替换
        const m = mode === 'polished' ? 'polished' : (mode === 'notes' ? 'notes' : (isPolishedOnly ? 'polished' : 'notes'))
        const rb = reasoningBuf.current.get(taskKey) || { notes: '', polished: '' }
        rb[m] = (rb[m] + text).slice(-2000)
        reasoningBuf.current.set(taskKey, rb)
        const r = rb[m]
        const cur = useStore.getState().processingTasks[taskKey]
        // 节流 ~200 字符更新一次（思考链到达频繁，避免 store 高频快照）。
        // 注意：并行双产物时 cur.mode 可能是另一产物（两路交替 setProcessing），
        // 节流判断只看当前产物的 reasoning 长度差
        if (cur && cur.reasoning?.[m] && r.length - (cur.reasoning?.[m]?.length || 0) < 200) return
        const pc = productChars.current.get(taskKey) || { notes: 0, polished: 0 }
        setProcessing(taskKey, {
          kind: 'generate', mode: m, title: doc?.title || '',
          progress: { notes: pc.notes || 0, polished: pc.polished || 0 },
          reasoning: reasoningBuf.current.get(taskKey),
        })
      },
      onStage(message) {
        // 生成前置阶段提示（参考文件超出上下文正在压缩等）——单值，由
        // ProcessingPlaceholder 小字显示。setProcessing 是全量替换：正式 chunk
        // 到达时不再携带 stage → 提示自动消失，无需手动清理。
        // 已取消/已完成的任务不复活（同 onChunk 的 cur 守卫）
        const cur = useStore.getState().processingTasks[taskKey]
        if (!cur) return
        setProcessing(taskKey, { ...cur, stage: message })
      },
      onDone(_result) {
        // 立即 flush 最终内容
        flushImmediate(() => bumpStreamTick())
        setProcessing(taskKey, null)
        productChars.current.delete(taskKey)
        reasoningBuf.current.delete(taskKey)
        deleteStreamBuffer(notesKey)
        deleteStreamBuffer(polishedKey)
        // 刷新版本列表 + 以服务器保存的最终内容为准刷新预览
        // （此前只刷 versions 不刷内容：streamDisplay=false 或流式丢失时产物 tab 永远空白）
        //
        // ⚠️ **不能因为用户已切走就整体跳过**：产物已经落盘，`markArtifact` 写的是
        // `docs` 里这篇的 `modes`，也就是「切回这篇时要不要发产物请求」的判据。
        // 跳过它的表现是「生成成功 → 切走 → 切回来」笔记显示成「尚未生成」，
        // 重新打开应用（重新拉列表）才恢复。批量生成一直是这个分工——产物位无条件记，
        // 预览只在当前文档时刷新（见 `useBatchGenerate.ts::refreshArtifacts`）。
        const refreshSaved = (mode: 'notes' | 'polished') => {
          getMarkdown(capturedId, mode).then(md => {
            // 防竞态：用户已重新生成（processingTasks 重新激活）→ 放弃旧响应，
            // 否则旧产物会覆盖新流式内容、污染版本列表
            if (useStore.getState().processingTasks[taskKey]) return
            // 产物已落盘 → 补记产物位。服务端确认存在才记，**与当前在看哪篇无关**。
            if (md) useStore.getState().markArtifact(capturedId, mode)
            if (!isSameDoc(capturedId)) return
            // 生成完成 → 新 entry 无 edited → 标记自动清除（方案 5.3）
            useStore.getState().setMarkdownEdited(mode, !!md?.edited)
            if (mode === 'notes') {
              // ⚠️ **追问竞态**（2026-10-11）：`followup` 事件推在 `done` **之后**，而本
              // fetch 由 `done` 触发 —— 它可能在事件**之后**才 resolve，把 `onFollowUp`
              // 刚写进去的 `followUps` 覆盖回 `undefined`（真实竞态，非理论）。故这里在
              // 赋值前用 ref 补一次：事件到得早 → 这句补回；到得晚 → onFollowUp 自己写。
              const meta = md ? toMarkdownMeta(md) : null
              const wanted = followUpsRef.current.get(taskKey)
              if (meta && wanted) meta.followUps = wanted
              setMarkdownMeta(meta)
              if (md) {
                setCurrentContent(md.content)
                const prev = useStore.getState().markdownVersions
                setMarkdownVersions([...(md.versions || []), ...prev.filter(v => v.mode !== 'notes')])
              } else { setMarkdownVersions([]) }
            } else if (md) {
              setCurrentPolishedContent(md.content)
              const prev = useStore.getState().markdownVersions
              setMarkdownVersions([...(md.versions || []), ...prev.filter(v => v.mode !== 'polished')])
            }
          })
        }
        refreshSaved('notes')
        refreshSaved('polished')
        // 切走时不在这篇之外的地方弹完成提示（后台生成照跑，产物位已在上面的
        // `refreshSaved` 里记好）。这里仍要复位 `genOutcomeRef`，免得留给下一篇。
        if (!isSameDoc(capturedId)) { genOutcomeRef.current.set(taskKey, 'ok'); return }
        // 按结果状态报 Toast——部分失败（polished 超时但 notes 成功）时报
        // "部分失败"而非"生成完成"（此前 warning + done 两个事件 → 双 Toast 矛盾）
        const outcome = genOutcomeRef.current.get(taskKey) || 'ok'
        if (outcome === 'partial') {
          addToast('部分产物生成失败，已完成的部分已保存', 'error')
        } else if (outcome === 'error') {
          // error 已 Toast，不重复报"生成完成"
        } else {
          addToast('生成完成')
        }
        genOutcomeRef.current.set(taskKey, 'ok')
      },
      onError(msg, info) {
        genOutcomeRef.current.set(taskKey, 'error')
        failTask(taskKey, msg)
        productChars.current.delete(taskKey)
        reasoningBuf.current.delete(taskKey)
        deleteStreamBuffer(notesKey)
        deleteStreamBuffer(polishedKey)
        if (!isSameDoc(capturedId)) return
        // 结构化落进红框（message + hint + detail），toast 仍只说「发生了什么」——
        // toast 会飘走，而「下一步该做什么」需要留在原地让人照着做。
        setError({
          message: msg, hint: info?.hint, detail: info?.detail, recoverable: info?.recoverable,
          // 重试 = 用当前面板参数再生成一次（四个拦截在 `handleGenerate` 里原样保留）
          retry: () => handleGenerate(''),
        })
        // toast 补一句「去哪儿重试」：用户此刻可能正看着预览区（生成失败的红框在
        // 左侧面板里，收起状态下根本看不见）。不可重试的错误不加这句 —— 说了只会
        // 让人去点一个不存在的按钮。
        addToast(info?.recoverable === false ? msg : `${msg}（可在生成面板重试）`, 'error')
      },
      onWarning(msg, kind) {
        // 图表未生成（kind=chart_missing，可选组件缺失）：产物本身成功，仅 info 提示
        // 不标 partial——避免 onDone 误报「部分产物生成失败」（协议收紧的语义区分）
        // doc_direct_raw_short（直传成功但本地抽取近乎为空）同理：生成是成功的，
        // 只是转录/导出/搜索会不完整——是提示不是失败。
        // web_search_failed（联网检索没生效）：同上——**产物本身是成功的**，只是少了一份
        // 参考资料。走 info 且不标 partial，否则 onDone 会把它报成「部分产物生成失败」。
        if (kind === 'chart_missing' || kind === 'doc_direct_raw_short' || kind === 'web_search_failed' || kind === 'screenshot_notice') {
          if (!isSameDoc(capturedId)) return
          addToast(msg, 'info')
          return
        }
        if ((genOutcomeRef.current.get(taskKey) || 'ok') === 'ok') {
          genOutcomeRef.current.set(taskKey, 'partial')
        }
        if (!isSameDoc(capturedId)) return
        addToast(msg, 'error')
      },
      onFollowUp(questions, error, version) {
        // 追问建议 —— **推在 `done` 之后**（此刻 processingTask 已清、流式 buffer 已删，
        // 故这里只碰 `markdownMeta`，绝不再动流式状态）。
        // ⚠️ 失败必须让用户看见：追问是**用户开了开关的承诺**，静默失败等于「勾了但没有」。
        //    与对话侧不同，这里没有气泡可挂小字，故走 toast（不进预览区留长期噪音）。
        //    ⚠️ 但只在**用户还看着这篇**时弹 —— 否则他在 B 文档里会收到 A 的报错。
        if (error) { if (isSameDoc(capturedId)) addToast(error, 'error'); return }
        // `version` 为 0 = 后端无法确定产物版本（那里同批会给 error，走到上面那支），
        // 这里只作防御：没有版本号就无处落位，写进去也永远读不到。
        if (!questions.length || version <= 0) return
        followUpsRef.current.set(taskKey, questions)
        // ⚠️ **不能因为用户已切走/切了 tab 就丢弃这批**（2026-10-26 修）：
        // 追问是一次独立 LLM 调用，等它回来的几十秒里切 tab、切文档都是常态。原来这里
        // 首行 `if (!isSameDoc) return`，紧接着又要求 `markdownMeta.mode === 'notes'`
        // —— 两条都命中就永久丢失（「数据已在盘上、切回来能拿到」这个理由不成立：
        // 切回来时产物 tab 若已在内存里，走的是 ref 同步而**不再发 GET**）。现改为
        // 无条件写进按 `docId::mode::version` 索引的晚到通道，预览区按当前显示的版本回退取。
        useStore.getState().setVersionFollowUps(capturedId, 'notes', version, questions)
        if (!isSameDoc(capturedId)) return
        const meta = useStore.getState().markdownMeta
        // ⚠️ **必须判 `meta.mode === 'notes'`**：`markdownMeta` 是**当前 tab 那份**，
        // 用户在等追问的这几十秒里若切到整理版 tab，无条件写会把笔记的追问塞给整理版。
        if (meta && meta.mode === 'notes') setMarkdownMeta({ ...meta, followUps: questions })
      },
      onCancelled(savedPartial) {
        // 并行双产物：两路各自发 cancelled 事件 → 只处理第一次（第二次 buffer 已清理）
        if (cancelledHandled.current.has(taskKey)) return
        cancelledHandled.current.add(taskKey)
        setProcessing(taskKey, null)
        productChars.current.delete(taskKey)
        reasoningBuf.current.delete(taskKey)
        const sameDoc = isSameDoc(capturedId)
        if (sameDoc) {
          // 将缓冲区内容写入 store（保留 partial）——双产物也保留
          // （此前 both 模式丢弃 buffer → 取消后产物 tab 空白，尽管后端保存了 partial）
          if (!isBoth) {
            const singleKey = isPolishedOnly ? polishedKey : notesKey
            const buf = getStreamBuffer(singleKey)
            if (isPolishedOnly) setCurrentPolishedContent(buf)
            else setCurrentContent(buf)
          } else {
            const nb = getStreamBuffer(notesKey)
            const pb = getStreamBuffer(polishedKey)
            if (nb) setCurrentContent(nb)
            if (pb) setCurrentPolishedContent(pb)
          }
        }
        // 切走时取消：不保留 buffer（切回时 effect 从服务器加载），但仍要清理
        deleteStreamBuffer(notesKey)
        deleteStreamBuffer(polishedKey)
        if (savedPartial) {
          if (sameDoc) addToast('生成已取消，已生成的内容已保留', 'success')
          // P1-21：取消时 notes + polished 都可能已保存 partial——两路都刷新版本
          // （此前只刷 notes，polished 的 partial 不可见；getMarkdown 404 返回 null 不 throw）
          Promise.all([getMarkdown(capturedId, 'notes'), getMarkdown(capturedId, 'polished')]).then(([nmd, pmd]) => {
            if (useStore.getState().processingTasks[taskKey]) return  // 已重新生成，放弃旧响应
            // 取消也**落盘了 partial 产物** → 产物位无条件补记（与 `refreshSaved` 同一条
            // 判据：切走时漏记，切回来就会显示成「尚未生成」）
            if (nmd) useStore.getState().markArtifact(capturedId, 'notes')
            if (pmd) useStore.getState().markArtifact(capturedId, 'polished')
            if (!sameDoc || !isSameDoc(capturedId)) return
            const fresh = [...(nmd?.versions || []), ...(pmd?.versions || [])]
            if (fresh.length > 0) {
              const prev = useStore.getState().markdownVersions
              setMarkdownVersions([...fresh, ...prev.filter(v => !fresh.some(f => f.mode === v.mode))])
            }
          }).catch(() => {})  // 网络异常忽略，取消态不阻塞 UI
        }
      },
    }, signal)
    }

    // 有空位直接跑，没有就挂起排队（2026-11-23 用户要求：不要提示上限，自动排队）
    const genTitle = useStore.getState().docs.find(d => d.id === currentDocId)?.title || '生成'
    // 传 `queueKey`：排队条目因此落在 `${docId}__generate` 上，「这篇在忙」的既有判据
    // （`docTasks` / `DocLibrary.isDocBusy`）能看见它，连点不会排进两个。
    const queued = submitTask('generate', genTitle, startGenerate,
                              currentDocId ? currentDocId + '__generate' : '')
    if (queued) {
      addToast(`已有 ${MAX_CONCURRENT.generate} 个生成在跑，这一篇已排队（前面还有 ${pendingCount('generate') - 1} 个）`, 'info')
    }
  }

  // P2-1：监听「继续生成」事件——PreviewArea 的 PartialBanner「继续生成」按钮
  // dispatch limo:continue-generate → 触发 handleGenerate('partial') 续写残缺产物。
  // ref 保存最新 handleGenerate，effect 只绑定一次（避免 deps 里函数每次重建重绑）。
  const handleGenerateRef = useRef(handleGenerate)
  handleGenerateRef.current = handleGenerate
  useEffect(() => {
    const onContinue = () => {
      const st = useStore.getState()
      if (!st.currentDocId || st.processingTasks[st.currentDocId + '__generate']) return
      handleGenerateRef.current('partial')
    }
    window.addEventListener('limo:continue-generate', onContinue)
    return () => window.removeEventListener('limo:continue-generate', onContinue)
  }, [])

  // ── Render ──
  const isBusy = isImporting || isGenerating || isRetranscribing || isImageProcessing
  // 操作互斥（per-doc）：转录/图片处理中 → 禁生成
  const lockOtherOps = isRetranscribing || isImageProcessing
  return (
    <aside className="w-full border-r border-border-light flex flex-col shrink-0 bg-elevated/60 backdrop-blur-[20px] overflow-y-auto overflow-x-hidden h-full">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-border-light shrink-0">
        <span className="text-[12px] font-medium text-dimmed truncate">{currentDoc ? '生成选项' : '导入'}</span>
        <div className="flex items-center gap-1">
          {isBusy && (
            <button onClick={cancelOp}
              className="flex items-center gap-1 px-2 py-1 text-[11px] text-error hover:bg-error/10 rounded-full transition-colors">
              <XCircle size={12} />取消
            </button>
          )}
          {/* 走统一入口（不是直接 `setSlot(collapsed: true)`）：互斥模式下「收起」= 谁都不
              展开（`activeLeftPanel = null`），并排模式下才收起为 34px 窄条 —— 这个分歧
              属于布局层，不该由每个面板各判一次。 */}
          <button onClick={() => useStore.getState().closePanel('genPanel')}
            className="w-6 h-6 rounded-md hover:bg-surface-hover flex items-center justify-center"
            title="收起面板"
          ><PanelLeftClose size={14} className="text-muted" /></button>
        </div>
      </div>

      <div className="px-3 py-5 space-y-4">
        {/* M2: capabilities 加载中 → 引擎区骨架 */}
        {!caps && (
          <div className="space-y-2 animate-pulse">
            <div className="h-9 bg-surface-hover rounded-lg" />
            <div className="h-9 bg-surface-hover rounded-lg w-3/4" />
          </div>
        )}
        {/* ── 导入区（无选中文档时完整展示，选中文档后折叠） ── */}
        {currentDoc ? (
          <div className="border-b border-border-light pb-3">
            <button
              onClick={() => selectDoc('')}
              className="w-full flex items-center gap-2 px-3 py-2 rounded-[10px] bg-surface text-[12px] text-muted hover:text-dimmed hover:bg-surface-hover transition-colors"
            >
              <Plus size={14} />
              <span>导入新内容</span>
              {sourceRun?.phase === 'running' && (
                <span className="ml-auto text-[10px] text-accent">清单抓取中 {sourceRun.fetched}</span>
              )}
            </button>
          </div>
        ) : (
          <ImportSection
            inputType={inputType} setInputType={setInputType}
            fileObj={fileObj} setFileObj={setFileObj}
            fileSubType={fileSubType} setFileSubType={setFileSubType}
            importInput={importInput} setImportInput={setImportInput}
            importing={isImporting} importError={importError} importProgress={importProgress} importPercent={importPercent}
            engineOptions={engineOptions} engineBindings={engineBindings}
            handleEngineChange={handleEngineChange} handleImport={handleImport}
            isImageType={inputType === 'image'}
            preOcr={preOcr} setPreOcr={setPreOcr}
            onBatchFiles={batchImport.start}
            onOpenSourceList={() => setListDialogOpen(true)}
          />
        )}

        {/* ── 选中文档 → 生成区 ── */}
        {currentDoc && (
          <>
            {/* 当前文档 */}
            <div className="pt-3 border-t border-border-light space-y-3">
              <div className="px-3 py-2 rounded-[10px] bg-surface text-[12px]">
                <span className="text-disabled">当前文档: </span>
                <span className="font-medium text-foreground truncate">{currentDoc.title}</span>
              </div>

              {/* 重新转录 — 视频/文档有引擎选择，网页/文本仅重提取 */}
              {((currentDoc.sourceType === 'video' || currentDoc.sourceType === 'audio') || typeMeta.isDoc || currentDoc.sourceType === 'webpage' || currentDoc.sourceType === 'text') && (
                <div className="space-y-2">
                  {(currentDoc.sourceType === 'video' || currentDoc.sourceType === 'audio') && engineOptions.asr?.length > 0 && (
                    <EngineSelect category="asr" label="语音转写" options={engineOptions.asr}
                      binding={engineBindings.asr ?? null} onChange={handleEngineChange} variant="section" />
                  )}
                  {typeMeta.isDoc && filteredDocEngines.length > 0 && (() => {
                    const cat = getSubScenario(effectiveFileSubType)
                    return (
                      <EngineSelect category={cat} label="转录方案" options={filteredDocEngines}
                        binding={engineBindings[cat] ?? null} onChange={handleEngineChange} variant="section" />
                    )
                  })()}
                  {/* 待转录的文档没有「重新」可言 —— 它一次都没转录过。
                      **只改文案，不改行为**：两个状态调的是同一个 `handleRetranscribe`，
                      后端也是同一个端点（`retranscribe` 按 source_url / source_file_path
                      重建输入，不关心旧正文是什么）。 */}
                  <button onClick={handleRetranscribe} disabled={isRetranscribing || isGenerating}
                    className="w-full py-2 text-[11px] font-medium text-warning bg-warning/10 rounded-lg hover:bg-warning/20 disabled:opacity-40 transition-colors">
                    {isRetranscribing
                      ? '转录中...'
                      : currentDoc.transcribeState === 'pending' ? '▶ 开始转录' : '⟳ 重新转录'}
                  </button>
                </div>
              )}

              {/* 生成选项 — 仅非图片类型（图片用 ImageModeCards；epub 用一键解读 EpubInterpretPanel） */}
              {!typeMeta.isImage && !isEpub && (
                <GenerateOptions
                  selectedModelId={selectedModelId} setSelectedModelId={setSelectedModelId}
                  enabledModels={enabledModels}
                  providers={providers} providerName={providerName}
                  formatToc={formatToc} setFormatToc={setFormatToc}
                  formatLink={formatLink} setFormatLink={setFormatLink}
                  formatSummary={formatSummary} setFormatSummary={setFormatSummary}
                  formatScreenshot={formatScreenshot} setFormatScreenshot={setFormatScreenshot}
                  formatChart={formatChart} setFormatChart={setFormatChart}
                  formatFollowUp={formatFollowUp} setFormatFollowUp={setFormatFollowUp}
                  formatFormulas={formatFormulas} setFormatFormulas={setFormatFormulas}
                  formatReferences={formatReferences} setFormatReferences={setFormatReferences}
                  formatImages={formatImages} setFormatImages={setFormatImages}
                  imageAnalyze={imageAnalyze} setImageAnalyze={setImageAnalyze}
                  imageOptimize={imageOptimize} setImageOptimize={setImageOptimize}
                  ocrEnabled={ocrEnabled} setOcrEnabled={setOcrEnabled}
                  ocrModelId={ocrModelId} setOcrModelId={setOcrModelId}
                  hasImageModel={hasImageModel}
                  hasVideoModel={hasVideoModel}
                  hasDocumentModel={hasDocumentModel}
                  docDirect={docDirect} setDocDirect={setDocDirect}
                  webSearch={webSearch} setWebSearch={setWebSearch}
                  reasoningSupported={reasoningSupported}
                  reasoningEffort={reasoningEffort} setReasoningEffort={setReasoningEffort}
                  style={style} setStyle={setStyle} styleKeys={styleKeysWithNone}
                  selectedCore={selectedCore} setSelectedCore={setSelectedCore}
                  videoMode={videoMode} setVideoMode={setVideoMode}
                  screenshotCard={screenshotCard} setScreenshotCard={setScreenshotCard}
                  videoUnderstanding={videoUnderstanding} setVideoUnderstanding={setVideoUnderstanding}
                  videoDirect={videoDirect} setVideoDirect={setVideoDirect}
                  videoInterval={videoInterval} setVideoInterval={setVideoInterval}
                  gridCols={gridCols} setGridCols={setGridCols}
                  gridRows={gridRows} setGridRows={setGridRows}
                  dedupeEnabled={dedupeEnabled} setDedupeEnabled={setDedupeEnabled}
                  unitWidth={unitWidth} setUnitWidth={setUnitWidth}
                  unitHeight={unitHeight} setUnitHeight={setUnitHeight}
                  saveQuality={saveQuality} setSaveQuality={setSaveQuality}
                  frameQualityFilter={frameQualityFilter} setFrameQualityFilter={setFrameQualityFilter}
                  userNotes={userNotes} setUserNotes={setUserNotes}
                  notesExpanded={notesExpanded} setNotesExpanded={setNotesExpanded}
                  refFile={refFile} setRefFile={setRefFile}
                  typeMeta={typeMeta}
                />
              )}

              {/* 图片处理 — 模型选择 + 模式卡片 */}
              {typeMeta.isImage && (
                <>
                  <div>
                    <span className="text-[12px] font-medium text-dimmed mb-2 block">模型</span>
                    <select value={selectedModelId || ''} onChange={e => setSelectedModelId(e.target.value ? Number(e.target.value) : null)}
                      className="w-full px-3 py-2 bg-surface border border-border-default rounded-[10px] text-[13px] outline-none">
                      <option value="">默认</option>
                      {enabledModels.filter(m => m.capabilities?.includes('image')).map(m => (
                        <option key={m.id} value={m.id}>{m.model_name} · {providerName(m.provider_id)}</option>
                      ))}
                    </select>
                  </div>
                  <ImageModeCards
                    imageMode={imageMode} setImageMode={setImageMode}
                    ocrSupportedModes={ocrSupportedModes} ocrModesReady={ocrModesReady}
                    imageResults={imageResults} currentDocId={currentDocId}
                    setActiveView={setActiveView}
                  />
                </>
              )}

              {/* 错误提示 —— 结构化小卡片：主文案 + hint（下一步该做什么）+ detail（给开发者）
                   +「重试」。与 `ImportSection` 的失败卡片是同一套形态与判据，两处刻意长得像：
                  用户不该因为「这次是导入失败还是生成失败」而重新学一遍怎么读。

                  ⚠️ 按钮调的是**这条错误自己带上的** `error.retry`（生成 / 重新转录 / 图片处理
                  三条链路各挂各的，见 `GenError.retry` 的注释）—— 这个红框三者共用，
                  写死成 `handleGenerate` 会让「图片处理失败 → 点重试」在背后开始生成笔记。
                  生成那条挂的是 `handleGenerate('')` 本体，**四个拦截一个都不跳**
                  （未保存编辑 / 已手动编辑 / 无有效转录内容 / 全局并发上限）——它们拦的是
                  「会丢掉你已经写下的东西」与「真的没东西可生成」，而用户点重试时最容易
                  发生的正是「失败后去编辑器里改了几笔再回来重试」。
                  ⚠️ `recoverable` 缺失时**不因此隐藏按钮**（宁多勿少）：老后端/网关不回这个字段，
                  「点了还是同样的错」比「明明能重试却没有按钮」轻。纯前端校验显式标
                  `recoverable: false`（见上面几处 `setError({...})`）——它们要求先做别的事。 */}
              {error && (
                <div className="rounded-lg border border-border-default bg-error/5 px-2.5 py-2 space-y-1">
                  <div className="flex items-start gap-1.5 text-[12px] text-error">
                    <X size={12} className="mt-[3px] shrink-0" />
                    <span className="flex-1 leading-relaxed break-words">{error.message}</span>
                    {error.recoverable !== false && error.retry && (
                      <button
                        type="button"
                        onClick={error.retry}
                        className="shrink-0 px-1.5 py-0.5 rounded font-medium hover:bg-error/10 transition-colors"
                      >
                        重试
                      </button>
                    )}
                  </div>
                  {error.hint && (
                    <div className="pl-[18px] text-[11px] leading-relaxed text-muted break-words">{error.hint}</div>
                  )}
                  {error.detail && (
                    <div className="pl-[18px] text-[10px] leading-relaxed text-disabled break-all">{error.detail}</div>
                  )}
                </div>
              )}

              {/* 流式显示开关 — epub 一键解读不走流式 generate，隐藏 */}
              {!typeMeta.isImage && !isEpub && (
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="checkbox" checked={streamDisplay} onChange={e => setStreamDisplay(e.target.checked)} className="w-4 h-4 accent-accent" />
                  <span className="text-[12px] text-dimmed">实时流式显示（低性能电脑可关闭）</span>
                </label>
              )}

              {/* 操作按钮 — epub 走一键解读（三态：进度条 / 继续 / 一键解读） */}
              {isEpub ? (
                <EpubInterpretPanel docId={currentDocId!} modelId={selectedModelId} />
              ) : typeMeta.isImage ? (
                <button onClick={handleProcessImage} disabled={isImageProcessing || !currentDocId}
                  className="w-full py-2.5 bg-success text-white text-[15px] font-medium rounded-full hover:bg-success/80 active:scale-[0.97] transition-all disabled:opacity-40">
                  {isImageProcessing ? '处理中...' : `处理 — ${imageModeLabel(imageMode)}`}
                </button>
              ) : (
                <div className="flex gap-2">
                  {(() => {
                    const hasComplete = (Array.isArray(markdownVersions) && markdownVersions.some(v => v.status !== 'partial'))
                    if (hasComplete) {
                      return <button onClick={() => handleGenerate()} disabled={isGenerating || lockOtherOps || !currentDocId || selectedCore.length === 0}
                        className="flex-1 py-2.5 bg-accent text-on-accent text-[15px] font-medium rounded-lg hover:bg-accent-hover active:scale-[0.97] transition-all disabled:opacity-40">
                        {isGenerating ? '生成中...' : '重新生成'}
                      </button>
                    }
                    return <button onClick={() => handleGenerate()} disabled={isGenerating || lockOtherOps || !currentDocId || selectedCore.length === 0}
                      className="flex-1 py-2.5 bg-accent text-on-accent text-[15px] font-medium rounded-lg hover:bg-accent-hover active:scale-[0.97] transition-all disabled:opacity-40">
                      {isGenerating ? '生成中...' : typeMeta.generateLabel}
                    </button>
                  })()}
                </div>
              )}
            </div>
          </>
        )}
      </div>

      <SourceListDialog
        open={listDialogOpen}
        onClose={() => setListDialogOpen(false)}
        onImport={handleListImport}
      />

      {/* 批量导入对话框。Portal 到 body，故放在面板 JSX 里的位置不影响显示。 */}
      {batchImport.items && (
        <BatchImportDialog
          items={batchImport.items}
          phase={batchImport.phase}
          truncated={batchImport.truncated}
          onConfirm={batchImport.confirm}
          onCancel={batchImport.cancel}
          onClose={batchImport.reset}
        />
      )}
    </aside>
  )
}

