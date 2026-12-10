
import { useEffect, useState } from 'react'
import { getChatUsage, getArtifactUsage } from '../../api/chat'
import { getErrorMessage } from '../../api/core'
import { formatTokens } from '../../utils/token'

type UsageSummary = Awaited<ReturnType<typeof getChatUsage>>

export function UsageSettings() {
  const [source, setSource] = useState<'chat' | 'artifact'>('chat')
  const [days, setDays] = useState(7)
  const [data, setData] = useState<UsageSummary | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    setData(null)
    setError('')
    const getUsage = source === 'chat' ? getChatUsage : getArtifactUsage
    getUsage(days, controller.signal)
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch(err => { if (!controller.signal.aborted) setError(getErrorMessage(err)) })
    return () => controller.abort()
  }, [days, source])

  return (
    <section className="space-y-4">
      <h2 className="text-base font-semibold text-foreground">用量统计</h2>
      <div className="flex gap-2" aria-label="用量来源">
        {([['chat', '对话'], ['artifact', '产物生成']] as const).map(([key, label]) => (
          <button key={key} type="button" aria-pressed={source === key} onClick={() => setSource(key)}
            className={`rounded px-3 py-1 text-sm ${source === key ? 'bg-accent/10 text-accent' : 'text-muted hover:bg-surface-hover'}`}>{label}</button>
        ))}
      </div>
      <p className="text-sm text-muted">{source === 'chat' ? '统计网关返回用量的对话主回复。' : '统计已保存产物各版本记录的生成用量，包含历史记录。删除产物后移出统计，不含失败调用及追问补调。缓存和推理是已记录分项，不与输入、输出重复相加。'}</p>
      <div className="flex flex-wrap gap-2">
        {[[1, '今天'], [7, '近 7 天'], [30, '近 30 天']].map(([value, label]) => (
          <button key={value} type="button" aria-pressed={days === value}
            className={`rounded px-3 py-1 text-sm ${days === value ? 'bg-accent/10 text-accent' : 'text-muted hover:bg-surface-hover'}`}
            onClick={() => setDays(Number(value))}>{label}</button>
        ))}
      </div>
      {error ? <p role="alert" className="text-sm text-error">{error}</p>
        : !data ? <p className="text-sm text-muted">正在读取用量…</p>
        : !data.models.length ? <p className="text-sm text-muted">这段时间还没有记录到{source === 'chat' ? '对话' : '产物生成'}用量。</p>
        : <>
          <DailyUsageChart days={days} rows={data.days} />
          <UsageTable countLabel={source === 'chat' ? '轮次' : '版本数'} heading="按模型" rows={data.models.map(row => ({
            ...row, label: row.provider ? `${row.provider} / ${row.model}` : row.model,
          }))} />
          <UsageTable countLabel={source === 'chat' ? '轮次' : '版本数'} heading="按天" rows={data.days.map(row => ({ ...row, label: row.date }))} />
        </>}
    </section>
  )
}

function DailyUsageChart({ days, rows }: { days: number; rows: UsageSummary['days'] }) {
  const byDate = new Map(rows.map(row => [row.date, row]))
  const dateFormat = new Intl.DateTimeFormat('sv-SE')
  const today = new Date()
  const bars = Array.from({ length: days }, (_, index) => {
    const date = new Date(today.getFullYear(), today.getMonth(), today.getDate() - days + index + 1)
    const key = dateFormat.format(date)
    return { key, usage: byDate.get(key) }
  })
  const max = Math.max(1, ...rows.map(row => row.input + row.output))
  return (
    <figure className="rounded-lg border border-border-light p-4">
      <figcaption className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium text-foreground">每日 token 用量</span>
        <span className="flex items-center gap-3 text-xs text-muted">
          <span className="flex items-center gap-1"><i className="size-2 rounded-sm bg-accent" />输入</span>
          <span className="flex items-center gap-1"><i className="size-2 rounded-sm bg-[var(--tk-secondary)]" />输出</span>
        </span>
      </figcaption>
      <div role="img" aria-label="每日输入和输出 token 堆叠柱状图，明细见下方按天表格"
        className="mt-3 flex gap-2 text-[11px] text-muted">
        <div className="flex h-28 shrink-0 flex-col justify-between text-right leading-none tabular-nums">
          <span>{formatTokens(max)}</span><span>0</span>
        </div>
        <div className="relative flex min-w-0 flex-1 gap-1">
          <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-0 h-28 border-y border-border-light" />
          {bars.map(({ key, usage }, index) => (
            <div key={key} className="flex min-w-0 flex-1 flex-col items-center">
              <div
                title={usage ? key + ' · 输入 ' + usage.input.toLocaleString() + ' · 输出 ' + usage.output.toLocaleString() + ' token' : key + ' · 无用量记录'}
                className="flex h-28 w-full max-w-10 flex-col justify-end overflow-hidden rounded-sm">
                {usage && (
                  <>
                    <div className="shrink-0 bg-[var(--tk-secondary)]" style={{ height: (usage.output / max) * 100 + '%' }} />
                    <div className="shrink-0 bg-accent" style={{ height: (usage.input / max) * 100 + '%' }} />
                  </>
                )}
              </div>
              {(index === 0 || index === days - 1 || (index % 5 === 0 && index < days - 3)) && (
                <span className="mt-1 whitespace-nowrap tabular-nums">{key.slice(5).replace('-', '/')}</span>
              )}
            </div>
          ))}
        </div>
      </div>
    </figure>
  )
}

function UsageTable({ heading, rows, countLabel }: {
  countLabel: string
  heading: string
  rows: (UsageSummary['models'][number] & { label: string } | UsageSummary['days'][number] & { label: string })[]
}) {
  const showCached = rows.some(row => row.cached != null)
  const showReasoning = rows.some(row => row.reasoning != null)
  return (
    <div className="overflow-x-auto">
      <h3 className="mb-2 text-sm font-medium text-foreground">{heading}</h3>
      <table className="w-full text-left text-sm">
        <thead className="text-muted">
          <tr className="border-b border-border-light">
            <th scope="col">{heading === '按天' ? '日期' : '模型'}</th>
            <th scope="col">{countLabel}</th><th scope="col">输入 token</th>
            <th scope="col">输出 token</th>
            {showCached && <th scope="col" title="已记录的缓存 token，属于输入用量">缓存</th>}
            {showReasoning && <th scope="col" title="已记录的推理 token，属于输出用量">推理</th>}
            <th scope="col">估算金额</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(row => (
            <tr key={row.label} className="border-b border-border-light">
              <td className="py-2 pr-3">{row.label}</td><td>{row.turns}</td>
              <td>{row.input.toLocaleString()}</td><td>{row.output.toLocaleString()}</td>
              {showCached && <td>{row.cached?.toLocaleString() ?? '—'}</td>}
              {showReasoning && <td>{row.reasoning?.toLocaleString() ?? '—'}</td>}
              <td>{row.cost == null ? '—' : `¥${row.cost.toLocaleString('zh-CN', { maximumFractionDigits: 6 })}`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
