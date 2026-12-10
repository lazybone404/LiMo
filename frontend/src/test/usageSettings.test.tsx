import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { getChatUsage } from '../api/chat'
import { UsageSettings } from '../components/settings/UsageSettings'

vi.mock('../api/chat', () => ({ getChatUsage: vi.fn() }))

afterEach(() => vi.useRealTimers())

it('按时间范围绘制每日用量，缺失日期保留空位', async () => {
  vi.setSystemTime(new Date(2026, 11, 10, 12))
  const getUsage = vi.mocked(getChatUsage)
  const model = { provider: 'test', model: 'test-model', input: 120, output: 30, turns: 1, cost: null }
  getUsage.mockResolvedValue({
    models: [model],
    days: [{ date: '2026-12-10', input: 120, output: 30, turns: 1, cost: null, cached: 0, reasoning: 11 }],
  })
  render(<UsageSettings />)

  expect(await screen.findByRole('img', { name: /每日输入和输出 token/ })).toBeVisible()
  expect(screen.getByTitle('2026-12-10 · 输入 120 · 输出 30 token')).toBeInTheDocument()
  expect(screen.getByTitle('2026-12-09 · 无用量记录')).toBeInTheDocument()
  expect(screen.getByRole('columnheader', { name: '缓存' })).toBeVisible()
  expect(screen.getByRole('columnheader', { name: '推理' })).toBeVisible()
  expect(screen.getByRole('cell', { name: '0' })).toBeVisible()
  expect(screen.getByRole('cell', { name: '11' })).toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: '今天' }))
  await waitFor(() => expect(getUsage).toHaveBeenLastCalledWith(1, expect.any(AbortSignal)))
  expect(await screen.findByTitle('2026-12-10 · 输入 120 · 输出 30 token')).toBeInTheDocument()
  expect(screen.queryByTitle('2026-12-09 · 无用量记录')).not.toBeInTheDocument()
})
