<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue"

import TopBar from "@/components/TopBar.vue"
import DirectoryDrawer from "@/components/DirectoryDrawer.vue"
import ImageStage from "@/components/ImageStage.vue"
import MetaPanel from "@/components/MetaPanel.vue"
import CropPreview from "@/components/CropPreview.vue"
import CandidateList from "@/components/CandidateList.vue"
import RolePicker from "@/components/RolePicker.vue"
import DecisionBar from "@/components/DecisionBar.vue"
import Toast from "@/components/Toast.vue"
import GuideModal from "@/components/GuideModal.vue"

import { useDirectoryState } from "@/composables/useDirectory"
import { useRolesState } from "@/composables/useRoles"
import { useReviewSession } from "@/composables/useReviewSession"
import { useToast } from "@/composables/useToast"
import type { BoxRect } from "@/types/api"

const dir = useDirectoryState()
const toast = useToast()
const roles = useRolesState()
/** 会话状态：解构出的 ref/computed 在模板中自动解包，脚本中加 .value。 */
const session = useReviewSession(dir, toast)
const {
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
  heads,
  selectedHead,
  hasData,
  canAccept,
  canMove,
  canDeleteBox,
  canComplete,
  canReset,
  canToggleFlag,
  canPrev,
  canNext,
  canNextPending,
  canManual,
  canEditHead,
  canToggleNonTraining,
  dirty,
  acceptLabel,
  moveLabel,
  manualLabel,
  stageHint,
  transformStyle,
  zoom,
  panX,
  panY,
  finishedMessage,
  metaMessage,
} = session

const candidateList = computed(() => selectedHead.value?.candidates ?? [])
const guideOpen = ref(false)

/* ---------------- 交互联动 ---------------- */

function onSetDraftBbox(b: BoxRect | null): void {
  session.setDraftBbox(b)
}

function onSetPan(x: number, y: number): void {
  session.setPan(x, y)
}

function onZoomBy(factor: number): void {
  session.setZoom(zoom.value * factor)
}

function onManualBox(b: BoxRect): void {
  void session.createManualBox(b)
}

/** 角色选择器「刷新」：从 1999 服务拉取最新角色，结果用 toast 提示。 */
async function onRefreshRoles(q: string): Promise<void> {
  const r = await roles.refreshRoles(q)
  toast.show(r.message, r.ok ? "ok" : "err")
}

/* ---------------- 键盘快捷键 ----------------
 * R 重置 · X 删除框选 · N 添加框选 · M 修改位置 · 空格 完成审批
 * A 上一张 · D 下一张(列表下一张) · Q 待定 · F 标记 · T 目录
 * C 确认 · Z 非训练数据 · 1~5 选候选 · Esc 退出模式
 * 带 Ctrl/Meta/Alt 的组合键不触发单键快捷键（避免 Ctrl+Z 等误触）。
 */
function isEditableTarget(target: EventTarget | null): boolean {
  const tag = (target as HTMLElement | null)?.tagName
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT"
}

function onKeydown(e: KeyboardEvent): void {
  if (isEditableTarget(e.target)) {
    if (e.key === "Escape") (e.target as HTMLElement).blur()
    return
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (e.key === "Escape") {
    // 弹窗打开时 Esc 只关弹窗，避免误退编辑模式
    if (guideOpen.value) {
      guideOpen.value = false
      return
    }
    if (manualMode.value) session.toggleManual()
    if (boxEditMode.value) session.toggleBoxEdit()
    if (dir.isOpen.value) dir.close()
    return
  }
  // 说明弹窗打开时，屏蔽其余快捷键
  if (guideOpen.value) return
  if (e.key >= "1" && e.key <= "5") {
    const c = selectedHead.value?.candidates?.[parseInt(e.key) - 1]
    if (c) session.chooseRole(c.role_id, c.role_name)
    return
  }
  const key = e.key.toLowerCase()
  // 单次动作类快捷键长按时不重复触发
  if (e.repeat && key !== "a" && key !== "d") return
  switch (key) {
    case "c":
      if (canAccept.value) session.confirmSelected()
      break
    case " ":
      // 空格：完成审批（阻止页面滚动 / 焦点按钮的默认点击）
      e.preventDefault()
      if (canComplete.value) void session.completeReview()
      break
    case "z":
      if (canToggleNonTraining.value) void session.toggleNonTraining()
      break
    case "x":
      if (canDeleteBox.value) void session.deleteSelectedBox()
      break
    case "n":
      if (canManual.value) session.toggleManual()
      break
    case "m":
      if (canMove.value) session.toggleBoxEdit()
      break
    case "q":
      if (canToggleFlag.value) void session.toggleDeferred()
      break
    case "r":
      if (canReset.value) void session.resetImage()
      break
    case "f":
      if (canToggleFlag.value) void session.toggleFlagged()
      break
    case "t":
      session.toggleDirectory()
      break
    case "a":
      if (canPrev.value) void session.loadPrev()
      break
    case "d":
      if (canNext.value) void session.loadNext()
      break
  }
}

onMounted(() => {
  window.addEventListener("keydown", onKeydown)
  window.addEventListener("beforeunload", onBeforeUnload)
  void session.init(roles)
})

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown)
  window.removeEventListener("beforeunload", onBeforeUnload)
})

