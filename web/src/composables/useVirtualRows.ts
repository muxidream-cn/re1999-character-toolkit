import { computed, onBeforeUnmount, ref, watch, type ComputedRef, type Ref } from "vue"

/**
 * 固定行高的列表窗口化（虚拟滚动）。
 * 对应旧 renderDirVirtual：只算可见区间与占位高度，滚动容器由调用方绑定。
 * 容器可能是 v-if 条件渲染的（目录抽屉），因此用 watch 跟随 ref 挂载/卸载。
 */
export function useVirtualRows<T>(source: ComputedRef<T[]>, itemHeight: number, overscan = 6) {
  const containerRef = ref<HTMLElement | null>(null)
  const scrollTop = ref(0)
  const viewportHeight = ref(0)

  let el: HTMLElement | null = null
  let observer: ResizeObserver | null = null

  function onScroll(): void {
    scrollTop.value = el?.scrollTop ?? 0
  }

  function detach(): void {
    el?.removeEventListener("scroll", onScroll)
    observer?.disconnect()
    observer = null
    el = null
    scrollTop.value = 0
    viewportHeight.value = 0
  }

  watch(
    containerRef,
    (next) => {
      detach()
      if (!next) return
      el = next
      el.addEventListener("scroll", onScroll, { passive: true })
      viewportHeight.value = el.clientHeight
      observer = new ResizeObserver(() => {
        if (el) viewportHeight.value = el.clientHeight
      })
      observer.observe(el)
    },
    { flush: "post" },
  )

  onBeforeUnmount(detach)

  /** 全部行占位总高度 */
  const totalHeight = computed(() => source.value.length * itemHeight)
  /** 可见区间起点 */
  const startIndex = computed(() => Math.max(0, Math.floor(scrollTop.value / itemHeight) - overscan))
  /** 可见区间终点（不包含） */
  const endIndex = computed(() => {
    const viewH = viewportHeight.value || 600
    return Math.min(
      source.value.length,
      Math.ceil((scrollTop.value + viewH) / itemHeight) + overscan,
    )
  })
  /** 顶部占位高度（旧 rowsBox translateY(start * rowH)） */
  const offsetY = computed(() => startIndex.value * itemHeight)
  /** 需要渲染的行（带原始索引） */
  const visibleRows = computed(() => {
    const list = source.value
    const rows: { item: T; index: number }[] = []
    for (let index = startIndex.value; index < endIndex.value; index++) {
      rows.push({ item: list[index], index })
    }
    return rows
  })

  // 数据总量收缩（筛选变化）后修正越界的滚动位置，避免停在空白区域
  watch(
    () => source.value.length,
    () => {
      if (!el) return
      const maxTop = Math.max(0, source.value.length * itemHeight - el.clientHeight)
      if (el.scrollTop > maxTop) {
        el.scrollTop = maxTop
        scrollTop.value = maxTop
      }
    },
  )

  // 数据总量收缩（筛选变化）后修正越界的滚动位置，避免停在空白区域
  watch(
    () => source.value.length,
    () => {
      if (!el) return
      const maxTop = Math.max(0, source.value.length * itemHeight - el.clientHeight)
      if (el.scrollTop > maxTop) {
        el.scrollTop = maxTop
        scrollTop.value = maxTop
      }
    },
  )

  /** 滚动到指定行（用于目录「定位当前」）。 */
  function scrollToIndex(index: number, mode: "center" | "top" = "center"): void {
    const element = el ?? containerRef.value
    const total = source.value.length
    if (index < 0 || index >= total) return
    if (!element) {
      scrollTop.value = Math.max(0, index * itemHeight)
      return
    }
    const viewH = element.clientHeight || 600
    const maxTop = Math.max(0, total * itemHeight - viewH)
    const raw =
      mode === "top" ? index * itemHeight : index * itemHeight - (viewH - itemHeight) / 2
    const target = Math.max(0, Math.min(maxTop, raw))
    element.scrollTop = target
    scrollTop.value = element.scrollTop
  }

  return {
    containerRef,
    scrollTop,
    viewportHeight,
    totalHeight,
    startIndex,
    endIndex,
    offsetY,
    visibleRows,
    scrollToIndex,
  }
}
