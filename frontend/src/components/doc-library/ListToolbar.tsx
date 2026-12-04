/**
 * 列表工具栏 —— 「排列」与「排序」两个**互不干扰**的旋钮（2026-12-04 改成下拉）。
 *
 * - **排列**（`groupBy`）管横向归类：怎么分组呈现
 * - **排序**（`sort`）管**组内**纵向顺序
 *
 * 原先四个排列键 + 四个排序键各是一排文字按钮，在窄左栏里会折成两行；
 * 收成两个原生下拉后固定一行，右侧顺便显示「N 篇 · 已显示 M」——
 * 分批深度第一次有了读数（此前只能靠滚到底才发现还有）。
 *
 * 两者正交，刻意不做成「筛选时退化成扁平」那种联动：筛了「PDF」而排列仍是「按文件夹」时，
 * 列表按文件夹分组、每组里只显示 PDF、空组自动隐藏——用户能一眼看到「这些 PDF 分别在
 * 哪些文件夹里」。加了联动反而多出一个「树和筛选打架」的状态要解释。
 */
import { ArrowUpDown } from 'lucide-react'
import { GROUP_OPTIONS, SORT_OPTIONS, type GroupBy, type SortKey } from './useDocQuery'

export interface ListToolbarProps {
  groupBy: GroupBy
  sort: SortKey
  onGroupBy: (g: GroupBy) => void
  onSort: (s: SortKey) => void
  /** 本次搜索有真命中（`rankOf.size > 0`）—— 决定「相关度」键出不出现在选项里 */
  showRelevance: boolean
  /** 当前筛选结果总条数（未受分批限制） */
  total: number
  /** 已渲染的行数（分批深度） */
  shown: number
}

const selectClass = 'bg-transparent text-[11px] font-medium text-foreground outline-none cursor-pointer max-w-24'

export function ListToolbar({
  groupBy, sort, onGroupBy, onSort, showRelevance, total, shown,
}: ListToolbarProps) {
  return (
    <div data-list-toolbar className="shrink-0 flex items-center gap-1 px-3 pb-1">
      <label className="flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[11px] text-disabled hover:bg-surface-hover">
        排列
        <select
          data-group-by-select
          value={groupBy}
          onChange={e => onGroupBy(e.target.value as GroupBy)}
          aria-label="排列方式"
          className={selectClass}
        >
          {GROUP_OPTIONS.map(o => (
            <option key={o.key} value={o.key} data-group-by={o.key}>{o.label}</option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[11px] text-disabled hover:bg-surface-hover">
        <ArrowUpDown size={11} className="text-disabled shrink-0" />
        排序
        <select
          data-sort-select
          value={sort}
          onChange={e => onSort(e.target.value as SortKey)}
          aria-label="排序方式"
          className={selectClass}
        >
          {SORT_OPTIONS.filter(o => !o.requiresRank || showRelevance).map(o => (
            <option key={o.key} value={o.key} data-sort-key={o.key}>{o.label}</option>
          ))}
        </select>
      </label>
      <span data-list-count className="ml-auto text-[10px] text-disabled shrink-0 tabular-nums">
        {total} 篇 · 已显示 {shown}
      </span>
    </div>
  )
}
