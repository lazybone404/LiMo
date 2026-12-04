/**
 * 遮罩点击关闭 —— 判据是「**按下点**是否就在遮罩上」，不是 `click` 的目标。
 *
 * ⚠️ 用 `onClick` 判 `target === currentTarget` 有个真实误触：在对话框的输入框里
 * 拖选文字，鼠标移出对话框再松开 —— `mousedown` 在输入框、`mouseup` 在遮罩，
 * 浏览器把 `click` 派发到两者的共同祖先（遮罩），于是「选个字」把对话框关了。
 * `mousedown` 的 target 永远是按下的那一下，拖选不会命中。
 */
import type { MouseEvent } from 'react'

export function overlayCloseProps(onClose: () => void, enabled = true) {
  return {
    onMouseDown: (e: MouseEvent<HTMLDivElement>) => {
      if (enabled && e.target === e.currentTarget) onClose()
    },
  }
}
