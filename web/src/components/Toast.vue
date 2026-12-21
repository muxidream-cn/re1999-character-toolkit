<script setup lang="ts">
import { useToast } from "@/composables/useToast"

const { message, kind } = useToast()
</script>

<template>
  <div v-if="message" class="toast" :class="kind">{{ message }}</div>
</template>
