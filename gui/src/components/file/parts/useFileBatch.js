import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { callApi, callApiRaw, hasPyApi } from '@/utils/pyapi'
import { fileIdentity } from '@/utils/inputOrigins.mjs'

export const parseExtensions = (value) => (Array.isArray(value) ? value : String(value || '').split(/[,，;；\s]+/)).map((item) => String(item).trim().replace(/^\./, '')).filter(Boolean)

export const readableSize = (bytes) => {
  if (bytes == null || !Number.isFinite(bytes)) return '—'
  const level = Math.min(4, Math.floor(Math.log(Math.max(1, bytes)) / Math.log(1024)))
  return (bytes / 1024 ** level).toLocaleString(undefined, { maximumFractionDigits: 2 }) + ' ' + ['B', 'KB', 'MB', 'GB', 'TB'][level]
}

export const ready = () => {
  if (hasPyApi()) return true
  ElMessage.warning('该功能需在桌面客户端中使用')
  return false
}

export async function openPath(path) {
  if (!path || !ready()) return
  try {
    const response = await callApi('system_pyOpenFile', path)
    if (!response.ok) ElMessage.error(response.message || '无法打开，请检查文件是否仍在原位置')
  } catch (failure) {
    ElMessage.error(failure.message || '无法打开文件')
  }
}

function displayRows(data) {
  if (!data) return []
  if (data.previewRows) return data.previewRows
  if (data.restored) {
    return [...data.restored.map((row) => ({ ...row, status: 'done' })), ...(data.removed || []).map((row) => ({ from: row.from, to: '', status: 'done', reason: '已移除分类副本' })), ...(data.skipped || []).map((row) => ({ ...row, status: 'skipped', reason: row.reason || '文件已修改或存在冲突' }))]
  }
  if (data.renamed || data.operations) {
    return [...(data.renamed || data.operations), ...(data.notApplied || [])].sort((left, right) => left.index - right.index)
  }
  if (Array.isArray(data.preview)) return data.preview
  return (data.failures || []).map((item) => ({ from: item.input, status: 'failed', reason: item.error }))
}

// Drafts survive switching tools. Keep the selection in memory for the same
// lifetime, outside presets and backups. Every new preview supplies fresh
// indices and fingerprints. Never reuse either to identify a previous choice.
const reviewedSources = new WeakMap()

export function useFileSelection(draft, source, rows) {
  if (!reviewedSources.has(draft)) reviewedSources.set(draft, shallowRef(null))
  const previous = reviewedSources.get(draft)
  const key = computed(() => fileIdentity(source()))
  const current = computed(() => (key.value && previous.value?.source === key.value ? previous.value : null))
  const requiresPreview = computed(() => !!current.value)
  const checked = shallowRef(new Set())
  function remember(indices) {
    const paths = new Set(rows.value.filter((row) => row.fingerprint && indices.has(row.index)).map((row) => fileIdentity(row.from)))
    previous.value = { source: key.value, paths }
  }
  const selected = computed({
    get: () => checked.value,
    set(indices) {
      checked.value = indices
      if (key.value) remember(indices)
    }
  })
  const beginRequest = (dryRun) => {
    if (dryRun && key.value && !current.value) previous.value = { source: key.value, paths: null }
    if (!dryRun && current.value) {
      // Do not silently include arrivals when the initial selection was all.
      remember(checked.value)
    }
    checked.value = new Set()
  }
  const refreshSelection = (data) => {
    if (data?.dryRun) {
      const paths = current.value?.paths
      checked.value = new Set(rows.value.filter((row) => row.fingerprint && !row.changed && (!paths || paths.has(fileIdentity(row.from)))).map((row) => row.index))
      return
    }
    checked.value = new Set()
    if (key.value && (data?.failures?.length || (data?.code !== 0 && data?.outputAssets?.length))) {
      // A canceled worker can report published files without reporting all
      // failed items. Leave an uncertain selection empty for manual review.
      const paths = new Set((data.failures || []).map((row) => fileIdentity(row.input)).filter(Boolean))
      previous.value = { source: key.value, paths }
    }
  }
  return { selected, requiresPreview, beginRequest, refreshSelection }
}

