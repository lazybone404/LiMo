/**
 * 清单对话框 —— 打开最近清单 / 全选 / 入库参数 / 切换筛选清空已选。
 *
 * 抓取本身由 runner 用例覆盖；这里 mock 掉 runner（返回 null）与 api 的清单读取，
 * 只钉「视图与选择集」这一层。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'
import { useStore } from '../store'
import type { SourceListDetail, SourceListSummary } from '../api/sources'

const listSavedMock = vi.fn()
const openSavedMock = vi.fn()
const deleteSavedMock = vi.fn()

vi.mock('../api/sources', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/sources')>()
  return {
    ...actual,
    listSavedLists: () => listSavedMock(),
    openSavedList: (id: string) => openSavedMock(id),
    deleteSavedList: (id: string) => deleteSavedMock(id),
  }
})

const runnerRef = vi.hoisted(() => ({ state: null as unknown }))
vi.mock('../lib/source-list-runner', () => ({
  useSourceRun: () => runnerRef.state,
  startSourceRun: vi.fn(),
  stopSourceRun: vi.fn(),
}))

const { SourceListDialog } = await import('../components/gen-panel/SourceListDialog')

const SUMMARY: SourceListSummary = {
  id: 'sid1', source: 'bili', input: '777', title: 'UP 名',
  folder: 'UP 名', count: 2, savedAt: '2026-12-04T08:00:00',
  complete: true, stale: false,
}

const DETAIL: SourceListDetail = {
  id: 'sid1', source: 'bili', input: '777',
  meta: { title: 'UP 名', folder: 'UP 名' },
  cursor: '2', savedAt: '2026-12-04T08:00:00', complete: true, stale: false,
  items: [
    { url: 'https://v/1', title: '视频一', extra: { duration: 120, published: '2026-11-01' } },
    { url: 'https://v/2', title: '视频二', imported: true, extra: { duration: 1800, published: '2026-10-01' } },
  ],
}

beforeEach(() => {
  runnerRef.state = null
  useStore.setState({
    capabilities: {
      sourcePlugins: [{
        name: 'bili', displayName: 'B站 UP 主', userDesc: '', inputHint: '空间链接或 UID',
        ready: true, precheckReason: '',
      }],
    } as never,
    docs: [],
  })
  listSavedMock.mockResolvedValue([SUMMARY])
  openSavedMock.mockResolvedValue(DETAIL)
  deleteSavedMock.mockResolvedValue(undefined)
})

afterEach(() => cleanup())

describe('SourceListDialog', () => {
  it('打开时只有**正在跑**的抓取才直奔列表；已结束的回到选来源', async () => {
    runnerRef.state = {
      key: 'bili::777', source: 'bili', input: '777', phase: 'done',
      items: [{ url: 'https://old/1', title: '旧抓取条目' }], meta: {},
      fetched: 1, total: 1, cursor: '1', error: null, complete: true, savedAt: '',
    }
    render(<SourceListDialog open onClose={() => {}} onImport={vi.fn()} />)
    // 选来源界面在（最近清单标题可见），而不是直接展示旧抓取的列表
    expect(await screen.findByText('最近获取的清单')).toBeTruthy()
    expect(screen.queryByText('旧抓取条目')).toBeNull()
    expect(document.querySelector('[data-source-input]')).toBeTruthy()
  })

  const openList = async (onImport = vi.fn()) => {
    const utils = render(<SourceListDialog open onClose={() => {}} onImport={onImport} />)
    const row = await screen.findByText('UP 名')
    fireEvent.click(row.closest('[data-recent-row]')!.querySelectorAll('button')[0])
    await screen.findByText('视频一')
    return { ...utils, onImport }
  }

  it('打开最近清单后展示条目，全选并带着文件夹 / 标签提交', async () => {
    const { onImport } = await openList()

    fireEvent.click(screen.getByText('全选当前 2 条'))
    expect(screen.getByText('导入 2 篇')).toBeTruthy()

    // 默认文件夹与标签来自 meta（抓回来的 UP 名）
    const folder = document.querySelector('[data-import-folder]') as HTMLInputElement
    const tags = document.querySelector('[data-import-tags]') as HTMLInputElement
    await waitFor(() => expect(folder.value).toBe('UP 名'))
    expect(tags.value).toBe('UP 名')

    fireEvent.click(screen.getByText('导入 2 篇'))
    expect(onImport).toHaveBeenCalledTimes(1)
    const [items, opts] = onImport.mock.calls[0]
    expect(items.map((it: { url: string }) => it.url)).toEqual(['https://v/1', 'https://v/2'])
    expect(opts).toEqual({ folder: 'UP 名', tags: ['UP 名'], moveExisting: false })
  })

  it('在输入框里拖选、松开落在遮罩上不会关闭对话框', () => {
    const onClose = vi.fn()
    render(<SourceListDialog open onClose={onClose} onImport={vi.fn()} />)
    const input = document.querySelector('[data-source-input]') as HTMLElement
    const overlay = document.querySelector('[data-source-list-dialog]')!.parentElement as HTMLElement

    fireEvent.mouseDown(input)          // 拖选从输入框开始
    fireEvent.click(overlay)            // mouseup 在遮罩上 → click 派发到遮罩
    expect(onClose).not.toHaveBeenCalled()

    fireEvent.mouseDown(overlay)        // 直接按在遮罩上才算关闭
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('列表页可以返回来源选择（不关闭对话框）', async () => {
    await openList()
    fireEvent.click(document.querySelector('[data-back-to-pick]') as HTMLElement)
    expect(document.querySelector('[data-source-input]')).toBeTruthy()
    expect(document.querySelector('[data-source-list-dialog]')).toBeTruthy()
  })

  it('切换筛选会清空已选（已选的永远是当前看得见的那批）', async () => {
    await openList()
    fireEvent.click(screen.getByText('全选当前 2 条'))
    expect(screen.getByText('导入 2 篇')).toBeTruthy()

    fireEvent.click(screen.getByText('未导入'))
    // 只剩 1 条可见，但已选必须归零 —— 不能把「已导入」那条一起导进去
    await waitFor(() => expect(screen.queryByText('导入 0 篇')).toBeTruthy())
    expect(screen.queryByText('导入 2 篇')).toBeNull()
  })
})
