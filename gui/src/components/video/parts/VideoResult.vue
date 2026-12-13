<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'

import ResultActions from '@/components/shared/ResultActions.vue'
import { callApi } from '@/utils/pyapi'
import { asSize, asTime } from '../videoMedia'

const props = defineProps({ result: { type: Object, default: null } })
const summary = computed(() => {
  const result = props.result
  if (!result) return ''
  const info = result.summary || {}
  const parts = [info.duration ? asTime(info.duration) : '', info.width ? info.width + ' × ' + info.height : '', result.sampleRate ? result.sampleRate + ' Hz' : '', result.channels ? result.channels + ' 声道' : '', result.sourceBytes ? asSize(result.sourceBytes) + ' → ' + asSize(result.outputBytes) : asSize(result.outputBytes)]
  if (result.requestedDuration && info.duration && Math.abs(result.requestedDuration - info.duration) > 0.05) {
    parts.push('选区 ' + asTime(result.requestedDuration))
  }
  if (result.sourceBytes) {
    const saved = (1 - result.outputBytes / result.sourceBytes) * 100
    parts.push((saved >= 0 ? '节省 ' : '增大 ') + Math.abs(saved).toFixed(1) + '%')
  }
  if (result.targetBytes) {
    const delta = result.outputBytes - result.targetBytes
    parts.push('目标 ' + asSize(result.targetBytes) + (delta > 0 ? '，超出 ' + asSize(delta) : ''))
  }
  return parts.filter(Boolean).join(' · ')
})

async function openResult() {
  try {
    const { ok, message } = await callApi('system_pyOpenFile', props.result.file)
    if (!ok) ElMessage.error(message || '请检查文件是否仍在原位置')
  } catch (error) {
    ElMessage.error(error.message || '打开文件失败')
  }
}
</script>

<template>
  <div v-if="result?.file || result?.outputAssets?.length" class="video-result" role="status">
    <template v-if="result.file">
      <strong>已导出 {{ summary }}</strong>
      <span>{{ result.file }}</span>
      <el-button size="small" @click="openResult">打开文件</el-button>
    </template>
    <strong v-else>任务未完成，已保留生成的文件</strong>
    <ResultActions v-if="result.outputAssets?.length" :assets="result.outputAssets" />
  </div>
</template>

<style scoped>
.video-result {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 14px;
  color: var(--ppx-text-secondary);
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.video-result :deep(.el-button + .el-button) {
  margin-left: 0;
}
.video-result strong {
  width: 100%;
  color: var(--ppx-text-primary);
}
.video-result span {
  flex: 1;
  min-width: 180px;
}
</style>
