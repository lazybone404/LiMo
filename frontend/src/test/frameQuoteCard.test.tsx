import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { FrameQuoteCard } from '../components/preview/FrameQuoteCard'
import { apiFetch } from '../api/core'
import { downloadBlob } from '../lib/download'

vi.mock('../api/core', async importOriginal => ({
  ...await importOriginal<typeof import('../api/core')>(),
  apiFetch: vi.fn(),
}))
vi.mock('../lib/download', async importOriginal => ({
  ...await importOriginal<typeof import('../lib/download')>(),
  downloadBlob: vi.fn(() => ({ ok: true })),
}))

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('选择字幕图，调整裁剪并导出预览的 PNG', async () => {
  const band = { width: 400, height: 30, close: vi.fn() }
  const png = new Blob([], { type: 'image/png' })
  vi.stubGlobal('createImageBitmap', vi.fn(async () => band))
  vi.mocked(apiFetch).mockResolvedValueOnce(new Response(JSON.stringify({
    frameSize: [400, 225], hasLocalFrame: false,
    quotes: [{ index: 0, time: 1, text: '这是金句' }],
  }))).mockResolvedValueOnce(new Response(png))
  const drawImage = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    fillRect: vi.fn(), drawImage,
  } as unknown as CanvasRenderingContext2D)
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(callback => callback(png))

  const { container } = render(<FrameQuoteCard id="tr_test" title="样片" />)
  const card = container.querySelector('details')!
  card.open = true
  fireEvent(card, new Event('toggle'))
  await screen.findByLabelText('金句卡预览')
  fireEvent.change(screen.getByRole('slider', { name: '左侧裁剪' }), { target: { value: '25' } })
  await waitFor(() => expect(drawImage.mock.lastCall?.slice(0, 5)).toEqual([band, 100, 0, 300, 30]))
  fireEvent.click(screen.getByRole('button', { name: '导出 PNG' }))
  expect(downloadBlob).toHaveBeenCalledWith(png, '样片-金句卡-1.png')
})
