/**
 * 清单导入对话框（2026-12-04）—— 选来源 / 抓取中 / 预览筛选三步，同一个对话框。
 *
 * 抓取跑在 `lib/source-list-runner.ts`（模块级），本组件只是视图：关掉对话框不停止，
 * 重新打开时从运行器读回进度。已存清单走 `GET /sources/lists/{id}`（服务端文件是
 * 清单的真相），localStorage 不存整份清单。
 *
 * ⚠️ **切换筛选清空已选**：已选集合必须永远等于「当前看得见的集合」的子集，
 * 否则用户会导入一批自己已经看不见的条目。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { overlayCloseProps } from '../ui/overlayClose'
import { createPortal } from 'react-dom'
import { Check, Loader2, RefreshCw, Trash2, X } from 'lucide-react'
import { useStore } from '../../store'
import {
  deleteSavedList, listSavedLists, openSavedList,
  type SourceItem, type SourceListDetail, type SourceListSummary,
} from '../../api/sources'
import { startSourceRun, stopSourceRun, useSourceRun } from '../../lib/source-list-runner'
import { getErrorMessage } from '../../api/core'

export interface ListImportOptions {
  folder: string
  tags: string[]
  moveExisting: boolean
}

export interface SourceListDialogProps {
  open: boolean
  onClose: () => void
  onImport: (items: SourceItem[], opts: ListImportOptions) => void
}

type ImportedFilter = 'all' | 'new' | 'done'
type TimeFilter = 'all' | '30d' | '1y'
type DurFilter = 'all' | 'short' | 'mid' | 'long'
type SortKey = 'published' | 'duration' | 'title'

const EMPTY_ITEMS: SourceItem[] = []
const EMPTY_SOURCES: never[] = []

const fmtDur = (sec?: number) => {
  if (typeof sec !== 'number' || sec <= 0) return ''
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return `${m}:${String(s).padStart(2, '0')}`
}
const fmtSaved = (iso: string) => {
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  const d = new Date(t)
  return `${d.getMonth() + 1}-${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const errorHint = (code: string, cursor: string) => {
  if (code === 'invalid_input') return '输入里找不到可识别的来源，改一下输入再试。'
  if (code === 'auth_required') return '需要登录凭据：去 设置 → 插件 → 这个插件 的配置里填写。'
  if (code === 'blocked') return `平台风控/限流，稍后重试${cursor ? `（可从第 ${cursor} 页继续）` : ''}。`
  return '插件执行失败，原因见上方；可刷新重试。'
}

export function SourceListDialog({ open, onClose, onImport }: SourceListDialogProps) {
  const sources = useStore(s => s.capabilities?.sourcePlugins) || EMPTY_SOURCES
  const run = useSourceRun()

  const [phase, setPhase] = useState<'pick' | 'list'>('pick')
  const [sourceName, setSourceName] = useState('')
  const [input, setInput] = useState('')
  const [recent, setRecent] = useState<SourceListSummary[]>([])
  const [loaded, setLoaded] = useState<SourceListDetail | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const [importedF, setImportedF] = useState<ImportedFilter>('all')
  const [timeF, setTimeF] = useState<TimeFilter>('all')
  const [durF, setDurF] = useState<DurFilter>('all')
  const [sort, setSort] = useState<SortKey>('published')
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<Set<string>>(new Set())

  const [folder, setFolder] = useState('')
  const [tags, setTags] = useState('')
  const [moveExisting, setMoveExisting] = useState(false)

  const reloadRecent = useCallback(async () => {
    try { setRecent(await listSavedLists()) } catch { /* 最近清单读失败不影响抓取 */ }
  }, [])

  // 打开时：**正在跑**的抓取才直奔列表；已经结束的不算（它的清单在最近列表里，
  // 重新打开应该先让用户选来源）。此前 `run ? 'list' : 'pick'` 会把上一次早已结束的
  // 抓取当成当前状态，用户一打开就看到旧列表、也找不到取消入口。
  useEffect(() => {
    if (!open) return
    setError('')
    const runningNow = run?.phase === 'running'
    setPhase(runningNow ? 'list' : 'pick')
    if (runningNow && run) { setSourceName(run.source); setInput(run.input) }
    void reloadRecent()
    // 只在「打开」这一跳执行，不跟随 run 的每次变化重跑
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // Esc 关闭（关闭不停止抓取，见顶部标题栏按钮）
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  useEffect(() => {
    if (!sourceName && sources.length) setSourceName(sources[0].name)
  }, [sourceName, sources])

  const activeSource = sources.find(s => s.name === sourceName)

  const live = run && run.source === sourceName && run.input === input ? run : null
  const items: SourceItem[] = live ? live.items : (loaded?.items || EMPTY_ITEMS)
  const metaFolder = live?.meta.folder || loaded?.meta.folder || ''
  const metaTitle = live?.meta.title || loaded?.meta.title || ''
  const cursor = live?.cursor || loaded?.cursor || ''
  const partial = !live && loaded ? !loaded.complete : false
  const running = live?.phase === 'running'
  /** 任意一次抓取在跑 —— 打开的是别的清单时也要能停掉后台那次 */
  const anyRunning = run?.phase === 'running'

  // 默认文件夹 / 标签跟随抓回来的 meta，用户改过就不再覆盖
  useEffect(() => {
    if (metaFolder) setFolder(f => f || metaFolder)
    if (metaTitle) setTags(t => t || metaTitle)
  }, [metaFolder, metaTitle])

  // 筛选一变，已选清空（见文件头）
  useEffect(() => {
    setSelected(new Set())
  }, [importedF, timeF, durF, sort, query])

  const visible = useMemo(() => {
    const now = Date.now()
    const q = query.trim().toLowerCase()
    const list = items.filter(it => {
      if (importedF === 'new' && it.imported) return false
      if (importedF === 'done' && !it.imported) return false
      if (timeF !== 'all') {
        const t = it.extra?.published ? Date.parse(it.extra.published) : NaN
        if (Number.isNaN(t)) return false
        if (now - t > (timeF === '30d' ? 30 : 365) * 86400000) return false
      }
      if (durF !== 'all') {
        const d = it.extra?.duration
        if (typeof d !== 'number') return false
        if (durF === 'short' && d >= 600) return false
        if (durF === 'mid' && (d < 600 || d > 1800)) return false
        if (durF === 'long' && d <= 1800) return false
      }
      if (q && !it.title.toLowerCase().includes(q)) return false
      return true
    })
    return [...list].sort((a, b) => {
      if (sort === 'title') return a.title.localeCompare(b.title, 'zh')
      if (sort === 'duration') return (b.extra?.duration || 0) - (a.extra?.duration || 0)
      return (b.extra?.published || '').localeCompare(a.extra?.published || '')
    })
  }, [items, importedF, timeF, durF, query, sort])

  const toggle = (url: string) => setSelected(prev => {
    const next = new Set(prev)
    if (next.has(url)) next.delete(url)
    else next.add(url)
    return next
  })
  const allVisibleSelected = visible.length > 0 && visible.every(it => selected.has(it.url))
  const toggleAll = () => setSelected(allVisibleSelected
    ? new Set()
    : new Set(visible.map(it => it.url)))

  const fetchList = (refresh = false) => {
    if (!sourceName || !input.trim()) return
    setError('')
    // 新抓取开始前清掉上一份清单的选择与元信息：留着的话，新抓取在第一个事件
    // 到达前出错，`items` 会回落成旧列表（看起来像「抓错了」），已选数也会指向
    // 已经看不见的条目。
    setLoaded(null)
    setSelected(new Set())
    setFolder('')
    setTags('')
    setPhase('list')
    startSourceRun(sourceName, input.trim(), { refresh })
  }

  const openRecent = async (id: string) => {
    setBusy(true); setError('')
    try {
      const d = await openSavedList(id)
      setLoaded(d)
      setSourceName(d.source)
      setInput(d.input)
      setFolder(d.meta.folder || '')
      setTags(d.meta.title || '')
      setPhase('list')
      setSelected(new Set())
    } catch (e) {
      setError(getErrorMessage(e))
    } finally { setBusy(false) }
  }

  const removeRecent = async (id: string) => {
    try { await deleteSavedList(id); await reloadRecent() } catch (e) { setError(getErrorMessage(e)) }
  }

  const continueRun = () => {
    if (!loaded) return
    setError('')
    setSelected(new Set())
    startSourceRun(sourceName, input, {
      resume: { cursor: loaded.cursor },
      seedItems: loaded.items,
    })
  }

  const doImport = () => {
    const chosen = visible.filter(it => selected.has(it.url))
    if (!chosen.length) return
    onImport(chosen, {
      folder: folder.trim(),
      tags: tags.split(/[,，]/).map(t => t.trim()).filter(Boolean),
      moveExisting,
    })
  }

  if (!open) return null

  const errorCode = live?.error?.code || ''
  const errorMsg = error || live?.error?.message || ''

  return createPortal(
    <div className="fixed inset-0 z-300 flex items-center justify-center bg-black/20 backdrop-blur-sm"
      {...overlayCloseProps(onClose)}>
      <div data-source-list-dialog
        className="relative bg-elevated rounded-2xl shadow-2xl border border-border-light w-[760px] max-w-[94vw] max-h-[86vh] flex flex-col mx-4"
        onClick={e => e.stopPropagation()}>

        <div className="flex items-center gap-2 px-5 py-3.5 border-b border-border-light shrink-0">
          {phase === 'list' && (
            <button data-back-to-pick onClick={() => setPhase('pick')}
              title="返回来源选择（不停止抓取）"
              className="shrink-0 px-1.5 py-0.5 -ml-1 rounded text-[12px] text-muted hover:bg-surface-hover">
              ‹ 来源
            </button>
          )}
          <h3 className="text-[15px] font-semibold">从清单导入</h3>
          {phase === 'list' && (
            <span className="text-[11px] text-disabled truncate">
              {metaTitle || activeSource?.displayName || sourceName}
              {input ? ` · ${input}` : ''}
            </span>
          )}
          {anyRunning && (
            <button data-stop-source onClick={() => stopSourceRun()}
              title="停止后台抓取；已取到的部分会保存"
              className="ml-auto shrink-0 px-2 py-0.5 rounded text-[11px] text-error hover:bg-error/10">
              停止抓取
            </button>
          )}
          <span className={`${anyRunning ? '' : 'ml-auto'} text-[11px] text-disabled tabular-nums`}>
            {anyRunning
              ? `已取 ${run?.fetched || 0}${run?.total ? ` / ${run.total}` : ''}`
              : `${items.length} 条`}
          </span>
          <button onClick={onClose} title="关闭（抓取不会停止）" className="w-6 h-6 rounded-md hover:bg-surface-hover flex items-center justify-center">
            <X size={13} className="text-disabled" />
          </button>
        </div>

        {errorMsg && (
          <div data-source-error className="mx-5 mt-3 rounded-lg border border-error/30 bg-error/5 px-3 py-2 text-[11px] text-error">
            <div>{errorMsg}</div>
            <div className="mt-0.5 text-muted">{errorHint(errorCode, cursor)}</div>
          </div>
        )}

        {phase === 'pick' ? (
          <div className="flex-1 overflow-y-auto px-5 py-4 space-y-4">
            {anyRunning && (
              <div data-run-banner className="flex items-center gap-2 rounded-lg bg-accent/5 px-3 py-2 text-[11px] text-accent">
                <Loader2 size={12} className="animate-spin" />
                后台正在抓取 {run?.fetched || 0}{run?.total ? ` / ${run.total}` : ''} 条
                <button onClick={() => {
                  if (run) { setSourceName(run.source); setInput(run.input); setPhase('list') }
                }} className="ml-auto rounded px-2 py-0.5 hover:bg-accent/10">回到进度</button>
                <button onClick={() => stopSourceRun()} className="rounded px-2 py-0.5 text-error hover:bg-error/10">停止</button>
              </div>
            )}
            <div className="space-y-2">
              {sources.length > 1 && (
                <label className="flex items-center gap-2 text-[12px] text-muted">
                  来源
                  <select data-source-select value={sourceName} onChange={e => setSourceName(e.target.value)}
                    className="px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none">
                    {sources.map(s => <option key={s.name} value={s.name}>{s.displayName}</option>)}
                  </select>
                  {activeSource?.ready === false && (
                    <span className="text-[11px] text-warning">{activeSource.precheckReason}</span>
                  )}
                </label>
              )}
              <textarea data-source-input rows={2} value={input}
                onChange={e => setInput(e.target.value)}
                placeholder={activeSource?.inputHint || '输入链接、UID 或文本'}
                className="w-full px-3 py-2 bg-surface border border-border-default rounded-lg text-[13px] outline-none resize-none" />
              <div className="flex items-center gap-2">
                <button data-source-fetch onClick={() => fetchList(false)}
                  disabled={!sourceName || !input.trim() || activeSource?.ready === false}
                  className="px-4 py-1.5 rounded-lg text-[12px] font-medium bg-accent text-on-accent hover:bg-accent-hover disabled:opacity-40">
                  获取清单
                </button>
                <span className="text-[11px] text-disabled">抓取在后台进行，关掉对话框不会中断</span>
              </div>
            </div>

            <div>
              <div className="flex items-center mb-1.5">
                <span className="text-[11px] text-disabled uppercase tracking-wide">最近获取的清单</span>
                {busy && <Loader2 size={12} className="ml-2 animate-spin text-disabled" />}
              </div>
              {recent.length === 0 ? (
                <p className="text-[11px] text-disabled py-3">还没有取过的清单。</p>
              ) : recent.map(r => (
                <div key={r.id} data-recent-row
                  className="flex items-center gap-2 px-2 py-2 rounded-lg hover:bg-surface-hover">
                  <div className="flex-1 min-w-0">
                    <div className="text-[12px] text-foreground truncate">{r.title || r.input}</div>
                    <div className="text-[10.5px] text-disabled">
                      {r.count} 条 · {r.complete ? '已完成' : '未完成'} · {fmtSaved(r.savedAt)}获取
                      {r.stale ? ' · 可能已过期' : ''}
                    </div>
                  </div>
                  <button onClick={() => void openRecent(r.id)}
                    className="px-2 py-1 text-[11px] text-accent rounded-md hover:bg-accent/10">打开</button>
                  <button onClick={() => {
                    setSourceName(r.source); setInput(r.input); setPhase('list')
                    startSourceRun(r.source, r.input, { refresh: true })
                  }} className="px-2 py-1 text-[11px] text-muted rounded-md hover:bg-surface-hover">刷新</button>
                  <button onClick={() => void removeRecent(r.id)}
                    className="px-2 py-1 text-[11px] text-disabled rounded-md hover:bg-surface-hover flex items-center gap-0.5">
                    <Trash2 size={10} />删除
                  </button>
                </div>
              ))}
              <p className="text-[10.5px] text-disabled mt-2">
                清单存在库目录的 cache/source-lists 下，7 天没有打开会自动清理；删除清单不会删除已导入的文档。
              </p>
            </div>
          </div>
        ) : (
          <>
            <div className="px-5 pt-3 shrink-0 flex items-center gap-2 flex-wrap">
              <span className="inline-flex bg-surface rounded-lg p-0.5">
                {([['all', '全部'], ['new', '未导入'], ['done', '已导入']] as const).map(([key, label]) => (
                  <button key={key} data-imported-filter={key} onClick={() => setImportedF(key)}
                    className={`px-2 py-1 rounded-md text-[11px] ${importedF === key ? 'bg-elevated text-foreground font-medium shadow-sm' : 'text-muted'}`}>
                    {label}
                  </button>
                ))}
              </span>
              <select data-time-filter value={timeF} onChange={e => setTimeF(e.target.value as TimeFilter)}
                className="px-2 py-1 bg-surface rounded-lg text-[11px] text-muted outline-none">
                <option value="all">发布时间不限</option>
                <option value="30d">近一月</option>
                <option value="1y">近一年</option>
              </select>
              <select data-dur-filter value={durF} onChange={e => setDurF(e.target.value as DurFilter)}
                className="px-2 py-1 bg-surface rounded-lg text-[11px] text-muted outline-none">
                <option value="all">时长不限</option>
                <option value="short">10 分钟内</option>
                <option value="mid">10–30 分钟</option>
                <option value="long">30 分钟以上</option>
              </select>
              <select data-sort-select value={sort} onChange={e => setSort(e.target.value as SortKey)}
                className="px-2 py-1 bg-surface rounded-lg text-[11px] text-muted outline-none">
                <option value="published">最新发布</option>
                <option value="duration">时长</option>
                <option value="title">标题</option>
              </select>
              <input data-title-search value={query} onChange={e => setQuery(e.target.value)}
                placeholder="搜索标题"
                className="ml-auto w-40 px-2 py-1 bg-surface rounded-lg text-[11px] outline-none placeholder:text-disabled" />
              <button data-select-all onClick={toggleAll} className="text-[11px] text-accent shrink-0">
                {allVisibleSelected ? '取消全选' : `全选当前 ${visible.length} 条`}
              </button>
            </div>

            <div className="px-5 pt-2 shrink-0 flex items-center gap-2 text-[11px]">
              {running && (
                <>
                  <Loader2 size={12} className="animate-spin text-accent" />
                  <span className="text-accent">正在抓取…</span>
                  <button onClick={() => { stopSourceRun() }} className="text-error hover:bg-error/10 rounded px-2 py-0.5">停止</button>
                </>
              )}
              {partial && (
                <button data-continue onClick={continueRun}
                  className="text-accent hover:bg-accent/10 rounded px-2 py-0.5">
                  上次取到第 {loaded?.cursor || '?'} 页 · 继续
                </button>
              )}
              {!running && !anyRunning && (
                <button onClick={() => fetchList(true)} className="flex items-center gap-1 text-muted hover:text-dimmed">
                  <RefreshCw size={11} />重新抓取
                </button>
              )}
              {live?.phase === 'done' && <span className="text-disabled">抓取完成</span>}
              {live?.phase === 'stopped' && <span className="text-disabled">已停止，已取到的清单已保存</span>}
            </div>

            <div className="flex-1 overflow-y-auto px-2 py-2 min-h-[180px]">
              {visible.length === 0 && !running && (
                <p className="text-[12px] text-disabled text-center py-8">
                  {items.length === 0 ? '还没有条目；点「重新抓取」或检查插件配置。' : '当前筛选下没有条目。'}
                </p>
              )}
              {visible.map(it => {
                const on = selected.has(it.url)
                return (
                  <div key={it.url} data-source-item data-selected={on ? 'true' : undefined}
                    onClick={() => toggle(it.url)}
                    className={`flex items-center gap-2 px-3 py-1.5 rounded-lg cursor-pointer ${on ? 'bg-accent/10' : 'hover:bg-surface-hover'}`}>
                    <span className={`w-4 h-4 rounded border flex items-center justify-center shrink-0 ${
                      on ? 'bg-accent border-accent text-on-accent' : 'border-border-default'
                    }`}>
                      {on && <Check size={11} />}
                    </span>
                    <div className="flex-1 min-w-0">
                      <div className={`text-[12px] truncate ${it.imported ? 'text-muted' : 'text-foreground'}`}>{it.title || it.url}</div>
                      <div className="text-[10.5px] text-disabled flex gap-2">
                        {it.extra?.duration != null && <span>{fmtDur(it.extra.duration)}</span>}
                        {it.extra?.published && <span>{it.extra.published}</span>}
                        {it.extra?.collection && <span className="text-accent/70">{it.extra.collection}</span>}
                      </div>
                    </div>
                    {it.imported && (
                      <span className="shrink-0 text-[10px] px-1.5 py-0.5 rounded-full bg-surface text-muted">已导入</span>
                    )}
                  </div>
                )
              })}
            </div>

            <div className="border-t border-border-light px-5 py-3 shrink-0 flex items-center gap-2 flex-wrap">
              <span className="text-[12px]">已选 <b className="text-accent">{selected.size}</b> 篇</span>
              <label className="flex items-center gap-1 text-[11px] text-muted">
                文件夹
                <input data-import-folder value={folder} onChange={e => setFolder(e.target.value)}
                  placeholder="留空则不归类"
                  className="w-44 px-2 py-1 bg-surface rounded-md text-[11px] outline-none" />
              </label>
              <label className="flex items-center gap-1 text-[11px] text-muted" title="默认自动加来源名（如 UP 名）；清空则不自动打标签">
                标签
                <input data-import-tags value={tags} onChange={e => setTags(e.target.value)}
                  placeholder="默认加 UP 名"
                  className="w-40 px-2 py-1 bg-surface rounded-md text-[11px] outline-none" />
              </label>
              <label className="flex items-center gap-1.5 text-[11px] text-muted cursor-pointer">
                <input type="checkbox" data-move-existing checked={moveExisting}
                  onChange={e => setMoveExisting(e.target.checked)} className="accent-accent" />
                把已导入的移到该文件夹
              </label>
              <button onClick={onClose} title="关闭对话框；正在进行的抓取不会被取消"
                className="ml-auto px-3 py-1.5 rounded-lg text-[12px] text-dimmed hover:bg-surface-hover">关闭</button>
              <button data-source-import onClick={doImport} disabled={selected.size === 0}
                className="px-3 py-1.5 rounded-lg text-[12px] bg-accent text-on-accent hover:bg-accent-hover disabled:opacity-40">
                导入 {selected.size} 篇
              </button>
            </div>
          </>
        )}
      </div>
    </div>,
    document.body,
  )
}
