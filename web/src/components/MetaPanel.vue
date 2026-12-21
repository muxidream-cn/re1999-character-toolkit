<script setup lang="ts">
import { computed } from "vue"

import type { Head, ReviewImagePayload } from "@/types/api"

const props = defineProps<{
  data: ReviewImagePayload | null
  heads: Head[]
  finishedMessage: string
  dirty: boolean
}>()

const declared = computed(() => {
  const d = props.data
  if (!d) return ""
  return (d.declared_roles || []).map((r) => r.role_name).join("、") || "无"
})

/** 已框选角色：已确认头以确认角色为准（覆盖模型推荐），待审头显示模型推荐，按头顺序去重。 */
const framedRoles = computed(() => {
  const seen = new Set<string | number>()
  const names: string[] = []
  const push = (id: number | null | undefined, name: string | null | undefined) => {
    if (!name) return
    const key = id ?? name
    if (seen.has(key)) return
    seen.add(key)
    names.push(name)
  }
  for (const h of props.heads) {
    if (h.review_status === "deleted") continue
    if (h.review_status === "accepted") {
      if (h.assigned_role_id != null && h.assigned_role_name) {
        push(h.assigned_role_id, h.assigned_role_name)
      } else if (h.predicted_role) {
        push(h.predicted_role.role_id, h.predicted_role.role_name)
      }
    } else if (h.predicted_role) {
      push(h.predicted_role.role_id, h.predicted_role.role_name)
    }
  }
  return names.join("、") || "无"
})

const badge = computed(() => {
  const d = props.data
  if (!d) return ""
  if (d.failed) return "读取失败"
  return (
    (d.approved ? "已审批" : "未审批") +
    (d.deferred ? " · 待定" : "") +
    (d.flagged ? " · 标记" : "") +
    (props.dirty ? " · 有未提交修改" : "")
  )
})

const badgeClass = computed(() => (props.data?.failed ? "badge err" : "badge"))

/** 当前图是否有头框被标记为非训练数据（已删除的不算） */
const nonTrainingCount = computed(
  () =>
    props.heads.filter((h) => h.review_status !== "deleted" && h.non_training).length,
)
</script>

<template>
  <div v-if="data" class="img-meta">
    <div>
      <b>{{ data.file_name }}</b>
      <span :class="badgeClass">{{ badge }}</span>
      <span v-if="nonTrainingCount > 0" class="badge blue" title="有框选仅作图片信息标注，不参与角色识别训练">
        非训练数据{{ nonTrainingCount > 1 ? ` · ${nonTrainingCount}` : "" }}
      </span>
    </div>
    <div>来源：{{ data.source }} · 类别：{{ data.category || "-" }}</div>
    <div>
      尺寸：{{ data.width || "?" }} × {{ data.height || "?" }} · 检出 <b>{{ data.n_heads }}</b> 个头
    </div>
    <div>原标注角色：{{ declared }}</div>
    <div>已框选角色：{{ framedRoles }}</div>
  </div>
  <div v-else-if="finishedMessage" class="img-meta">{{ finishedMessage }}</div>
</template>
