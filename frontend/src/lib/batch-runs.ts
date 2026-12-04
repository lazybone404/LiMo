/**
 * 可取消的批处理登记表。
 *
 * 批量转录 / 批量导入的循环住在各自的 hook 里，TaskPanel 的「取消全部」够不到
 * 它们的 `cancelledRef` —— 它只能 abort 当前那一篇的 AbortController，循环随后
 * 继续跑下一篇，表现就是「要一个一个点取消」。这里给每个批次登记一个取消函数，
 * 取消全部时一次置位，循环在下一项开始前自己停下。
 *
 * ⚠️ 登记必须在 `finally` 里注销：批次结束后留着，下一次「取消全部」会去调一个
 * 已经结束的批次的取消函数（大多无害，但会让计数虚高，排查时误导）。
 */
export type BatchCancel = () => void

const runs = new Map<string, BatchCancel>()
let seq = 0

export function registerBatchRun(cancel: BatchCancel): string {
  const key = `batch-${++seq}`
  runs.set(key, cancel)
  return key
}

export function unregisterBatchRun(key: string): void {
  runs.delete(key)
}

/** 取消所有仍在跑的批次，返回被置位的个数。 */
export function cancelAllBatchRuns(): number {
  const n = runs.size
  for (const cancel of runs.values()) {
    try { cancel() } catch { /* 单个批次取消失败不该挡住其他批次 */ }
  }
  return n
}
