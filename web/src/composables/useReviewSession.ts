import { computed, nextTick, ref, watch } from "vue"

import { errorMessage } from "@/api/client"
import { reviewApi } from "@/api/endpoints"
import { readFastMode, writeFastMode } from "@/config/reviewMode"
import { usePrefetch } from "@/composables/usePrefetch"
import type { useDirectoryState } from "@/composables/useDirectory"
import type { useToast } from "@/composables/useToast"
import { isReviewImagePayload } from "@/types/api"
import type {
  Bbox,
  BoxRect,
  CommitHead,
  DraftRole,
  Head,
  HeadEdit,
  NewHeadDraft,
  ReviewImagePayload,
  Stats,
} from "@/types/api"

type DirectoryState = ReturnType<typeof useDirectoryState>
type Toast = ReturnType<typeof useToast>

const MAX_SNAPSHOTS = 16

/** 离开一张图时暂留的完整会话状态，用于按目录返回时原样恢复。 */
interface ImageStateSnapshot {
  data: ReviewImagePayload
  headEdits: Record<number, HeadEdit>
  newHeads: NewHeadDraft[]
  tempIdCounter: number
  selectedCropId: number | null
  draftRole: DraftRole | null
  draftBbox: BoxRect | null
  boxEditMode: boolean
  manualMode: boolean
  noteValue: string
  zoom: number
  panX: number
  panY: number
}

/**
 * 复核会话状态机：整图 payload、选中头、draft（未确认的角色/框位置）、
 * 加载与全部动作。视图只读这里的响应式状态与计算属性，不再手工重渲染。
 *
 * 审批语义（v3）：
 *  - 头部级操作（确认 / 删除框选 / 改框 / 添加框）只写前端暂存覆盖层，
 *    不立即请求后端；点「完成审批」才一次性 POST /api/review/commit 落库
 *  - 「完成审批」前必须没有待审头（pending）；提交后切到下一张待审图，待审走完则按目录顺序切下一张
 *  - 审批全部完成后仍可浏览/修改：入口不再清空到空态，而是打开目录第一张，最后一张停留当前图
 *  - 顶栏「待定 / 标记」仍立即入库，并保留未提交的暂存修改
 *  - 整图切换 / 重置会丢弃暂存；离开前若 dirty 需确认
 */
