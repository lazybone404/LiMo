/**
 * 文档库的「停留位置」持久化（滚动 + 分批深度）。
 *
 * 判据：
 * 1. 保存的 `scrollTop` / `limit` / `sig` 能原样读回；
 * 2. 坏 JSON、负值、非数字一律回落成 0，不能把 `NaN` 写进滚动容器
 *    （`scrollTop = NaN` 在浏览器里是静默无效，表现为「位置没恢复」而不是报错）。
 */
import { describe, it, expect, beforeEach } from 'vitest'
import { loadDocLibraryView, saveDocLibraryView } from '../components/doc-library/docLibraryPrefs'

const KEY = 'mbw_docLibView'

beforeEach(() => {
  localStorage.clear()
})

describe('文档库停留位置', () => {
  it('保存后能原样读回滚动位置、深度与签名', () => {
    saveDocLibraryView({ scrollTop: 1234.5, limit: 300, sig: '["",""]' })
    expect(loadDocLibraryView()).toEqual({ scrollTop: 1234.5, limit: 300, sig: '["",""]' })
  })

  it('坏 JSON 与非法数值回落成 0', () => {
    localStorage.setItem(KEY, '{not json')
    expect(loadDocLibraryView()).toEqual({ scrollTop: 0, limit: 0, sig: '' })

    localStorage.setItem(KEY, JSON.stringify({ scrollTop: -5, limit: 'abc', sig: 7 }))
    expect(loadDocLibraryView()).toEqual({ scrollTop: 0, limit: 0, sig: '' })
  })
})
