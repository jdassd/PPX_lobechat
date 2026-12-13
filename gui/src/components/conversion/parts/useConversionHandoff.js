import { computed, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { consumeIncomingFiles, currentIncomingAssets, fileIdentity, incomingConversion, mergeFileQueue, workspaceFeatures } from '@/utils/workspace'
import { filePath } from './useConversionTargets'

// An explicit direction is scoped to this handoff. A second group of PDFs
// should not change a page export that was already prepared in the queue.
export function useConversionHandoff({ files, form, direction, loading, targetFor, replaceQueue }) {
  const incoming = computed(() => (currentIncomingAssets.value.length && workspaceFeatures.conversion === 'universal' ? incomingConversion.value : null))
  const accept = () => {
    const choice = incoming.value
    if (!choice || loading.value) return
    const paths = new Set(files.value.map((file) => fileIdentity(filePath(file))))
    for (const asset of currentIncomingAssets.value) paths.add(fileIdentity(asset.path))
    if (paths.size > 10000) {
      ElMessage.warning('合并后超过 10000 个文件。请先整理当前队列，或将待接收文件放回首页分批处理。')
      return
    }
    const received = consumeIncomingFiles('conversion/universal')
    if (!received.length) return
    if (!files.value.length) {
      direction.value = { ...choice, confirm: false }
      replaceQueue(received)
      return
    }
    const next = mergeFileQueue(files.value, received)
    const requested = new Set(received.map((file) => fileIdentity(file.path)))
    const targets = next.map((file) => {
      const path = filePath(file)
      return [path, requested.has(fileIdentity(path)) ? choice.target : targetFor(file) || '']
    })
    direction.value = null
    form.targetsByFile = Object.fromEntries(targets)
    form.targetScope = 'file'
    replaceQueue(next)
  }
  watch(
    incoming,
    (choice) => {
      if (choice && !files.value.length && !loading.value) accept()
    },
    { immediate: true, flush: 'post' }
  )
  return { incoming, accept }
}
