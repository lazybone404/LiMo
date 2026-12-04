/**
 * 文档库筛选入口 —— 一个按钮 + 浮层，**两种密度共用**。
 *
 * 2026-12-04：原先详细模式有一个常驻的 `FilterArea`（默认 176px 高、内部再滚动），
 * 简略模式才用浮层 —— 同一件事两套外壳，且默认吃掉近 200px 列表高度。
 * 统一为浮层之后，当前生效的条件由浮层外的 `ActiveFilterChips` 常驻一行补回可见性。
 *
 * ⚠️ 浮层走 **Portal + `position: fixed` + 按按钮 rect 算坐标**，不再用
 * `absolute` 挂在按钮上。历史结论「absolute 下拉不能 Portal（会失去定位基准）」
 * 说的是**不传坐标**的 Portal；这里坐标由 `getBoundingClientRect` 现算，反而避开了
 * 文档库 `<aside>` 的 `backdrop-filter`（创建包含块，会把 fixed 后代锁进面板）
 * 与面板自身的 `overflow` 裁剪 —— 面板贴着屏幕边时，旧实现有一部分永远在屏幕外，
 * 用户也没法把它拖回来。现在坐标被夹在视口内，宽度放宽到 320px，下方不够高就向上展开。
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
import { createPortal } from 'react-dom'
import { SlidersHorizontal, X } from 'lucide-react'
import { useStore } from '../../store'
import { DateFilter, FolderFilter, ProductFilter, TagFilter, TitleFilter, TranscribeFilter, TypeFilter, clearAllFilters } from './filters'
import { SECTION_IDS, type SectionId } from './docLibraryPrefs'

export interface FilterPopoverProps {
  /** 开合状态由父级持有：浮层外的已激活条件 chip 也能把它打开 */
  open: boolean
  onOpenChange: (open: boolean) => void
}

const PANEL_W = 320
const GAP = 4
const MARGIN = 8

interface PanelPos {
  left: number
  width: number
  maxHeight: number
  top?: number
  bottom?: number
}

export function FilterPopover({ open, onOpenChange }: FilterPopoverProps) {
  // 浮层内小节一律默认展开（每次打开重置）
  const [openSections, setOpenSections] = useState<string[]>([...SECTION_IDS])
  const [pos, setPos] = useState<PanelPos | null>(null)
  // 按钮 + 浮层的共同祖先：判断「点在内部还是外部」的界。浮层已 Portal，故另存 ref。
  const rootRef = useRef<HTMLDivElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (open) setOpenSections([...SECTION_IDS])
  }, [open])

  // 按按钮位置算浮层坐标，并夹在视口内；下方空间不足时向上展开。
  useEffect(() => {
    if (!open) return
    const calc = () => {
      const btn = rootRef.current?.querySelector('[data-filter-popover-toggle]') as HTMLElement | null
      if (!btn) return
      const r = btn.getBoundingClientRect()
      const below = window.innerHeight - r.bottom - GAP - MARGIN
      const above = r.top - GAP - MARGIN
      const down = below >= 280 || below >= above
      const maxHeight = Math.max(160, Math.min(460, down ? below : above))
      let left = r.right - PANEL_W
      left = Math.min(Math.max(MARGIN, left), window.innerWidth - PANEL_W - MARGIN)
      const width = Math.min(PANEL_W, window.innerWidth - MARGIN * 2)
      setPos(down
        ? { left, width, maxHeight, top: r.bottom + GAP }
        : { left, width, maxHeight, bottom: window.innerHeight - r.top + GAP })
    }
    calc()
    window.addEventListener('resize', calc)
    // 面板滚动、页面滚动都会让按钮 rect 变化；capture 才能收到内层滚动容器的 scroll
    window.addEventListener('scroll', calc, true)
    return () => {
      window.removeEventListener('resize', calc)
      window.removeEventListener('scroll', calc, true)
    }
  }, [open])

  // 点浮层外关闭走 document 监听（不是透明遮罩：`backdrop-filter` 会把 fixed
  // 遮罩锁进侧栏，见文件头）。按钮与浮层都在「内部」的判定里。
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node
      if (rootRef.current?.contains(t) || panelRef.current?.contains(t)) return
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
    (s.activeProduct ? 1 : 0) +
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

      {open && pos && createPortal(
        <div
          ref={panelRef}
          data-filter-popover
          style={{
            position: 'fixed',
            left: pos.left,
            width: pos.width,
            maxHeight: pos.maxHeight,
            ...(pos.top !== undefined ? { top: pos.top } : { bottom: pos.bottom }),
          }}
          className="z-50 overflow-y-auto rounded-xl border border-border-light bg-elevated shadow-2xl py-1"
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
          <ProductFilter expanded={isOpen('product')} onToggle={toggleSection} />
          <TagFilter expanded={isOpen('tag')} onToggle={toggleSection} />
          <TitleFilter expanded={isOpen('title')} onToggle={toggleSection} />
          <DateFilter expanded={isOpen('date')} onToggle={toggleSection} />
        </div>,
        document.body,
      )}
    </div>
  )
}
