/**
 * 清单抓取的模块级运行器（2026-12-04）。
 *
 * 状态住在模块里而不是对话框的 `useState`：抓取可能跑十几分钟，用户会关掉对话框
 * 去干别的。组件卸载后这份状态仍要能读回来（模式 #73），所以它必须有一个组件之外的
 * 读口 —— `useSourceRun()`。
 *
 * 「清单本身」不落 localStorage：服务端已经每页写一份文件（`cache/source-lists`），
 * 内存里这份只服务「正在看的那次抓取」。页面刷新后运行器丢失，用户从「最近清单」
 * 打开服务端文件即可，不会出现两份状态对不上。
 */
import { useSyncExternalStore } from 'react'
import { streamSourceList, type SourceItem } from '../api/sources'

export type SourceRunPhase = 'running' | 'done' | 'stopped' | 'error'

export interface SourceRunState {
  key: string
  source: string
  input: string
  phase: SourceRunPhase
  items: SourceItem[]
  meta: { title?: string; folder?: string }
  fetched: number
  total: number
  cursor: string
  error: { code: string; message: string } | null
  complete: boolean
  savedAt: string
}

export interface StartOptions {
  refresh?: boolean
  resume?: { cursor: string } | null
  /** 续跑时先把已取的条目接回来，避免新条目从「第 1 条」重新长出来 */
  seedItems?: SourceItem[]
}

let current: SourceRunState | null = null
let controller: AbortController | null = null
let seenUrls = new Set<string>()
let notifyTimer: ReturnType<typeof setTimeout> | null = null
const listeners = new Set<() => void>()

export function getSourceRun(): SourceRunState | null {
  return current
}

export function subscribeSourceRun(fn: () => void): () => void {
  listeners.add(fn)
  return () => { listeners.delete(fn) }
}

function notifyNow(): void {
  if (notifyTimer) { clearTimeout(notifyTimer); notifyTimer = null }
  for (const fn of listeners) fn()
}

/** 每条 item 都通知一次会让 822 行的列表重渲染 822 次；按 120ms 合并。 */
function scheduleNotify(): void {
  if (notifyTimer) return
  notifyTimer = setTimeout(() => { notifyTimer = null; notifyNow() }, 120)
}

function set(next: SourceRunState, immediate = false): void {
  current = next
  if (immediate) notifyNow()
  else scheduleNotify()
}

export function runKey(source: string, input: string): string {
  return `${source}::${input}`
}

/** 开始（或续跑）一次抓取。同一来源同一输入正在跑时复用，不重开。 */
export function startSourceRun(source: string, input: string, opts: StartOptions = {}): void {
  const key = runKey(source, input)
  if (current?.key === key && current.phase === 'running') return

  controller?.abort()
  const ctrl = new AbortController()
  controller = ctrl
  seenUrls = new Set((opts.seedItems || []).map(it => it.url))
  set({
    key, source, input, phase: 'running',
    items: opts.seedItems ? [...opts.seedItems] : [],
    meta: {}, fetched: opts.seedItems?.length ?? 0, total: 0,
    cursor: opts.resume?.cursor || '', error: null, complete: false,
    savedAt: new Date().toISOString(),
  }, true)

  const patch = (p: Partial<SourceRunState>, immediate = false) => {
    if (!current || current.key !== key) return
    set({ ...current, ...p }, immediate)
  }

  void streamSourceList(
    source,
    { input, resume: opts.resume ?? null, refresh: opts.refresh ?? false },
    evt => {
      if (evt.type === 'meta') {
        patch({
          meta: {
            title: evt.title || current?.meta.title,
            folder: evt.folder || current?.meta.folder,
          },
        })
      } else if (evt.type === 'item') {
        const url = evt.url || ''
        if (!url || seenUrls.has(url)) return
        seenUrls.add(url)
        const item: SourceItem = { url, title: evt.title || url, extra: evt.extra, imported: evt.imported }
        patch({
          items: [...(current?.items || []), item],
          fetched: Math.max(current?.fetched || 0, (current?.items.length || 0) + 1),
        })
      } else if (evt.type === 'progress') {
        patch({
          fetched: typeof evt.fetched === 'number' ? evt.fetched : current?.fetched || 0,
          total: typeof evt.total === 'number' ? evt.total : current?.total || 0,
          cursor: evt.cursor || current?.cursor || '',
        })
      } else if (evt.type === 'error') {
        patch({
          phase: 'error',
          error: { code: evt.code || 'failed', message: evt.message || '抓取失败' },
        }, true)
      } else if (evt.type === 'done') {
        patch({ phase: 'done', complete: true }, true)
      }
    },
    ctrl.signal,
  ).then(() => {
    // 流干净结束但没收到 done：按完成处理（服务端 done 事件丢失时不要让界面永远转圈）
    if (current?.key === key && current.phase === 'running') {
      patch({ phase: 'done', complete: true }, true)
    }
  }).catch(err => {
    if (!current || current.key !== key) return
    if (ctrl.signal.aborted) patch({ phase: 'stopped' }, true)
    else patch({ phase: 'error', error: { code: 'failed', message: (err as Error).message || '抓取失败' } }, true)
  }).finally(() => {
    if (controller === ctrl) controller = null
  })
}

/** 用户点「停止」：中断当前流；后端在 finally 里把已取到的部分落盘。 */
export function stopSourceRun(): void {
  controller?.abort()
  if (current?.phase === 'running') set({ ...current, phase: 'stopped' }, true)
}

export function clearSourceRun(): void {
  controller?.abort()
  controller = null
  current = null
  notifyNow()
}

/** 组件读口 —— 关掉对话框再打开，读到的仍是同一次抓取。 */
export function useSourceRun(): SourceRunState | null {
  return useSyncExternalStore(subscribeSourceRun, getSourceRun, getSourceRun)
}
