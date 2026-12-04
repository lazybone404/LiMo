/**
 * 清单来源 —— 插件列表、抓取 SSE、最近清单。
 *
 * 抓取是 SSE（后端把插件的 NDJSON 逐行转过来），与 ingest 同用 `parseSSEStream`；
 * 不走 `apiFetch` 的 JSON 回退，因为流一旦开始就没有「普通响应」这个形态。
 */
import { apiFetch, BASE, type SourcePluginInfo } from './core'
import { parseSSEStream } from './sse'

export type { SourcePluginInfo }

export interface SourceItem {
  url: string
  title: string
  extra?: {
    /** 秒；插件负责把 `"12:34"` 这类平台格式换算好 */
    duration?: number
    /** YYYY-MM-DD */
    published?: string
    collection?: string
    /** 封面（平台 CDN URL；前端以 no-referrer 加载） */
    cover?: string
  }
  /** 后端按 `store.find_by_url` 实时补的，不落盘 */
  imported?: boolean
}

export interface SourceListSummary {
  id: string
  source: string
  input: string
  title: string
  folder: string
  count: number
  savedAt: string
  complete: boolean
  /** 超过 24h 未刷新 —— 只提示，不阻止打开 */
  stale: boolean
}

export interface SourceListDetail {
  id: string
  source: string
  input: string
  meta: { title?: string; folder?: string }
  cursor: string
  savedAt: string
  complete: boolean
  stale: boolean
  items: SourceItem[]
}

export interface SourceStreamEvent {
  type: 'meta' | 'item' | 'progress' | 'error' | 'done'
  title?: string
  folder?: string
  url?: string
  extra?: SourceItem['extra']
  imported?: boolean
  fetched?: number
  total?: number
  cursor?: string
  code?: string
  message?: string
  cached?: boolean
}

/** 已加载的来源插件（与 capabilities 同一份数据） */
export async function listSources(): Promise<SourcePluginInfo[]> {
  const r = await apiFetch(`${BASE}/sources`)
  const data = await r.json() as { sources: SourcePluginInfo[] }
  return data.sources || []
}

export async function listSavedLists(): Promise<SourceListSummary[]> {
  const r = await apiFetch(`${BASE}/sources/lists`)
  const data = await r.json() as { lists: SourceListSummary[] }
  return data.lists || []
}

export async function openSavedList(id: string): Promise<SourceListDetail> {
  const r = await apiFetch(`${BASE}/sources/lists/${encodeURIComponent(id)}`)
  return r.json() as Promise<SourceListDetail>
}

export async function deleteSavedList(id: string): Promise<void> {
  await apiFetch(`${BASE}/sources/lists/${encodeURIComponent(id)}`, { method: 'DELETE' })
}

export interface StreamListOptions {
  input: string
  limit?: number
  resume?: { cursor: string } | null
  refresh?: boolean
}

export async function streamSourceList(
  source: string,
  opts: StreamListOptions,
  onEvent: (evt: SourceStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const r = await apiFetch(`${BASE}/sources/${encodeURIComponent(source)}/list`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      input: opts.input,
      limit: opts.limit ?? 0,
      resume: opts.resume ?? null,
      refresh: opts.refresh ?? false,
    }),
    signal,
  })
  const reader = r.body?.getReader()
  if (!reader) throw new Error('无法读取清单流')
  await parseSSEStream(reader, onEvent)
}


export interface QuickImportRow {
  status: string
  id: string
  title: string
  message?: string
  sourceType?: string
  transcribeState?: string
}

export interface QuickImportResponse {
  results: QuickImportRow[]
  done: number
  duplicate: number
  failed: number
}

/**
 * 快速入库：只带清单里的 url/title/duration，后端跳过 yt-dlp 探测与封面下载，
 * 直接建「待转录」占位文档。单条耗时从 2–5 秒降到毫秒级。
 */
export async function importSourceItems(
  items: SourceItem[], signal?: AbortSignal,
): Promise<QuickImportResponse> {
  const r = await apiFetch(`${BASE}/sources/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      items: items.map(it => ({
        url: it.url,
        title: it.title || '',
        duration: it.extra?.duration || 0,
        cover: it.extra?.cover || '',
      })),
    }),
    signal,
  })
  return r.json() as Promise<QuickImportResponse>
}
