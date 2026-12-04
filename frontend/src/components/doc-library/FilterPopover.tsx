/**
 * 文档库筛选入口 —— 一个图标按钮 + 浮层，**两种密度共用**。
 *
 * 2026-12-04：原先详细模式有一个常驻的 `FilterArea`（默认 176px 高、内部再滚动），
 * 简略模式才用浮层 —— 同一件事两套外壳，且默认吃掉近 200px 列表高度。
 * 统一为浮层之后，当前生效的条件由浮层外的 `ActiveFilterChips` 常驻一行补回可见性。
 *
 * ⚠️ 浮层是**卸载式**的（`open && <div/>`），不是 CSS 隐藏：把 6 个小节留在 DOM 里
 * 会占掉「收起筛选」本该省下的全部空间；测试判据「浮层关闭时 `[data-filter-section]`
 * 数为 0」正是在钉住这一点。
 *
 * ⚠️ 浮层内小节每次打开都**恢复全展开**：它是用户主动点开的、高度自适应，
 * 把内容再藏一层等于让用户点两次才看到东西。这个开合状态**不落盘**（见
 * `docLibraryPrefs` 的头注释）—— 它是一次性动作，不是呈现偏好。
 */
import { useEffect, useRef, useState } from 'react'
import { SlidersHorizontal, X } from 'lucide-react'
import { useStore } from '../../store'
import { DateFilter, FolderFilter, TagFilter, TitleFilter, TranscribeFilter, TypeFilter, clearAllFilters } from './filters'
import { SECTION_IDS, type SectionId } from './docLibraryPrefs'

export interface FilterPopoverProps {
  /** 开合状态由父级持有：浮层外的已激活条件 chip 也能把它打开 */
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function FilterPopover({ open, onOpenChange }: FilterPopoverProps) {
  // 浮层内小节一律默认展开（每次打开重置）
  const [openSections, setOpenSections] = useState<string[]>([...SECTION_IDS])
  // 按钮 + 浮层的共同祖先：判断「点在内部还是外部」的界
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (open) setOpenSections([...SECTION_IDS])
  }, [open])

  // ⚠️ 点浮层外关闭走 **document 监听**，不是透明遮罩（2026-10-11 改）：
  // 本组件挂在文档库的 `<aside>` 里，而那个 aside 带 `backdrop-blur-[20px]`——
  // `backdrop-filter` 会**创建包含块**，把 `fixed` 后代锁进面板自身的大小，于是
  // `fixed inset-0` 遮罩实际只盖住侧栏那一条：点预览区根本关不掉浮层（模式 #67，
  // 与用户报的「浮层卡在文档栏里」同源）。而把浮层整个 Portal 到 body 也不可行——
  // 它是 `absolute` 定位于这个按钮的下拉，脱离 `relative` 父就失去定位基准。
  // 原注释担心的「点按钮本身也算外部」由 `contains` 解决：按钮在 rootRef 内。
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (rootRef.current?.contains(e.target as Node)) return
      onOpenChange(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open, onOpenChange])

  // ⚠️ 选择器返回**数字**：返回对象时 zustand 用 Object.is 比较，每次都算新对象 → 无限重渲染
  const activeCount = useStore(s =>
    (s.activeFolderId !== null ? 1 : 0) +
    (s.activeType ? 1 : 0) +
    (s.activeTranscribe ? 1 : 0) +
    (s.activeTags.length ? 1 : 0) +
    (s.titleFilter.trim() ? 1 : 0) +
    (s.dateFrom !== null || s.dateTo !== null ? 1 : 0),
  )

  const toggleSection = (id: SectionId) => setOpenSections(s =>
    s.includes(id) ? s.filter(x => x !== id) : [...s, id])
  const isOpen = (id: SectionId) => openSections.includes(id)

  return (
    <div ref={rootRef} className="relative shrink-0 flex">
      <button
        data-filter-popover-toggle
        onClick={() => onOpenChange(!open)}
        aria-expanded={open}
        className={`h-full flex items-center gap-1 px-2 rounded-lg transition-colors ${
          activeCount > 0 ? 'bg-accent/10 text-accent' : 'bg-surface text-muted hover:bg-surface-hover'
        }`}
        title="筛选"
      >
        <SlidersHorizontal size={14} />
        {activeCount > 0 && <span data-filter-badge className="text-[10px] font-medium">{activeCount}</span>}
      </button>

      {open && (
        <div
          data-filter-popover
          className="absolute right-0 top-full mt-1 z-50 w-[264px] max-h-[420px] overflow-y-auto rounded-xl border border-border-light bg-elevated shadow-2xl py-1"
        >
          <div className="flex items-center justify-between px-3 py-1">
            <span className="text-[11px] font-medium text-dimmed">筛选</span>
            <span className="flex items-center gap-2">
              {activeCount > 0 && (
                <button
                  data-filter-popover-clear
                  onClick={clearAllFilters}
                  className="text-[11px] text-muted hover:text-dimmed"
                >
                  清除全部
                </button>
              )}
              <button onClick={() => onOpenChange(false)} title="关闭">
                <X size={12} className="text-disabled hover:text-dimmed" />
              </button>
            </span>
          </div>
          <FolderFilter expanded={isOpen('folder')} onToggle={toggleSection} />
          <TypeFilter expanded={isOpen('type')} onToggle={toggleSection} />
          <TranscribeFilter expanded={isOpen('transcribe')} onToggle={toggleSection} />
          <TagFilter expanded={isOpen('tag')} onToggle={toggleSection} />
          <TitleFilter expanded={isOpen('title')} onToggle={toggleSection} />
          <DateFilter expanded={isOpen('date')} onToggle={toggleSection} />
        </div>
      )}
    </div>
  )
}
