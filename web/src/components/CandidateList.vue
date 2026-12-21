<script setup lang="ts">
import type { Candidate, DraftRole } from "@/types/api"

const props = defineProps<{
  candidates: Candidate[]
  draftRole: DraftRole | null
  disabled: boolean
}>()

const emit = defineEmits<{ (e: "choose", roleId: number, roleName: string): void }>()
</script>

<template>
  <div class="cands">
    <div
      v-for="(c, i) in props.candidates"
      :key="c.role_id"
      class="cand"
      :class="{
        chosen: c.role_id === (draftRole?.role_id ?? null),
        disabled: disabled,
      }"
      @click="disabled ? undefined : emit('choose', c.role_id, c.role_name)"
    >
      <span class="idx">{{ i + 1 }}</span>
      <span class="nm">{{ c.role_name }}</span>
      <span
        v-if="c.tie_count > 1"
        class="tie"
        :title="`该分数上有 ${c.tie_count} 张参考图，可能与其他角色共享标注`"
      >
        共享×{{ c.tie_count }}
      </span>
      <span class="sc" :class="{ hi: (c.similarity_percent ?? 0) >= 85 }">
        {{ (c.similarity_percent ?? 0).toFixed(1) }}%
      </span>
    </div>
  </div>
</template>
