<script setup lang="ts">
import { computed } from "vue"

import type { Stats } from "@/types/api"

const props = defineProps<{
  stats: Stats | null
  deferred: boolean
  flagged: boolean
  canReset: boolean
  canToggle: boolean
  canPrev: boolean
  canNext: boolean
  canNextPending: boolean
}>()

const emit = defineEmits<{
  (e: "reset"): void
  (e: "toggle-deferred"): void
  (e: "toggle-flagged"): void
  (e: "prev"): void
  (e: "next"): void
  (e: "next-pending"): void
  (e: "directory"): void
  (e: "guide"): void
}>()

const statText = computed(() => {
  const s = props.stats
  if (!s) return "加载中…"
  const total = s.images_total || 0
  const approved = s.images_approved || 0
  const pendingReview = s.images_pending_review || 0
  const deferred = s.images_deferred || 0
  const flagged = s.images_flagged || 0
  const pct = total ? Math.round((approved / total) * 100) : 0
  return `已审批 ${approved} / 共 ${total}（${pct}%）· 待审 ${pendingReview} · 待定 ${deferred} · 标记 ${flagged}`
})

const pct = computed(() => {
  const s = props.stats
  if (!s || !s.images_total) return 0
  return Math.round((s.images_approved / s.images_total) * 100)
})
</script>

<template>
  <header class="topbar">
    <div class="brand">角色复核工作台</div>
    <div class="progress">
      <span>{{ statText }}</span>
      <div class="bar">
        <div class="fill" :style="{ width: pct + '%' }"></div>
      </div>
    </div>
    <div class="actions">
      <button class="btn ghost" :disabled="!canReset" @click="emit('reset')">重置 <kbd>R</kbd></button>
      <button
        class="btn toggle"
        :class="{ active: deferred }"
        :disabled="!canToggle"
        @click="emit('toggle-deferred')"
      >
        待定 <kbd>Q</kbd>
      </button>
      <button
        class="btn toggle"
        :class="{ active: flagged }"
        :disabled="!canToggle"
        @click="emit('toggle-flagged')"
      >
        标记 <kbd>F</kbd>
      </button>
      <span class="sep"></span>
      <button class="btn ghost" :disabled="!canPrev" @click="emit('prev')">上一张 <kbd>A</kbd></button>
      <button class="btn" :disabled="!canNext" @click="emit('next')">下一张 <kbd>D</kbd></button>
      <button class="btn ghost" :disabled="!canNextPending" @click="emit('next-pending')">最新待审批</button>
      <button class="btn ghost" @click="emit('guide')">框选说明</button>
      <a class="btn ghost" href="/score" target="_blank" rel="noopener">打分明细</a>
      <a class="btn ghost" href="/test" target="_blank" rel="noopener">识别测试</a>
      <button class="btn" @click="emit('directory')">目录 <kbd>T</kbd></button>
    </div>
  </header>
</template>
