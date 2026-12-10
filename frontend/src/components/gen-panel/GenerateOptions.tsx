import { useState, type ChangeEvent } from 'react'
import { ChevronDown, Camera, Upload, FileText, X, Globe } from 'lucide-react'
import { normalizeStyle, isFormatVisible, type TypeMeta } from './constants'
import { useStore } from '../../store'
import { saveReference } from '../../api/references'
import { getErrorMessage } from '../../api/core'
import { formatSize } from '../../lib/format'
// 能力位徽标映射：与设置页共用一份（见 lib/modelCaps.ts 的文件头说明）
import { capLabel } from '../../lib/modelCaps'

export interface EnabledModel {
  id: number; provider_id: string; model_name: string
  capabilities?: string[]
}
export interface Provider {
  id: string; name: string
}

/** 思考档位的三档定义（顺序即展示顺序；value 直接下发给后端） */
const EFFORT_TIERS: { value: 'low' | 'high' | 'max'; label: string }[] = [
  { value: 'low', label: '快速' },
  { value: 'high', label: '标准' },
  { value: 'max', label: '最强' },
]

interface Props {
  // 模型
  selectedModelId: number | null; setSelectedModelId: (v: number | null) => void
  enabledModels: EnabledModel[]; providers: Provider[]
  providerName: (pid: string) => string
  // 格式
  formatToc: boolean; setFormatToc: (v: boolean) => void
  formatLink: boolean; setFormatLink: (v: boolean) => void
  formatSummary: boolean; setFormatSummary: (v: boolean) => void
  formatScreenshot: boolean; setFormatScreenshot: (v: boolean) => void
  formatChart: boolean; setFormatChart: (v: boolean) => void
  // 追问卡片（笔记专属 —— 与图表同款：整理版原文不产出）
  formatFollowUp: boolean; setFormatFollowUp: (v: boolean) => void
  // PDF 专属格式
  formatFormulas: boolean; setFormatFormulas: (v: boolean) => void
  formatReferences: boolean; setFormatReferences: (v: boolean) => void
  // 文档图片
  formatImages: boolean; setFormatImages: (v: boolean) => void
  imageAnalyze: boolean; setImageAnalyze: (v: boolean) => void
  imageOptimize: boolean; setImageOptimize: (v: boolean) => void
  ocrEnabled: boolean; setOcrEnabled: (v: boolean) => void
  ocrModelId: number | null; setOcrModelId: (v: number | null) => void
  hasImageModel: boolean  // 当前模型是否支持多模态
  hasVideoModel: boolean  // 当前模型是否支持视频直传（capabilities 含 video）
  hasDocumentModel: boolean  // 当前模型是否支持 PDF 直传（capabilities 含 document）
  // PDF 直传（仅 PDF 且模型支持时可选）
  docDirect: boolean; setDocDirect: (v: boolean) => void
  // 联网检索（与「参考文件」并列的资料获取方式 —— 只注 notes）
  webSearch: boolean; setWebSearch: (v: boolean) => void
  // 思考强度（capabilities 含 reasoning 时才展示 —— 见下方渲染处的取舍说明）
  reasoningSupported: boolean
  reasoningEffort: 'low' | 'high' | 'max'; setReasoningEffort: (v: 'low' | 'high' | 'max') => void
  // 风格
  style: string; setStyle: (v: string) => void
  styleKeys: string[]
  // 生成产物
  selectedCore: string[]; setSelectedCore: (v: string[]) => void
  // VL 参数
  videoUnderstanding: boolean; setVideoUnderstanding: (v: boolean) => void
  videoDirect: boolean; setVideoDirect: (v: boolean) => void
  videoInterval: number; setVideoInterval: (v: number) => void
  videoMode?: "interval" | "keyframes"; setVideoMode?: (value: "interval" | "keyframes") => void
  screenshotCard?: boolean; setScreenshotCard?: (value: boolean) => void
  gridCols: number; setGridCols: (v: number) => void
  gridRows: number; setGridRows: (v: number) => void
  dedupeEnabled: boolean; setDedupeEnabled: (v: boolean) => void
  unitWidth: number; setUnitWidth: (v: number) => void
  unitHeight: number; setUnitHeight: (v: number) => void
  saveQuality: number; setSaveQuality: (v: number) => void
  frameQualityFilter: boolean; setFrameQualityFilter: (v: boolean) => void
  // 用户备注
  userNotes: string; setUserNotes: (v: string) => void
  notesExpanded: boolean; setNotesExpanded: (v: boolean) => void
  // 参考文件（内容已暂存后端，前端只持 id + 元信息；仅会话内）
  refFile: { id: string; name: string; size: number } | null
  setRefFile: (v: { id: string; name: string; size: number } | null) => void
  // 类型元数据（替代原来 7 个散落的布尔值）
  typeMeta: TypeMeta
}

