<script setup lang="ts">
/** 入口壳：按路径分发页面。
 *  - /score、/scoring → 打分可视化页面
 *  - /test、/testing  → 识别测试（上传图片 / 文件夹遍历）
 *  - 其他路径         → 审批工作台（原 App.vue，已改名 ReviewApp.vue）
 * 不引入 vue-router，各页面互不加载对方逻辑。
 */
import { defineAsyncComponent } from "vue"

import ReviewApp from "@/ReviewApp.vue"

const path = window.location.pathname.replace(/\/+$/, "") || "/"
const isScoring = path === "/score" || path === "/scoring"
const isTest = path === "/test" || path === "/testing"
const ScoringPage = defineAsyncComponent(() => import("@/components/ScoringPage.vue"))
const TestPage = defineAsyncComponent(() => import("@/components/TestPage.vue"))
</script>

<template>
  <ScoringPage v-if="isScoring" />
  <TestPage v-else-if="isTest" />
  <ReviewApp v-else />
</template>
