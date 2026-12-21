import type { DirectoryItem, ReviewImagePayload } from "@/types/api"

const PREFETCH_AFTER = 8
const PREFETCH_BEFORE = 1
const MAX_PAYLOAD_CACHE = 16
const MAX_IMAGE_CACHE = 20

/**
 * 前端的整图 payload 预取缓存 + 图片预加载。
 *
 * 语义：
 *  - 不论当前图是否已审批，按目录顺序预取前 1 张 + 后 8 张（不筛选 pending_review）
 *  - 顺序抓取，避免打满后端；payload 缓存上限 16、图片 URL 缓存上限 20
 *  - 淘汰按目录里离当前图最远的一项，绝不淘汰当前图
 */
export function usePrefetch(
  getDirectoryItems: () => DirectoryItem[],
  getCurrentImageId: () => number | null,
) {
  /** 普通 Map（不放进响应式代理）：key = image_id，value = /api/review/image/{id}?warm_next=0 的响应。 */
  const cache = new Map<number, ReviewImagePayload>()
  const queue: number[] = []
  const imgCache = new Set<string>()

  function preloadImage(url: string | null | undefined): void {
    if (!url || imgCache.has(url)) return
    imgCache.add(url)
    const im = new Image()
    im.src = url
    if (imgCache.size > MAX_IMAGE_CACHE) {
      const first = imgCache.values().next().value
      if (first !== undefined) imgCache.delete(first)
    }
  }

  function pruneCache(): void {
    const currentId = getCurrentImageId()
    while (cache.size > MAX_PAYLOAD_CACHE) {
      const items = getDirectoryItems()
      const indexOf = new Map<number, number>(items.map((it, i) => [it.id, i]))
      const currentIndex = currentId !== null ? (indexOf.get(currentId) ?? -1) : -1
      let victim: number | undefined
      let worstDistance = -1
      for (const id of cache.keys()) {
        if (id === currentId) continue
        const pos = indexOf.get(id)
        const distance =
          pos === undefined || currentIndex < 0
            ? Number.MAX_SAFE_INTEGER
            : Math.abs(pos - currentIndex)
        if (distance > worstDistance) {
          worstDistance = distance
          victim = id
        }
      }
      if (victim === undefined) break
      cache.delete(victim)
    }
  }

  function pumpPrefetch(): void {
    while (queue.length) {
      // 只并发/顺序取一个，避免打满后端
      const id = queue.shift() as number
      if (cache.has(id)) continue
      fetch(`/api/review/image/${id}?warm_next=0`)
        .then((r) => (r.ok ? (r.json() as Promise<ReviewImagePayload & { detail?: string }>) : null))
        .then((d) => {
          if (!d || d.detail || d.error) {
            pumpPrefetch()
            return
          }
          cache.set(id, d)
          preloadImage(d.image_url)
          pruneCache()
          pumpPrefetch()
        })
        .catch(() => {
          pumpPrefetch()
        })
      return
    }
  }

  /** 加载当前图后，按目录顺序预取前 1 张 + 后 8 张（不限审批状态）。 */
  function prefetchAfter(imageId: number): void {
    const items = getDirectoryItems()
    if (!items.length) return
    const idx = items.findIndex((it) => it.id === imageId)
    if (idx < 0) return
    const ids: number[] = []
    for (let i = Math.max(0, idx - PREFETCH_BEFORE); i <= Math.min(items.length - 1, idx + PREFETCH_AFTER); i++) {
      if (i === idx) continue
      ids.push(items[i].id)
    }
    for (const id of ids) {
      if (id === imageId) continue
      if (cache.has(id)) continue
      if (queue.includes(id)) continue
      queue.push(id)
    }
    pumpPrefetch()
  }

  return { cache, queue, imgCache, prefetchAfter, preloadImage }
}
