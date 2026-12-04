/**
 * 清单抓取运行器 —— 事件合并 / 去重 / 取消语义。
 *
 * 运行器是模块级单例，每个用例前必须 clear；断言只读 `getSourceRun()`，
 * 不经过 React（组件那一层由 dialog 用例覆盖）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { waitFor } from '@testing-library/react'

const streamMock = vi.fn()
vi.mock('../api/sources', () => ({
  streamSourceList: (...args: unknown[]) => streamMock(...args),
}))

const { startSourceRun, stopSourceRun, clearSourceRun, getSourceRun } =
  await import('../lib/source-list-runner')

beforeEach(() => {
  clearSourceRun()
  streamMock.mockReset()
})

describe('source-list-runner', () => {
  it('合并 meta / item / progress，按 URL 去重，done 后进入完成态', async () => {
    streamMock.mockImplementation(async (
      _source: string, _opts: unknown,
      onEvent: (e: Record<string, unknown>) => void,
    ) => {
      onEvent({ type: 'meta', title: 'UP', folder: 'UP' })
      onEvent({ type: 'item', url: 'u1', title: 'A' })
      onEvent({ type: 'item', url: 'u1', title: 'A' })       // 重复，丢弃
      onEvent({ type: 'item', url: 'u2', title: 'B', imported: true })
      onEvent({ type: 'progress', fetched: 2, total: 3, cursor: '2' })
      onEvent({ type: 'done' })
    })

    startSourceRun('src', 'input')
    await waitFor(() => expect(getSourceRun()?.phase).toBe('done'))

    const s = getSourceRun()!
    expect(s.items.map(it => it.url)).toEqual(['u1', 'u2'])
    expect(s.items[1].imported).toBe(true)
    expect(s.meta).toEqual({ title: 'UP', folder: 'UP' })
    expect(s.fetched).toBe(2)
    expect(s.total).toBe(3)
    expect(s.cursor).toBe('2')
    expect(s.complete).toBe(true)
  })

  it('error 事件保留 code 并进入错误态', async () => {
    streamMock.mockImplementation(async (
      _s: string, _o: unknown, onEvent: (e: Record<string, unknown>) => void,
    ) => {
      onEvent({ type: 'error', code: 'auth_required', message: '需要登录' })
    })

    startSourceRun('src', 'input')
    await waitFor(() => expect(getSourceRun()?.phase).toBe('error'))
    expect(getSourceRun()?.error).toEqual({ code: 'auth_required', message: '需要登录' })
  })

  it('停止会 abort 当前请求，并落到 stopped（不是 error）', async () => {
    streamMock.mockImplementation((_s: string, _o: unknown,
      _cb: unknown, signal: AbortSignal) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    }))

    startSourceRun('src', 'input')
    expect(getSourceRun()?.phase).toBe('running')
    stopSourceRun()
    await waitFor(() => expect(getSourceRun()?.phase).toBe('stopped'))
  })

  it('续跑把 resume 与 seed items 传下去，并把种子条目接回状态', async () => {
    streamMock.mockImplementation(async () => undefined)
    startSourceRun('src', 'input', {
      resume: { cursor: '5' },
      seedItems: [{ url: 'old', title: '旧条目' }],
    })
    await waitFor(() => expect(getSourceRun()?.phase).toBe('done'))

    expect(streamMock).toHaveBeenCalledWith(
      'src',
      { input: 'input', resume: { cursor: '5' }, refresh: false },
      expect.any(Function),
      expect.any(AbortSignal),
    )
    expect(getSourceRun()?.items.map(it => it.url)).toEqual(['old'])
  })
})
