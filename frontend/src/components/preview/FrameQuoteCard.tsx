
import { useEffect, useRef, useState } from 'react'
import { apiFetch, BASE, getErrorMessage } from '../../api/core'
import { downloadBlob, sanitizeExportName } from '../../lib/download'

interface QuoteSet {
  frameSize?: [number, number] | null
  hasLocalFrame: boolean
  quotes: { index: number; time: number; text: string }[]
}

export function FrameQuoteCard({ id, title }: { id: string; title: string }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="mb-4 rounded-lg border border-border-light" onToggle={event => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer px-3 py-2 text-sm font-medium text-foreground">制作金句卡</summary>
      {open && <QuoteEditor id={id} title={title} />}
    </details>
  )
}

function QuoteEditor({ id, title }: { id: string; title: string }) {
  const base = `${BASE}/transcripts/${id}/frame-subtitle/quotes`
  const [data, setData] = useState<QuoteSet | null>(null)
  const [selected, setSelected] = useState(0)
  const [left, setLeft] = useState(0)
  const [right, setRight] = useState(0)
  const [error, setError] = useState('')
  const [images, setImages] = useState<{ band: ImageBitmap; frame?: ImageBitmap } | null>(null)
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
    let loaded: { band: ImageBitmap; frame?: ImageBitmap } | undefined
    const load = async (kind: 'band' | 'frame') => {
      const response = await apiFetch(`${base}/${selected}/${kind}`, { signal })
      return createImageBitmap(await response.blob())
    }
    void load('band').then(async band => {
      const frame = data.hasLocalFrame && !signal.aborted ? await load('frame').catch(() => undefined) : undefined
      if (signal.aborted) { band.close(); frame?.close(); return }
      loaded = { band, frame }
      setImages(loaded)
    }).catch(err => { if (!signal.aborted) setError(getErrorMessage(err)) })
    return () => {
      controller.abort()
      loaded?.band.close()
      loaded?.frame?.close()
    }
  }, [base, data, selected])

  useEffect(() => {
    const el = canvas.current
    if (!images || !el) return
    const { band, frame } = images
    const [sourceW, sourceH] = data?.frameSize ?? (frame ? [frame.width, frame.height] : [16, 9])
    const scale = 1080 / Math.max(sourceW, sourceH)
    el.width = Math.round(sourceW * scale)
    el.height = Math.round(sourceH * scale)
    const ctx = el.getContext('2d')
    if (!ctx) return
    const { width, height } = el
    const padding = Math.round(width * 0.045)
    ctx.fillStyle = getComputedStyle(el).backgroundColor
    ctx.fillRect(0, 0, width, height)
    if (frame) {
      const mainH = height * 0.76
      const fit = Math.min(width / frame.width, mainH / frame.height)
      const w = frame.width * fit
      const h = frame.height * fit
      ctx.drawImage(frame, (width - w) / 2, (mainH - h) / 2, w, h)
    }
    const x = Math.round(band.width * left / 100)
    const cropped = Math.max(1, band.width - x - Math.round(band.width * right / 100))
    const fit = Math.min((width - padding * 2) / cropped, height * 0.18 / band.height)
    const w = cropped * fit
    const h = band.height * fit
    ctx.drawImage(band, x, 0, cropped, band.height, (width - w) / 2,
      frame ? height - h - padding : (height - h) / 2, w, h)
  }, [data, images, left, right])

  const download = () => {
    canvas.current?.toBlob(blob => {
      if (!blob) { setError('无法导出金句卡'); return }
      const result = downloadBlob(blob, `${sanitizeExportName(title)}-金句卡-${selected + 1}.png`)
      if (!result.ok) setError(result.error || '下载失败')
    })
  }

  if (!data) return <p role={error ? 'alert' : 'status'} className="px-3 pb-3 text-sm text-muted">{error || '正在读取字幕…'}</p>
  if (!data.quotes.length) return <p className="px-3 pb-3 text-sm text-muted">没有可用字幕。</p>

  return (
    <div className="space-y-3 px-3 pb-3 text-sm">
      <label className="block">
        <span className="mb-1 block">选择字幕</span>
        <select value={selected} className="w-full rounded border border-border-light bg-surface p-1.5"
          onChange={event => {
            setImages(null)
            setSelected(Number(event.target.value))
            setLeft(0)
            setRight(0)
          }}>
          {data.quotes.map(quote => (
            <option key={quote.index} value={quote.index}>{Math.round(quote.time)} 秒 · {quote.text}</option>
          ))}
        </select>
      </label>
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
      {images && <canvas ref={canvas} aria-label="金句卡预览" className="max-h-80 max-w-full rounded bg-elevated" />}
      {!images && !error && <p role="status" className="text-muted">正在加载预览…</p>}
      {images && !images.frame && <p className="text-xs text-muted">这张卡使用保存的字幕图。</p>}
      <button type="button" disabled={!images} onClick={download}
        className="rounded-md bg-accent/10 px-3 py-1.5 text-accent disabled:opacity-50">
        导出 PNG
      </button>
    </div>
  )
}
