/**
 * 单条 URL 导入的 Promise 包装 —— 批量链接导入与清单导入**共用**。
 *
 * `ingestURL` 是回调式接口，且用户取消时**两个回调都不调**（`ingestStream` 在
 * AbortError 分支直接 return）。只等 `onDone` / `onError` 会让 Promise 永远不落地，
 * 串行循环卡在第一项。故取消必须由 `signal` 的 abort 事件独立结算。
 */
import { ingestURL, type ProbeOnlyOptions } from '../api/ingest'

export type IngestOneOutcome =
  | { type: 'done'; doc: any }
  | { type: 'error'; message: string }
  | { type: 'aborted' }

export function ingestOneUrl(
  url: string,
  probeOpts: ProbeOnlyOptions,
  signal: AbortSignal,
  onProgress?: (text: string) => void,
): Promise<IngestOneOutcome> {
  return new Promise(resolve => {
    let settled = false
    const settle = (outcome: IngestOneOutcome) => {
      if (settled) return
      settled = true
      resolve(outcome)
    }
    signal.addEventListener('abort', () => settle({ type: 'aborted' }))

    ingestURL(
      url,
      ev => {
        const text = ev.message || ev.phase || ''
        if (text) onProgress?.(text)
      },
      doc => settle({ type: 'done', doc }),
      err => {
        // 取消途中 fallbackJson 的 catch 会把 AbortError 报成「网络错误」——
        // 那不是用户的失败，按取消处理。
        if (signal.aborted) settle({ type: 'aborted' })
        else settle({ type: 'error', message: err })
      },
      signal,
      probeOpts,
    )
  })
}