export function useReviewSession(dir: DirectoryState, toast: Toast) {
  /** 服务端返回的整图 base（不叠加暂存修改） */
  /** 运行时快速模式开关（按钮下方的 switch 控制，持久化在 localStorage） */
  const fastMode = ref(readFastMode())
  function setFastMode(v: boolean): void {
    fastMode.value = v
    writeFastMode(v)
  }
  const data = ref<ReviewImagePayload | null>(null)
  const stats = ref<Stats | null>(null)
  const loading = ref(false)
  /** 当前整图图片地址（带时间戳防缓存） */
  const imageSrc = ref("")

  /** 选中状态（整图切换时全部重置） */
  const selectedCropId = ref<number | null>(null)
  const draftRole = ref<DraftRole | null>(null)
  const draftBbox = ref<BoxRect | null>(null)
  const boxEditMode = ref(false)
  const manualMode = ref(false)
  /** 备注输入框的受控值：跟随选中头的 note 变化 */
  const noteValue = ref("")

  /** 当前图的暂存覆盖层 */
  const headEdits = ref<Record<number, HeadEdit>>({})
  const newHeads = ref<NewHeadDraft[]>([])
  /** 新头临时 id：负数递减，避开正数 crop_id */
  let tempIdCounter = 0

  /** 非响应式快照：key = image_id，只保留最近 16 张，避免回到旧图时丢失草稿。 */
  const snapshots = new Map<number, ImageStateSnapshot>()

  /** 缩放/平移 */
  const zoom = ref(1)
  const panX = ref(0)
  const panY = ref(0)

  /** 审完所有图后 data 为 null：分别保存裁图区与 meta 区的提示语 */
  const finishedMessage = ref("")
  const metaMessage = ref("")

  const prefetch = usePrefetch(
    () => dir.items.value,
    () => data.value?.image_id ?? null,
  )

  /* ---------------- 派生 ---------------- */

  /** 服务端头 + 暂存覆盖层 + 新添加的框，统一成视图数据。 */
  const heads = computed<Head[]>(() => {
    const base = data.value?.heads ?? []
    const out: Head[] = []
    for (const h of base) {
      const edit = headEdits.value[h.crop_id]
      if (!edit) {
        out.push(h)
        continue
      }
      const status = edit.status ?? h.review_status
      let assignedId = h.assigned_role_id
      let assignedName = h.assigned_role_name
      if (status === "accepted") {
        if (edit.role !== undefined) {
          assignedId = edit.role?.role_id ?? null
          assignedName = edit.role?.role_name ?? null
        }
      } else if (status === "deleted") {
        assignedId = null
        assignedName = null
      }
      const bbox: Bbox = edit.bbox
        ? [edit.bbox.x, edit.bbox.y, edit.bbox.w, edit.bbox.h]
        : h.bbox
      const note = edit.note !== undefined ? edit.note : h.note
      const nonTraining = edit.non_training !== undefined ? edit.non_training : h.non_training
      out.push({
        ...h,
        review_status: status,
        assigned_role_id: assignedId,
        assigned_role_name: assignedName,
        bbox,
        note,
        non_training: nonTraining,
      })
    }
    for (const nh of newHeads.value) {
      out.push({
        crop_id: nh.tempId,
        head_index: null,
        detector: "manual",
        bbox: [nh.bbox.x, nh.bbox.y, nh.bbox.w, nh.bbox.h],
        area_ratio: nh.bbox.w * nh.bbox.h,
        review_status: nh.status,
        assigned_role_id: nh.role?.role_id ?? null,
        assigned_role_name: nh.role?.role_name ?? null,
        predicted_role: null,
        note: nh.note,
        confidence: null,
        non_training: nh.non_training,
        crop_url: "",
        candidates: [],
        is_new: true,
        client_id: nh.clientId,
      })
    }
    return out
  })

  const selectedHead = computed<Head | null>(
    () => heads.value.find((h) => h.crop_id === selectedCropId.value) ?? null,
  )
  /** 是否存在可操作的头（不是已删除） */
  const hasHead = computed(
    () => !!selectedHead.value && selectedHead.value.review_status !== "deleted",
  )
  const hasData = computed(() => !!data.value)

  /** 是否有尚未提交的头部修改 */
  const dirty = computed(
    () => Object.keys(headEdits.value).length > 0 || newHeads.value.length > 0,
  )
  /** 当前图还有几个未确认/未删除的头（含新添加的框） */
  const pendingCount = computed(
    () => heads.value.filter((h) => h.review_status === "pending").length,
  )

  const hasReviewData = computed(() => {
    const d = data.value
    if (!d) return false
    if (d.deferred || d.flagged) return true
    if (dirty.value) return true
    return (d.heads || []).some(
      (h) =>
        h.review_status === "accepted" ||
        h.review_status === "deleted" ||
        !!h.assigned_role_id ||
        !!h.note,
    )
  })

  const canAccept = computed(() => hasHead.value && !!draftRole.value && !loading.value)
  const canMove = computed(() => hasHead.value && !loading.value)
  const canDeleteBox = computed(() => hasHead.value && !loading.value)
  const canReset = computed(() => hasData.value && !loading.value && hasReviewData.value)
  const canToggleFlag = computed(() => hasData.value && !loading.value)
  const canPrev = computed(() => {
    if (!hasData.value || loading.value) return false
    const idx = dir.items.value.findIndex((it) => it.id === data.value?.image_id)
    return idx > 0
  })
  /** 目录中还有下一张（按当前列表顺序，不限审批状态） */
  const canNext = computed(() => {
    if (!hasData.value || loading.value) return false
    const idx = dir.items.value.findIndex((it) => it.id === data.value?.image_id)
    return idx >= 0 && idx < dir.items.value.length - 1
  })
  /** 是否可用「最新待审批」（旧的寻下一张待审逻辑） */
  const canNextPending = computed(() => !loading.value)
  const canManual = computed(() => hasData.value && !loading.value)
  const canEditHead = computed(() => hasHead.value && !loading.value)
  const canToggleNonTraining = computed(() => hasHead.value && !loading.value)
  /** 普通模式必须所有头都已确认/删除后才能点完成审批；快速模式随时可点 */
  const canComplete = computed(
    () => hasData.value && !loading.value && (fastMode.value || pendingCount.value === 0),
  )

  const acceptLabel = computed(() => (boxEditMode.value ? "确认修改" : "确认"))
  const moveLabel = computed(() => (boxEditMode.value ? "取消修改" : "修改位置"))
  const manualLabel = computed(() => (manualMode.value ? "退出添加" : "添加框选"))
  const stageHint = computed(() =>
    manualMode.value
      ? "在图上拖拽画出头部区域（漏检/纠错）"
      : "点击头部框选中 · 滚轮缩放 · 拖拽空白处平移",
  )

  const transformStyle = computed(
    () => `translate(${panX.value}px, ${panY.value}px) scale(${zoom.value})`,
  )

  watch(
    () => selectedHead.value?.crop_id,
    () => {
      noteValue.value = selectedHead.value?.note ?? ""
    },
  )

  /* ---------------- 统计 / 基础 ---------------- */

  function applyStats(s: Stats | undefined): void {
    if (s) stats.value = s
  }

  function clearDrafts(): void {
    headEdits.value = {}
    newHeads.value = []
    tempIdCounter = 0
  }

  function resetView(): void {
    selectedCropId.value = null
    draftRole.value = null
    draftBbox.value = null
    boxEditMode.value = false
    manualMode.value = false
    noteValue.value = ""
    zoom.value = 1
    panX.value = 0
    panY.value = 0
  }

  function cloneState<T>(value: T): T {
    return JSON.parse(JSON.stringify(value)) as T
  }

  /** 离开当前图前保存草稿与视图；只对实际离开的路径调用。 */
  function saveSnapshot(): void {
    const cur = data.value
    if (!cur) return
    snapshots.set(cur.image_id, {
      data: cloneState(cur),
      headEdits: cloneState(headEdits.value),
      newHeads: cloneState(newHeads.value),
      tempIdCounter,
      selectedCropId: selectedCropId.value,
      draftRole: cloneState(draftRole.value),
      draftBbox: cloneState(draftBbox.value),
      boxEditMode: boxEditMode.value,
      manualMode: manualMode.value,
      noteValue: noteValue.value,
      zoom: zoom.value,
      panX: panX.value,
      panY: panY.value,
    })
    while (snapshots.size > MAX_SNAPSHOTS) {
      const oldest = snapshots.keys().next().value
      if (oldest === undefined) break
      snapshots.delete(oldest)
    }
  }

  /** 待定/标记等图片级操作会改服务端 base，快照里的 base 同步更新。 */
  function syncSnapshotBase(res: ReviewImagePayload): void {
    const s = snapshots.get(res.image_id)
    if (s) s.data = cloneState(res)
  }

  /** 命中快照时原样恢复，不重新请求、不重置视图。 */
  function restoreSnapshot(imageId: number): boolean {
    const s = snapshots.get(imageId)
    if (!s) return false
    data.value = cloneState(s.data)
    headEdits.value = cloneState(s.headEdits)
    newHeads.value = cloneState(s.newHeads)
    tempIdCounter = s.tempIdCounter
    selectedCropId.value = s.selectedCropId
    draftRole.value = cloneState(s.draftRole)
    draftBbox.value = cloneState(s.draftBbox)
    boxEditMode.value = s.boxEditMode
    manualMode.value = s.manualMode
    noteValue.value = s.noteValue
    zoom.value = s.zoom
    panX.value = s.panX
    panY.value = s.panY
    finishedMessage.value = ""
    metaMessage.value = ""
    imageSrc.value = s.data.image_url + "?t=" + Date.now()
    applyStats(s.data.stats)
    dir.syncItem(s.data)
    prefetch.cache.set(imageId, s.data)
    prefetch.prefetchAfter(imageId)
    // selectedHead 的 watch 会按服务端 note 覆盖备注，恢复后下一拍写回草稿备注。
    void nextTick(() => {
      noteValue.value = s.noteValue
    })
    return true
  }

  function firstSelectableHead(excludeCropId?: number): Head | null {
    const list = heads.value.filter(
      (h) => h.review_status !== "deleted" && h.crop_id !== excludeCropId,
    )
    return list.find((h) => h.review_status === "pending") ?? list[0] ?? null
  }

  /* ---------------- 载入 ---------------- */

  /** 整包替换当前图状态，并重置选中/视图/暂存。 */
  function applyLoaded(d: ReviewImagePayload, fromCache = false): void {
    clearDrafts()
    data.value = d
    finishedMessage.value = ""
    metaMessage.value = ""
    resetView()
    imageSrc.value = d.image_url + "?t=" + Date.now()
    applyStats(d.stats)
    const first = firstSelectableHead()
    if (first) selectHead(first.crop_id)
    // 目录缓存刷新
    if (d.image_id) {
      if (!fromCache) prefetch.cache.set(d.image_id, d)
      dir.syncItem(d)
      prefetch.prefetchAfter(d.image_id)
    }
  }

  /**
   * 顶栏「待定 / 标记」等图片级操作只更新服务端 base 与统计，
   * 保留未提交的暂存修改、当前选中与缩放平移状态。
   */
  function updateBaseKeepDrafts(res: ReviewImagePayload): void {
    data.value = res
    applyStats(res.stats)
    prefetch.cache.set(res.image_id, res)
    syncSnapshotBase(res)
    dir.syncItem(res)
    // 选中的已有头若已不在服务端（极少见），回退到第一个可审头
    const sel = selectedCropId.value
    if (sel !== null && sel > 0 && !(res.heads || []).some((h) => h.crop_id === sel)) {
      const first = firstSelectableHead()
      if (first) selectHead(first.crop_id)
      else selectedCropId.value = null
    }
    // 选中的是新添加的暂存头（负数 id）：保持不动
  }

  /** 选中一个头，恢复 draft：已确认→assigned；未确认→predicted；否则无。 */
  function selectHead(cropId: number): void {
    const hd = heads.value.find((h) => h.crop_id === cropId)
    if (!hd || hd.review_status === "deleted") return
    selectedCropId.value = cropId
    draftBbox.value = null
    boxEditMode.value = false
    noteValue.value = hd.note ?? ""
    if (hd.review_status === "accepted") {
      draftRole.value = hd.assigned_role_id
        ? { role_id: hd.assigned_role_id, role_name: hd.assigned_role_name ?? "" }
        : null
    } else if (hd.predicted_role) {
      draftRole.value = { ...hd.predicted_role }
    } else {
      draftRole.value = null
    }
  }

  function chooseRole(roleId: number, roleName: string): void {
    if (!selectedCropId.value) return
    draftRole.value = { role_id: roleId, role_name: roleName }
  }

  /** 向后找下一张待审图；includeHeadless=true 时把「没有头」的图也纳入（完成审批跳转用）。 */
  function nextPendingId(afterId: number, includeHeadless = false): number | null {
    if (!dir.items.value.length) return null
    for (const it of dir.items.value) {
      if (it.id <= afterId) continue
      if (it.pending_review) return it.id
      if (includeHeadless && !it.failed && it.n_crops === 0) return it.id
    }
    return null
  }

  function handleDone(d: { message?: string; stats?: Stats }, isNext: boolean): void {
    data.value = null
    imageSrc.value = ""
    clearDrafts()
    resetView()
    applyStats(d.stats)
    if (isNext) {
      finishedMessage.value = "全部审完了 🎉"
      metaMessage.value = d.message || ""
      toast.show("全部审完了", "ok")
      void refreshDirectory(true)
    } else {
      finishedMessage.value = d.message || ""
      metaMessage.value = d.message || ""
      toast.show(d.message || "已经是第一张了", "err")
    }
  }

  /* ---------------- 离开保护 ---------------- */

  function confirmDiscard(): boolean {
    if (fastMode.value) return true
    if (!dirty.value) return true
    return window.confirm("当前图有未提交的修改，离开将丢弃，是否继续？")
  }

  /** 目录顺序中的下一张图（imageId=null 取第一张）；没有则返回 null。 */
  function directoryNeighbor(imageId: number | null): number | null {
    const items = dir.items.value
    if (!items.length) return null
    if (imageId === null) return items[0].id
    const idx = items.findIndex((it) => it.id === imageId)
    if (idx < 0 || idx >= items.length - 1) return null
    return items[idx + 1].id
  }

  /** 在当前 loading 锁内按 id 打开一张图（缓存优先）；返回是否成功切换。 */
  async function openImagePayload(imageId: number): Promise<boolean> {
    if (prefetch.cache.has(imageId)) {
      const d = prefetch.cache.get(imageId) as ReviewImagePayload
      applyLoaded(d)
      return true
    }
    const d = await reviewApi.image(imageId)
    if (d.error) {
      toast.show(d.error, "err")
      return false
    }
    if (!isReviewImagePayload(d)) return false
    applyLoaded(d)
    return true
  }

  /** 原有「下一张」逻辑：向后找下一张待审图；待审已走完时按目录顺序继续下一张，停留在最后一张。 */
  async function loadNextPending(fromCommit = false): Promise<void> {
    if (loading.value) return
    if (!fromCommit && !confirmDiscard()) return
    const afterImageId = data.value?.image_id ?? null
    if (afterImageId !== null) {
      // 提交后的图不再保留旧草稿；普通切图则暂存，方便返回。
      if (fromCommit) snapshots.delete(afterImageId)
      else saveSnapshot()
    }
    loading.value = true
    try {
      if (afterImageId !== null) {
        const nextId = nextPendingId(afterImageId, fromCommit)
        if (nextId !== null) {
          if (prefetch.cache.has(nextId)) {
            const d = prefetch.cache.get(nextId) as ReviewImagePayload
            prefetch.cache.delete(nextId)
            applyLoaded(d, true)
            return
          }
          if (fromCommit) {
            // 完成审批后按目录顺序跳到下一张待审/无头图，不经后端待审队列（后者会跳过无头图）
            const d = await reviewApi.image(nextId)
            if (d.error) {
              toast.show(d.error, "err")
              return
            }
            if (!isReviewImagePayload(d)) return
            applyLoaded(d)
            return
          }
        } else if (fromCommit) {
          // 待审/无头图已走完：不再清空到「全部审完了」，按目录顺序正常打开下一张（已审图也可继续查看/修改）
          const nextDirId = directoryNeighbor(afterImageId)
          if (nextDirId !== null) {
            await openImagePayload(nextDirId)
          } else {
            toast.show("已是最后一张", "ok")
          }
          return
        }
      }
      const d = await reviewApi.next(afterImageId)
      if (d.done) {
        applyStats(d.stats)
        if (afterImageId !== null) {
          // 保留当前图，只提示「没有待审图片了」，方便继续查看已审批内容
          toast.show(d.message || "没有待审图片了", "ok")
          return
        }
        // 初始加载 / 无当前图：全部审批完成时打开目录第一张，允许继续浏览审批
        const firstId = directoryNeighbor(null)
        if (firstId !== null) {
          if (await openImagePayload(firstId)) {
            toast.show("已无待审图片，可继续浏览已审批内容", "ok")
            return
          }
        }
        handleDone(d, true)
        return
      }
      if (d.error) {
        toast.show(d.error, "err")
        return
      }
      if (!isReviewImagePayload(d)) return
      applyLoaded(d)
    } catch (e) {
      toast.show("加载失败：" + errorMessage(e), "err")
    } finally {
      loading.value = false
    }
  }

  /** 按当前列表（目录）顺序跳到下一张；已审/待定图同样可跳转，草稿随快照恢复。 */
  async function loadNext(): Promise<void> {
    if (!canNext.value) return
    const cur = data.value
    if (!cur) return
    const items = dir.items.value
    const idx = items.findIndex((it) => it.id === cur.image_id)
    if (idx < 0 || idx >= items.length - 1) return
    await loadById(items[idx + 1].id, true, true)
  }

  /**
   * 加载指定图。skipDiscardCheck=true 表示调用方已确认过丢弃暂存（目录点行）；
   * preserveCurrent=true 表示这是「返回上一张」，不另存快照并优先恢复目标图快照。
   */
  async function loadById(
    imageId: number,
    skipDiscardCheck = false,
    preserveCurrent = false,
  ): Promise<void> {
    if (loading.value) return
    if (!skipDiscardCheck && !confirmDiscard()) return
    if (!preserveCurrent) {
      saveSnapshot()
      // 目录主动跳转按服务端最新状态打开，不复用旧快照。
      snapshots.delete(imageId)
    } else {
      // 上一张/下一张：先暂存当前图，再优先恢复目标图快照。
      saveSnapshot()
      if (restoreSnapshot(imageId)) {
        return
      }
    }
    if (prefetch.cache.has(imageId)) {
      const d = prefetch.cache.get(imageId) as ReviewImagePayload
      applyLoaded(d, true)
      return
    }
    loading.value = true
    try {
      const d = await reviewApi.image(imageId)
      if (d.error) {
        toast.show(d.error, "err")
        return
      }
      applyLoaded(d)
    } catch (e) {
      toast.show("加载失败：" + errorMessage(e), "err")
    } finally {
      loading.value = false
    }
  }

  /** 按目录顺序返回上一张；已审/待定图同样可返回，草稿随快照一起恢复。 */
  async function loadPrev(): Promise<void> {
    const cur = data.value
    if (!cur || loading.value) return
    const items = dir.items.value
    const idx = items.findIndex((it) => it.id === cur.image_id)
    if (idx <= 0) return
    await loadById(items[idx - 1].id, true, true)
  }

  /* ---------------- 暂存的头部操作 ---------------- */

  function ensureEdit(cropId: number, patch: HeadEdit): void {
    const cur = headEdits.value[cropId]
    headEdits.value = {
      ...headEdits.value,
      [cropId]: { ...(cur ?? {}), ...patch },
    }
  }

  /** 确认选中的头（只写前端暂存；落库在「完成审批」） */
  function confirmSelected(): void {
    const hd = selectedHead.value
    const role = draftRole.value
    if (!hd || !role || hd.review_status === "deleted") return
    const note = noteValue.value || null
    const bbox = boxEditMode.value && draftBbox.value ? { ...draftBbox.value } : undefined
    const confirmedId = hd.crop_id

    if (hd.is_new) {
      const target = newHeads.value.find((n) => n.tempId === confirmedId)
      if (target) {
        target.status = "accepted"
        target.role = { ...role }
        target.note = note
        if (bbox) target.bbox = bbox
      }
    } else {
      const patch: HeadEdit = { status: "accepted", role: { ...role }, note }
      if (bbox) patch.bbox = bbox
      ensureEdit(confirmedId, patch)
    }
    boxEditMode.value = false
    draftBbox.value = null

    // 若本图仍有未确认头，自动选中下一个 pending；否则保持当前已确认头
    const nextPending = heads.value.find(
      (h) => h.review_status === "pending" && h.crop_id !== confirmedId,
    )
    if (nextPending) selectHead(nextPending.crop_id)
    else syncDraftFromSelection()
    toast.show(`已暂存确认：${role.role_name}`, "ok")
  }

  /** 当前选中的头在确认后刷新 draft（保持选中，角色取 assigned）。 */
  function syncDraftFromSelection(): void {
    const hd = selectedHead.value
    if (!hd) return
    noteValue.value = hd.note ?? ""
    if (hd.review_status === "accepted") {
      draftRole.value = hd.assigned_role_id
        ? { role_id: hd.assigned_role_id, role_name: hd.assigned_role_name ?? "" }
        : null
    } else if (hd.predicted_role) {
      draftRole.value = { ...hd.predicted_role }
    } else {
      draftRole.value = null
    }
  }

  /** 删除选中的框（暂存）：已有头软删除覆盖，新头直接移除 */
  function deleteSelectedBox(): void {
    const hd = selectedHead.value
    if (!hd) return
    if (hd.is_new) {
      newHeads.value = newHeads.value.filter((n) => n.tempId !== hd.crop_id)
      toast.show("已移除添加的框", "ok")
    } else {
      ensureEdit(hd.crop_id, { status: "deleted", role: null })
      const cur = headEdits.value[hd.crop_id]
      if (cur && cur.bbox) {
        const copy = { ...headEdits.value }
        delete copy[hd.crop_id].bbox
        headEdits.value = copy
      }
      toast.show("已暂存删除框选", "ok")
    }
    draftBbox.value = null
    boxEditMode.value = false
    const first = firstSelectableHead()
    if (first) selectHead(first.crop_id)
    else {
      selectedCropId.value = null
      draftRole.value = null
      noteValue.value = ""
    }
  }

  function toggleBoxEdit(): void {
    const hd = selectedHead.value
    if (!hd) return
    boxEditMode.value = !boxEditMode.value
    if (boxEditMode.value) {
      draftBbox.value = { x: hd.bbox[0], y: hd.bbox[1], w: hd.bbox[2], h: hd.bbox[3] }
    } else {
      draftBbox.value = null
    }
  }

  function setDraftBbox(b: BoxRect | null): void {
    draftBbox.value = b
  }

  /** 切换选中头的「非训练数据」标记：已入库头立即写库；新添加的暂存头随完成审批入库 */
  async function toggleNonTraining(): Promise<void> {
    const hd = selectedHead.value
    if (!hd || hd.review_status === "deleted") return
    const next = !hd.non_training
    if (hd.is_new) {
      const target = newHeads.value.find((n) => n.tempId === hd.crop_id)
      if (target) target.non_training = next
      toast.show(next ? "已标记为非训练数据" : "已取消非训练数据标记", "ok")
      return
    }
    try {
      const res = await reviewApi.headNonTraining(hd.crop_id, next)
      // 清掉暂存里的 non_training 覆盖，以服务端 base 为准，避免误判为有未提交修改
      const cur = headEdits.value[hd.crop_id]
      if (cur && "non_training" in cur) {
        const copy = { ...headEdits.value }
        const edit: HeadEdit = { ...cur }
        delete edit.non_training
        if (Object.keys(edit).length) copy[hd.crop_id] = edit
        else delete copy[hd.crop_id]
        headEdits.value = copy
      }
      updateBaseKeepDrafts(res)
      toast.show(next ? "已标记为非训练数据" : "已取消非训练数据标记", "ok")
    } catch (e) {
      toast.show("操作失败：" + errorMessage(e), "err")
    }
  }

  /* ---------------- 添加框选（暂存） ---------------- */

  function toggleManual(): void {
    if (!data.value) return
    manualMode.value = !manualMode.value
  }

  function makeClientId(): string {
    const c = (globalThis as { crypto?: Crypto }).crypto
    if (c && typeof c.randomUUID === "function") return c.randomUUID()
    return `c-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  }

  /** 在图上拖出一个新框：只加入暂存的新头列表，不请求后端 */
  function createManualBox(b: BoxRect): void {
    if (!data.value) return
    tempIdCounter -= 1
    const tempId = tempIdCounter
    newHeads.value = [
      ...newHeads.value,
      {
        tempId,
        clientId: makeClientId(),
        bbox: { ...b },
        status: "pending",
        role: null,
        note: null,
        non_training: false,
      },
    ]
    manualMode.value = false
    selectHead(tempId)
    toast.show("已添加框选，请选择角色后点确认", "ok")
  }

  /* ---------------- 图片级动作（立即入库，不丢暂存） ---------------- */

  async function toggleDeferred(): Promise<void> {
    const cur = data.value
    if (!cur) return
    try {
      const res = await reviewApi.imageFlags({
        image_id: cur.image_id,
        deferred: cur.deferred ? 0 : 1,
      })
      updateBaseKeepDrafts(res)
      toast.show(res.deferred ? "已标记为待定" : "已取消待定", "ok")
    } catch (e) {
      toast.show("操作失败：" + errorMessage(e), "err")
    }
  }

  async function toggleFlagged(): Promise<void> {
    const cur = data.value
    if (!cur) return
    try {
      const res = await reviewApi.imageFlags({
        image_id: cur.image_id,
        flagged: cur.flagged ? 0 : 1,
      })
      updateBaseKeepDrafts(res)
      toast.show(res.flagged ? "已标记" : "已取消标记", "ok")
    } catch (e) {
      toast.show("操作失败：" + errorMessage(e), "err")
    }
  }

  async function resetImage(): Promise<void> {
    const cur = data.value
    if (!cur) return
    if (
      !fastMode.value &&
      !window.confirm(
        "重置这张图的全部审批结果、备注、待定/标记？\n未提交的修改也会丢弃。检测框与裁图会保留，恢复为未审批。",
      )
    ) {
      return
    }
    try {
      const res = await reviewApi.reset(cur.image_id)
      snapshots.delete(cur.image_id)
      applyLoaded(res)
      prefetch.cache.set(res.image_id, res)
      toast.show("已重置为未审批", "ok")
    } catch (e) {
      toast.show("重置失败：" + errorMessage(e), "err")
    }
  }

  /* ---------------- 完成审批（一次性提交） ---------------- */

  /**
   * 组装提交操作：
   *  - 已有头：提交暂存覆盖层里的修改（确认 / 删除 / 改框 / 备注）
   *  - 仍未处理的 pending 头：若模型有 top1 推荐（predicted_role）则直接采用推荐通过；
   *    没有推荐（含新添加的框）则计入 unresolved，阻止「完成审批」
   */
  function buildCommitHeads(): { ops: CommitHead[]; unresolved: number } {
    const ops: CommitHead[] = []
    let unresolved = 0
    const editedIds = new Set<number>()
    for (const h of data.value?.heads ?? []) {
      const edit = headEdits.value[h.crop_id]
      if (!edit) continue
      editedIds.add(h.crop_id)
      if (edit.status === "deleted") {
        ops.push({ crop_id: h.crop_id, status: "deleted" })
        continue
      }
      // pending / accepted 的编辑：必须有角色才能提交
      const isAccepted =
        edit.status === "accepted" || !!edit.role || h.review_status === "accepted"
      if (isAccepted) {
        const role =
          edit.role ??
          (h.assigned_role_id
            ? { role_id: h.assigned_role_id, role_name: h.assigned_role_name ?? "" }
            : null)
        if (!role) {
          unresolved += 1
          continue
        }
        const nonTraining =
          edit.non_training !== undefined ? edit.non_training : h.non_training
        const op: CommitHead = {
          crop_id: h.crop_id,
          status: "accepted",
          role_id: role.role_id,
          role_name: role.role_name,
          note: edit.note !== undefined ? edit.note : (h.note ?? null),
          non_training: nonTraining,
        }
        if (edit.bbox) {
          op.bbox = [edit.bbox.x, edit.bbox.y, edit.bbox.w, edit.bbox.h]
        }
        ops.push(op)
      } else {
        // pending 头只改了非训练标记等其他字段：仍按未确认处理，交给后面的快速/普通模式逻辑
        editedIds.delete(h.crop_id)
      }
    }
    // 未编辑但仍为 pending 的已有头：
    //  - 快速模式：有模型推荐直接按推荐通过；没有推荐的按「删除框选」软删除
    //  - 普通模式：不自动处理，计入 unresolved（必须逐个手动确认/删除）
    for (const h of data.value?.heads ?? []) {
      if (editedIds.has(h.crop_id)) continue
      if (h.review_status !== "pending") continue
      const nonTraining =
        headEdits.value[h.crop_id]?.non_training ?? h.non_training
      if (!fastMode.value) {
        unresolved += 1
      } else if (h.predicted_role) {
        ops.push({
          crop_id: h.crop_id,
          status: "accepted",
          role_id: h.predicted_role.role_id,
          role_name: h.predicted_role.role_name,
          note: h.note ?? null,
          non_training: nonTraining,
        })
      } else {
        ops.push({ crop_id: h.crop_id, status: "deleted" })
      }
    }
    for (const nh of newHeads.value) {
      if (nh.status === "accepted" && nh.role) {
        ops.push({
          client_id: nh.clientId,
          status: "accepted",
          role_id: nh.role.role_id,
          role_name: nh.role.role_name,
          note: nh.note,
          non_training: nh.non_training,
          bbox: [nh.bbox.x, nh.bbox.y, nh.bbox.w, nh.bbox.h],
        })
      } else if (!fastMode.value) {
        // 新添加的框没有模型推荐，必须手动选角色后才能通过
        unresolved += 1
      }
      // 快速模式：未确认的新添加框直接丢弃（从未入库，不产生提交操作）
    }
    return { ops, unresolved }
  }

  async function completeReview(): Promise<void> {
    if (loading.value || !data.value) return
    if (boxEditMode.value || manualMode.value) {
      toast.show("有未确认的框图修改或添加，请先确认或退出后再完成审批", "err")
      return
    }
    const imageId = data.value.image_id
    const { ops, unresolved } = buildCommitHeads()
    if (unresolved > 0) {
      toast.show(
        fastMode.value
          ? `还有 ${unresolved} 个头没有推荐角色，请先确认或删除`
          : `还有 ${unresolved} 个待审头，请先逐个确认或删除`,
        "err",
      )
      return
    }
    if (ops.length === 0) {
      // 没有任何待提交的修改（例如 0 个检测头的图）：按完成审批跳下一张
      await loadNextPending(true)
      return
    }
    loading.value = true
    try {
      const res = await reviewApi.commit({ image_id: imageId, heads: ops })
      snapshots.delete(imageId)
      prefetch.cache.set(res.image_id, res)
      dir.syncItem(res)
      applyLoaded(res, true)
      toast.show("已完成审批", "ok")

    } catch (e) {
      toast.show("完成审批失败：" + errorMessage(e), "err")
      return
    } finally {
      loading.value = false
    }
    // 提交后当前图已不在待审队列：data.image_id 仍是刚完成的图，
    // 按「最新待审批」语义取其后第一张待审图（没有则进入空态）。
    await loadNextPending(true)
  }

  /* ---------------- 备注 / 缩放平移 ---------------- */

  function setNote(v: string): void {
    noteValue.value = v
  }

  function setZoom(v: number): void {
    zoom.value = Math.min(6, Math.max(0.4, v))
  }

  function setPan(x: number, y: number): void {
    panX.value = x
    panY.value = y
  }

  /* ---------------- 目录 ---------------- */

  async function refreshDirectory(silent: boolean): Promise<void> {
    try {
      const d = await reviewApi.directory()
      dir.items.value = d.items
      applyStats(d.stats)
      if (!silent && !dir.isOpen.value) dir.open()
    } catch (e) {
      toast.show("目录加载失败：" + errorMessage(e), "err")
    }
  }

  function toggleDirectory(): void {
    if (dir.isOpen.value) dir.close()
    else dir.open()
  }

  function openImageFromDirectory(imageId: number): void {
    if (imageId === data.value?.image_id) {
      dir.close()
      return
    }
    if (!confirmDiscard()) return
    dir.close()
    void loadById(imageId, true)
  }

  /* ---------------- 初始化 ---------------- */

  /** 支持 `/?image=<id>&crop=<crop_id>` 直达指定图（打分页 / 识别测试页的匹配图跳转用）。 */
  async function openDeepLink(): Promise<boolean> {
    const params = new URLSearchParams(window.location.search)
    const wantImage = Number(params.get("image") || 0)
    const wantCrop = Number(params.get("crop") || 0)
    if (!Number.isFinite(wantImage) || wantImage <= 0) return false
    if (!dir.items.value.some((it) => it.id === wantImage)) return false
    // 消费后清理地址栏参数，避免刷新/再切图后又被拉回这张
    params.delete("image")
    params.delete("crop")
    const qs = params.toString()
    window.history.replaceState(
      null,
      "",
      window.location.pathname + (qs ? `?${qs}` : "") + window.location.hash,
    )
    await loadById(wantImage, true)
    if (!data.value || data.value.image_id !== wantImage) return false
    if (wantCrop > 0 && data.value.heads.some((h) => h.crop_id === wantCrop)) {
      selectedCropId.value = wantCrop
    }
    return true
  }

  async function init(roles: { loadRoles: (q?: string) => Promise<void> }): Promise<void> {
    await roles.loadRoles()
    await refreshDirectory(true)
    if (await openDeepLink()) return
    await loadNextPending()
  }

  return {
    // state
    data,
    stats,
    loading,
    imageSrc,
    selectedCropId,
    draftRole,
    draftBbox,
    boxEditMode,
    manualMode,
    noteValue,
    headEdits,
    newHeads,
    zoom,
    panX,
    panY,
    finishedMessage,
    metaMessage,
    prefetch,
    // derived
    heads,
    selectedHead,
    hasHead,
    hasData,
    hasReviewData,
    dirty,
    pendingCount,
    fastMode,
    setFastMode,
    canAccept,
    canMove,
    canDeleteBox,
    canReset,
    canToggleFlag,
    canPrev,
    canNext,
    canNextPending,
    canManual,
    canEditHead,
    canToggleNonTraining,
    canComplete,
    acceptLabel,
    moveLabel,
    manualLabel,
    stageHint,
    transformStyle,
    // actions
    selectHead,
    chooseRole,
    loadNext,
    loadNextPending,
    loadById,
    loadPrev,
    confirmSelected,
    deleteSelectedBox,
    toggleBoxEdit,
    setDraftBbox,
    toggleNonTraining,
    toggleDeferred,
    toggleFlagged,
    resetImage,
    toggleManual,
    createManualBox,
    completeReview,
    setNote,
    setZoom,
    setPan,
    refreshDirectory,
    toggleDirectory,
    openImageFromDirectory,
    init,
    applyStats,
  }
}

export type ReviewSession = ReturnType<typeof useReviewSession>
