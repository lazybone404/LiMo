/**
 * 插件为空时仍必须能看到「安装插件」入口。
 *
 * 判据：空状态渲染「暂无插件」的同时，顶部工具条里的安装按钮与 `.zip` 文件输入
 * 都在 DOM 里。此前空状态提前 `return`，把工具条一起短路了——第一次用的用户
 * 看到的是一段「手动拷贝到 ~/.limo/plugins/」的说明，却没有任何安装入口。
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, waitFor } from '@testing-library/react'

vi.mock('../api/plugins', () => ({
  listPlugins: vi.fn().mockResolvedValue([]),
  setPluginEnabled: vi.fn(),
  deletePlugin: vi.fn(),
  savePluginConfig: vi.fn(),
  restartBackend: vi.fn(),
  installPluginDeps: vi.fn(),
  installPluginZip: vi.fn(),
}))

import { PluginSettings } from '../components/settings/PluginSettings'

afterEach(() => cleanup())

describe('插件页空状态', () => {
  it('没有插件时仍渲染「安装插件」与 zip 文件输入', async () => {
    const { container } = render(<PluginSettings />)
    expect(await screen.findByText('暂无插件')).toBeTruthy()
    expect(screen.getByText('安装插件')).toBeTruthy()
    await waitFor(() => {
      const input = container.querySelector('input[type="file"][accept=".zip"]')
      expect(input).toBeTruthy()
    })
  })
})
