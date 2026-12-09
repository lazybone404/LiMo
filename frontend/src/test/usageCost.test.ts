/** 对话用量费用：两侧单价都配了才给金额；缺一侧不按 0 计算。 */
import { describe, it, expect } from 'vitest'
import { calcUsageCost } from '../lib/usage'

describe('calcUsageCost', () => {
  it('两侧单价齐全时按百万 token 折算', () => {
    const cost = calcUsageCost({ prompt: 1000, completion: 500 }, 0.5, 1)
    expect(cost).toBeCloseTo((1000 * 0.5 + 500 * 1) / 1e6)
  })

  it('缺输出单价时返回 null，不把输出按 0 计', () => {
    expect(calcUsageCost({ prompt: 1000, completion: 500 }, 0.5, null)).toBeNull()
  })

  it('缺输入单价时返回 null', () => {
    expect(calcUsageCost({ prompt: 1000, completion: 500 }, null, 1)).toBeNull()
  })

  it('没有 usage 时返回 null', () => {
    expect(calcUsageCost(null, 1, 1)).toBeNull()
  })
})
