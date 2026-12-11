
import { useEffect, useState } from 'react'
import { apiFetch, BASE, getErrorMessage } from '../../api/core'
import { downloadBlob, sanitizeExportName } from '../../lib/download'

interface QuoteSet {
  frameSize?: [number, number] | null
  hasLocalFrame: boolean
  quotes: { index: number; time: number; endTime: number; text: string }[]
}

const timeLabel = (seconds: number) => `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${(seconds % 60).toFixed(1).padStart(4, '0')}`

export function FrameQuoteCard({ id, title }: { id: string; title: string }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="mb-4 rounded-lg border border-border-light" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-foreground">原片字幕截取</summary>
      {open && <QuoteEditor id={id} title={title} />}
    </details>
  )
}

function QuoteEditor({ id, title }: { id: string; title: string }) {
  const base = `${BASE}/transcripts/${id}/frame-subtitle/quotes`
  const [data, setData] = useState<QuoteSet | null>(null)
  const [start, setStart] = useState(0)
  const [end, setEnd] = useState(0)
  const [left, setLeft] = useState(0)
  const [right, setRight] = useState(0)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState<{ blob: Blob; url: string } | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    apiFetch(base, { signal: controller.signal }).then(response => response.json())
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch(err => { if (!controller.signal.aborted) setError(getErrorMessage(err)) })
    return () => controller.abort()
  }, [base])

  useEffect(() => {
    if (!data?.quotes.length) return
    setPreview(null)
    setError('')
    const controller = new AbortController()
    let loadedUrl: string | undefined
    const timer = setTimeout(() => {
      const query = new URLSearchParams({ end: String(end), left: String(left), right: String(right) })
      apiFetch(`${base}/${start}/montage?${query}`, { signal: controller.signal })
        .then(response => response.blob())
        .then(blob => {
          if (controller.signal.aborted) return
          loadedUrl = URL.createObjectURL(blob)
          setPreview({ blob, url: loadedUrl })
        }).catch(err => { if (!controller.signal.aborted) setError(getErrorMessage(err)) })
    }, 180)
    return () => {
      clearTimeout(timer)
      controller.abort()
      if (loadedUrl) URL.revokeObjectURL(loadedUrl)
    }
  }, [base, data, start, end, left, right])

  const download = () => {
    if (!preview) return
    const range = start === end ? `${start + 1}` : `${start + 1}-${end + 1}`
    const result = downloadBlob(preview.blob, `${sanitizeExportName(title)}-原片字幕截取-${range}.png`)
    if (!result.ok) setError(result.error || '下载失败')
  }

  if (!data) return <p role={error ? 'alert' : 'status'} className="px-3 pb-3 text-sm text-muted">{error || '正在读取字幕…'}</p>
  if (!data.quotes.length) return <p className="px-3 pb-3 text-sm text-muted">没有可用字幕。</p>

  return (
    <div className="space-y-3 px-3 pb-3 text-sm">
      <label className="block">
        <span className="mb-1 block">开始节点</span>
        <select value={start} className="w-full rounded border border-border-light bg-surface p-1.5"
          onChange={event => {
            setPreview(null)
            const value = Number(event.target.value)
            setStart(value)
            setEnd(current => Math.max(current, value))
            setLeft(0)
            setRight(0)
          }}>
          {data.quotes.map(quote => (
            <option key={quote.index} value={quote.index}>{timeLabel(quote.time)} · {quote.text}</option>
          ))}
        </select>
      </label>
      <label className="block">
        <span className="mb-1 block">结束节点</span>
        <select value={end} className="w-full rounded border border-border-light bg-surface p-1.5"
          onChange={event => { setPreview(null); setEnd(Number(event.target.value)) }}>
          {data.quotes.map(quote => (
            <option key={quote.index} value={quote.index} disabled={quote.index < start}>
              {timeLabel(quote.endTime ?? quote.time)} · {quote.text}
            </option>
          ))}
        </select>
      </label>
      <div className="rounded border border-border-light bg-surface p-2">
        <p className="text-xs text-muted">截取范围 {timeLabel(data.quotes[start].time)} — {timeLabel(data.quotes[end].endTime ?? data.quotes[end].time)}，包含首尾共 {end - start + 1} 条字幕。</p>
        <p aria-label="选中字幕全文" className="mt-1 whitespace-pre-wrap">{data.quotes.slice(start, end + 1).map(quote => quote.text).join('\n')}</p>
      </div>
      <p className="text-xs text-muted">按字幕节点选择需要截取的字幕；上方保留首句对应的完整原帧，下方只拼接后续字幕条。左右裁剪应用于追加的字幕条。</p>
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        <label className="flex items-center gap-2">左侧裁剪 {left}%
          <input aria-label="左侧裁剪" className="min-w-0 accent-accent" type="range" disabled={data.hasLocalFrame && start === end} min={0} max={45} value={left}
            onChange={event => setLeft(Number(event.target.value))} />
        </label>
        <label className="flex items-center gap-2">右侧裁剪 {right}%
          <input aria-label="右侧裁剪" className="min-w-0 accent-accent" type="range" disabled={data.hasLocalFrame && start === end} min={0} max={45} value={right}
            onChange={event => setRight(Number(event.target.value))} />
        </label>
      </div>
      {error && <p role="alert" className="text-warning">{error}</p>}
      {preview && <img src={preview.url} alt="原片字幕截取预览" className="max-h-80 max-w-full rounded bg-elevated" />}
      {!preview && !error && <p role="status" className="text-muted">正在加载预览…</p>}
      {!data.hasLocalFrame && <p className="text-xs text-muted">原片不在本机，当前仅展示保存的字幕条。</p>}
      <button type="button" disabled={!preview} onClick={download}
        className="rounded-md bg-accent/10 px-3 py-1.5 text-accent disabled:opacity-50">
        导出 PNG
      </button>
    </div>
  )
}
