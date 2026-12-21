<script setup lang="ts">
import { computed } from "vue"

import type { Head } from "@/types/api"

const props = defineProps<{
  head: Head
  selected: boolean
  editing: boolean
  /** 选中的框在编辑时使用的临时几何；未提供则用 head.bbox */
  draftBbox: [number, number, number, number] | null
}>()

const emit = defineEmits<{
  (e: "select", cropId: number): void
  (e: "drag-start", ev: MouseEvent, handle: string | null): void
}>()

const bbox = computed(() => props.draftBbox ?? props.head.bbox)

const boxClass = computed(() => {
  const h = props.head
  return [
    "head-box",
    h.detector === "manual" ? "manual" : "",
    h.review_status === "accepted" ? "accepted" : "",
    h.review_status === "accepted" && h.non_training ? "non-training" : "",
    h.review_status === "deleted" ? "deleted" : "",
    props.selected ? "selected" : "",
    props.selected && props.editing ? "editing" : "",
  ]
    .filter(Boolean)
    .join(" ")
})

const label = computed(() => {
  const h = props.head
  if (h.review_status === "deleted") return "已删除"
  if (h.review_status === "accepted") return h.assigned_role_name || "已确认"
  if (h.predicted_role) return "推荐：" + h.predicted_role.role_name
  return "待审"
})

const boxStyle = computed(() => ({
  left: bbox.value[0] * 100 + "%",
  top: bbox.value[1] * 100 + "%",
  width: bbox.value[2] * 100 + "%",
  height: bbox.value[3] * 100 + "%",
}))

const HANDLES = ["nw", "ne", "sw", "se", "n", "s", "w", "e"] as const

function onClick(ev: MouseEvent): void {
  if (props.editing) return
  ev.stopPropagation()
  emit("select", props.head.crop_id)
}

function onMousedown(ev: MouseEvent): void {
  if (!props.editing) return
  ev.preventDefault()
  ev.stopPropagation()
  const target = ev.target as HTMLElement
  const handle = target.dataset.h ?? null
  if (!handle && !target.classList.contains("head-box")) return
  emit("drag-start", ev, handle)
}
</script>

<template>
  <div
    :class="boxClass"
    :style="boxStyle"
    :data-crop="head.crop_id"
    @click="onClick"
    @mousedown="onMousedown"
  >
    <span class="tag">{{ label }}</span>
    <template v-if="selected && editing">
      <span v-for="h in HANDLES" :key="h" class="handle" :class="h" :data-h="h"></span>
    </template>
  </div>
</template>
