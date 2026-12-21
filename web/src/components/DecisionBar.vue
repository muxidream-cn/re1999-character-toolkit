<script setup lang="ts">
const props = defineProps<{
  canManual: boolean
  canMove: boolean
  canDelete: boolean
  canAccept: boolean
  canComplete: boolean
  manualMode: boolean
  manualLabel: string
  moveLabel: string
  acceptLabel: string
  /** 当前选中头是否标记为非训练数据 */
  nonTraining: boolean
  canToggleNonTraining: boolean
  /** 快速审批模式（按钮下方 switch 控制，持久化到 localStorage） */
  fastMode: boolean
}>()

const emit = defineEmits<{
  (e: "manual"): void
  (e: "move"): void
  (e: "delete-box"): void
  (e: "toggle-non-training"): void
  (e: "accept"): void
  (e: "complete"): void
  (e: "toggle-fast", value: boolean): void
}>()
</script>

<template>
  <div class="decision-wrap">
    <div class="decision">
      <button
        class="btn manual"
        :class="{ active: props.manualMode }"
        :disabled="!props.canManual"
        data-tip="漏检的头 / 标错了要补一个"
        aria-label="添加框选：漏检的头 / 标错了要补一个"
        @click="emit('manual')"
      >
        {{ props.manualLabel }} <kbd>{{ props.manualMode ? "Esc" : "N" }}</kbd>
      </button>
      <button class="btn" :disabled="!props.canMove" @click="emit('move')">
        {{ props.moveLabel }} <kbd>M</kbd>
      </button>
      <button class="btn danger" :disabled="!props.canDelete" @click="emit('delete-box')">
        删除框选 <kbd>X</kbd>
      </button>
    </div>
    <div class="decision">
      <button
        class="btn toggle non-training"
        :class="{ active: props.nonTraining }"
        :disabled="!props.canToggleNonTraining"
        :aria-pressed="props.nonTraining"
        data-tip="只作为图片信息标注，不用于角色识别训练"
        @click="emit('toggle-non-training')"
      >
        非训练数据 <kbd>Z</kbd>
      </button>
      <button class="btn primary" :disabled="!props.canAccept" @click="emit('accept')">
        {{ props.acceptLabel }} <kbd>C</kbd>
      </button>
      <button
        class="btn complete"
        :disabled="!props.canComplete"
        :data-tip="
          props.fastMode
            ? '快速模式：自动采用推荐，无推荐按删除处理，不弹确认'
            : '逐个确认/删除全部头后才能完成审批'
        "
        @click="emit('complete')"
      >
        完成审批 <kbd>空格</kbd>
      </button>
    </div>

    <label class="mode-switch">
      <input
        type="checkbox"
        role="switch"
        :checked="props.fastMode"
        @change="emit('toggle-fast', ($event.target as HTMLInputElement).checked)"
      />
      <span class="mode-track" aria-hidden="true"><span class="mode-thumb"></span></span>
      <span class="mode-text">
        <span class="mode-name">快速审批</span>
        <small class="mode-hint">
          {{
            props.fastMode
              ? "开：有待审时点击完成审批——有推荐按推荐通过，无推荐按删除，未确认的新框丢弃【容易误通过，请注意验证】"
              : "关：必须逐个确认完才能完成审批"
          }}
        </small>
      </span>
    </label>
  </div>
</template>
