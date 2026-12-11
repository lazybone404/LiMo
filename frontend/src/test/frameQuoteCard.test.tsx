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

function setupPreview() {
  const create = vi.fn((_blob: Blob) => 'blob:preview')
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = create
    static revokeObjectURL = vi.fn()
  })
  const png = new Blob(['preview'], {type: 'image/png'})
  vi.mocked(apiFetch).mockImplementation(async url => {
    if (String(url).includes('/montage?')) return new Response(png)
    return new Response(JSON.stringify({hasLocalFrame: false, quotes: [0,1,2].map(index => ({
      index, time: 1 + index * 3, endTime: 3 + index * 3, text: `第${index + 1}句`,
    }))}))
  })
  const {container} = render(<FrameQuoteCard id="tr_test" title="样片" />)
  const card = container.querySelector('details')!
  card.open = true
  fireEvent(card, new Event('toggle'))
  return create
}

it('使用共享拼图预览，裁剪后直接导出同一 PNG', async () => {
  const create = setupPreview()
  await screen.findByRole('img', {name: '原片字幕截取预览'})
  fireEvent.change(screen.getByRole('slider', {name: '左侧裁剪'}), {target: {value: '25'}})
  await waitFor(() => expect(apiFetch).toHaveBeenLastCalledWith(expect.stringContaining('/0/montage?end=0&left=25&right=0'), expect.anything()))
  await screen.findByRole('img', {name: '原片字幕截取预览'})
  fireEvent.click(screen.getByRole('button', {name: '导出 PNG'}))
  expect(downloadBlob).toHaveBeenCalledWith(create.mock.calls.at(-1)?.[0], '样片-原片字幕截取-1.png')
})

it('开始结束节点决定连续范围和导出文件名', async () => {
  setupPreview()
  await screen.findByRole('img', {name: '原片字幕截取预览'})
  fireEvent.change(screen.getByRole('combobox', {name: '结束节点'}), {target: {value: '2'}})
  await waitFor(() => expect(apiFetch).toHaveBeenLastCalledWith(expect.stringContaining('/0/montage?end=2'), expect.anything()))
  await screen.findByRole('img', {name: '原片字幕截取预览'})
  expect(screen.getByLabelText('选中字幕全文').textContent).toBe('第1句\n第2句\n第3句')
  expect(screen.getByText(/00:01.0 — 00:09.0/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', {name: '导出 PNG'}))
  expect(downloadBlob).toHaveBeenCalledWith(expect.any(Blob), '样片-原片字幕截取-1-3.png')
})

it('开始节点越过结束时同步结束并禁止反向范围', async () => {
  setupPreview()
  await screen.findByRole('img', {name: '原片字幕截取预览'})
  fireEvent.change(screen.getByRole('combobox', {name: '开始节点'}), {target: {value: '2'}})
  const end = screen.getByRole('combobox', {name: '结束节点'})
  expect(end).toHaveValue('2')
  expect(end.querySelector('option[value="0"]')).toBeDisabled()
  expect(end.querySelector('option[value="1"]')).toBeDisabled()
  expect(screen.getByLabelText('选中字幕全文').textContent).toBe('第3句')
  await screen.findByRole('img', {name: '原片字幕截取预览'})
})