export function GenerateOptions(props: Props) {
  const p = props
  const caps = useStore(s => s.capabilities)
  const addToast = useStore(s => s.addToast)
  const [refExpanded, setRefExpanded] = useState(false)
  const [refLoading, setRefLoading] = useState(false)
  // 风格档位默认收起：11 个档位平铺会占掉四行高度，而大多数用户只在换风格时点一次
  const [styleExpanded, setStyleExpanded] = useState(false)

  const handleRefFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    e.target.value = ''  // 允许重复选同一文件
    if (!f) return
    if (f.size > 1024 * 1024) {  // 与后端 MAX_REF_BYTES 同值（1MB，routers/references.py）
      addToast('参考文件超过 1MB，请精简后重试', 'error')
      return
    }
    setRefLoading(true)
    try {
      const content = await f.text()
      const { id } = await saveReference(f.name, content)
      p.setRefFile({ id, name: f.name, size: f.size })
      addToast(`已选择参考文件 ${f.name}`, 'success')
    } catch (err) {
      addToast(`参考文件暂存失败: ${getErrorMessage(err)}`, 'error')
    } finally {
      setRefLoading(false)
    }
  }

  const currentModel = p.enabledModels.find(m => m.id === p.selectedModelId)
  const isPolishedOnly = p.selectedCore.includes('polished') && !p.selectedCore.includes('notes')
  const isBoth = p.selectedCore.includes('notes') && p.selectedCore.includes('polished')

  // style 参数 normalize（兼容旧 meeting_minutes key）
  const normalizedStyle = normalizeStyle(p.style)

  return <>
    {/* 模型 */}
    <div>
      <span className="text-[11px] font-medium text-dimmed mb-1.5 block">模型</span>
      {(() => {
        // 图片类型：仅显示有多模态能力的模型
        // 文档类型：显示全部模型（用户可能想用多模态模型处理图片密集型 PDF）
        const filtered = p.typeMeta.isImage
          ? p.enabledModels.filter(m => m.capabilities?.includes('image'))
          : p.enabledModels
        if (filtered.length === 0 && p.typeMeta.isImage) {
          return <p className="text-[12px] text-warning">请先在设置中启用多模态模型（如 GPT-4o、Qwen-VL 等），并绑定到「图片处理」用途</p>
        }
        if (filtered.length === 0) {
          return <p className="text-[12px] text-dimmed">暂无可用模型，请在设置中启用并绑定到对应用途</p>
        }
        // 文档类型也会列出多模态模型（用「视觉」标记），方便用户选用
        return (
          <select value={p.selectedModelId || ''} onChange={e => p.setSelectedModelId(e.target.value ? Number(e.target.value) : null)}
            className="w-full px-2.5 py-1.5 bg-surface border border-border-default rounded-[10px] text-[12px] outline-none">
            <option value="">场景默认</option>
            {filtered.map(m => {
              const isImage = m.capabilities?.includes('image')
              return (
                <option key={m.id} value={m.id}>
                  {p.providerName(m.provider_id)} · {m.model_name}{isImage ? ' (视觉)' : ''}
                </option>
              )
            })}
          </select>
        )
      })()}
      {currentModel?.capabilities && (
        <div className="flex gap-1 mt-1.5">
          {currentModel.capabilities.map(c => (
            <span key={c} className="px-1.5 py-0.5 bg-surface-hover rounded-full text-[10px]">{capLabel(c)}</span>
          ))}
        </div>
      )}
    </div>

    {/* 链接/视频：笔记格式（Excel 不适用） */}
    {!p.typeMeta.isExcel && p.typeMeta.isMedia && (
      <div className="pt-2.5 border-t border-border-light">
        <span className="text-[11px] font-medium text-dimmed mb-1.5 block">笔记格式</span>
        <div className="space-y-1">
          {/* ⚠️ 逐项可见性一律走 `isFormatVisible`（= 后端 `AVAILABLE_OPTIONS` 能力表），
              不在 JSX 里另写 `isVideo`/`isMedia` 判据 —— 那正是 P0-01 的成因：
              UI 显示一个后端不认的项 = 用户勾了、提交时被静默抹掉。 */}
          {isFormatVisible('toc', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatToc} onChange={e => p.setFormatToc(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">目录</span></label>
          )}
          {isFormatVisible('link', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatLink} onChange={e => p.setFormatLink(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">原片跳转</span></label>
          )}
          {isFormatVisible('screenshot', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatScreenshot} onChange={e => p.setFormatScreenshot(e.target.checked)}
                className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">原片截图</span>
              <span className="text-[10px] text-disabled">在对应讲解旁保留真实画面，与 AI 画面理解分别控制</span>
            </label>
          )}
          {p.formatScreenshot && <label className="ml-5 flex items-center gap-1.5 text-[12px]">
            <input type="checkbox" checked={p.screenshotCard ?? false} onChange={e => p.setScreenshotCard?.(e.target.checked)} />
            将相关画面组合展示
          </label>}
          {isFormatVisible('summary', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatSummary} onChange={e => p.setFormatSummary(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">AI 总结</span></label>
          )}
          {isFormatVisible('chart', p.typeMeta) && (
            <label className={`flex items-center gap-1.5 ${isPolishedOnly ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
              <input type="checkbox" checked={p.formatChart} onChange={e => p.setFormatChart(e.target.checked)} disabled={isPolishedOnly} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">图表</span>
              {isPolishedOnly
                ? <span className="text-[10px] text-disabled">图表仅笔记产出</span>
                : <span className="text-[10px] text-disabled">AI 选结构（9 种）→ 本地绘制 PNG 嵌入</span>}</label>
          )}
          {isFormatVisible('followup', p.typeMeta) && (
            <label className={`flex items-center gap-1.5 ${isPolishedOnly ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
              <input type="checkbox" checked={p.formatFollowUp} onChange={e => p.setFormatFollowUp(e.target.checked)} disabled={isPolishedOnly} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">追问卡片</span>
              {isPolishedOnly
                ? <span className="text-[10px] text-disabled">追问仅笔记产出</span>
                : <span className="text-[10px] text-disabled">读完可点的问题，点了直接问 AI</span>}</label>
          )}
        </div>
      </div>
    )}

    {/* PDF 直传 — 仅 PDF 显示（Word/PPT/Excel/EPUB 的厂商支持未查证，不给假入口）。
        它管的是**材料怎么给模型**（输入），故与下方「笔记格式」（输出）分开成块。 */}
    {p.typeMeta.isPDF && (
      <div className="pt-2.5 border-t border-border-light">
        <span className="text-[11px] font-medium text-dimmed mb-1.5 block">材料输入方式</span>
        <label className={`flex items-center gap-1.5 ${p.hasDocumentModel ? 'cursor-pointer' : 'cursor-not-allowed'}`}
          title={!p.hasDocumentModel ? '当前模型不支持 PDF 直传' : '把 PDF 原件直接发给模型阅读，本地抽取的文本不进提示词'}>
          <input type="checkbox" checked={p.docDirect} onChange={e => p.setDocDirect(e.target.checked)}
            disabled={!p.hasDocumentModel} className="w-3.5 h-3.5 accent-accent disabled:opacity-30" />
          <Upload size={13} className="text-muted" />
          <span className={`text-[12px] ${!p.hasDocumentModel ? 'text-disabled' : ''}`}>PDF 直传模型处理</span>
          <span className="text-[10px] text-disabled">
            {p.hasDocumentModel ? '（原件发给模型，本地文本不进提示词）' : '需支持 PDF 直传的模型'}
          </span>
        </label>
        {p.docDirect && p.hasDocumentModel && (
          <p className="text-[11px] text-disabled ml-6 mt-1">
            转录 / 导出 / 搜索仍用本地抽取的文本，扫描件可能为空（生成不受影响）
          </p>
        )}
      </div>
    )}

    {/* 文本/文件/合成：简化格式（Excel 不适用）；epub 走独立解读管道，无图表勾选。
        ⚠️ `isComposite` 单列一支（2026-11-07）：它不在 `isDoc` 里（那是「文档解析类型」
        的集合，见 constants.ts），漏了它这一整块不渲染 —— 后端已经允许合成产物勾选
        目录/公式集/图表/追问，界面上却一个选项都看不到，勾不上也就提交不出。
        具体哪几项可见仍由 `isFormatVisible`（= 后端能力表）逐项裁定，这里只管区块开关。 */}
    {!p.typeMeta.isExcel && p.typeMeta.sourceType !== 'epub'
      && (p.typeMeta.sourceType === 'text' || p.typeMeta.isDoc || p.typeMeta.isComposite) && (
      <div className="pt-2.5 border-t border-border-light">
        <span className="text-[11px] font-medium text-dimmed mb-1.5 block">笔记格式</span>
        <div className="space-y-1">
          {isFormatVisible('toc', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatToc} onChange={e => p.setFormatToc(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">目录</span></label>
          )}
          {/* ⚠️ 此前这两项同包在 `{isPDF && <>…</>}` 里 —— 而能力表里 `formulas` 有
              **pdf/docx/pptx/text** 四类、`references` 只有 pdf。把「一组」当「一项」写，
              症状是 Word/PPT/文本下后端支持、UI 藏起来（P0-01 的目标形态）；
              若反过来只拆一半（留着 `isPDF` 给 formulas），则是「UI 显示、提交被抹掉」。 */}
          {isFormatVisible('formulas', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatFormulas} onChange={e => p.setFormatFormulas(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">公式集</span>
              <span className="text-[10px] text-disabled">LaTeX 独立汇总</span></label>
          )}
          {isFormatVisible('references', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatReferences} onChange={e => p.setFormatReferences(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">参考文献</span>
              <span className="text-[10px] text-disabled">BibTeX + 可读列表</span></label>
          )}
          {isFormatVisible('summary', p.typeMeta) && (
            <label className="flex items-center gap-1.5 cursor-pointer">
              <input type="checkbox" checked={p.formatSummary} onChange={e => p.setFormatSummary(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">AI 总结</span></label>
          )}
          {isFormatVisible('chart', p.typeMeta) && (
            <label className={`flex items-center gap-1.5 ${isPolishedOnly ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
              <input type="checkbox" checked={p.formatChart} onChange={e => p.setFormatChart(e.target.checked)} disabled={isPolishedOnly} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">图表</span>
              {isPolishedOnly
                ? <span className="text-[10px] text-disabled">图表仅笔记产出</span>
                : <span className="text-[10px] text-disabled">AI 选结构（9 种）→ 本地绘制 PNG 嵌入</span>}</label>
          )}
          {isFormatVisible('followup', p.typeMeta) && (
            <label className={`flex items-center gap-1.5 ${isPolishedOnly ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
              <input type="checkbox" checked={p.formatFollowUp} onChange={e => p.setFormatFollowUp(e.target.checked)} disabled={isPolishedOnly} className="w-3.5 h-3.5 accent-accent" />
              <span className="text-[12px]">追问卡片</span>
              {isPolishedOnly
                ? <span className="text-[10px] text-disabled">追问仅笔记产出</span>
                : <span className="text-[10px] text-disabled">读完可点的问题，点了直接问 AI</span>}</label>
          )}
          {isFormatVisible('images', p.typeMeta) && (
            <>
              {/* 三个正交维度，独立组合，互不依赖：
                  保留图片引用 / OCR 提取文字 / AI 分析图片 可任意搭配 */}
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={p.formatImages} onChange={e => p.setFormatImages(e.target.checked)}
                  className="w-3.5 h-3.5 accent-accent" />
                <span className="text-[12px]">保留文档图片</span>
                <span className="text-[10px] text-disabled">笔记中保留 ![](assets/xxx) 图片引用</span></label>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={p.ocrEnabled} onChange={e => p.setOcrEnabled(e.target.checked)}
                  className="w-3.5 h-3.5 accent-accent" />
                <span className="text-[12px]">OCR 提取图中文字</span>
                <span className="text-[10px] text-disabled">先用 OCR 模型识别图片内容插入原文，再交给文本模型生成</span>
              </label>
              {p.ocrEnabled && (
                <div className="ml-10">
                  <span className="text-[11px] text-dimmed mb-1 block">OCR 模型</span>
                  {(() => {
                    const ocrModels = p.enabledModels.filter(m => m.capabilities?.includes('image'))
                    if (ocrModels.length === 0) return <p className="text-[12px] text-warning">暂无可用 OCR 模型，请在设置中启用视觉模型</p>
                    return (
                      <select value={p.ocrModelId || ''} onChange={e => p.setOcrModelId(e.target.value ? Number(e.target.value) : null)}
                        className="w-full px-3 py-1.5 bg-surface border border-border-default rounded-[10px] text-[12px] outline-none">
                        <option value="">选择 OCR 模型</option>
                        {ocrModels.map(m => (
                          <option key={m.id} value={m.id}>{p.providerName(m.provider_id)} · {m.model_name}</option>
                        ))}
                      </select>
                    )
                  })()}
                </div>
              )}
              <label className={`flex items-center gap-1.5 ${p.hasImageModel ? 'cursor-pointer' : 'cursor-not-allowed'}`}>
                <input type="checkbox" checked={p.imageAnalyze} onChange={e => p.setImageAnalyze(e.target.checked)}
                  disabled={!p.hasImageModel} className="w-3.5 h-3.5 accent-accent disabled:opacity-30" />
                <span className={`text-[12px] ${!p.hasImageModel ? 'text-disabled' : ''}`}>AI 分析图片</span>
                <span className="text-[10px] text-disabled">
                  {p.hasImageModel ? '图片发给多模态 LLM 做视觉理解' : '需多模态模型（当前模型不支持图片）'}
                </span></label>
              {p.imageAnalyze && (
                <label className="flex items-center gap-1.5 cursor-pointer ml-10">
                  <input type="checkbox" checked={p.imageOptimize} onChange={e => p.setImageOptimize(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
                  <span className="text-[12px]">图片预处理</span>
                  <span className="text-[10px] text-disabled">PIL 缩放（长边≤1024px），省 Token</span>
                </label>
              )}
            </>
          )}
        </div>
      </div>
    )}

    {/* 生成产物 — 非图片类型，从注册表动态渲染 */}
    {!p.typeMeta.isImage && p.typeMeta.coreProducts.length > 0 && (
      <div className="pt-2.5 border-t border-border-light">
        <span className="text-[11px] font-medium text-dimmed mb-1.5 block">生成产物</span>
        <div className="space-y-1">
          {p.typeMeta.coreProducts.map(prod => {
            const checked = p.selectedCore.includes(prod.name)
            const toggle = () => {
              if (checked) p.setSelectedCore(p.selectedCore.filter(n => n !== prod.name))
              else p.setSelectedCore([...p.selectedCore, prod.name])
            }
            return (
              <label key={prod.name} className="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={checked} onChange={toggle}
                  className="w-3.5 h-3.5 accent-accent" />
                <span className="text-[12px]">{prod.label}</span>
              </label>
            )
          })}
        </div>
      </div>
    )}

    {/* 思考强度 — 仅标注了 reasoning 能力的模型可见。
        ⚠️ 取舍：不支持时**整块不渲染**，而不是像「AI 分析图片」那样灰掉加提示 ——
        后者是用户主动要开的功能（他要的是「为什么不能开」），而档位是模型的固有属性，
        给不支持的模型挂一个灰块只是噪音。 */}
    {p.reasoningSupported && (
      <div className="pt-2.5 border-t border-border-light">
        <span className="text-[11px] font-medium text-dimmed mb-1.5 block">思考强度</span>
        <div className="flex gap-1">
          {EFFORT_TIERS.map(t => (
            <button key={t.value} onClick={() => p.setReasoningEffort(t.value)}
              className={`px-2.5 py-1 text-[12px] rounded-full font-medium transition-colors ${p.reasoningEffort === t.value ? 'bg-accent text-on-accent' : 'text-dimmed hover:bg-surface-hover'}`}>
              {t.label}</button>
          ))}
        </div>
        <p className="text-[10px] text-disabled mt-1">
          {p.reasoningEffort === 'max'
            ? '笔记与整理版都用最高档（更慢）'
            : isPolishedOnly
              ? '整理版固定快速整理；选「最强」才会深度思考'
              : '笔记深度思考；整理版保持快速'}
        </p>
      </div>
    )}

    {/* AI 画面理解 — 视频专属 */}
    {p.typeMeta.isVideo && (
      <div className="pt-2.5 border-t border-border-light">
        <span className="text-[11px] font-medium text-dimmed mb-1.5 block">AI 画面理解</span>
        <span className="text-[10px] text-disabled block -mt-1 mb-1.5">截取视频画面发给多模态模型辅助分析</span>
        {!p.hasImageModel && (
          <p className="text-[11px] text-warning mb-2">需多模态模型（当前模型不支持图片），请在设置中启用</p>
        )}
        <label className={`flex items-center gap-1.5 mb-2 ${p.hasImageModel ? 'cursor-pointer' : 'cursor-not-allowed'}`}>
          <input type="checkbox" checked={p.videoUnderstanding} onChange={e => p.setVideoUnderstanding(e.target.checked)}
            disabled={!p.hasImageModel} className="w-3.5 h-3.5 accent-accent disabled:opacity-30" />
          <Camera size={13} className="text-muted" />
          <span className={`text-[12px] ${!p.hasImageModel ? 'text-disabled' : ''}`}>启用</span>
        </label>
        {p.videoUnderstanding && !p.videoDirect && (
          <label className="mb-3 block text-[12px]">
            查看方式
            <select className="mt-1 w-full rounded border border-border-default bg-surface p-2"
              value={p.videoMode ?? 'interval'} onChange={event => p.setVideoMode?.(event.target.value as 'interval' | 'keyframes')}>
              <option value="keyframes">按需查看关键片段</option>
              <option value="interval">按固定间隔查看全片</option>
            </select>
            <span className="mt-1 block text-[11px] text-muted">用于理解视频内容；需要在产物里保留画面时勾选「原片截图」。自动选帧需要复核，会增加视觉模型调用。</span>
          </label>
        )}
        {/* 视频直传模型处理：选中模型支持 video 时才可选（方案 §5.1） */}
        <label className={`flex items-center gap-1.5 mb-2 ${p.hasVideoModel ? 'cursor-pointer' : 'cursor-not-allowed'}`}
          title={!p.hasVideoModel ? '当前模型不支持视频直传' : '视频直接传给模型（服务端抽帧），无需本地截帧'}>
          <input type="checkbox" checked={p.videoDirect} onChange={e => p.setVideoDirect(e.target.checked)}
            disabled={!p.hasVideoModel || !p.videoUnderstanding} className="w-3.5 h-3.5 accent-accent disabled:opacity-30" />
          <Upload size={13} className="text-muted" />
          <span className={`text-[12px] ${!p.hasVideoModel || !p.videoUnderstanding ? 'text-disabled' : ''}`}>视频直传模型处理</span>
          <span className="text-[10px] text-disabled">（服务端抽帧，无需本地截帧）</span>
        </label>
        {p.videoUnderstanding && p.hasVideoModel && !p.videoDirect && (
          <p className="text-[11px] text-disabled -mt-1 mb-2">直传开启时无需本地截帧，下方截图参数将置灰</p>
        )}
        {p.videoUnderstanding && p.videoMode !== "keyframes" && (
          <div className={`space-y-2 pl-6 border-l-2 border-accent/20 ${p.videoDirect ? 'opacity-40 pointer-events-none' : ''}`} aria-disabled={p.videoDirect}>
            <div>
              <label className="text-[11px] text-muted block mb-0.5">截图间隔（秒）</label>
              <input type="number" value={p.videoInterval} onChange={e => p.setVideoInterval(Math.max(1, Math.min(30, +e.target.value)))}
                className="w-20 px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none" />
            </div>
            <div>
              <label className="text-[11px] text-muted block mb-0.5">拼图尺寸（列 × 行）</label>
              <div className="flex items-center gap-1">
                <input type="number" value={p.gridCols} onChange={e => p.setGridCols(Math.max(1, Math.min(10, +e.target.value)))}
                  className="w-14 px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none" />
                <span className="text-[12px] text-disabled">×</span>
                <input type="number" value={p.gridRows} onChange={e => p.setGridRows(Math.max(1, Math.min(10, +e.target.value)))}
                  className="w-14 px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none" />
              </div>
            </div>
            <details className="text-[11px] text-muted">
              <summary className="cursor-pointer hover:text-dimmed">高级设置</summary>
              <div className="mt-2 space-y-2">
                <div>
                  <label className="text-[11px] text-muted block mb-0.5">单帧分辨率</label>
                  <div className="flex items-center gap-1">
                    <input type="number" value={p.unitWidth} onChange={e => p.setUnitWidth(Math.max(160, Math.min(1920, +e.target.value)))}
                      className="w-14 px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none" />
                    <span className="text-[12px] text-disabled">×</span>
                    <input type="number" value={p.unitHeight} onChange={e => p.setUnitHeight(Math.max(120, Math.min(1080, +e.target.value)))}
                      className="w-14 px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none" />
                  </div>
                </div>
                <div>
                  <label className="text-[11px] text-muted block mb-0.5">JPEG 质量</label>
                  <input type="number" value={p.saveQuality} onChange={e => p.setSaveQuality(Math.max(1, Math.min(100, +e.target.value)))}
                    className="w-20 px-2 py-1.5 bg-surface border border-border-default rounded-lg text-[12px] outline-none" />
                </div>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={p.dedupeEnabled} onChange={e => p.setDedupeEnabled(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
                  <span className="text-[11px]">相邻重复帧去重</span></label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={p.frameQualityFilter} onChange={e => p.setFrameQualityFilter(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
                  <span className="text-[11px]">帧质量过滤（跳过模糊/纯色帧）</span></label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={p.imageOptimize} onChange={e => p.setImageOptimize(e.target.checked)} className="w-3.5 h-3.5 accent-accent" />
                  <span className="text-[11px]">图片预处理（PIL 缩放 ≤1024px，省 Token）</span></label>
              </div>
            </details>
          </div>
        )}
      </div>
    )}

    {/* 风格 — 仅 notes / both 模式显示；polished only 隐藏。
        默认收起：11 个档位平铺占四行，而换风格是低频操作。
        收起时要能看出当前选的是哪一档，否则用户会以为「没选风格」。 */}
    {!isPolishedOnly && (p.typeMeta.isMedia || p.typeMeta.sourceType === 'text' || p.typeMeta.isDoc) && (
      <div className="pt-2.5 border-t border-border-light">
        <button type="button" onClick={() => setStyleExpanded(!styleExpanded)}
          aria-expanded={styleExpanded}
          className="flex items-center gap-1.5 text-[12px] font-medium text-dimmed hover:text-foreground transition-colors">
          <ChevronDown size={12} className={`transition-transform ${styleExpanded ? '' : '-rotate-90'}`} />
          <span>{isBoth ? '笔记风格' : '风格'}</span>
          {!styleExpanded && (
            <span className="px-1.5 py-px rounded-full text-[10px] leading-tight bg-accent/15 text-accent">
              {caps?.styleLabels?.[p.style] || caps?.styleLabels?.[normalizedStyle] || normalizedStyle}
            </span>
          )}
        </button>
        {styleExpanded && (
          <>
            <div className="flex gap-1 flex-wrap mt-2">
              {p.styleKeys.map(s => (
                <button key={s} type="button"
                  onClick={() => { p.setStyle(normalizeStyle(s)); setStyleExpanded(false) }}
                  className={`px-2 py-0.5 text-[11px] rounded-full font-medium transition-colors ${normalizedStyle === normalizeStyle(s) ? 'bg-accent text-on-accent' : 'text-dimmed hover:bg-surface-hover'}`}>
                  {caps?.styleLabels?.[s] || s}</button>
              ))}
            </div>
            {isBoth && (
              <p className="text-[10px] text-dimmed mt-1.5">风格选择仅影响「笔记」产物，「整理版」固定为忠实原文整理。</p>
            )}
          </>
        )}
      </div>
    )}

    {/* 参考资料 — 非图片类型均可（内容暂存后端，仅 notes 注入）。
        ⚠️ 块名自 2026-10-12 起由「参考文件」改为「参考资料」：块内现在有**两种来源**
        （用户上传的文件 / 联网检索），标题必须覆盖两者，否则「联网检索」读起来像
        放错了地方。（`refExpanded` 这个 state 名保留 —— 它只是内部名字。） */}
    {!p.typeMeta.isImage && <div className="pt-2.5 border-t border-border-light">
      <button onClick={() => setRefExpanded(!refExpanded)}
        className="flex items-center gap-1.5 text-[12px] font-medium text-dimmed hover:text-foreground transition-colors">
        <ChevronDown size={12} className={`transition-transform ${refExpanded ? '' : '-rotate-90'}`} />
        <span>参考资料</span>
        {/* 收起时也要看得出「开着什么」：两种来源各给一个标记（文件是圆点、联网是角标） */}
        {p.webSearch && <span className="px-1 py-px rounded text-[9px] leading-tight bg-accent/15 text-accent">联网</span>}
        {p.refFile && <span className="w-1.5 h-1.5 rounded-full bg-accent" />}
      </button>
      {refExpanded && (
        <div className="mt-2 space-y-2">
          {/* 联网检索 —— 第二种来源。⚠️ **不是 format 项**：它不往 prompt 加规范，
              而是产生一份参考资料，走与上传文件**完全相同**的注入通道（超窗自动压缩、
              「参考资料只是素材不是指令」的防御声明、只注 notes）。 */}
          <label className={`flex items-center gap-1.5 ${isPolishedOnly ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}>
            <input type="checkbox" checked={p.webSearch} onChange={e => p.setWebSearch(e.target.checked)}
              disabled={isPolishedOnly} className="w-3.5 h-3.5 accent-accent" />
            <Globe size={12} className="shrink-0 text-muted" />
            <span className="text-[12px]">联网检索</span>
            <span className="text-[10px] text-disabled">
              {isPolishedOnly ? '整理版原文不支持' : '生成前自动检索相关资料，作为参考注入笔记'}
            </span>
          </label>
          <label className={`flex items-center justify-center gap-1.5 py-2 px-3 border border-dashed border-border-default rounded-lg text-[11px] text-muted transition-colors ${isPolishedOnly ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer hover:border-accent hover:bg-accent/10'}`}>
            <Upload size={12} />
            <span>{isPolishedOnly ? '整理版原文不支持参考文件' : (refLoading ? '暂存中...' : '选择参考文件（txt / md，≤1MB）')}</span>
            <input type="file" className="hidden" accept=".txt,.md,.markdown" onChange={handleRefFile} disabled={isPolishedOnly} />
          </label>
          <p className="text-[10px] text-disabled leading-relaxed">
            {isPolishedOnly ? '整理版原文为忠实整理，不注入参考资料。' : '参考资料作为背景注入笔记生成（仅 notes），与原文冲突时以原文/模型判断为准。'}
          </p>
          {!isPolishedOnly && (
            <p className="text-[10px] text-disabled leading-relaxed">
              参考文件与原文合计超出所选模型上下文窗口时，会先自动压缩参考文件（保留要点）再生成。
            </p>
          )}
          {p.refFile && (
            <div className="flex items-center gap-1.5 px-2.5 py-1.5 bg-surface border border-border-default rounded-lg text-[12px]">
              <FileText size={12} className="shrink-0 text-muted" />
              <span className="flex-1 min-w-0 truncate text-dimmed">{p.refFile.name}</span>
              <span className="text-[10px] text-disabled shrink-0">{formatSize(p.refFile.size)}</span>
              <button onClick={() => p.setRefFile(null)} aria-label="移除参考文件"
                className="text-muted hover:text-red-500 shrink-0">
                <X size={12} />
              </button>
            </div>
          )}
        </div>
      )}
    </div>}

    {/* 用户备注 / 分析指引 — 非图片类型均可 */}
    {!p.typeMeta.isImage && <div className="pt-2.5 border-t border-border-light">
      <button onClick={() => p.setNotesExpanded(!p.notesExpanded)}
        className="flex items-center gap-1.5 text-[12px] font-medium text-dimmed hover:text-foreground transition-colors">
        <ChevronDown size={12} className={`transition-transform ${p.notesExpanded ? '' : '-rotate-90'}`} />
        <span>{p.typeMeta.isExcel ? '分析指引' : '用户备注'}</span>
        {p.userNotes.trim() && <span className="w-1.5 h-1.5 rounded-full bg-accent" />}
      </button>
      {p.notesExpanded && (
        <textarea value={p.userNotes}
          onChange={e => { if (!isPolishedOnly) p.setUserNotes(e.target.value) }}
          disabled={isPolishedOnly}
          placeholder={p.typeMeta.isExcel
            ? '输入你的分析要求：关注哪些指标？需要什么对比维度？有什么假设需要验证？…'
            : isPolishedOnly
              ? '整理版原文不接受备注（仅「笔记」生成时可填）'
              : p.refFile
                ? '说明参考文件来源与用途，如：来自视频评论区，请参考其中的讨论角度'
                : '输入你的备注、上下文或特殊要求，AI 生成时会参考这些信息…'}
          rows={3}
          className="w-full mt-2 px-2.5 py-2 bg-surface border border-border-default rounded-lg text-[12px] outline-none resize-none placeholder:text-disabled disabled:opacity-50" />
      )}
    </div>}
  </>
}
