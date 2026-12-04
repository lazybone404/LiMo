/**
 * 筛选区六个小节 —— 文件夹范围 / 文件类型 / 正文状态 / 标签 / 标题关键词 / 日期范围。
 *
 * 每个都**直接读 store**，不抽成受控组件：它们本就只服务文档库，
 * 外面再套一层 props 管道会比组件本身还长，且容易在中转时漏掉一个维度。
 *
 * ⚠️ 除了「标题关键词」「日期范围」「正文状态」，其余三节都是原来的常驻行搬进来的。
 * 搬动时最容易出的错是把某个条件搬丢了（比如类型筛选的「全部」与文件夹的「未分类」
 * 都是 `''`，看着像同一个值，实际一个表示「不限」一个表示「一个真实分组」）。
 */
import { useMemo, useState } from 'react'
import { useStore } from '../../store'
import { SOURCE_FILTERS, IconByName } from './docMeta'
import { collectTagFacets, countByFolder } from './useDocQuery'
import { buildFolderTree } from './folderTree'
import { FilterSection } from './FilterSection'
import type { SectionId } from './docLibraryPrefs'

interface SectionProps {
  expanded: boolean
  onToggle: (id: SectionId) => void
}

/**
 * 筛选 chip —— 视觉与既有的类型/标签按钮一致。
 * `value` 只用于测试定位（`[data-chip]`）：文件夹允许重名、标签可能与文件夹同名，
 * 按文本定位会命中多个元素。
 */
