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
    quotes: [{ index: 0, time: 1, endTime: 3, text: '这是金句' }],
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
  await screen.findByLabelText('原片字幕截取预览')
  fireEvent.change(screen.getByRole('slider', { name: '左侧裁剪' }), { target: { value: '25' } })
  await waitFor(() => expect(drawImage.mock.lastCall?.slice(0, 5)).toEqual([band, 100, 0, 300, 30]))
  fireEvent.click(screen.getByRole('button', { name: '导出 PNG' }))
  expect(downloadBlob).toHaveBeenCalledWith(png, '样片-原片字幕截取-1.png')
})

it('选择开始和结束节点，拼合首尾之间的全部字幕并导出范围', async () => {
  const bands = [0, 1, 2].map(index => ({ width: 400, height: 30, index, close: vi.fn() }))
  vi.stubGlobal('createImageBitmap', vi.fn(async (blob: Blob) => bands[Number(await blob.text())]))
  vi.mocked(apiFetch).mockImplementation(async url => {
    const match = String(url).match(/\/(\d+)\/band$/)
    if (match) return new Response(match[1])
    return new Response(JSON.stringify({ frameSize: [400, 225], hasLocalFrame: false,
      quotes: bands.map((_, index) => ({index, time: 1 + index * 3, endTime: 3 + index * 3, text: `金句第${index + 1}句`})) }))
  })
  const drawImage = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    fillRect: vi.fn(), drawImage,
  } as unknown as CanvasRenderingContext2D)
  const png = new Blob([], { type: 'image/png' })
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(callback => callback(png))
  const { container } = render(<FrameQuoteCard id="tr_test" title="样片" />)
  const card = container.querySelector('details')!
  card.open = true
  fireEvent(card, new Event('toggle'))
  await screen.findByLabelText('原片字幕截取预览')
  fireEvent.change(screen.getByRole('combobox', {name: '结束节点'}), {target: {value: '2'}})
  await waitFor(() => expect(drawImage.mock.calls.slice(-3).map(call => call[0])).toEqual(bands))
  expect(screen.getByLabelText('选中字幕全文').textContent).toBe('金句第1句\n金句第2句\n金句第3句')
  expect(screen.getByText(/00:01.0 — 00:09.0/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', {name: '导出 PNG'}))
  expect(downloadBlob).toHaveBeenCalledWith(png, '样片-原片字幕截取-1-3.png')
})

it('开始节点越过原结束节点时，结束节点跟随且禁止反向范围', async () => {
  vi.stubGlobal('createImageBitmap', vi.fn(async () => ({width: 400, height: 30, close: vi.fn()})))
  vi.mocked(apiFetch).mockImplementation(async url => new Response(String(url).endsWith('/band') ? '' : JSON.stringify({
    hasLocalFrame: false, quotes: [0, 1, 2].map(index => ({index, time: index * 3, endTime: index * 3 + 2, text: `第${index}句`})) })))
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    fillRect: vi.fn(), drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D)
  const { container } = render(<FrameQuoteCard id="tr_test" title="样片" />)
  const card = container.querySelector('details')!
  card.open = true
  fireEvent(card, new Event('toggle'))
  await screen.findByLabelText('原片字幕截取预览')
  fireEvent.change(screen.getByRole('combobox', {name: '开始节点'}), {target: {value: '2'}})
  expect(screen.getByRole('combobox', {name: '结束节点'})).toHaveValue('2')
  const end = screen.getByRole('combobox', {name: '结束节点'})
  expect(end.querySelector('option[value="0"]')).toBeDisabled()
  expect(end.querySelector('option[value="1"]')).toBeDisabled()
  expect(screen.getByLabelText('选中字幕全文').textContent).toBe('第2句')
  await screen.findByLabelText('原片字幕截取预览')
})
