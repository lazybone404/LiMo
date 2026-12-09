/** 对话 token 用量的费用折算。两侧单价都配了才给金额，缺一侧返回 null。 */
export type TokenUsage = { prompt: number; completion: number } | null

export function calcUsageCost(
  usage: TokenUsage,
  priceIn: number | null | undefined,
  priceOut: number | null | undefined,
): number | null {
  if (!usage || priceIn == null || priceOut == null) return null
  return (usage.prompt * priceIn + usage.completion * priceOut) / 1e6
}
