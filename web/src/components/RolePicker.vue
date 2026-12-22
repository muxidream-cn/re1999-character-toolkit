<script setup lang="ts">
import { ref } from "vue"

import type { DraftRole, Role } from "@/types/api"

const props = withDefaults(defineProps<{
  roles: Role[]
  rolesError: string
  draftRole: DraftRole | null
  disabled: boolean
  refreshing?: boolean
}>(), {
  refreshing: false,
})

const emit = defineEmits<{
  (e: "choose", roleId: number, roleName: string): void
  (e: "search", q: string): void
  (e: "refresh", q: string): void
}>()

/** 与旧实现一致：输入去抖 250ms 后请求后端搜索。 */
let searchTimer: ReturnType<typeof setTimeout> | undefined
const searchText = ref("")

function onInput(): void {
  clearTimeout(searchTimer)
  const q = searchText.value.trim()
  searchTimer = setTimeout(() => emit("search", q), 250)
}

function onRefresh(): void {
  clearTimeout(searchTimer)
  emit("refresh", searchText.value.trim())
}

defineExpose({ searchText })
</script>

<template>
  <div class="role-picker">
    <div class="role-head">
      <label for="roleSearch">全部角色（可搜索）</label>
      <button
        type="button"
        class="role-refresh"
        :disabled="disabled || refreshing"
        :title="refreshing ? '正在从 1999 服务同步最新角色…' : '从 1999 服务手动获取最新角色'"
        @click="onRefresh"
      >
        {{ refreshing ? "刷新中…" : "刷新" }}
      </button>
    </div>
    <input
      id="roleSearch"
      v-model="searchText"
      type="text"
      placeholder="输入角色名 / 阵营 / 种族…"
      autocomplete="off"
      :disabled="disabled"
      @input="onInput"
    />
    <div class="role-list">
      <div v-if="rolesError" class="role-empty">{{ rolesError }}</div>
      <div v-else-if="!roles.length" class="role-empty">没有匹配的角色</div>
      <template v-else>
        <div
          v-for="r in roles.slice(0, 300)"
          :key="r.id"
          class="role-item"
          :class="{
            active: r.id === (draftRole?.role_id ?? null),
            disabled: disabled,
          }"
          @click="disabled ? undefined : emit('choose', r.id, r.name)"
        >
          {{ r.name }}
          <span class="meta">{{ r.camp || "" }}{{ r.race ? " · " + r.race : "" }}</span>
        </div>
      </template>
    </div>
  </div>
</template>
