/**
 * 文档库偏好 — 排序 / 密度 / 排列方式 / 分组折叠（localStorage，同 genPrefs 的手写模式）。
 *
 * ⚠️ 只持久化「用户显式选过」的**呈现偏好**。筛选条件（搜索词/类型/标签/文件夹/标题/日期）
 * **不持久化**：下次打开应用时若还带着上次的筛选，用户会以为「文档库空了」——那是最难自查的一类故障。
 * 分界线是「这一项会不会让用户看到一份不完整的列表」：密度、排列方式、分组折叠都不会。
 *
 * ⚠️ 2026-12-04：常驻筛选区已删除，筛选统一走 `FilterPopover`。因此
 * `filterCollapsed` / `filterAreaHeight` / `expandedSections` 三个字段一并移除；
 * 旧 localStorage 里的这些键会被浅合并忽略，不需要迁移脚本。
 * 浮层内各小节的开合只活在会话内（见 `FilterPopover`），不再落盘 ——
 * 它是一次性展开/收起的临时动作，不是「下次打开也这样」的呈现偏好。
 */
import type { SortKey, GroupBy } from './useDocQuery'

/** 行密度：detailed = 现有卡片；compact = 30px 单行 */
export type Density = 'detailed' | 'compact'

export interface DocLibraryPrefs {
  /**
   * 结构版本号 —— 目前**只写不判**：浅合并 `{...DEFAULTS, ...raw}` 已能向后兼容
   * （旧值缺字段 = 取默认），它只是将来「某个字段语义变了需要作废旧值时」的锚点。
   */
  version: number
  sort: SortKey
  density: Density
  groupBy: GroupBy
  /**
   * 被**收起**的列表分组 key（存「收起的」→ 新出现的组默认展开，符合预期）。
   *
   * ⚠️ 与筛选小节的开合**刻意分开**：分组头是新数据（新建的文件夹、刚出现的类型），
   * 用户会预期它就在那儿、看得见，故存「收起的」而不是「展开的」。
   */
  collapsedGroups: string[]
}

export const PREFS_VERSION = 1

/**
 * 筛选小节的 id —— 顺序即渲染顺序（按使用频次排：文件夹范围 → 类型 → 正文状态 →
 * 生成产物 → 标签 → 标题 → 日期）。
 * 放这里而不是 filters.tsx，是因为 `FilterPopover` 要用它生成「默认全展开」的顺序；
 * 「有哪些小节」写两处，早晚会有一边漏改。
 */
export const SECTION_IDS = ['folder', 'type', 'transcribe', 'product', 'tag', 'title', 'date'] as const
export type SectionId = typeof SECTION_IDS[number]

const DEFAULTS: DocLibraryPrefs = {
  version: PREFS_VERSION,
  sort: 'date',
  density: 'detailed',
  groupBy: 'folder',
  collapsedGroups: [],
}

const KEY = 'mbw_docLibPrefs'

export function loadDocLibraryPrefs(): DocLibraryPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || '{}')
    return { ...DEFAULTS, ...raw }
  } catch {
    return { ...DEFAULTS }
  }
}

export function saveDocLibraryPrefs(prefs: Partial<DocLibraryPrefs>) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...loadDocLibraryPrefs(), ...prefs }))
  } catch {
    // 配额超限 / 隐私模式：静默失败（偏好丢失不影响功能）
  }
}

/**
 * 列表的「停留位置」—— 滚动到了哪里、已分批加载到第几条。
 *
 * ⚠️ 与 `DocLibraryPrefs` **分开存**：它每次滚动都会变，不能走 `patchPrefs`
 * （那条路径会 `setState` 并整份写盘，滚动时逐帧写 localStorage 没有意义）。
 * 保存由 `DocLibrary` 的滚动回调节流 200ms 完成，卸载时再补一次。
 *
 * ⚠️ `sig` 是保存时的筛选/排序签名：筛选条件**刻意不持久化**（见文件头），
 * 所以重启后默认视图与保存时的视图可能不是同一份列表 —— 签名不一致就不恢复，
 * 否则会把「上次在 PDF 筛选里滚到的位置」套到全库列表上。
 */
export interface DocLibraryView {
  scrollTop: number
  /** 分批渲染深度（已渲染条数）；小于 PAGE_SIZE 或缺失时按 store 默认值 */
  limit: number
  sig: string
}

const VIEW_KEY = 'mbw_docLibView'

const EMPTY_VIEW: DocLibraryView = { scrollTop: 0, limit: 0, sig: '' }

export function loadDocLibraryView(): DocLibraryView {
  try {
    const raw = JSON.parse(localStorage.getItem(VIEW_KEY) || '{}')
    return {
      scrollTop: Math.max(0, Number(raw.scrollTop) || 0),
      limit: Math.max(0, Math.floor(Number(raw.limit) || 0)),
      sig: typeof raw.sig === 'string' ? raw.sig : '',
    }
  } catch {
    return { ...EMPTY_VIEW }
  }
}

export function saveDocLibraryView(view: DocLibraryView) {
  try {
    localStorage.setItem(VIEW_KEY, JSON.stringify(view))
  } catch {
    // 配额超限 / 隐私模式：静默失败（位置丢失不影响功能）
  }
}
