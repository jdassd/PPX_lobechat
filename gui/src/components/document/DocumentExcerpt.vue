<script setup>
defineProps({ parts: { type: Array, default: () => [] } })
</script>

<template>
  <template v-for="(part, index) in parts" :key="index">
    <mark v-if="part.highlight">{{ part.text }}</mark
    ><span v-else>{{ part.text }}</span>
  </template>
</template>

<style scoped>
mark {
  color: var(--ppx-text-primary);
  background: color-mix(in srgb, var(--el-color-warning) 35%, transparent);
  border-radius: 2px;
  padding: 0 1px;
}
</style>