function Chip({ value, on, onClick, children, title }: {
  value: string
  on: boolean
  onClick: () => void
  children: React.ReactNode
  /** 悬停说明（文件夹用完整路径：同名夹靠它区分） */
  title?: string
}) {
  return (
    <button
      data-chip={value}
      onClick={onClick}
      title={title}
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] transition-colors ${
        on ? 'bg-accent/10 text-accent font-medium' : 'text-dimmed hover:bg-surface-hover'
      }`}
    >
      {children}
    </button>
  )
}

// ── 文件夹范围 ────────────────────────────────────────────────

export function FolderFilter({ expanded, onToggle }: SectionProps) {
  const docs = useStore(s => s.docs)
  const folders = useStore(s => s.folders)
  const activeFolderId = useStore(s => s.activeFolderId)
  const setActiveFolderId = useStore(s => s.setActiveFolderId)
  const tree = useMemo(() => buildFolderTree(folders), [folders])
  // ⚠️ chip 上的数字必须是**含子树**的总数：点一个文件夹筛出的是它**整棵子树**的文档，
  // 只显示直接数会让「技术（3）」点开列出 12 篇。直接数（`byFolder`）另有用途——
  // 对账求和只能用那一份，把 `totalByFolder` 加起来会把每篇文档数 N 遍。
  const { totalByFolder, uncategorized } = useMemo(
    () => countByFolder(docs, folders, tree), [docs, folders, tree])

  // 摘要写**具体名字**（写「已筛选」等于什么都没说——收起后这是唯一的线索）。
  // 非根文件夹用路径：同名夹在不同父级下光看名字区分不出是哪一个。
  const summary = activeFolderId === null ? null
    : activeFolderId === '' ? '未分类'
      : tree.pathOf.get(activeFolderId) || '已删除的文件夹'

  return (
    <FilterSection
      id="folder" label="文件夹范围" summary={summary} expanded={expanded} onToggle={onToggle}
      onClear={activeFolderId !== null ? () => setActiveFolderId(null) : undefined}
    >
      <Chip value="__all__" on={activeFolderId === null} onClick={() => setActiveFolderId(null)}>全部</Chip>
      {/* ⚠️ 哨兵值 `__uncat__` 仅为测试定位：`data-chip=""` 已经被「全部」占了，
          而这一项的真实值是 `''`（未分类），两个 `''` 在 DOM 上无法区分。 */}
      <Chip value="__uncat__" on={activeFolderId === ''} onClick={() => setActiveFolderId('')}>
        未分类 <span className="text-disabled">{uncategorized}</span>
      </Chip>
      {/* 前序输出（父在子前）：chip 本身不缩进，但相邻父子排在一起时层级一眼可读 */}
      {tree.preorder.map(id => {
        const path = tree.pathOf.get(id) || tree.byId.get(id)!.name
        return (
          <Chip
            key={id} value={id} on={activeFolderId === id}
            onClick={() => setActiveFolderId(activeFolderId === id ? null : id)}
            title={path}
          >
            {/* ⚠️ 路径要能截断：三层以上（`技术 › 前端 › React`）的 chip 会把整块
                筛选区撑得很宽，而同行还有其他 chip 与「已激活 N 项」摘要。完整路径在
                `title` 里（同名夹的区分全靠它），chip 上只保留能扫一眼的前缀。 */}
            <span className="truncate max-w-48">{path}</span>
            <span className="text-disabled shrink-0">{totalByFolder.get(id) || 0}</span>
          </Chip>
        )
      })}
    </FilterSection>
  )
}

// ── 文件类型 ──────────────────────────────────────────────────

/** 类型 key → 展示名。筛选小节摘要与浮层外的 chip 行共用这一份，避免两处各翻一遍。 */
export function typeLabel(key: string): string {
  return SOURCE_FILTERS.find(t => t.key === key)?.label || key
}

export function TypeFilter({ expanded, onToggle }: SectionProps) {
  const activeType = useStore(s => s.activeType)
  const setActiveType = useStore(s => s.setActiveType)
  const summary = activeType ? typeLabel(activeType) : null

  return (
    <FilterSection
      id="type" label="文件类型" summary={summary} expanded={expanded} onToggle={onToggle}
      onClear={activeType ? () => setActiveType('') : undefined}
    >
      {SOURCE_FILTERS.map(t => (
        // ⚠️ 「全部」的 key 是 `''`，与文件夹的「未分类」同为 `''` 但语义完全不同
        // （这里是不限，那里是一个真实分组），故哨兵值也分开取。
        <Chip key={t.key} value={t.key || '__all__'} on={activeType === t.key} onClick={() => setActiveType(t.key)}>
          {t.icon && <IconByName name={t.icon} size={13} />} {t.label}
        </Chip>
      ))}
    </FilterSection>
  )
}

// ── 正文状态（已转录 / 待转录）────────────────────────────────

/** 三档固定取值 —— `''` = 不限。顺序即渲染顺序。 */
const TRANSCRIBE_OPTIONS: { key: '' | 'pending' | 'done'; label: string }[] = [
  { key: '', label: '全部' },
  { key: 'pending', label: '待转录' },
  { key: 'done', label: '已转录' },
]

/** 正文状态 key → 展示名（小节摘要与 chip 行共用）。 */
export function transcribeLabel(key: string): string {
  return TRANSCRIBE_OPTIONS.find(o => o.key === key)?.label || key
}

/**
 * 正文状态筛选 —— 主要服务「攒了一批只收纳的视频，想一次性把它们转录掉」这个动作：
 * 筛到「待转录」→ 全选 → 批量转录按钮就在批量条上。
 *
 * ⚠️ 计数与筛选**必须同源**（都按 `?? 'done'` 读）。计数用 `d.transcribeState === 'pending'`
 * 数待转录（缺键天然不算）、用 `!== 'pending'` 数已转录，与 `filterDocs` 里那条
 * `(d.transcribeState ?? 'done') === q.transcribe` 是同一件事的两种写法；写成
 * 「已转录 = `=== 'done'`」会让计数比实筛少一整批（历史文档全部缺键），
 * chip 上写 12、点进去列出 30，而两处都不报错。
 */
export function TranscribeFilter({ expanded, onToggle }: SectionProps) {
  const docs = useStore(s => s.docs)
  const activeTranscribe = useStore(s => s.activeTranscribe)
  const setActiveTranscribe = useStore(s => s.setActiveTranscribe)

  const { pending, done } = useMemo(() => {
    let p = 0
    for (const d of docs) { if (d.transcribeState === 'pending') p++ }
    return { pending: p, done: docs.length - p }
  }, [docs])

  const countOf = (key: '' | 'pending' | 'done') =>
    key === '' ? docs.length : key === 'pending' ? pending : done

  const summary = activeTranscribe === '' ? null : transcribeLabel(activeTranscribe)

  return (
    <FilterSection
      id="transcribe" label="正文状态" summary={summary} expanded={expanded} onToggle={onToggle}
      onClear={activeTranscribe ? () => setActiveTranscribe('') : undefined}
    >
      {TRANSCRIBE_OPTIONS.map(o => (
        <Chip
          key={o.key}
          // 与类型筛选同款：`''`（不限）不能当 `data-chip` 的值，否则与「筛到某个具体值」
          // 在测试里定位不开 —— 取哨兵。
          value={o.key || '__all__'}
          on={activeTranscribe === o.key}
          onClick={() => setActiveTranscribe(o.key)}
        >
          {o.label} <span className="text-[10px] opacity-60">{countOf(o.key)}</span>
        </Chip>
      ))}
    </FilterSection>
  )
}

// ── 生成产物（未生成 / 已生成笔记）──────────────────────────────

/** 三档固定取值 —— `''` = 不限。顺序即渲染顺序。 */
const PRODUCT_OPTIONS: { key: '' | 'none' | 'notes'; label: string }[] = [
  { key: '', label: '全部' },
  { key: 'none', label: '未生成笔记' },
  { key: 'notes', label: '已生成笔记' },
]

/** 产物 key → 展示名（摘要与 chip 行共用）。 */
export function productLabel(key: string): string {
  return PRODUCT_OPTIONS.find(o => o.key === key)?.label || key
}

/**
 * 生成产物筛选 —— 主要服务「筛出还没生成笔记的，再全选批量生成」。
 *
 * 判据是 `d.modes.includes('notes')`。`modes === undefined`（旧后端 / 测试 mock /
 * 乐观插入的新文档）按「没有笔记」处理：用户点「未生成笔记」时预期看到它们，
 * 而不是被静默排除。
 */
export function ProductFilter({ expanded, onToggle }: SectionProps) {
  const docs = useStore(s => s.docs)
  const activeProduct = useStore(s => s.activeProduct)
  const setActiveProduct = useStore(s => s.setActiveProduct)

  const withNotes = useMemo(
    () => docs.filter(d => (d.modes || []).includes('notes')).length,
    [docs],
  )
  const countOf = (key: '' | 'none' | 'notes') =>
    key === '' ? docs.length : key === 'notes' ? withNotes : docs.length - withNotes
  const summary = activeProduct ? productLabel(activeProduct) : null

  return (
    <FilterSection
      id="product" label="生成产物" summary={summary} expanded={expanded} onToggle={onToggle}
      onClear={activeProduct ? () => setActiveProduct('') : undefined}
    >
      {PRODUCT_OPTIONS.map(o => (
        <Chip
          key={o.key}
          value={o.key || '__all__'}
          on={activeProduct === o.key}
          onClick={() => setActiveProduct(o.key)}
        >
          {o.label} <span className="text-[10px] opacity-60">{countOf(o.key)}</span>
        </Chip>
      ))}
    </FilterSection>
  )
}

// ── 标签（用户自定义，多选 AND）─────────────────────────────────

/** 超过这个数才给过滤输入框——不到 20 个标签时，输入框比标签本身还占地方 */
const TAG_SEARCH_THRESHOLD = 20

export function TagFilter({ expanded, onToggle }: SectionProps) {
  const docs = useStore(s => s.docs)
  const activeTags = useStore(s => s.activeTags)
  const setActiveTags = useStore(s => s.setActiveTags)
  const [needle, setNeedle] = useState('')

  const facets = useMemo(() => collectTagFacets(docs), [docs])

  // ⚠️ 已选**置顶**，且在下面按关键词过滤时**永不消失**：这是「取消 12 个上限」之外
  // 唯一能保证「已激活的标签始终看得见、点得到」的机制——否则用户输入过滤词后，
  // 自己刚选的标签被滤掉了，连取消都取消不了。
  const ordered = useMemo(() => {
    const on = facets.filter(f => activeTags.includes(f.tag))
    const off = facets.filter(f => !activeTags.includes(f.tag))
    return [...on, ...off]
  }, [facets, activeTags])

  const n = needle.trim().toLowerCase()
  const shown = n
    ? ordered.filter(f => activeTags.includes(f.tag) || f.tag.toLowerCase().includes(n))
    : ordered

  if (!facets.length) return null

  const summary = activeTags.length === 0 ? null
    : activeTags.length === 1 ? activeTags[0]
      : `${activeTags[0]} 等 ${activeTags.length} 个`

  return (
    <FilterSection
      id="tag" label="标签" summary={summary} expanded={expanded} onToggle={onToggle}
      onClear={() => setActiveTags([])}
    >
      {facets.length > TAG_SEARCH_THRESHOLD && (
        <input
          data-tag-filter-search
          value={needle}
          onChange={e => setNeedle(e.target.value)}
          placeholder="过滤标签…"
          className="w-full px-2 py-0.5 mb-0.5 text-[11px] bg-surface rounded-md outline-none placeholder:text-disabled"
        />
      )}
      <div className="flex flex-wrap gap-1 w-full max-h-[120px] overflow-y-auto content-start">
        {shown.map(({ tag, count }) => {
          const on = activeTags.includes(tag)
          return (
            <Chip
              key={tag} value={tag} on={on}
              onClick={() => setActiveTags(on ? activeTags.filter(t => t !== tag) : [...activeTags, tag])}
            >
              {tag} <span className="text-disabled">{count}</span>
            </Chip>
          )
        })}
      </div>
    </FilterSection>
  )
}

// ── 标题关键词 ────────────────────────────────────────────────

export function TitleFilter({ expanded, onToggle }: SectionProps) {
  const titleFilter = useStore(s => s.titleFilter)
  const setTitleFilter = useStore(s => s.setTitleFilter)
  const v = titleFilter.trim()

  return (
    <FilterSection
      id="title" label="标题关键词" summary={v ? `「${v}」` : null}
      expanded={expanded} onToggle={onToggle} onClear={() => setTitleFilter('')}
    >
      {/* 与搜索框的分工写在 placeholder 里：那个找内容，这个只筛标题 */}
      <input
        data-title-filter
        value={titleFilter}
        onChange={e => setTitleFilter(e.target.value)}
        placeholder="只匹配标题…"
        className="w-full px-2 py-1 text-[11px] bg-surface rounded-md outline-none placeholder:text-disabled"
      />
    </FilterSection>
  )
}

// ── 日期范围 ──────────────────────────────────────────────────

const pad = (n: number) => String(n).padStart(2, '0')
/** 本地日期 → `YYYY-MM-DD`。⚠️ 不用 `toISOString()`：那是 UTC，东八区的今天 00:00 会变成昨天 */
const toDay = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`

interface QuickRange { key: string; label: string; from: string; to: string }

function quickRanges(): QuickRange[] {
  const now = new Date()
  const today = toDay(now)
  const weekStart = new Date(now)
  // ⚠️ 「本周」= 本**自然周**（周一起），不是「最近 7 天」——后者在周一那天会带出上周一二的文档
  weekStart.setDate(now.getDate() - ((now.getDay() + 6) % 7))
  const monthStart = new Date(now.getFullYear(), now.getMonth(), 1)
  return [
    { key: 'today', label: '今天', from: today, to: today },
    { key: 'week', label: '本周', from: toDay(weekStart), to: today },
    { key: 'month', label: '本月', from: toDay(monthStart), to: today },
  ]
}

/**
 * 日期筛选的展示文案（日期小节摘要与浮层外的 chip 行共用）。
 * 命中快捷项时写「本周」这类短名，自定义区间写 `from ~ to`；两端都为空返回 null。
 */
export function dateRangeSummary(from: string | null, to: string | null): string | null {
  if (from === null && to === null) return null
  const cur = quickRanges().find(r => r.from === from && r.to === to)
  return cur ? cur.label : `${from || '…'} ~ ${to || '…'}`
}

export function DateFilter({ expanded, onToggle }: SectionProps) {
  const dateFrom = useStore(s => s.dateFrom)
  const dateTo = useStore(s => s.dateTo)
  const setDateRange = useStore(s => s.setDateRange)

  // 空依赖：只在挂载时算一次。跨午夜后快捷项的边界会过期，但用户下次打开面板就更新了，
  // 为此挂一个每分钟跳动的定时器不划算。
  const ranges = useMemo(() => quickRanges(), [])
  const cur = ranges.find(r => r.from === dateFrom && r.to === dateTo)
  const active = dateFrom !== null || dateTo !== null

  const summary = dateRangeSummary(dateFrom, dateTo)

  return (
    <FilterSection
      id="date" label="日期范围" summary={summary} expanded={expanded} onToggle={onToggle}
      onClear={() => setDateRange(null, null)}
    >
      <div className="flex flex-wrap gap-1 w-full">
        {ranges.map(r => (
          <Chip
            key={r.key} value={r.key} on={cur?.key === r.key}
            // 再点一次已激活的快捷项 = 取消（与 chip 的通用习惯一致）
            onClick={() => cur?.key === r.key ? setDateRange(null, null) : setDateRange(r.from, r.to)}
          >
            {r.label}
          </Chip>
        ))}
        <Chip value="__all__" on={!active} onClick={() => setDateRange(null, null)}>不限</Chip>
      </div>
      <div className="flex items-center gap-1 w-full mt-0.5">
        <input
          type="date" data-date-from value={dateFrom || ''}
          onChange={e => setDateRange(e.target.value || null, dateTo)}
          className="flex-1 min-w-0 px-1.5 py-0.5 text-[11px] bg-surface rounded-md outline-none"
        />
        <span className="text-[10px] text-disabled shrink-0">~</span>
        <input
          type="date" data-date-to value={dateTo || ''}
          onChange={e => setDateRange(dateFrom, e.target.value || null)}
          className="flex-1 min-w-0 px-1.5 py-0.5 text-[11px] bg-surface rounded-md outline-none"
        />
      </div>
    </FilterSection>
  )
}

/**
 * 清除全部筛选 —— 逐个走 store 的 setter，**不**在这里 `set({...})` 一把梭。
 *
 * 每个 setter 内部已经把「清空选择」和筛选变更放在同一次 `set` 里（见 docsSlice）；
 * 绕过它们直接 set 就绕过了清选那一半，恰好复活了「筛选变了、选择还留着」的时序窗口。
 * 搜索框**不在清除范围内**：它在筛选之外，是独立的一行，用户点「清除全部筛选」
 * 时不会预期自己的搜索词也没了。
 *
 * 2026-12-04 从 `FilterArea.tsx` 搬到这里：常驻筛选区删除后，浮层与浮层外的
 * chip 行都要调它，而 `filters.tsx` 是两边的共同依赖。
 */
export function clearAllFilters() {
  const s = useStore.getState()
  s.setActiveFolderId(null)
  s.setActiveType('')
  s.setActiveTranscribe('')
  s.setActiveProduct('')
  s.setActiveTags([])
  s.setTitleFilter('')
  s.setDateRange(null, null)
}
