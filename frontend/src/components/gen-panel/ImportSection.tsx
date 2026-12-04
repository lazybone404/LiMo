import { useMemo, useState, useCallback } from 'react'
import { Plus, Link, FileText, Image, Upload, Loader2, X, Film, Paperclip, KeyRound, List } from 'lucide-react'
import { EngineSelect, type EngineOption } from './EngineSelect'
import { getSubScenario, DROP_ACCEPT, INPUT_TYPE_LABELS, IMPORTING_LABELS } from './constants'
import { planBatchUrls } from './batchImport'
import { useStore } from '../../store'
import { useSourceRun } from '../../lib/source-list-runner'
import { formatSize } from '../../lib/format'

const MEDIA_INPUT_TYPES = ['video', 'image', 'file']

/**
 * 导入失败的展示形状。
 *
 * ⚠️ 从 `string` 升级成对象是因为「一句话 + 一个 X 图标」装不下三件事：**发生了什么**
 * （`message`）、**那我现在该做什么**（`hint`，后端可选给）、**能不能直接再试**
 * （`recoverable`）。全塞进一条 message 会让卡片变成一段读不完的长句，而用户在
 * 失败当下最需要的恰恰是能一眼扫到的那句「下一步」。
 */
export interface ImportError {
  message: string
  /** 后端给的可行动文案（`AppError.hint`）。没给就不渲染那一行 */
  hint?: string
  /** 原始报错（`ProxyError: … WinError 10061`）—— 降为补充行，不再当唯一文案 */
  detail?: string
  /** `false` = 后端明确说重试没用（如格式不支持）。**缺失时按可重试处理** */
  recoverable?: boolean
}

function validateDropFile(file: File, inputType: string): boolean {
  const exts = DROP_ACCEPT[inputType]
  if (!exts) return true // link/text 不应该有拖拽
  const name = file.name.toLowerCase()
  return exts.some(ext => name.endsWith(ext))
}

interface Props {
  inputType: string; setInputType: (t: 'link' | 'video' | 'text' | 'file' | 'image') => void
  fileObj: File | null; setFileObj: (f: File | null) => void
  fileSubType: string; setFileSubType: (t: string) => void
  importInput: string; setImportInput: (v: string) => void
  importing: boolean; importError: ImportError | null; importProgress: string
  importPercent: number | null
  engineOptions: Record<string, EngineOption[]>
  engineBindings: Record<string, number | null>
  handleEngineChange: (category: string, modelId: number | null) => void
  handleImport: () => void
  isImageType: boolean
  preOcr: boolean; setPreOcr: (v: boolean) => void
  /**
   * 一次拖入或选中多个文件时转交批量导入（2026-11-07）。
   *
   * 单个文件不走这条路，仍由 `pickFile` 填进当前表单。分开的理由：批量导入要先识别
   * 每个文件的类型、在对话框里给用户确认，与「选好一个文件再点导入」是两种交互。
   */
  onBatchFiles: (files: File[]) => void
  /** 打开「从清单导入」对话框；仅在 capabilities 里有来源插件时渲染入口 */
  onOpenSourceList: () => void
}

