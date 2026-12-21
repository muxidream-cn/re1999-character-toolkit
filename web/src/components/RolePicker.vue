<script setup lang="ts">
import { ref } from "vue"

import type { DraftRole, Role } from "@/types/api"

const props = defineProps<{
  roles: Role[]
  rolesError: string
  draftRole: DraftRole | null
  disabled: boolean
}>()

const emit = defineEmits<{
  (e: "choose", roleId: number, roleName: string): void
  (e: "search", q: string): void
}>()

/** 与旧实现一致：输入去抖 250ms 后请求后端搜索。 */
let searchTimer: ReturnType<typeof setTimeout> | undefined
const searchText = ref("")

function onInput(): void {
  clearTimeout(searchTimer)
  const q = searchText.value.trim()
  searchTimer = setTimeout(() => emit("search", q), 250)
}

defineExpose({ searchText })
</script>

<template>
  <div class="role-picker">
    <label for="roleSearch">全部角色（可搜索）</label>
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
