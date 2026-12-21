<script setup lang="ts">
import { computed } from "vue"

import type { Head } from "@/types/api"

const props = defineProps<{
  head: Head | null
  hasData: boolean
  loading: boolean
  finishedMessage: string
  /** 手动模式下的提示/选中态 */
  manualMode: boolean
}>()

const cropUrl = computed(() =>
  !props.loading && props.head && props.head.review_status !== "deleted" && !props.head.is_new
    ? props.head.crop_url
    : "",
)

const emptyText = computed(() => {
  if (props.loading) return "加载中…"
  if (!props.hasData) return props.finishedMessage || ""
  if (props.head?.is_new) return "新添加的框：完成审批后生成裁图"
  if (!props.head) return "← 点击左侧头部框开始"
  return "← 点击左侧头部框开始"
})
</script>

<template>
  <div class="crop-box">
    <img v-if="cropUrl" :src="cropUrl" alt="头部裁图" />
    <div v-else class="crop-empty">{{ emptyText }}</div>
  </div>
</template>