export function useFileBatch(method, state, buildOptions, { requireReview = () => true, confirmation, undoMethod } = {}) {
  const options = computed(buildOptions)
  const busy = ref(false)
  const result = shallowRef(null)
  const rows = computed(() => displayRows(result.value))
  const source = () => {
    if (method === 'file_recycle_restore') {
      const { directory, id } = options.value
      return directory && id ? directory + '\0' + id : ''
    }
    return options.value.sourceDir || options.value.directory
  }
  const { selected, requiresPreview, beginRequest, refreshSelection } = useFileSelection(state, source, rows)
  const error = ref('')
  const previewing = computed(() => !!result.value?.dryRun)
  const needsPreview = computed(() => !previewing.value && requiresPreview.value)
  const canExecute = computed(() => !busy.value && (previewing.value ? selected.value.size > 0 : !requireReview() && !needsPreview.value))
  const recent = computed(() => state.history?.directory === state.directory && !!state.history?.transactionId)
  let revision = 0
  let disposed = false

  const clear = () => {
    revision += 1
    result.value = null
    refreshSelection()
    error.value = ''
  }
  watch(options, clear, { deep: true, flush: 'sync' })
  onBeforeUnmount(() => {
    disposed = true
    revision += 1
  })

  async function choose(field) {
    if (busy.value || !ready()) return
    const current = revision
    busy.value = true
    try {
      const path = await callApiRaw('system_pySelectDirDialog', state[field] || state.directory || state.sourceDir || '')
      if (!disposed && current === revision && path) state[field] = path
    } catch (failure) {
      if (!disposed && current === revision) error.value = failure.message || '选择目录失败'
    } finally {
      busy.value = false
    }
  }

  async function execute(dryRun) {
    if (busy.value || !ready()) return
    const args = { ...options.value, dryRun }
    if (!args.directory && !args.sourceDir) return ElMessage.warning('请选择源目录')
    if (method === 'file_batch_copy' && !args.targetDir) return ElMessage.warning('请选择目标目录')
    if (!dryRun && !canExecute.value) return ElMessage.warning('请先预览并勾选要处理的文件')
    if (!dryRun && previewing.value) {
      const approved = rows.value.filter((row) => row.fingerprint && selected.value.has(row.index))
      args.review = {
        moment: result.value.moment,
        selected: approved.map((row) => [row.index, row.fingerprint])
      }
      const conflicts = approved.filter((row) => row.conflictNumber).map((row) => [row.index, row.conflictNumber])
      if (conflicts.length) args.review.conflicts = Object.fromEntries(conflicts)
    }
    const current = revision
    busy.value = true
    try {
      if (!dryRun && confirmation) {
        const dialog = confirmation(selected.value.size)
        if (dialog) {
          try {
            await ElMessageBox.confirm(dialog.message, dialog.title, { confirmButtonText: dialog.action, cancelButtonText: '取消', type: 'warning' })
          } catch {
            return
          }
        }
      }
      if (disposed || current !== revision) return
      error.value = ''
      beginRequest(dryRun)
      result.value = null
      const response = await callApi(method, args)
      const data = response.data
      if (!dryRun && undoMethod && data?.transactionId && data?.summary?.processed) {
        state.history = { directory: args.directory, transactionId: data.transactionId }
      }
      if (disposed || current !== revision) return
      if (!response.ok) error.value = response.message || '处理失败，请重新预览'
      if (!data) return
      result.value = data
      refreshSelection(data)
      if (response.ok && !dryRun) ElMessage[data.partial ? 'warning' : 'success'](response.message || '处理完成')
    } catch (failure) {
      if (!disposed && current === revision) error.value = failure.message || '处理失败'
    } finally {
      busy.value = false
    }
  }

  async function undo(record = state.history) {
    if (busy.value || !undoMethod || !record?.transactionId || state.directory !== record.directory || !ready()) return
    const args = { directory: record.directory, transactionId: record.transactionId }
    const current = revision
    busy.value = true
    try {
      try {
        await ElMessageBox.confirm('将按所选记录恢复原名或位置，复制生成的副本会在核对原件后移除。已修改或存在同名冲突的文件会保留。', '确认撤销', { confirmButtonText: '撤销', cancelButtonText: '取消', type: 'warning' })
      } catch {
        return
      }
      if (disposed || current !== revision) return
      result.value = null
      refreshSelection()
      error.value = ''
      const response = await callApi(undoMethod, args)
      if (response.ok && !response.data.skipped?.length && state.history?.transactionId === args.transactionId) state.history = null
      if (disposed || current !== revision) return
      if (!response.ok) {
        error.value = response.message || '撤销失败'
        return
      }
      result.value = response.data
      ElMessage[response.data.skipped?.length ? 'warning' : 'success'](response.message || '撤销完成')
    } catch (failure) {
      if (!disposed && current === revision) error.value = failure.message || '撤销失败'
    } finally {
      busy.value = false
    }
  }
  return { busy, error, previewing, canExecute, needsPreview, selected, rows, result, recent, choose, execute, undo }
}
