/**
 * 生成在后台跑完时，产物位仍要补记。
 *
 * 判据：用户在等待期间切到别的文档，`onDone` 里对 **capturedId** 调用的
 * `markArtifact` 必须照常执行。漏掉它的表现是「生成成功 → 切走 → 切回来」
 * 笔记显示成「尚未生成」（`modes` 缺项，PreviewArea 一个产物请求都不发），
 * 重新打开应用拉一次列表才恢复。
 *
 * 这条与 `useBatchGenerate.ts::refreshArtifacts` 是同一条分工：产物位无条件记，
 * 预览赋值只在 `currentDocId` 就是这篇时做。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'

const streamGenerateMock = vi.fn()

vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client')>()
  return {
    ...actual,
    streamGenerate: (...args: unknown[]) => streamGenerateMock(...args),
    listEnabledModels: vi.fn().mockResolvedValue([]),
    listProviders: vi.fn().mockResolvedValue([]),
    getMarkdown: vi.fn().mockResolvedValue(null),
    getTranscript: vi.fn().mockResolvedValue(null),
  }
})

import { getMarkdown } from '../api/client'
import { useStore } from '../store'
import { GenPanel } from '../components/gen-panel/GenPanel'

const DOC = {
  id: 'd1', title: '测试文档', sourceType: 'webpage', sourceFileName: '', sourceUrl: '',
  coverUrl: '', engine: '', language: '', contentHash: '', tags: [], createdAt: '2026-01-01T00:00:00Z',
  // 列表端点总会带 modes（数组）；`undefined` 是「未知」，markArtifact 会刻意不动它。
  modes: [] as string[],
}

beforeEach(() => {
  streamGenerateMock.mockReset()
  localStorage.clear()
  useStore.setState({
    currentDocId: 'd1',
    docs: [DOC, { ...DOC, id: 'd2', title: '另一篇' }] as never,
    currentRawText: '正文内容',
    processingTasks: {},
    dirtyEditingDocId: null,
  })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('后台生成完成后的产物位', () => {
  it('用户切走后完成的生成，仍给原文档补记 modes', async () => {
    let cb: { onDone: (r: unknown) => void } | null = null
    streamGenerateMock.mockImplementationOnce((_id: string, _opts: unknown, callbacks: typeof cb) => {
      cb = callbacks
    })

    render(<GenPanel />)
    fireEvent.click(screen.getByRole('button', { name: '生成' }))
    expect(streamGenerateMock).toHaveBeenCalledTimes(1)

    // 生成还没回来，用户切到另一篇去看别的
    useStore.setState({ currentDocId: 'd2' })
    // 产物已经在盘上 —— 服务端读得到
    vi.mocked(getMarkdown).mockResolvedValue({
      content: '# 笔记', versions: [], mode: 'notes',
    } as never)

    cb!.onDone({})

    await waitFor(() => {
      expect(useStore.getState().docs.find(d => d.id === 'd1')?.modes).toContain('notes')
    })
    // 切走的那篇不该被塞进预览区
    expect(useStore.getState().currentDocId).toBe('d2')
  })
})
