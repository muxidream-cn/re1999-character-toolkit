import { ref } from "vue"

import type { DirectoryItem } from "@/types/api"

/** 审批进度目录的状态：列表数据 + 抽屉开关 + 当前图状态同步（旧 syncDirectoryItem）。 */
export function useDirectoryState() {
  /** 后端 /api/review/directory 的紧凑列表；syncItem 原地更新其中的状态字段。 */
  const items = ref<DirectoryItem[]>([])
  const isOpen = ref(false)

  /** 写操作/加载完成后，把整图 payload 的状态同步回目录项，避免「下一张」按旧状态跳转。 */
  function syncItem(d: {
    image_id?: number
    prepared?: boolean
    approved?: boolean
    deferred?: boolean
    flagged?: boolean
    heads?: { review_status: string }[]
    n_heads?: number | null
  }): void {
    if (!d.image_id || !items.value.length) return
    const it = items.value.find((x) => x.id === d.image_id)
    if (!it) return
    const heads = d.heads || []
    it.prepared = !!d.prepared
    it.approved = !!d.approved
    it.pending_review = !d.approved && !d.deferred
    it.deferred = !!d.deferred
    it.flagged = !!d.flagged
    it.n_crops = heads.length
    it.n_pending = heads.filter((h) => h.review_status === "pending").length
    it.n_accepted = heads.filter((h) => h.review_status === "accepted").length
    it.n_deleted = heads.filter((h) => h.review_status === "deleted").length
    it.n_heads = d.n_heads ?? null
  }

  function open(): void {
    isOpen.value = true
  }

  function close(): void {
    isOpen.value = false
  }

  return { items, isOpen, syncItem, open, close }
}
