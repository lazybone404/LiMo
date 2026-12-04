/**
 * 筛选区测试 —— 两级折叠 / 摘要带值 / 就地清除 / 标签无上限且已选置顶 /
 * 标题关键词不触发 FTS / 「本周」是自然周 / 清除全部。
 *
 * 这些判据的共同点：**实现写成「看起来等效」的样子时功能照常、界面看着也对**。
 * 典型如「收起用 CSS 隐藏」与「收起不渲染」——用户看不出差别，但 Tab 顺序、
 * `querySelectorAll`、将来包进 form 的提交行为全都在骗人。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, fireEvent, cleanup } from '@testing-library/react'
import { useStore } from '../store'
import type { DocEntry } from '../store/types'

class IO {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() { return [] }
}
;(globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver = IO

const searchMock = vi.fn()
vi.mock('../api/search', () => ({
  // 桩返回 **hits 数组**，包装层补 `semantic: null`（= 未启用语义检索）——
  // 真实 `searchDocs` 返回 `{hits, semantic}`，理由见 `docLibrarySearch` 同名注释。
  searchDocs: async (q: string, limit?: number, signal?: AbortSignal) => ({
    hits: await searchMock(q, limit, signal),
    semantic: null,
  }),
  // `DocLibrary` 顶部挂了一条索引健康横幅，它挂载时会取一次状态。这些用例关心的是
  // 筛选/列表，给「一切正常」的固定答复即可 —— `available: true` 时横幅**一个字都不渲染**。
  getSearchStatus: async () => ({
    available: true, docCount: 0, sizeBytes: 0, lastError: null, rebuiltAt: null,
  }),
  reindexSearch: async () => { throw new Error('本用例不应触发索引重建') },
}))

vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client')>()
  return {
    ...actual,
    batchTranscripts: vi.fn(),
    listFolders: vi.fn().mockResolvedValue([]),
    listTranscripts: vi.fn().mockResolvedValue([]),
    getMarkdown: vi.fn(),
    createFolder: vi.fn(),
    renameFolder: vi.fn(),
    deleteFolder: vi.fn(),
    updateTranscript: vi.fn(),
  }
})

const { DocLibrary } = await import('../components/doc-library/DocLibrary')

function doc(over: Partial<DocEntry> & { id: string }): DocEntry {
  return {
    title: `文档 ${over.id}`, sourceType: 'pdf', engine: 'e',
    contentHash: `h-${over.id}`, tags: [], createdAt: '2026-01-01T00:00:00', ...over,
  }
}

const rows = (c: HTMLElement) => c.querySelectorAll('[data-doc-row]')
/** 某个小节**内部**的 chip —— 选择器必须限定在节内：folder 与 type 都有一个 `__all__` */
// 浮层内容 Portal 到 body，选择器必须以 document 为根（不能限定在 render 容器里）
const chips = (_c: HTMLElement, section: string) =>
  document.querySelectorAll(`[data-filter-section="${section}"] [data-chip]`)
const toggle = (_c: HTMLElement, id: string) =>
  document.querySelector(`[data-filter-section-toggle="${id}"]`) as HTMLElement
/** 打开筛选浮层（2026-12-04 起它是唯一入口；常驻筛选区已删除） */
const openFilters = (_c: HTMLElement) =>
  fireEvent.click(document.querySelector('[data-filter-popover-toggle]') as HTMLElement)