/** 有未提交的暂存修改时阻止直接刷新/关闭页签；快速模式自动放弃暂存、不弹提示。 */
function onBeforeUnload(e: BeforeUnloadEvent): void {
  if (!dirty.value || session.fastMode.value) return
  e.preventDefault()
  e.returnValue = ""
}
</script>

<template>
  <TopBar
    :stats="stats"
    :deferred="!!data?.deferred"
    :flagged="!!data?.flagged"
    :can-reset="canReset"
    :can-toggle="canToggleFlag"
    :can-prev="canPrev"
    :can-next="canNext"
    :can-next-pending="canNextPending"
    @reset="session.resetImage()"
    @toggle-deferred="session.toggleDeferred()"
    @toggle-flagged="session.toggleFlagged()"
    @prev="session.loadPrev()"
    @next="session.loadNext()"
    @next-pending="session.loadNextPending()"
    @directory="session.toggleDirectory()"
    @guide="guideOpen = true"
  />

  <main class="layout">
    <ImageStage
      :heads="heads"
      :image-src="imageSrc"
      :selected-crop-id="selectedCropId"
      :draft-bbox="draftBbox"
      :box-edit-mode="boxEditMode"
      :manual-mode="manualMode"
      :zoom="zoom"
      :pan-x="panX"
      :pan-y="panY"
      :transform-style="transformStyle"
      :stage-hint="stageHint"
      @select="session.selectHead"
      @set-draft-bbox="onSetDraftBbox"
      @set-pan="onSetPan"
      @zoom-by="onZoomBy"
      @manual-box="onManualBox"
    />

    <aside class="panel">
      <MetaPanel :data="data" :heads="heads" :finished-message="metaMessage" :dirty="dirty" />

      <CropPreview
        :head="selectedHead"
        :has-data="hasData"
        :loading="loading"
        :finished-message="finishedMessage"
        :manual-mode="manualMode"
      />

      <CandidateList
        :candidates="candidateList"
        :draft-role="draftRole"
        :disabled="!canEditHead"
        @choose="session.chooseRole"
      />

      <RolePicker
        :roles="roles.roles.value"
        :roles-error="roles.rolesError.value"
        :draft-role="draftRole"
        :disabled="!canEditHead"
        :refreshing="roles.refreshing.value"
        @choose="session.chooseRole"
        @search="roles.loadRoles"
        @refresh="onRefreshRoles"
      />

      <DecisionBar
        :can-manual="canManual"
        :can-move="canMove"
        :can-delete="canDeleteBox"
        :can-accept="canAccept"
        :can-complete="canComplete"
        :manual-mode="manualMode"
        :manual-label="manualLabel"
        :accept-label="acceptLabel"
        :move-label="moveLabel"
        :non-training="selectedHead?.non_training ?? false"
        :can-toggle-non-training="canToggleNonTraining"
        :fast-mode="session.fastMode.value"
        @toggle-fast="session.setFastMode"
        @manual="session.toggleManual()"
        @accept="session.confirmSelected()"
        @toggle-non-training="session.toggleNonTraining()"
        @move="session.toggleBoxEdit()"
        @delete-box="session.deleteSelectedBox()"
        @complete="session.completeReview()"
      />

      <div class="note-row">
        <input
          :value="noteValue"
          type="text"
          placeholder="备注（可选）"
          :disabled="!canEditHead"
          @input="session.setNote(($event.target as HTMLInputElement).value)"
        />
      </div>
    </aside>
  </main>

  <DirectoryDrawer
    :items="dir.items.value"
    :stats="stats"
    :current-image-id="data?.image_id ?? null"
    :is-open="dir.isOpen.value"
    @close="dir.close"
    @open-image="session.openImageFromDirectory"
  />

  <GuideModal :is-open="guideOpen" @close="guideOpen = false" />

  <Toast />
</template>
