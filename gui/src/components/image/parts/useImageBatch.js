import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw } from '@/utils/pyapi'
import { mergeFileQueue } from '@/utils/workspace'
import { ready } from '../../file/parts/useFileBatch'

export const pathOf = (item) => (typeof item === 'string' ? item : item?.path || '')

export function useImageBatch(form, buildOptions) {
  const activity = ref('')
  const busy = computed(() => Boolean(activity.value))
  const result = shallowRef(null)
  const error = ref('')
  const revision = ref(0)
  let disposed = false
  const options = computed(() => ({
    ...buildOptions(),
    outputDir: form.outputDir,
    files: form.files.map(pathOf)
  }))
  watch(
    options,
    () => {
      revision.value += 1
      result.value = null
      error.value = ''
    },
    { flush: 'sync' }
  )
  onBeforeUnmount(() => {
    disposed = true
    revision.value += 1
  })

  async function guarded(action, request) {
    if (disposed || busy.value || !ready()) return
    const current = revision.value
    activity.value = action
    error.value = ''
    try {
      const response = await request()
      if (!disposed && current === revision.value) return response
    } catch (failure) {
      if (!disposed && current === revision.value) error.value = failure.message || '处理失败'
    } finally {
      activity.value = ''
    }
  }

  async function appendFiles(request) {
    const files = await guarded('choose', request)
    if (files?.length) form.files = mergeFileQueue(form.files, files)
  }

  async function chooseDir() {
    const path = await guarded('directory', () => callApiRaw('system_pySelectDirDialog', form.outputDir))
    if (path) form.outputDir = path
  }

  async function process(action, request) {
    const response = await guarded(action, request)
    if (!response) return
    const data = response.data
    if (!response.ok) error.value = response.message || '处理失败'
    if (!data || (!response.ok && !data.previewRows && !data.failures?.length)) return
    result.value = data
    if (response.ok && action !== 'preview') {
      const missed = data.items?.filter((item) => item.targetMet === false).length || 0
      const warning = data.partial || missed || data.warnings?.length || (action === 'undo' && data.skipped?.length)
      const message = missed ? '已生成副本，' + missed + ' 张未达到目标体积' : response.message
      ElMessage[warning ? 'warning' : 'success'](message || '处理完成')
    }
    return data
  }

  return { options, activity, busy, result, error, guarded, appendFiles, chooseDir, process }
}