beforeEach(() => {
  localStorage.clear()
  searchMock.mockReset()
  searchMock.mockResolvedValue([])
  useStore.setState({
    docs: [doc({ id: 'a', tags: ['重点'] })], folders: [], currentDocId: null, toasts: [],
    selectedIds: new Set(), listLimit: 60, docsLoading: false,
    searchQuery: '', activeType: '', activeTags: [], activeFolderId: null,
    titleFilter: '', dateFrom: null, dateTo: null, activeTranscribe: '',
    activeProduct: '',
  })
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('浮层开合（2026-12-04 起唯一入口）', () => {
  it('浮层关闭：所有小节不进 DOM（不是 CSS 隐藏）', () => {
    const { container } = render(<DocLibrary />)
    expect(document.querySelectorAll('[data-filter-section]').length).toBe(0)

    openFilters(container)
    expect(document.querySelectorAll('[data-filter-section]').length).toBeGreaterThan(0)

    fireEvent.click(container.querySelector('[data-filter-popover-toggle]') as HTMLElement)
    // ⚠️ 对照（有区分力）：把浮层实现成 `hidden` / `max-h-0 overflow-hidden`（省空间、
    // DOM 还在），上面那条仍是 0，本断言红。
    expect(document.querySelectorAll('[data-filter-section]').length).toBe(0)
  })

  it('小节折叠是**独立**的：收起一节不动另一节', () => {
    const { container } = render(<DocLibrary />)
    openFilters(container)
    // 浮层内默认**全展开**：两节都有 chip
    expect(chips(container, 'type').length).toBeGreaterThan(0)
    expect(chips(container, 'folder').length).toBeGreaterThan(0)

    fireEvent.click(toggle(container, 'type'))
    // ⚠️ 对照（有区分力）：只做一级（小节头不可点 / 点了没反应），本条仍是全部 chip，红。
    expect(chips(container, 'type').length).toBe(0)
    expect(chips(container, 'folder').length).toBeGreaterThan(0)
  })

  it('每次打开都恢复全展开（开合**不**落盘）', () => {
    const { container } = render(<DocLibrary />)
    openFilters(container)
    fireEvent.click(toggle(container, 'type'))
    expect(chips(container, 'type').length).toBe(0)

    fireEvent.click(container.querySelector('[data-filter-popover-toggle]') as HTMLElement)
    openFilters(container)
    expect(chips(container, 'type').length).toBeGreaterThan(0)
  })
})

describe('摘要与小节级清除', () => {
  it('收起的小节标题行显示**具体值**（不是「已筛选」）', () => {
    useStore.setState({ activeType: 'pdf' })
    const { container } = render(<DocLibrary />)
    openFilters(container)
    // 浮层默认展开 → 先收起 type 节，内容才离场
    fireEvent.click(toggle(container, 'type'))
    expect(chips(container, 'type').length).toBe(0)
    // ⚠️ 对照（有区分力）：摘要写成 `activeType ? '已筛选' : ''`（有文案无信息），
    // 或干脆不渲染摘要 → 本断言红。
    expect(document.querySelector('[data-filter-summary="type"]')?.textContent).toContain('PDF')
  })

  it('摘要旁的 × 就地清除该条件（不必先展开）', () => {
    useStore.setState({ activeType: 'pdf' })
    const { container } = render(<DocLibrary />)
    openFilters(container)
    fireEvent.click(toggle(container, 'type'))
    fireEvent.click(document.querySelector('[data-filter-clear="type"]') as HTMLElement)
    expect(useStore.getState().activeType).toBe('')
  })

  it('无激活条件时不渲染摘要（不留空位）', () => {
    const { container } = render(<DocLibrary />)
    openFilters(container)
    expect(document.querySelector('[data-filter-summary="type"]')).toBeNull()
  })
})

describe('标签小节', () => {
  /**
   * ⚠️ 标签名**零填充**：facet 按「频次降序 + 同频字典序」排，13 个标签各出现 1 次 →
   * 纯字典序。不填充时 `标签12` 排在 `标签1` 与 `标签2` 之间（**第 5 位**），
   * `slice(0, 12)` 砍不到它，对照实验会假绿。
   */
  const manyTags = () => Array.from({ length: 13 }, (_, i) =>
    doc({ id: `d${i}`, tags: [`标签${String(i + 1).padStart(2, '0')}`] }))

  it('**没有** 12 个上限：第 13 个标签可点且能激活', () => {
    useStore.setState({ docs: manyTags() })
    const { container } = render(<DocLibrary />)
    openFilters(container)

    const last = document.querySelector('[data-chip="标签13"]') as HTMLElement
    // ⚠️ 对照（有区分力）：恢复 `tagFacets.slice(0, 12)`（或「slice(0,12) + 已选补回」这种
    // 部分修正——已选的能显示，但第 13 个**未选**标签依然够不到）→ 本断言红。
    expect(last).toBeTruthy()
    fireEvent.click(last)
    expect(useStore.getState().activeTags).toEqual(['标签13'])
  })

  it('已选标签**置顶**（低频标签选中后不会被排到末尾看不见的地方）', () => {
    // 「热门」出现 3 次（频次降序排第一）；「冷门」只 1 次（排最后）
    useStore.setState({
      docs: [
        doc({ id: 'h1', tags: ['热门'] }), doc({ id: 'h2', tags: ['热门'] }),
        doc({ id: 'h3', tags: ['热门'] }), doc({ id: 'c1', tags: ['冷门'] }),
      ],
      activeTags: ['冷门'],
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)
    const all = [...chips(container, 'tag')].map(e => e.getAttribute('data-chip'))
    // ⚠️ 对照（有区分力）：直接用 `collectTagFacets` 的顺序（不置顶）→ 首位是「热门」，红。
    // （这条在标签多到要滚动时才真正影响可用性，但它是个不能用肉眼看出来的顺序错。）
    expect(all[0]).toBe('冷门')
  })
})

describe('标题关键词与搜索框的分工', () => {
  it('只填标题关键词 → **不**打 /api/search（纯内存筛选）', async () => {
    useStore.setState({
      docs: [doc({ id: 'a', title: '论文A' }), doc({ id: 'b', title: '另一篇' })],
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)

    fireEvent.change(document.querySelector('[data-title-filter]') as HTMLElement, { target: { value: '论文' } })

    // 等过搜索的 debounce 窗口（250ms）——若这条路走了 FTS，早就发出请求了
    await new Promise(r => setTimeout(r, 350))
    // ⚠️ 对照（有区分力）：把这一节复用 `searchQuery`（同一个 setter）实现 —— 看着没问题、
    // 结果也一样，但每次敲标题都会打一次 FTS，本断言红。
    expect(searchMock).not.toHaveBeenCalled()
    // 结果确实收窄了（不是「没报错但也没筛」）
    expect(rows(container).length).toBe(1)
  })
})

describe('日期范围', () => {
  it('「本周」= 本**自然周**（周一起），不是「最近 7 天」', () => {
    // 2026-09-25 是周五 → 本周一是 09-21；而「最近 7 天」= 09-19 起
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-25T12:00:00'))
    useStore.setState({
      docs: [
        doc({ id: 'today', createdAt: '2026-09-25T08:00:00' }),
        doc({ id: 'sunday', createdAt: '2026-09-20T08:00:00' }),  // 上周日：在「最近 7 天」内、不在本周
      ],
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)
    expect(rows(container).length).toBe(2)

    fireEvent.click(document.querySelector('[data-chip="week"]') as HTMLElement)
    // ⚠️ 对照（有区分力）：「本周」实现成 `now - 6d ~ now`（看着更「宽松友好」的实现）→
    // 上周日那篇也被带出来，本断言红。
    expect(rows(container).length).toBe(1)
    expect(rows(container)[0].textContent).toContain('文档 today')
  })

  it('再点一次已激活的快捷项 = 取消（不落到「全部」）', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-09-25T12:00:00'))
    useStore.setState({ docs: [doc({ id: 'today', createdAt: '2026-09-25T08:00:00' })] })
    const { container } = render(<DocLibrary />)
    openFilters(container)

    const chip = document.querySelector('[data-chip="today"]') as HTMLElement
    fireEvent.click(chip)
    expect(useStore.getState().dateFrom).not.toBeNull()
    fireEvent.click(chip)
    expect(useStore.getState().dateFrom).toBeNull()
  })
})

describe('正文状态筛选', () => {
  it('筛「待转录」只留只收纳的；筛「已转录」把缺键的历史文档也算进来', () => {
    useStore.setState({
      docs: [
        // ⚠️ `legacy` 整个字段都没有 —— 真实库里这类文档占绝大多数
        doc({ id: 'legacy' }),
        doc({ id: 'stored', transcribeState: 'pending' }),
        doc({ id: 'ready', transcribeState: 'done' }),
      ],
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)

    expect(rows(container).length).toBe(3)
    // chip 上的计数与筛选同源：写成 `transcribeState === 'done'` 时这里会是 1，而实筛 2 条
    const chip = (v: string) =>
      document.querySelector(`[data-filter-section="transcribe"] [data-chip="${v}"]`) as HTMLElement
    expect(chip('pending').textContent).toContain('1')
    expect(chip('done').textContent).toContain('2')

    fireEvent.click(chip('pending'))
    expect(rows(container).length).toBe(1)
    expect(rows(container)[0].textContent).toContain('文档 stored')

    fireEvent.click(chip('done'))
    // ⚠️ 对照（有区分力）：判据写成直接比 `d.transcribeState` 时这里只剩 1 条（只有 ready），
    // 表面上「筛出来了」、不报错，少的却是整个历史库。
    expect(rows(container).length).toBe(2)
    const text = container.textContent || ''
    expect(text).toContain('文档 legacy')
    expect(text).toContain('文档 ready')
  })
})

describe('生成产物筛选', () => {
  it('已生成笔记 / 未生成；modes 缺键算未生成', () => {
    useStore.setState({
      docs: [doc({ id: 'a', modes: ['notes'] }), doc({ id: 'b', modes: [] })],
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)

    fireEvent.click(document.querySelector('[data-filter-section="product"] [data-chip="notes"]') as HTMLElement)
    expect(rows(container).length).toBe(1)
    expect(rows(container)[0].textContent).toContain('文档 a')

    fireEvent.click(document.querySelector('[data-filter-section="product"] [data-chip="none"]') as HTMLElement)
    expect(rows(container).length).toBe(1)
    expect(rows(container)[0].textContent).toContain('文档 b')
  })
})

describe('清除全部', () => {
  it('一次清掉六个维度，但**保留**搜索词（搜索框不在筛选区里）', () => {
    useStore.setState({
      docs: [doc({ id: 'a', folderId: 'f1' })],
      folders: [{ id: 'f1', name: '工作', createdAt: '2026-01-01T00:00:00', count: 0 }],
      activeFolderId: 'f1', activeType: 'pdf', activeTranscribe: 'pending', activeTags: ['重点'],
      titleFilter: 'x', dateFrom: '2026-01-01', dateTo: null,
      searchQuery: '保留我', selectedIds: new Set(['a']),
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)
    expect(container.querySelector('[data-filter-badge]')?.textContent).toContain('6')

    fireEvent.click(document.querySelector('[data-filter-popover-clear]') as HTMLElement)
    const s = useStore.getState()
    expect([s.activeFolderId, s.activeType, s.activeTranscribe, s.titleFilter, s.dateFrom, s.dateTo])
      .toEqual([null, '', '', '', null, null])
    expect(s.activeProduct).toBe('')
    expect(s.activeTags).toEqual([])
    // ⚠️ 对照（有区分力）：`clearAllFilters` 里直接 `setState({...})` 一把梭（绕过各 setter）——
    // 五个筛选确实都清空了、界面看起来完全正确，但**同时绕过了各 setter 内联的「清空选择」**，
    // 复活了本轮要消灭的时序窗口。故这里同时断言选择集也被清掉（那半是本轮新增的不变量）。
    expect(s.selectedIds.size).toBe(0)
    expect(s.searchQuery).toBe('保留我')
  })
})

describe('筛选变更清空选择（同一次 set 内原子发生）', () => {
  it('改任一筛选条件 → selectedIds 立即清空（不留时序窗口）', async () => {
    useStore.setState({
      docs: [doc({ id: 'a', title: '论文A' })], selectedIds: new Set(['a']),
    })
    const { container } = render(<DocLibrary />)
    openFilters(container)
    expect(useStore.getState().selectedIds.size).toBe(1)

    fireEvent.change(document.querySelector('[data-title-filter]') as HTMLElement, { target: { value: '论' } })
    // 同步断言：没有 await —— 「下一帧才清」的实现（组件 effect）在这里会红
    expect(useStore.getState().selectedIds.size).toBe(0)
  })
})
