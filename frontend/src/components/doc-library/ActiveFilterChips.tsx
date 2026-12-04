/**
 * 已激活的筛选条件 —— 一行常驻 chip（2026-12-04 加）。
 *
 * 常驻筛选区删除后，条件本身只住在浮层里；浮层一关，用户就只剩筛选按钮上的数字。
 * 这一行把「现在到底在筛什么」放回可见处：点 chip 打开浮层，点 × 只清这一项。
 *
 * ⚠️ 文案调 `filters.tsx` 导出的同一批 label 函数（`typeLabel` / `transcribeLabel` /
 * `dateRangeSummary`），不在这里再翻一遍 —— 两处各写一遍的失效形态是「浮层里写 PDF、
 * 外面写 paper」，改了其中一处另一处不报错。
 *
 * ⚠️ 清除走 store 的 setter（与 `clearAllFilters` 同款理由）：每个 setter 内部把
 * 「清空选择」和「筛选变更」放在同一次 `set` 里，直接 `setState` 会绕掉清选那一半。
 */
import { useMemo } from 'react'
import { X } from 'lucide-react'
import { useStore } from '../../store'
import { buildFolderTree } from './folderTree'
import { clearAllFilters, dateRangeSummary, productLabel, transcribeLabel, typeLabel } from './filters'

interface Chip {
  key: string
  label: string
  value: string
  clear: () => void
}

export function ActiveFilterChips({ onOpen }: { onOpen: () => void }) {
  const folders = useStore(s => s.folders)
  const activeFolderId = useStore(s => s.activeFolderId)
  const activeType = useStore(s => s.activeType)
  const activeTranscribe = useStore(s => s.activeTranscribe)
  const activeProduct = useStore(s => s.activeProduct)
  const activeTags = useStore(s => s.activeTags)
  const titleFilter = useStore(s => s.titleFilter)
  const dateFrom = useStore(s => s.dateFrom)
  const dateTo = useStore(s => s.dateTo)
  const setActiveFolderId = useStore(s => s.setActiveFolderId)
  const setActiveType = useStore(s => s.setActiveType)
  const setActiveTranscribe = useStore(s => s.setActiveTranscribe)
  const setActiveProduct = useStore(s => s.setActiveProduct)
  const setActiveTags = useStore(s => s.setActiveTags)
  const setTitleFilter = useStore(s => s.setTitleFilter)
  const setDateRange = useStore(s => s.setDateRange)

  const tree = useMemo(() => buildFolderTree(folders), [folders])

  const chips: Chip[] = []
  if (activeFolderId !== null) {
    chips.push({
      key: 'folder',
      label: '文件夹',
      value: activeFolderId === '' ? '未分类' : tree.pathOf.get(activeFolderId) || '已删除的文件夹',
      clear: () => setActiveFolderId(null),
    })
  }
  if (activeType) {
    chips.push({ key: 'type', label: '类型', value: typeLabel(activeType), clear: () => setActiveType('') })
  }
  if (activeTranscribe) {
    chips.push({
      key: 'transcribe',
      label: '正文',
      value: transcribeLabel(activeTranscribe),
      clear: () => setActiveTranscribe(''),
    })
  }
  if (activeProduct) {
    chips.push({
      key: 'product', label: '产物', value: productLabel(activeProduct),
      clear: () => setActiveProduct(''),
    })
  }
  // 标签是多选，各占一个 chip —— 把「清除标签」做成一个 chip 的话，用户看不出选了哪几个
  for (const tag of activeTags) {
    chips.push({
      key: `tag:${tag}`,
      label: '标签',
      value: tag,
      clear: () => setActiveTags(activeTags.filter(t => t !== tag)),
    })
  }
  const v = titleFilter.trim()
  if (v) {
    chips.push({ key: 'title', label: '标题', value: `「${v}」`, clear: () => setTitleFilter('') })
  }
  const date = dateRangeSummary(dateFrom, dateTo)
  if (date) {
    chips.push({ key: 'date', label: '日期', value: date, clear: () => setDateRange(null, null) })
  }

  if (!chips.length) return null
  return (
    <div data-active-filters className="shrink-0 flex items-center gap-1 flex-wrap px-3 pt-1.5">
      {chips.map(c => (
        <span
          key={c.key}
          data-active-filter={c.key}
          className="inline-flex items-center gap-1 pl-2 pr-1 py-0.5 rounded-md border border-border-light bg-surface text-[10.5px] text-muted"
        >
          <button onClick={onOpen} title="打开筛选" className="truncate max-w-40 hover:text-dimmed">
            {c.label} <span className="text-foreground font-medium">{c.value}</span>
          </button>
          <button
            data-active-filter-clear={c.key}
            onClick={c.clear}
            title={`清除${c.label}`}
            className="shrink-0 rounded hover:bg-surface-hover p-px text-disabled hover:text-dimmed"
          >
            <X size={9} />
          </button>
        </span>
      ))}
      <button
        data-active-filters-clear-all
        onClick={clearAllFilters}
        className="ml-auto shrink-0 text-[10.5px] text-disabled hover:text-dimmed"
      >
        清除全部
      </button>
    </div>
  )
}
