
import { useEffect, useRef, useState } from 'react'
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
  const [images, setImages] = useState<{ bands: ImageBitmap[]; frame?: ImageBitmap } | null>(null)
  const canvas = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    apiFetch(base, { signal: controller.signal }).then(response => response.json())
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch(err => { if (!controller.signal.aborted) setError(getErrorMessage(err)) })
    return () => controller.abort()
  }, [base])

  useEffect(() => {
    if (!data?.quotes.length) return
    setImages(null)
    setError('')
    const controller = new AbortController()
    const signal = controller.signal
    const loaded: { bands: ImageBitmap[]; frame?: ImageBitmap } = { bands: [] }
    const load = async (index: number, kind: 'band' | 'frame') => {
      const response = await apiFetch(`${base}/${index}/${kind}`, { signal })
      const image = await createImageBitmap(await response.blob())
      if (signal.aborted) { image.close(); return undefined }
      return image
    }
    void (async () => {
      for (const quote of data.quotes.filter(quote => quote.index >= start && quote.index <= end)) {
        const band = await load(quote.index, 'band')
        if (!band) return
        loaded.bands.push(band)
      }
      loaded.frame = data.hasLocalFrame && !signal.aborted ? await load(start, 'frame').catch(() => undefined) : undefined
      if (signal.aborted) return
      setImages(loaded)
    })().catch(err => {
      loaded.bands.forEach(band => band.close())
      loaded.frame?.close()
      if (!signal.aborted) setError(getErrorMessage(err))
    })
    return () => {
      controller.abort()
      loaded.bands.forEach(band => band.close())
      loaded.frame?.close()
    }
  }, [base, data, start, end])

  useEffect(() => {
    const el = canvas.current
    if (!images || !el) return
    const { bands, frame } = images
    const [sourceW, sourceH] = data?.frameSize ?? (frame ? [frame.width, frame.height] : [16, 9])
    const scale = 1080 / Math.max(sourceW, sourceH)
    el.width = Math.round(sourceW * scale)
    const baseHeight = Math.round(sourceH * scale)
    const padding = Math.round(el.width * 0.045)
    const gap = Math.max(8, Math.round(el.width * 0.012))
    const tiles = bands.map(band => {
      const x = Math.round(band.width * left / 100)
      const cropped = Math.max(1, band.width - x - Math.round(band.width * right / 100))
      const fit = Math.min((el.width - padding * 2) / cropped, baseHeight * 0.18 / band.height)
      return { band, x, cropped, width: cropped * fit, height: band.height * fit }
    })
    const bandsHeight = tiles.reduce((sum, tile) => sum + tile.height, 0) + gap * (tiles.length - 1)
    const mainH = frame ? baseHeight * 0.76 : 0
    el.height = Math.ceil(Math.max(baseHeight, mainH + bandsHeight + padding * 2))
    const ctx = el.getContext('2d')
    if (!ctx) return
    const { width, height } = el
    ctx.fillStyle = getComputedStyle(el).backgroundColor
    ctx.fillRect(0, 0, width, height)
    if (frame) {
      const fit = Math.min(width / frame.width, mainH / frame.height)
      const w = frame.width * fit
      const h = frame.height * fit
      ctx.drawImage(frame, (width - w) / 2, (mainH - h) / 2, w, h)
    }
    let y = frame ? height - bandsHeight - padding : (height - bandsHeight) / 2
    for (const tile of tiles) {
      ctx.drawImage(tile.band, tile.x, 0, tile.cropped, tile.band.height,
        (width - tile.width) / 2, y, tile.width, tile.height)
      y += tile.height + gap
    }
  }, [data, images, left, right])

  const download = () => {
    canvas.current?.toBlob(blob => {
      if (!blob) { setError('无法导出原片字幕截取'); return }
      const range = start === end ? `${start + 1}` : `${start + 1}-${end + 1}`
      const result = downloadBlob(blob, `${sanitizeExportName(title)}-原片字幕截取-${range}.png`)
      if (!result.ok) setError(result.error || '下载失败')
    })
  }

  if (!data) return <p role={error ? 'alert' : 'status'} className="px-3 pb-3 text-sm text-muted">{error || '正在读取字幕…'}</p>
  if (!data.quotes.length) return <p className="px-3 pb-3 text-sm text-muted">没有可用字幕。</p>

  return (
    <div className="space-y-3 px-3 pb-3 text-sm">
      <label className="block">
        <span className="mb-1 block">开始节点</span>
        <select value={start} className="w-full rounded border border-border-light bg-surface p-1.5"
          onChange={event => {
            setImages(null)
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
          onChange={event => { setImages(null); setEnd(Number(event.target.value)) }}>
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
      <p className="text-xs text-muted">按字幕节点选择需要截取的字幕；导出时将范围内的字幕图按顺序拼合。左右裁剪应用于全部选中字幕图。</p>
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        <label className="flex items-center gap-2">左侧裁剪 {left}%
          <input aria-label="左侧裁剪" className="min-w-0 accent-accent" type="range" min={0} max={45} value={left}
            onChange={event => setLeft(Number(event.target.value))} />
        </label>
        <label className="flex items-center gap-2">右侧裁剪 {right}%
          <input aria-label="右侧裁剪" className="min-w-0 accent-accent" type="range" min={0} max={45} value={right}
            onChange={event => setRight(Number(event.target.value))} />
        </label>
      </div>
      {error && <p role="alert" className="text-warning">{error}</p>}
      {images && <canvas ref={canvas} aria-label="原片字幕截取预览" className="max-h-80 max-w-full rounded bg-elevated" />}
      {!images && !error && <p role="status" className="text-muted">正在加载预览…</p>}
      {images && !images.frame && <p className="text-xs text-muted">这张卡使用保存的字幕图。</p>}
      <button type="button" disabled={!images} onClick={download}
        className="rounded-md bg-accent/10 px-3 py-1.5 text-accent disabled:opacity-50">
        导出 PNG
      </button>
    </div>
  )
}