export function ImportSection(props: Props) {
  const p = props
  const isDisabled = p.importing || ((p.inputType === 'link' || p.inputType === 'text') ? !p.importInput.trim() : (!p.fileObj && !p.importInput.trim()))

  // ── 拖拽上传 ──
  const [dragOver, setDragOver] = useState(false)
  const addToast = useStore(s => s.addToast)
  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault(); e.stopPropagation(); setDragOver(true)
  }, [])
  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault(); e.stopPropagation()
    // 只在真正离开拖拽区时取消高亮（子元素触发的不算）
    if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(false)
  }, [])
  // P2-6：文件大小预检——后端上传硬上限 2GB；接近上限（>1GB）警告但不拦截。
  // 拖拽 / 文件选择 / 视频选择统一走这里，避免各自为政。
  const MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
  const WARN_FILE_BYTES = 1 * 1024 * 1024 * 1024
  const pickFile = useCallback((f: File) => {
    if (f.size > MAX_FILE_BYTES) {
      addToast('文件超过 2GB 上传上限，请压缩后重试', 'error')
      return
    }
    if (f.size > WARN_FILE_BYTES) {
      addToast(`文件较大（${formatSize(f.size)}），上传与解析可能较慢`, 'info')
    }
    p.setFileObj(f); p.setImportInput('')
  }, [addToast, p.setFileObj, p.setImportInput])
  /**
   * 多个文件转批量，单个文件按当前标签页的扩展名过滤后填进表单。
   *
   * 多文件分支不过滤扩展名：批量导入按每个文件各自的扩展名决定走哪条通道，
   * 拖进视频标签页的一张图片也该被识别成图片，而不是被静默丢掉。
   */
  const handlePickedFiles = useCallback((files: File[]) => {
    if (files.length === 0) return
    if (files.length > 1) { p.onBatchFiles(files); return }
    const f = files[0]
    if (validateDropFile(f, p.inputType)) pickFile(f)
  }, [p.inputType, p.onBatchFiles, pickFile])
  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault(); e.stopPropagation(); setDragOver(false)
    handlePickedFiles(Array.from(e.dataTransfer.files || []))
  }, [handlePickedFiles])
  const dropHandlers = { onDragOver: handleDragOver, onDragLeave: handleDragLeave, onDrop: handleDrop }

  const dropZoneClass = (base: string) =>
    `${base} ${dragOver ? '!border-accent !bg-accent/10' : ''}`

  /**
   * 网页/视频输入框是多行 textarea（2026-12-04）：单行 `<input>` 装不下换行，
   * 粘贴多条链接时浏览器会把换行压成空格，批量识别就没法按行拆。
   * 高度随内容长、封顶 120px；Enter 提交沿用旧习惯，Shift+Enter 换行。
   */
  const autoGrow = (el: HTMLTextAreaElement) => {
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 120) + 'px'
  }

  /** 当前输入里的链接行数（≥2 时按钮改为「批量导入 N 条链接」） */
  const urlBatchCount = (p.inputType === 'link' || p.inputType === 'video') && !p.fileObj
    ? planBatchUrls(p.importInput).candidates.length
    : 0

  // 动态文件子类型：从 capabilities 获取
  const caps = useStore(s => s.capabilities)
  const sourcePlugins = caps?.sourcePlugins || []
  const sourceRun = useSourceRun()
  const fileTypes = useMemo(() => {
    return Object.keys(caps?.fileTypeMap || {})
  }, [caps])

  // ── P2.2：DashScope 缺 key 提示（图片 OCR / 视频识别需要，前端主动前置）──
  // 内联提示条（非 toast——切类型时不会重复打扰），可 X 关闭（localStorage 记忆）
  const [hintDismissed, setHintDismissed] = useState(() => {
    try { return localStorage.getItem('mbw_dashscope_hint_dismissed') === '1' } catch { return false }
  })
  const needsDashScope = (caps?.missingKeys?.engine?.includes('dashscope') ?? false)
  const showDashScopeHint = needsDashScope && !hintDismissed && (p.inputType === 'video' || p.isImageType)

  // 导入区始终基于用户选择的子标签过滤引擎，不受已选中文档影响
  const filteredDocEngines = useMemo(() => {
    const all = p.engineOptions.doc || []
    const names = caps?.fileTypeMap?.[p.fileSubType] || []
    return all.filter(e => names.includes(e.name))
  }, [p.engineOptions.doc, p.fileSubType, caps])

  return <>
    {/* ── 类型选择器 ── */}
    <div className="flex bg-surface rounded-[10px] p-0.5">
      {(['video', 'file', 'link', 'text', 'image'] as const).map(t => (
        <button key={t} onClick={() => { p.setInputType(t); p.setImportInput(''); p.setFileObj(null) }}
          className={`flex-1 flex items-center justify-center gap-1 py-1.5 rounded-[8px] text-[11px] font-medium transition-all
            ${p.inputType === t ? 'bg-elevated text-foreground shadow-[0_1px_3px_rgba(0,0,0,.08)]' : 'text-muted hover:text-dimmed'}`}>
          {t === 'link' && <Link size={12} />}
          {t === 'video' && <Film size={12} />}
          {t === 'text' && <FileText size={12} />}
          {t === 'file' && <Upload size={12} />}
          {t === 'image' && <Image size={12} />}
          {INPUT_TYPE_LABELS[t]}
        </button>
      ))}
    </div>

    {/* ── 输入区 ── */}
    <div className="rounded-[10px] bg-surface p-3 space-y-2">
      {/* 转录方案 — 视频/文件/图片专属 */}
      {(p.inputType === 'video' || p.inputType === 'file' || p.isImageType) && (
        <>
          {/* P2.2：DashScope 缺 key 前置提示（图片 OCR / 视频识别需要） */}
          {showDashScopeHint && (
            <div className="flex items-start gap-2 p-2.5 rounded-lg bg-warning/10 text-warning text-[11px] leading-relaxed">
              <KeyRound size={13} className="mt-0.5 shrink-0" />
              <span className="flex-1">图片 OCR 与视频语音识别需要 DashScope API Key（设置 → 引擎 → 阿里云 DashScope 填入 Key）</span>
              <button
                onClick={() => { setHintDismissed(true); try { localStorage.setItem('mbw_dashscope_hint_dismissed', '1') } catch {} }}
                className="shrink-0 text-warning/70 hover:text-warning transition-colors" aria-label="关闭提示">
                <X size={12} />
              </button>
            </div>
          )}

          {/* 视频 ASR */}
          {p.inputType === 'video' && p.engineOptions.asr?.length > 0 && (
            <EngineSelect category="asr" label="语音转写" options={p.engineOptions.asr}
              binding={p.engineBindings.asr ?? null} onChange={p.handleEngineChange} />
          )}

          {/* 文件 → 子标签 + Doc 引擎 */}
          {p.inputType === 'file' && (
            <div className="space-y-1">
              {/* 子类型标签 */}
              <div className="flex bg-surface-hover rounded-[7px] p-0.5">
                {fileTypes.map(st => (
                  <button key={st} onClick={() => p.setFileSubType(st)}
                    className={`flex-1 py-1 rounded-[5px] text-[10px] font-medium transition-all
                      ${p.fileSubType === st ? 'bg-elevated text-foreground shadow-[0_1px_2px_rgba(0,0,0,.06)]' : 'text-muted hover:text-dimmed'}`}>
                    {st.toUpperCase()}
                  </button>
                ))}
              </div>
              {filteredDocEngines.length > 0 && (() => {
                const cat = getSubScenario(p.fileSubType)
                return (
                  <EngineSelect category={cat} label="转录方案" options={filteredDocEngines}
                    binding={p.engineBindings[cat] ?? null} onChange={p.handleEngineChange}
                    extraHint={(() => {
                      const names = caps?.fileTypeMap?.[p.fileSubType] || []
                      const first = names[0]
                      const desc = first ? (caps?.engineOptions?.doc || []).find(e => e.name === first)?.desc : ''
                      return desc || `为 ${p.fileSubType.toUpperCase()} 选择合适的转录引擎`
                    })()} />
                )
              })()}
            </div>
          )}

          {/* 图片 OCR */}
          {p.isImageType && p.engineOptions.ocr?.length > 0 && (
            <>
              <EngineSelect category="ocr" label="OCR 引擎" options={p.engineOptions.ocr}
                binding={p.engineBindings.ocr ?? null} onChange={p.handleEngineChange} />
              <label className="flex items-center gap-1.5 cursor-pointer text-[11px] text-muted">
                <input type="checkbox" checked={p.preOcr} onChange={e => p.setPreOcr(e.target.checked)}
                  className="w-3.5 h-3.5 rounded" />
                导入时提取文字
              </label>
            </>
          )}
        </>
      )}

      {/* 网页 — 多行输入框（可一次粘贴多条链接） */}
      {p.inputType === 'link' && (
        <>
          <div className="flex items-center gap-1 text-[11px] text-disabled">
            <Plus size={12} />
            <span>粘贴网页链接（可多行）</span>
          </div>
          <textarea rows={1} value={p.importInput}
            onChange={e => { p.setImportInput(e.target.value); autoGrow(e.currentTarget) }}
            onKeyDown={e => {
              if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); p.handleImport() }
            }}
            placeholder="https://example.com/article/..."
            disabled={false}
            className="w-full px-2.5 py-2 bg-elevated border border-border-default rounded-lg text-[13px] font-mono outline-none placeholder:text-disabled resize-none disabled:opacity-50" />
        </>
      )}

      {/* 文本 — 纯输入框 */}
      {p.inputType === 'text' && (
        <>
          <div className="flex items-center gap-1 text-[11px] text-disabled">
            <Plus size={12} />
            <span>粘贴或输入文本</span>
          </div>
          <input value={p.importInput} onChange={e => p.setImportInput(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && p.handleImport()}
            placeholder="粘贴聊天记录、文章、笔记..."
            disabled={false}
            className="w-full px-2.5 py-2 bg-elevated border border-border-default rounded-lg text-[13px] font-mono outline-none placeholder:text-disabled disabled:opacity-50" />
          {/* 文本类型：支持上传 MD/TXT 文件 */}
          {p.inputType === 'text' && (
            <label className="flex items-center justify-center gap-1.5 py-2 px-3 border border-dashed border-border-default rounded-lg cursor-pointer
              hover:border-accent hover:bg-accent/10 transition-colors text-[11px] text-muted">
              <Upload size={12} />
              <span>或上传 MD · TXT 文件（可多选）</span>
              <input type="file" className="hidden" multiple accept=".md,.txt,.markdown,.rst"
                onChange={e => {
                  const files = Array.from(e.target.files || [])
                  // 清空 value：否则连续两次选同一个文件，第二次不触发 change。
                  e.target.value = ''
                  if (files.length > 1) { p.onBatchFiles(files); return }
                  const f = files[0]
                  if (f) {
                    f.text().then(text => { p.setImportInput(text); p.setFileObj(null) }) // M7: 文本内容已提取到 input，不需保留 fileObj
                  }
                }} />
            </label>
          )}
        </>
      )}

      {/* 视频 — URL + 本地文件 */}
      {p.inputType === 'video' && (
        <>
          {!p.fileObj && (
            <>
              <div className="flex items-center gap-1 text-[11px] text-disabled">
                <Plus size={12} /><span>粘贴视频链接（可多行）</span>
              </div>
              <textarea rows={1} value={p.importInput}
                onChange={e => { p.setImportInput(e.target.value); autoGrow(e.currentTarget) }}
                onKeyDown={e => {
                  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); p.handleImport() }
                }}
                placeholder="https://www.bilibili.com/video/... 或 YouTube 链接"
                disabled={false}
                className="w-full px-2.5 py-2 bg-elevated border border-border-default rounded-lg text-[13px] font-mono outline-none placeholder:text-disabled resize-none disabled:opacity-50" />
              <div className="flex items-center gap-2">
                <div className="flex-1 h-px bg-border-default" />
                <span className="text-[10px] text-disabled">或上传本地音视频</span>
                <div className="flex-1 h-px bg-border-default" />
              </div>
            </>
          )}
          <label {...dropHandlers}
            className={dropZoneClass("flex flex-col items-center gap-2 py-4 px-3 border-2 border-dashed border-border-default rounded-[10px] cursor-pointer hover:border-accent hover:bg-accent/10 transition-colors text-center")}>
            {p.fileObj ? (
              <>
                <div className="w-9 h-9 rounded-lg bg-accent/10 flex items-center justify-center"><Film size={18} className="text-dimmed" /></div>
                <div>
                  <div className="text-[12px] font-medium text-foreground truncate max-w-full">{p.fileObj.name}</div>
                  <div className="text-[10px] text-disabled">{formatSize(p.fileObj.size)} · 点击更换</div>
                </div>
              </>
            ) : (
              <>
                <Upload size={20} className="text-disabled" />
                <div>
                  <div className="text-[12px] text-dimmed">拖拽或点击选择视频或音频文件</div>
                  <div className="text-[10px] text-disabled mt-0.5">视频 MP4 · MKV · MOV · WebM，音频 MP3 · WAV · M4A · FLAC · OGG · 可多选</div>
                </div>
              </>
            )}
            <input type="file" className="hidden" multiple
              accept={DROP_ACCEPT.video.join(",")}
              onChange={e => {
                const files = Array.from(e.target.files || [])
                e.target.value = ''
                handlePickedFiles(files)
              }} />
          </label>
          {p.fileObj && (
            <button onClick={() => p.setFileObj(null)}
              className="w-full py-1 text-[11px] text-muted hover:text-error transition-colors">移除文件</button>
          )}
        </>
      )}

      {/* 文件 / 图片 — 拖拽区 + URL */}
      {(p.inputType === 'file' || p.inputType === 'image') && (
        <>
          <label {...dropHandlers}
            className={dropZoneClass("flex flex-col items-center gap-2 py-5 px-3 border-2 border-dashed border-border-default rounded-[10px] cursor-pointer hover:border-accent hover:bg-accent/10 transition-colors text-center")}>
            {p.fileObj ? (
              <>
                <div className={`w-9 h-9 rounded-lg flex items-center justify-center text-lg ${p.inputType === 'image' ? 'bg-success/10' : 'bg-accent/10'}`}>
                  {p.inputType === 'image' ? <Image size={18} className="text-dimmed" /> : <Paperclip size={18} className="text-dimmed" />}
                </div>
                <div>
                  <div className="text-[12px] font-medium text-foreground truncate max-w-full">{p.fileObj.name}</div>
                  <div className="text-[10px] text-disabled">{formatSize(p.fileObj.size)} · 点击更换</div>
                </div>
              </>
            ) : (
              <>
                <Upload size={20} className="text-disabled" />
                <div>
                  <div className="text-[12px] text-dimmed">{p.inputType === 'image' ? '拖拽图片到此处或点击选择' : '拖拽文件到此处或点击选择'}</div>
                  <div className="text-[10px] text-disabled mt-0.5">
                    {p.inputType === 'image' ? 'PNG · JPG · WebP · BMP · TIFF' : 'PDF · Word · PPT · EPUB · Markdown'} · 可多选
                  </div>
                </div>
              </>
            )}
            <input type="file" className="hidden" multiple
              accept={p.inputType === 'image' ? '.png,.jpg,.jpeg,.webp,.bmp,.tiff,.gif' : '.pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.epub'}
              onChange={e => {
                const files = Array.from(e.target.files || [])
                e.target.value = ''
                handlePickedFiles(files)
              }} />
          </label>
          {p.fileObj && (
            <button onClick={() => p.setFileObj(null)}
              className="w-full py-1 text-[11px] text-muted hover:text-error transition-colors">移除文件</button>
          )}

          {/* 分割线 + URL 输入 */}
          {!p.fileObj && (
            <>
              <div className="flex items-center gap-2">
                <div className="flex-1 h-px bg-border-default" /><span className="text-[10px] text-disabled">或</span><div className="flex-1 h-px bg-border-default" />
              </div>
              <input value={p.importInput} onChange={e => p.setImportInput(e.target.value)}
                onKeyDown={e => e.key === 'Enter' && p.handleImport()}
                placeholder={p.inputType === 'image' ? '或粘贴图片 URL...' : '或粘贴文件 URL...'}
                disabled={false}
                className="w-full px-2.5 py-2 bg-elevated border border-border-default rounded-lg text-[12px] outline-none placeholder:text-disabled disabled:opacity-50" />
            </>
          )}
        </>
      )}

      {/* 进度 & 错误 */}
      {p.importProgress && (
        <div className="space-y-1.5">
          {p.importPercent != null && (
            <div className="h-1 rounded-full bg-surface-hover overflow-hidden">
              <div className="h-full rounded-full bg-accent transition-all duration-500" style={{ width: `${Math.round(p.importPercent)}%` }} />
            </div>
          )}
          <div className="flex items-center gap-2 text-[11px] text-accent">
            <Loader2 size={11} className="animate-spin" />
            {p.importProgress}
            {p.importPercent != null && <span className="text-disabled ml-auto">{Math.round(p.importPercent)}%</span>}
          </div>
        </div>
      )}
      {p.importError && (
        <div className="rounded-lg border border-border-default bg-error/5 px-2.5 py-2 space-y-1">
          <div className="flex items-start gap-1.5 text-[11px] text-error">
            <X size={11} className="mt-[3px] shrink-0" />
            <span className="flex-1 leading-relaxed break-words">{p.importError.message}</span>
            {/* 重试 = 用**当前输入**重新发起同一次导入，故直接复用 handleImport ——
                不另开一条链路（第 3 条的生成重试是另一件事，走 GenPanel 的失败红框）。
                `recoverable` **缺失时照样显示**：宁多勿少，点了最多再失败一次。 */}
            {p.importError.recoverable !== false && (
              <button type="button" onClick={p.handleImport}
                className="shrink-0 px-1.5 py-0.5 rounded font-medium hover:bg-error/10 transition-colors">
                重试
              </button>
            )}
          </div>
          {p.importError.hint && (
            <div className="pl-[17px] text-[11px] leading-relaxed text-muted break-words">
              {p.importError.hint}
            </div>
          )}
          {p.importError.detail && (
            <div className="pl-[17px] text-[10px] leading-relaxed text-disabled break-all">
              {p.importError.detail}
            </div>
          )}
        </div>
      )}

      {/* 导入按钮 */}
      <button onClick={p.handleImport} disabled={isDisabled}
        className="w-full py-1.5 bg-accent text-on-accent text-[12px] font-medium rounded-full hover:bg-accent-hover disabled:opacity-40 transition-all">
        {p.importing
          ? (IMPORTING_LABELS[p.inputType] || '导入中...')
          : urlBatchCount >= 2 ? `批量导入 ${urlBatchCount} 条链接`
          : MEDIA_INPUT_TYPES.includes(p.inputType) && p.fileObj ? '导入文件'
          : MEDIA_INPUT_TYPES.includes(p.inputType) && p.importInput.trim() ? '导入 URL'
          : '导入'}
      </button>
    </div>

    {/* 按来源批量导入 —— 与五个类型标签并列的第二条路，不在任何标签的内容区里。
        来源可能产出视频 / 文章 / 音频，绑到任一标签下都会让别的来源「点错地方」。 */}
    {sourcePlugins.length > 0 && (
      <>
        <div className="flex items-center gap-2 px-1">
          <div className="flex-1 h-px bg-border-default" />
          <span className="text-[10px] text-disabled">或</span>
          <div className="flex-1 h-px bg-border-default" />
        </div>
        <button data-open-source-list onClick={p.onOpenSourceList}
          className="w-full py-1.5 px-3 rounded-lg border border-dashed border-border-default text-[11px] text-muted hover:border-accent hover:text-accent hover:bg-accent/5 transition-colors flex items-center justify-center gap-1.5">
          <List size={12} />
          从清单导入
          <span className="text-[10px] text-disabled">
            {sourceRun?.phase === 'running' ? `抓取中 ${sourceRun.fetched}` : '按来源批量'}
          </span>
        </button>
      </>
    )}
  </>
}
