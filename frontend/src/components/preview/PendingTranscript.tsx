/**
 * PendingTranscript — 「只收纳了、正文还没提取」的文档在预览区看到的那张卡片。
 *
 * ## 它取代的是「占位正文」的渲染
 *
 * 收纳模式下 `rawText` 是一段占位 Markdown（`<!-- limo-pending:… -->` + 一句说明），
 * 直接渲染出来是**完全正常的内容块** —— 用户会以为转录已经完成了，往下找生成按钮，
 * 然后再被生成前置拦截挡一次。所以 `PreviewArea` 的 `case 'transcript'` 在**所有
 * 分支之前**判 `transcribeState === 'pending'`，命中就交到这里。
 *
 * ## 转录动作走 `useStartTranscription`，不自己调接口
 *
 * 「转录完要把 `docs` 里这条改回 `done`」这件事有两个入口（这里是新的那个，
 * 另一个是生成面板的「⟳ 重新转录」）。两份实现迟早会分叉，而分叉的形态是
 * 「后端已写回真正文、预览区也显示了，列表徽章还挂着『待转录』」—— 没有地方报错。
 * 所以只留一份，见 `hooks/useStartTranscription.ts`。
 *
 * ⚠️ **转录进行中时这个组件不会渲染**：`PreviewArea::isViewProcessing` 排在前面，
 * transcript tab 的 `processingKinds` 含 `'retranscribe'` ⇒ 那时显示的是
 * `ProcessingPlaceholder`（带已用时）。这里只管**空闲态**，不必自己维护进度条。
 */
import { useRef, useState } from 'react'
import { useStore } from '../../store'
import { FileSearch } from 'lucide-react'
import type { DocEntry } from '../../api/core'
import { EmptyState } from './EmptyState'
import { applyTranscriptionResult, useStartTranscription } from '../../hooks/useStartTranscription'
import { importVideoSubtitles } from '../../api/transcripts'
import { getErrorMessage } from '../../api/client'

export function PendingTranscript({ doc }: { doc: DocEntry }) {
  const { start } = useStartTranscription()
  // 失败只在卡片里说一句，不再往上抛 —— 面板那边的红框是生成面板的形态，
  // 这张卡片自己有地方放这句话。
  const [error, setError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const subtitleInput = useRef<HTMLInputElement>(null)
  const readers = useStore(state => state.capabilities?.frameSubtitle)
  const [readerId, setReaderId] = useState(() => localStorage.getItem('limo-frame-subtitle-reader') ?? '')
  const selected = readers?.find(reader => reader.id === readerId) ?? readers?.[0]
  const [showConfirm, setShowConfirm] = useState(false)

  function startFrameSubtitle() {
    if (!selected) return
    localStorage.setItem('limo-frame-subtitle-reader', selected.id)
    setShowConfirm(false)
    setError(null)
    void start(doc.id, {
      frameSubtitle: { executor: selected.id, confirmNetwork: selected.network },
      onError: setError,
      successToast: '画面字幕识别完成',
    })
  }

  async function importSubtitles(file: File) {
    setError(null)
    setUploading(true)
    try {
      await importVideoSubtitles(doc.id, file)
      await applyTranscriptionResult(doc.id)
    } catch (err) {
      setError(getErrorMessage(err))
    } finally {
      setUploading(false)
    }
  }

  return (
    <EmptyState
      icon={<FileSearch size={50} className="text-disabled mx-auto opacity-20" />}
      title={<h1 className="text-[22px] font-semibold">这篇已经收进来了，正文还没提取</h1>}
      description={
        doc.transcribePendingReason ?? <>
          导入时只做了收纳（视频默认如此，可在设置里改成导入即转录）。
          <br />
          点下面的按钮会重新拉取原始内容并提取正文，之后就能生成笔记了。
        </>
      }
      hint={error ? <span className="text-warning">{error}</span> : undefined}
      action={
        <div className="flex flex-col items-center gap-3">
          <div className="flex flex-wrap justify-center gap-2">
          <button
            disabled={uploading}
            onClick={() => {
              setError(null)
              void start(doc.id, { onError: setError, successToast: '转录完成' })
            }}
            className="px-5 py-2 text-[13px] font-medium text-accent bg-accent/10 rounded-lg hover:bg-accent/20 transition-colors"
          >
            ▶ 开始转录
          </button>
          {doc.sourceType === 'video' && (
            <>
              <input
                ref={subtitleInput}
                type="file"
                accept=".srt"
                hidden
                onChange={event => {
                  const file = event.currentTarget.files?.[0]
                  event.currentTarget.value = ''
                  if (file) void importSubtitles(file)
                }}
              />
              <button
                disabled={uploading}
                onClick={() => subtitleInput.current?.click()}
                className="px-5 py-2 text-[13px] font-medium text-accent bg-accent/10 rounded-lg hover:bg-accent/20 transition-colors"
              >
                {uploading ? '正在导入字幕…' : '导入 SRT'}
              </button>
            </>
          )}
          </div>
          {doc.sourceType === 'video' && selected && (
            <div className="flex flex-wrap items-center justify-center gap-2">
              {readers && readers.length > 1 && (
                <select aria-label="画面字幕识别方式" value={selected.id} onChange={event => {
                  setReaderId(event.target.value)
                  setShowConfirm(false)
                }} className="rounded-lg border border-border-light bg-surface px-2 py-2 text-sm">
                  {readers.map(reader => (
                    <option key={reader.id} value={reader.id}>{reader.label} · {reader.network ? '出网，可能计费' : '本地执行'}</option>
                  ))}
                </select>
              )}
              <button type="button" disabled={uploading}
                className="rounded-lg bg-accent/10 px-5 py-2 text-[13px] font-medium text-accent hover:bg-accent/20"
                onClick={() => selected.network ? setShowConfirm(true) : startFrameSubtitle()}>
                尝试画面字幕识别
              </button>
              {readers?.length === 1 && (
                <span className="text-xs text-muted">{selected.label} · {selected.network ? '出网，可能计费' : '本地执行'}</span>
              )}
            </div>
          )}
          {doc.sourceType === 'video' && readers?.length === 0 && (
            <p className="text-xs text-muted">当前没有可用的画面字幕识别方式，可手动导入 SRT。</p>
          )}
          {showConfirm && selected?.network && (
            <div className="max-w-lg rounded-lg border border-border-light p-3 text-sm">
              <p>字幕画面将发送给 {selected.label}，费用由服务商计收。
                {doc.duration ? ' 按视频时长粗估，最多约 ' + Math.ceil((2 * doc.duration + 2 * Math.ceil(doc.duration / 60)) / selected.batch) + ' 次调用。' :
                  ' 每分钟最多约 ' + Math.ceil(122 / selected.batch) + ' 次调用，实际按检测到的字幕数计。'}
              </p>
              <div className="mt-2 flex justify-center gap-2">
                <button type="button" className="px-3 py-1 text-muted" onClick={() => setShowConfirm(false)}>取消</button>
                <button type="button" className="rounded bg-accent/10 px-3 py-1 text-accent" onClick={startFrameSubtitle}>确认识别</button>
              </div>
            </div>
          )}
        </div>
      }
    />
  )
}
