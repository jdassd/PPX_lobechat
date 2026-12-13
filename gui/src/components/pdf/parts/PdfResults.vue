<script setup>
import { computed, inject, ref, watch } from 'vue'
import ResultActions from '@/components/shared/ResultActions.vue'

const props = defineProps({ result: { type: Object, default: null } })
const { openPath } = inject('pdfApi')
const page = ref(1)
const failurePage = ref(1)
const size = 30
const files = computed(() => {
  const result = props.result
  if (!result || result.dryRun) return []
  if (result.outputAssets?.length) {
    return result.outputAssets.filter((asset) => asset?.path && asset.kind !== 'directory').map((asset) => asset.path)
  }
  // Earlier desktop builds only returned paths. They can still be opened,
  // but only the task's actual output assets can be sent to another operation.
  return result.files?.length ? result.files : result.output ? [result.output] : []
})
const shown = computed(() => files.value.slice((page.value - 1) * size, page.value * size))
const failures = computed(() => props.result?.failures || [])
const failureRows = computed(() => failures.value.slice((failurePage.value - 1) * size, failurePage.value * size))
watch(
  () => props.result,
  () => {
    page.value = 1
    failurePage.value = 1
  }
)
</script>

<template>
  <section v-if="result" class="result-block" aria-live="polite">
    <div class="result-head">
      <p class="result-title"><el-tag v-if="result.partial" type="warning" size="small">部分完成</el-tag> {{ result.msg }}</p>
      <div v-if="files.length" class="result-actions">
        <el-button v-if="result.outputDir" link type="primary" @click="openPath(result.outputDir)">打开目录</el-button>
        <ResultActions v-if="result.outputAssets?.length" :assets="result.outputAssets" />
      </div>
    </div>
    <el-alert v-for="(warning, index) in result.warnings || []" :key="index" type="warning" :title="warning" :closable="false" />
    <slot />
    <el-scrollbar v-if="files.length" max-height="180px">
      <div class="result-list">
        <el-tag v-for="file in shown" :key="file" type="success" effect="light" role="button" tabindex="0" :title="file" @click="openPath(file)" @keydown.enter.prevent="openPath(file)" @keydown.space.prevent="openPath(file)">
          {{ file }}
        </el-tag>
      </div>
    </el-scrollbar>
    <el-pagination v-if="files.length > size" v-model:current-page="page" small layout="prev, pager, next, total" :pager-count="5" :total="files.length" :page-size="size" />
    <details v-if="failures.length" :open="!files.length">
      <summary>查看失败原因（{{ failures.length }} 项）</summary>
      <el-scrollbar max-height="150px">
        <p v-for="(item, index) in failureRows" :key="index">{{ item.input }} · {{ item.error || item.message }}</p>
      </el-scrollbar>
      <el-pagination v-if="failures.length > size" v-model:current-page="failurePage" small layout="prev, pager, next, total" :pager-count="5" :total="failures.length" :page-size="size" />
    </details>
  </section>
</template>

<style scoped>
.result-head {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
}
.result-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.result-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.result-list {
  display: grid;
  justify-items: start;
  gap: 5px;
  min-width: 0;
}
.result-list .el-tag {
  min-width: 0;
  max-width: 100%;
  height: auto;
  padding-block: 5px;
  cursor: pointer;
}
.result-list .el-tag :deep(.el-tag__content) {
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: 1.4;
}
details {
  margin-top: 8px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
}
summary {
  cursor: pointer;
}
</style>
