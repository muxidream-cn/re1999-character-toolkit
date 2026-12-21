<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue"

import HeadBox from "@/components/HeadBox.vue"
import { useToast } from "@/composables/useToast"
import { editBox, toNormPoint } from "@/utils/geometry"
import type { BoxRect, Head } from "@/types/api"

const props = defineProps<{
  heads: Head[]
  imageSrc: string
  selectedCropId: number | null
  draftBbox: BoxRect | null
  boxEditMode: boolean
  manualMode: boolean
  zoom: number
  panX: number
  panY: number
  transformStyle: string
  stageHint: string
}>()

const emit = defineEmits<{
  (e: "select", cropId: number): void
  (e: "set-draft-bbox", bbox: BoxRect | null): void
  (e: "set-pan", x: number, y: number): void
  (e: "zoom-by", factor: number): void
  (e: "manual-box", bbox: BoxRect): void
}>()

const toast = useToast()
const stageRef = ref<HTMLElement | null>(null)
const imgRef = ref<HTMLImageElement | null>(null)

/** 框层尺寸直接由 stage-inner（= 图片布局尺寸）撑开，无需手写 clientWidth/Height。 */

function imageRect(): DOMRect | null {
  return imgRef.value?.getBoundingClientRect() ?? null
}

/* ---------------- 框编辑（拖动 / 手柄缩放） ---------------- */

let editStart: { x: number; y: number } | null = null
let editBase: BoxRect | null = null
let editHandle: string | null = null

function startEditDrag(ev: MouseEvent, handle: string | null): void {
  const rect = imageRect()
  const head = props.heads.find((h) => h.crop_id === props.selectedCropId)
  if (!rect || !head) return
  const base = props.draftBbox ?? { x: head.bbox[0], y: head.bbox[1], w: head.bbox[2], h: head.bbox[3] }
  editBase = { ...base }
  editHandle = handle
  editStart = toNormPoint(rect, ev.clientX, ev.clientY)
  window.addEventListener("mousemove", onEditMove)
  window.addEventListener("mouseup", onEditUp)
}

function onEditMove(ev: MouseEvent): void {
  const rect = imageRect()
  if (!rect || !editStart || !editBase) return
  const p = toNormPoint(rect, ev.clientX, ev.clientY)
  emit("set-draft-bbox", editBox(editBase, editHandle, p.x - editStart.x, p.y - editStart.y))
}

function onEditUp(): void {
  window.removeEventListener("mousemove", onEditMove)
  window.removeEventListener("mouseup", onEditUp)
  editStart = null
  editBase = null
  editHandle = null
}

/* ---------------- 手动框选 ---------------- */

let manualStart: { x: number; y: number } | null = null
/** 归一化后的临时 marquee 框（用于显示） */
const marquee = ref<BoxRect | null>(null)

function startManual(ev: MouseEvent): void {
  if (!props.manualMode) return
  const rect = imageRect()
  if (!rect) return
  if (
    ev.clientX < rect.left ||
    ev.clientX > rect.right ||
    ev.clientY < rect.top ||
    ev.clientY > rect.bottom
  ) {
    return
  }
  manualStart = { x: ev.clientX, y: ev.clientY }
  marquee.value = { x: 0, y: 0, w: 0, h: 0 }
  window.addEventListener("mousemove", onManualMove)
  window.addEventListener("mouseup", onManualUp)
}

function onManualMove(ev: MouseEvent): void {
  const rect = imageRect()
  if (!rect || !manualStart) return
  const x1 = Math.max(rect.left, Math.min(rect.right, ev.clientX))
  const y1 = Math.max(rect.top, Math.min(rect.bottom, ev.clientY))
  const x = Math.min(manualStart.x, x1)
  const y = Math.min(manualStart.y, y1)
  marquee.value = {
    x: (x - rect.left) / rect.width,
    y: (y - rect.top) / rect.height,
    w: Math.abs(x1 - manualStart.x) / rect.width,
    h: Math.abs(y1 - manualStart.y) / rect.height,
  }
}

function onManualUp(ev: MouseEvent): void {
  window.removeEventListener("mousemove", onManualMove)
  window.removeEventListener("mouseup", onManualUp)
  const start = manualStart
  manualStart = null
  const rect = imageRect()
  const box = marquee.value
  marquee.value = null
  if (!rect || !start) return
  const x1 = Math.max(rect.left, Math.min(rect.right, ev.clientX))
  const y1 = Math.max(rect.top, Math.min(rect.bottom, ev.clientY))
  const bw = Math.abs(x1 - start.x)
  const bh = Math.abs(y1 - start.y)
  if (bw < 12 || bh < 12) {
    toast.show("框太小，请重新画", "err")
    return
  }
  if (!box) return
  emit("manual-box", box)
}

/* ---------------- 缩放与平移 ---------------- */

let panning = false
let panOrigin = { x: 0, y: 0 }

function onStageMousedown(ev: MouseEvent): void {
  if (props.manualMode) {
    startManual(ev)
    return
  }
  if (props.boxEditMode) return
  const target = ev.target as HTMLElement
  if (target.closest(".head-box")) return
  panning = true
  panOrigin = { x: ev.clientX - props.panX, y: ev.clientY - props.panY }
  window.addEventListener("mousemove", onPanMove)
  window.addEventListener("mouseup", onPanUp)
}

function onPanMove(ev: MouseEvent): void {
  if (!panning) return
  emit("set-pan", ev.clientX - panOrigin.x, ev.clientY - panOrigin.y)
}

function onPanUp(): void {
  panning = false
  window.removeEventListener("mousemove", onPanMove)
  window.removeEventListener("mouseup", onPanUp)
}

function onWheel(ev: WheelEvent): void {
  if (props.manualMode || props.boxEditMode) return
  ev.preventDefault()
  emit("zoom-by", ev.deltaY > 0 ? 0.9 : 1.1)
}

onMounted(() => {
  stageRef.value?.addEventListener("wheel", onWheel, { passive: false })
})

onBeforeUnmount(() => {
  stageRef.value?.removeEventListener("wheel", onWheel)
  onEditUp()
  onPanUp()
  window.removeEventListener("mousemove", onManualMove)
  window.removeEventListener("mouseup", onManualUp)
  editBase = null
  editStart = null
  manualStart = null
})

const editingBbox = computed<[number, number, number, number] | null>(() =>
  props.draftBbox
    ? [props.draftBbox.x, props.draftBbox.y, props.draftBbox.w, props.draftBbox.h]
    : null,
)
</script>

<template>
  <section
    ref="stageRef"
    class="stage"
    :class="{ 'manual-mode': manualMode }"
    @mousedown="onStageMousedown"
  >
    <div class="stage-inner" :style="{ transform: transformStyle }">
      <img ref="imgRef" :src="imageSrc" alt="全图" draggable="false" />
      <div class="box-layer">
        <HeadBox
          v-for="h in heads"
          :key="h.crop_id"
          :head="h"
          :selected="h.crop_id === selectedCropId"
          :editing="h.crop_id === selectedCropId && boxEditMode"
          :draft-bbox="h.crop_id === selectedCropId ? editingBbox : null"
          @select="emit('select', $event)"
          @drag-start="startEditDrag"
        />
        <div
          v-if="marquee"
          class="marquee"
          :style="{
            left: marquee.x * 100 + '%',
            top: marquee.y * 100 + '%',
            width: marquee.w * 100 + '%',
            height: marquee.h * 100 + '%',
          }"
        ></div>
      </div>
    </div>
    <div class="stage-hint">{{ stageHint }}</div>
  </section>
</template>
