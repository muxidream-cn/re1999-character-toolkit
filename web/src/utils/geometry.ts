import type { Bbox, BoxRect } from "@/types/api"

/** 归一化最小边长：与后端 review.MIN_BOX_SIDE 保持一致。 */
export const MIN_BOX_SIDE = 0.01

export function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v))
}

/** 客户端坐标 → 相对原图矩形（getBoundingClientRect）的归一化坐标。 */
export function toNormPoint(rect: DOMRect, clientX: number, clientY: number): { x: number; y: number } {
  return {
    x: (clientX - rect.left) / rect.width,
    y: (clientY - rect.top) / rect.height,
  }
}

export function bboxToRect(bbox: Bbox | number[]): BoxRect {
  return { x: bbox[0], y: bbox[1], w: bbox[2], h: bbox[3] }
}

/**
 * 框编辑（移动 / 8 方向手柄缩放），完全复刻旧 app.js 的约束：
 *  - 整体移动限制在 [0, 1] 内
 *  - 各边最小边长 MIN_BOX_SIDE
 *  - 拖动 n/s 保持 x，拖动 w/e 保持 y
 */
export function editBox(b0: BoxRect, handle: string | null, dx: number, dy: number): BoxRect {
  const S = MIN_BOX_SIDE
  let { x, y, w, h } = b0
  if (!handle) {
    x = Math.max(0, Math.min(1 - w, b0.x + dx))
    y = Math.max(0, Math.min(1 - h, b0.y + dy))
  } else {
    if (handle.includes("e")) w = Math.max(S, Math.min(1 - x, b0.w + dx))
    if (handle.includes("s")) h = Math.max(S, Math.min(1 - y, b0.h + dy))
    if (handle.includes("w")) {
      const nx = Math.max(0, Math.min(b0.x + b0.w - S, b0.x + dx))
      w = b0.x + b0.w - nx
      x = nx
    }
    if (handle.includes("n")) {
      const ny = Math.max(0, Math.min(b0.y + b0.h - S, b0.y + dy))
      h = b0.y + b0.h - ny
      y = ny
    }
    if (handle === "n" || handle === "s") x = b0.x
    if (handle === "w" || handle === "e") y = b0.y
  }
  return { x, y, w, h }
}
