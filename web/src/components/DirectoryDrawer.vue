<script setup lang="ts">
import { computed, nextTick, ref } from "vue"

import { useVirtualRows } from "@/composables/useVirtualRows"
import type { DirectoryItem, Stats } from "@/types/api"

const props = defineProps<{
  items: DirectoryItem[]
  stats: Stats | null
  currentImageId: number | null
  isOpen: boolean
}>()

const emit = defineEmits<{
  (e: "close"): void
  (e: "open-image", imageId: number): void
}>()

/* ---------------- 过滤 ---------------- */

const search = ref("")
const state = ref("all")
const source = ref("")
const category = ref("")

const filtered = computed<DirectoryItem[]>(() => {
  const q = search.value.trim().toLowerCase()
  const st = state.value
  const src = source.value
  const cat = category.value
  return props.items.filter((it) => {
    if (q && !(it.file_name || "").toLowerCase().includes(q)) return false
    if (src && it.source !== src) return false
    if (cat && it.category !== cat) return false
    if (st === "approved" && !it.approved) return false
    if (st === "pending" && !it.pending_review) return false
    if (st === "deferred" && !it.deferred) return false
    if (st === "flagged" && !it.flagged) return false
    return true
  })
})

const ROW_H = 46

const { containerRef, totalHeight, offsetY, visibleRows, scrollToIndex } =
  useVirtualRows<DirectoryItem>(filtered, ROW_H, 6)

/** 定位当前图片：被筛选挡住时先清空筛选，再滚动到当前行。 */
async function locateCurrent(): Promise<void> {
  const id = props.currentImageId
  if (id == null) return
  let index = filtered.value.findIndex((it) => it.id === id)
  if (index < 0) {
    search.value = ""
    state.value = "all"
    source.value = ""
    category.value = ""
    await nextTick()
    index = filtered.value.findIndex((it) => it.id === id)
  }
  if (index < 0) return
  scrollToIndex(index)
}
</script>

<template>
  <aside v-show="isOpen" class="drawer">
    <div class="drawer-head">
      <div class="drawer-title">审批进度目录</div>
      <div class="drawer-actions">
        <button class="btn ghost" :disabled="currentImageId == null" @click="locateCurrent">
          定位当前
        </button>
        <button class="btn ghost" @click="emit('close')">关闭</button>
      </div>
    </div>
    <div v-if="stats" class="drawer-stats">
      <div class="stat-grid">
        <div><b>{{ stats.images_total }}</b><span>总数</span></div>
        <div><b>{{ stats.images_approved }}</b><span>已审批</span></div>
        <div><b>{{ stats.images_pending_review }}</b><span>待审剩余</span></div>
        <div><b>{{ stats.images_deferred }}</b><span>待定</span></div>
        <div><b>{{ stats.images_flagged }}</b><span>标记</span></div>
      </div>
      <div class="stat-sub">
        剩余待审（按来源）：
        <b>立绘 {{ stats.pending_by_source?.official_art || 0 }}</b> ·
        <b>CG {{ stats.pending_by_source?.vendor_cg || 0 }}</b> ·
        <b>官图 {{ stats.pending_by_source?.wallpaper_total || 0 }}</b>
      </div>
      <div class="stat-sub">
        剩余待审（按类别）：
        <b>art {{ stats.pending_by_category?.art || 0 }}</b> ·
        <b>scene {{ stats.pending_by_category?.scene || 0 }}</b>
      </div>
    </div>
    <div class="drawer-filters">
      <input v-model="search" type="text" placeholder="搜索文件名…" />
      <select v-model="state">
        <option value="all">全部</option>
        <option value="pending">待审</option>
        <option value="approved">已审批</option>
        <option value="deferred">待定</option>
        <option value="flagged">标记</option>
      </select>
      <select v-model="source">
        <option value="">全部来源</option>
        <option value="official_art">官方立绘</option>
        <option value="vendor_cg">第三方CG</option>
        <option value="wallpaper_total">官图</option>
      </select>
      <select v-model="category">
        <option value="">全部类别</option>
        <option value="art">art</option>
        <option value="scene">scene</option>
      </select>
    </div>
    <div ref="containerRef" class="dir-list">
      <div class="dir-spacer" :style="{ height: totalHeight + 'px' }">
        <div class="dir-rows" :style="{ transform: `translateY(${offsetY}px)` }">
          <div
            v-for="row in visibleRows"
            :key="row.item.id"
            class="dir-row"
            :class="{
              current: row.item.id === currentImageId,
              'is-deferred': row.item.deferred,
              'is-flagged': row.item.flagged,
            }"
            :style="{ height: ROW_H + 'px' }"
            @click="emit('open-image', row.item.id)"
          >
            <span class="dir-name">{{ row.item.file_name }}</span>
            <span class="dir-badges">
              <span v-if="row.item.approved" class="b ok">已审批</span>
              <span v-else-if="row.item.pending_review" class="b warn">待审</span>
              <span v-else-if="row.item.deferred" class="b">待定</span>
              <span v-if="row.item.deferred && row.item.pending_review" class="b">待定</span>
              <span v-if="row.item.flagged" class="b flag">标记</span>
              <span v-if="row.item.failed" class="b err">失败</span>
            </span>
            <span class="dir-heads">
              {{ row.item.n_heads && row.item.n_heads > 0 ? row.item.n_heads + "头" : "" }}
            </span>
          </div>
          <div v-if="!filtered.length" class="dir-empty">没有匹配的图片</div>
        </div>
      </div>
    </div>
  </aside>
</template>
