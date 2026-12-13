<script setup>
import TaskItemResults from './shared/TaskItemResults.vue'
import TaskOrigins from './shared/TaskOrigins.vue'
import { computed, onActivated, onDeactivated, onUnmounted, reactive, ref, watch } from 'vue'
import ResultActions from './shared/ResultActions.vue'
import { CircleCheck, Clock, CopyDocument, Download, FolderOpened, Loading, RefreshRight, Search, VideoPause, VideoPlay, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { featureById, toolById } from '@/config/tools'
import { statusMeta } from '@/config/taskStatus'
import { directionById } from '@/utils/conversionDirections'
import { currentTarget } from '@/utils/toolTargets'
import { callApi, callApiRaw } from '@/utils/pyapi'
import { followTasks, hydrateBackendTasks, mapBackendTasks, queuePaused, removeTasksByIds, tasks } from '@/utils/taskCenter'
import { extractFailedTaskFiles, useFailedTaskRecovery } from '@/utils/taskRecovery'
import { pendingWebResult } from '@/utils/workspace'

const props = defineProps({ initialTab: { type: String, default: '' } })
const emit = defineEmits(['open'])
const query = ref('')
const statusFilter = ref('all')
const toolFilter = ref('all')
const focusedId = ref('')
const page = ref(1)
const pageSize = ref(20)
const serverRecords = ref(null)
const historyIndex = ref(null)
const matchingIds = ref([])
const appliedFilters = ref('')
const selectedIds = ref([])
const backendStats = ref(null)
const refreshing = ref(false)
const refreshError = ref('')
const exporting = ref(false)
const executingBatch = ref(false)
const retrying = reactive(new Set())
const batchProgress = ref('')
const moving = ref(false)
const queueVersion = ref(null)
const waitingCount = ref(0)
const queueView = computed(() => statusFilter.value === 'queued' && !focusedId.value && !query.value.trim() && toolFilter.value === 'all')
const lastExport = ref(null)
const showInsights = ref(false)
const cleanupVisible = ref(false)
const cleanupLoading = ref(false)
const { pending: editingTask, cancel: cancelEdit, recover } = useFailedTaskRecovery()
const cleanupForm = reactive({ scope: 'filtered', statuses: ['success', 'failed', 'interrupted', 'canceled'], olderThanDays: 0 })
let refreshTimer = null
let refreshAgain = false
let queuedNotification = false

const activeStatuses = ['queued', 'running', 'canceling']
const attentionStatuses = ['partial', 'failed', 'interrupted', 'canceled']
const statuses = computed(() => {
  if (statusFilter.value === 'all') return []
  if (statusFilter.value === 'active') return activeStatuses
  if (statusFilter.value === 'attention') return attentionStatuses
  return [statusFilter.value]
})
const taskStats = computed(() => {
  if (backendStats.value) return backendStats.value
  const counts = tasks.value.reduce((output, task) => ({ ...output, [task.status]: (output[task.status] || 0) + 1 }), {})
  const decisive = (counts.success || 0) + (counts.failed || 0) + (counts.partial || 0)
  const durations = tasks.value.filter((task) => task.startedAt && task.endedAt).map((task) => Math.max(0, (task.endedAt - task.startedAt) / 1000))
  return {
    active: activeStatuses.reduce((n, status) => n + (counts[status] || 0), 0),
    attention: attentionStatuses.reduce((n, status) => n + (counts[status] || 0), 0),
    successRate: decisive ? Math.round(((counts.success || 0) * 1000) / decisive) / 10 : 0,
    averageDurationSeconds: durations.length ? durations.reduce((total, item) => total + item, 0) / durations.length : 0
  }
})
const allRecords = computed(() => historyIndex.value ?? tasks.value)
const recordsById = computed(() => new Map(allRecords.value.map((task) => [task.id, task])))
const toolOptions = computed(() => {
  const ids = [...new Set(allRecords.value.map((task) => task.tool).filter(Boolean))]
  return ids.map((id) => ({ value: id, label: toolById(id)?.name || id }))
})
const filteredTasks = computed(() => {
  if (historyIndex.value) {
    return matchingIds.value.map((id) => recordsById.value.get(id)).filter(Boolean)
  }
  const keyword = query.value.trim().toLowerCase()
  return tasks.value.filter((task) => {
    if (focusedId.value && task.id !== focusedId.value) return false
    if (statuses.value.length && !statuses.value.includes(task.status)) return false
    if (toolFilter.value !== 'all' && task.tool !== toolFilter.value) return false
    if (!keyword) return true
    return [task.id, task.label, task.message, task.output, task.method, ...(task.inputItems || [])].join(' ').toLowerCase().includes(keyword)
  })
})
const selectedSet = computed(() => new Set(selectedIds.value))
const selectedTasks = computed(() => selectedIds.value.map((id) => recordsById.value.get(id)).filter(Boolean))
const selectedActive = computed(() => selectedTasks.value.filter((task) => activeStatuses.includes(task.status)))
const selectedRetryable = computed(() => selectedTasks.value.filter((task) => attentionStatuses.includes(task.status) && task.retryable !== false))
const pagedTasks = computed(() => {
  if (serverRecords.value) {
    const live = new Map(tasks.value.map((task) => [task.id, task]))
    return serverRecords.value.map((record) => {
      const current = live.get(record.id)
      if (!current || current.status !== 'queued') return current || record
      // Positions all belong to a single queue snapshot, independent of progress polls.
      return { ...current, queuePosition: record.queuePosition, queueExample: record.queueExample, queueFileCount: record.queueFileCount }
    })
  }
  const offset = (page.value - 1) * pageSize.value
  return filteredTasks.value.slice(offset, offset + pageSize.value)
})
const allVisibleSelected = computed(() => pagedTasks.value.length > 0 && pagedTasks.value.every((task) => selectedSet.value.has(task.id)))
const filters = () => ({
  page: page.value,
  pageSize: pageSize.value,
  query: query.value.trim(),
  status: statuses.value.join(','),
  order: ['active', 'queued'].includes(statusFilter.value) ? 'execution' : 'recent',
  tool: toolFilter.value === 'all' ? '' : toolFilter.value,
  taskId: focusedId.value,
  includeIndex: true
})
const scopeReady = computed(() => !refreshError.value && appliedFilters.value === JSON.stringify(filters()))
const canMove = computed(() => queueView.value && scopeReady.value && waitingCount.value > 1 && queueVersion.value !== null && !moving.value && !executingBatch.value)
const exportable = computed(() => scopeReady.value && (selectedIds.value.length || filteredTasks.value.length) && !exporting.value)
const dailyInsights = computed(() => backendStats.value?.daily || [])
const maxDailyTotal = computed(() => Math.max(1, ...dailyInsights.value.map((item) => Number(item.total || 0))))
const methodInsights = computed(() => (backendStats.value?.methodStats || []).filter((item) => item.method).slice(0, 5))
const outputCount = ref(0)
const cleanupCandidates = computed(() => {
  const terminal = new Set(cleanupForm.statuses)
  const source = cleanupForm.scope === 'selected' ? selectedTasks.value : cleanupForm.scope === 'filtered' ? filteredTasks.value : allRecords.value
  const before = cleanupForm.olderThanDays > 0 ? Date.now() - cleanupForm.olderThanDays * 24 * 60 * 60 * 1000 : 0
  return source.filter((task) => terminal.has(task.status) && (!before || Number(task.endedAt || task.startedAt || 0) < before))
})

const formatTime = (value) => {
  if (!value) return ''
  return new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(new Date(value))
}
const duration = (task) => {
  if (!task.startedAt) return '尚未开始'
  if (!task.endedAt) return task.status === 'queued' ? '等待执行' : '进行中'
  const seconds = Math.max(0, Math.round((task.endedAt - task.startedAt) / 1000))
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
}
const formatAverage = (value) => {
  const seconds = Math.max(0, Number(value || 0))
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`
  return `${Math.floor(seconds / 60)} 分 ${Math.round(seconds % 60)} 秒`
}
const formatBytes = (value) => {
  const bytes = Number(value)
  if (!Number.isFinite(bytes) || bytes < 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`
  return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`
}
const methodLabel = (method) => allRecords.value.find((task) => task.method === method)?.label || method
const shortDate = (value) => String(value || '').slice(5)

const refreshTasks = async (notify = false) => {
  if (refreshing.value) {
    refreshAgain = true
    queuedNotification ||= notify
    return
  }
  refreshing.value = true
  const requested = filters()
  const key = JSON.stringify(requested)
  try {
    const result = await callApi('task_list', requested)
    if (key !== JSON.stringify(filters())) return
    if (!result.ok) throw new Error(result.message || '无法读取任务列表')
    const data = result.data
    if (!Array.isArray(data.taskIndex) || !Array.isArray(data.matchingIds)) throw new Error('请更新桌面端以获取完整任务清单')
    const index = mapBackendTasks(data.taskIndex)
    historyIndex.value = index
    followTasks(index.filter((task) => activeStatuses.includes(task.status)).map((task) => task.id))
    matchingIds.value = data.matchingIds
    serverRecords.value = hydrateBackendTasks(data.tasks || [], data.paused)
    queueVersion.value = data.queueVersion ?? null
    waitingCount.value = data.queueSize ?? 0
    backendStats.value = data.stats || null
    outputCount.value = data.outputCount || 0
    const knownIds = new Set(index.map((task) => task.id))
    const matched = new Set(data.matchingIds)
    selectedIds.value = selectedIds.value.filter((id) => knownIds.has(id) && matched.has(id))
    appliedFilters.value = key
    refreshError.value = ''
    page.value = Math.min(page.value, Math.max(1, Math.ceil(data.matchingIds.length / pageSize.value)))
    if (notify) ElMessage.success('任务状态已刷新')
  } catch (error) {
    if (key === JSON.stringify(filters())) refreshError.value = error.message || '任务列表暂时无法刷新'
  } finally {
    refreshing.value = false
    if (refreshAgain) {
      const notifyNext = queuedNotification
      refreshAgain = false
      queuedNotification = false
      refreshTasks(notifyNext)
    }
  }
}

const resetFilters = (status = 'all') => {
  focusedId.value = ''
  query.value = ''
  toolFilter.value = 'all'
  statusFilter.value = status
  page.value = 1
}
const focusTask = (id) => {
  if (id) {
    resetFilters()
    focusedId.value = id
    showInsights.value = false
  } else focusedId.value = ''
}
watch(() => props.initialTab, focusTask, { immediate: true })

onActivated(() => {
  focusTask(props.initialTab)
  refreshTasks()
  refreshTimer = window.setInterval(() => refreshTasks(), 5000)
})
onDeactivated(() => {
  window.clearInterval(refreshTimer)
  cleanupVisible.value = false
})
onUnmounted(() => window.clearInterval(refreshTimer))

watch([query, statusFilter, toolFilter, focusedId], () => {
  selectedIds.value = []
  page.value = 1
})
watch(pageSize, () => {
  page.value = 1
})
watch([query, statusFilter, toolFilter, focusedId, page, pageSize], () => {
  cancelEdit()
  refreshTasks()
})

const webResult = (task) => {
  if (task.method === 'webauto_collect') return task.result?.resultId || ''
  if (task.method === 'webauto_export') return task.result?.resultId || task.args?.[0]?.resultId || ''
  return ''
}
const taskTarget = (task) => currentTarget(task.tool, webResult(task) ? 'collect' : task.feature, task.direction)
const taskLocation = (task) => {
  const { tool, feature, direction } = taskTarget(task)
  const action = directionById(direction)?.label || featureById(tool, feature)?.label
  const location = [toolById(tool)?.name, action].filter(Boolean).join(' · ') || '历史任务'
  // The original tool is still the one used by the history filter.
  if (task.tool !== tool) return (toolById(task.tool)?.name || '历史任务') + ' · 当前入口 ' + location
  return location
}
const openTask = (task) => {
  if (webResult(task)) pendingWebResult.value = webResult(task)
  emit('open', taskTarget(task))
}
const openAsset = async (asset) => {
  if (!asset?.path) return
  const result = await callApi('system_pyOpenFile', asset.path)
  if (!result.ok) ElMessage.error(result.message || '无法打开输出')
}
const revealAsset = async (asset) => {
  if (!asset?.path) return
  const result = await callApi('system_revealFile', asset.path)
  if (!result.ok) ElMessage.error(result.message || '无法定位输出')
}
const copyPath = async (asset) => {
  try {
    await navigator.clipboard.writeText(asset.path)
    ElMessage.success('输出路径已复制')
  } catch {
    ElMessage.error('复制失败，请手动选择路径')
  }
}
const cancelTask = async (task) => {
  try {
    const result = await callApi('task_cancel', { id: task.id })
    if (!result.ok) return ElMessage.error(result.message || '取消失败')
    ElMessage.success(result.message || '已请求取消')
    await refreshTasks()
  } catch (error) {
    ElMessage.error(error.message || '取消失败')
  }
}
const retryTask = async (task) => {
  if (executingBatch.value || retrying.has(task.id)) return
  cancelEdit()
  retrying.add(task.id)
  try {
    const result = await callApi('task_retry', { id: task.id })
    if (!result.ok) {
      if (result.data?.latestRetryId) focusTask(result.data.latestRetryId)
      return ElMessage.error(result.message || '重试失败')
    }
    followTasks([result.data.taskId])
    ElMessage.success('任务已重新加入队列')
    if (focusedId.value) focusTask(result.data.taskId)
    await refreshTasks()
  } catch (error) {
    ElMessage.error(error.message || '重试失败')
  } finally {
    retrying.delete(task.id)
  }
}
const toggleTaskSelection = (task, checked) => {
  selectedIds.value = checked ? [...new Set([...selectedIds.value, task.id])] : selectedIds.value.filter((id) => id !== task.id)
}
const toggleVisibleSelection = (checked) => {
  const visibleIds = pagedTasks.value.map((task) => task.id)
  selectedIds.value = checked ? [...new Set([...selectedIds.value, ...visibleIds])] : selectedIds.value.filter((id) => !visibleIds.includes(id))
}
const runBatchAction = async (action) => {
  if (executingBatch.value || !scopeReady.value) return
  cancelEdit()
  const candidates = action === 'cancel' ? selectedActive.value : selectedRetryable.value
  if (!candidates.length) return ElMessage.warning(action === 'cancel' ? '所选任务中没有活动任务' : '所选任务中没有可重试任务')
  const label = action === 'cancel' ? '取消' : '重试'
  try {
    const explanation = action === 'retry' ? '将按勾选顺序把 ' + candidates.length + ' 个任务加入队尾。' : '将取消 ' + candidates.length + ' 个排队或处理中的任务。'
    await ElMessageBox.confirm(explanation, `批量${label}`, {
      confirmButtonText: `批量${label}`,
      cancelButtonText: '返回',
      type: action === 'cancel' ? 'warning' : 'info'
    })
  } catch {
    return
  }
  const method = action === 'cancel' ? 'task_batch_cancel' : 'task_batch_retry'
  const submitted = new Set()
  let reason = ''
  executingBatch.value = true
  try {
    for (let offset = 0; offset < candidates.length; offset += 100) {
      const ids = candidates.slice(offset, offset + 100).map((item) => item.id)
      batchProgress.value = '正在' + label + ' · ' + offset + ' / ' + candidates.length
      const result = await callApi(method, { ids })
      const outcomes = result.data?.results
      if (!Array.isArray(outcomes)) throw new Error(result.message || '读取批次处理结果失败')
      for (const item of outcomes) {
        if (item.ok) submitted.add(item.id)
        else reason ||= item.message
      }
      if (action === 'retry') followTasks(outcomes.map((item) => item.taskId))
    }
  } catch (error) {
    reason = error.message || '与任务队列的连接中断'
  } finally {
    selectedIds.value = selectedIds.value.filter((id) => !submitted.has(id))
    const message = '已' + label + ' ' + submitted.size + ' / ' + candidates.length + ' 个任务'
    if (submitted.size === candidates.length) ElMessage.success(message)
    else ElMessage.warning(message + '。' + (reason || '其余任务未确认，请刷新核对'))
    executingBatch.value = false
    batchProgress.value = ''
    await refreshTasks()
  }
}
const moveInQueue = async (move, ids) => {
  if (!canMove.value || !ids.length) return
  const key = JSON.stringify(filters())
  moving.value = true
  try {
    const result = await callApi('task_queue_move', { move, ids: [...ids], queueVersion: queueVersion.value })
    if (!result.ok) return ElMessage.warning(result.message || '调整顺序失败')
    if (key === JSON.stringify(filters())) {
      page.value = Math.ceil(result.data.position / pageSize.value)
      const end = result.data.position + result.data.count - 1
      ElMessage.success(result.data.count > 1 ? '已移至第 ' + result.data.position + ' 至 ' + end + ' 位' : '已移至第 ' + result.data.position + ' 位')
    }
  } catch (error) {
    ElMessage.error(error.message || '调整顺序失败')
  } finally {
    await refreshTasks()
    moving.value = false
  }
}
const toggleQueue = async () => {
  try {
    const result = await callApi(queuePaused.value ? 'task_queue_resume' : 'task_queue_pause')
    if (!result.ok) return ElMessage.error(result.message || '操作失败')
    queuePaused.value = Boolean(result.data.paused)
    ElMessage.success(result.message)
    await refreshTasks()
  } catch (error) {
    ElMessage.error(error.message || '操作失败')
  }
}
const openCleanup = () => {
  cancelEdit()
  cleanupForm.scope = selectedIds.value.length ? 'selected' : filteredTasks.value.length < allRecords.value.length ? 'filtered' : 'all'
  cleanupVisible.value = true
}
const cleanupPayload = (dryRun = false) => {
  const payload = { statuses: [...cleanupForm.statuses], dryRun, ids: cleanupCandidates.value.map((task) => task.id) }
  if (cleanupForm.olderThanDays > 0) payload.before = (Date.now() - cleanupForm.olderThanDays * 24 * 60 * 60 * 1000) / 1000
  return payload
}
const clearTasks = async () => {
  if (!cleanupCandidates.value.length) return ElMessage.warning('当前条件下没有可清理记录')
  cleanupLoading.value = true
  try {
    const requested = cleanupPayload(true)
    const preview = await callApi('task_clear', requested)
    if (!preview.ok) return ElMessage.error(preview.message || '无法生成清理预览')
    const count = Number(preview.data.removableCount || 0)
    if (!count) return ElMessage.warning('后端确认没有可清理记录')
    if (preview.data.removableIds?.length !== count) return ElMessage.error('无法确认清理清单，请刷新后重试')
    await ElMessageBox.confirm(`将永久移除 ${count} 条本地任务历史。活动任务和已生成的文件会保留。`, '确认清理任务历史', { confirmButtonText: `清理 ${count} 条`, cancelButtonText: '返回', type: 'warning' })
    const response = await callApi('task_clear', { ...requested, ids: preview.data.removableIds, dryRun: false })
    if (!response.ok) return ElMessage.error(response.message || '清理失败')
    removeTasksByIds(response.data.removedIds || [])
    selectedIds.value = selectedIds.value.filter((id) => !(response.data.removedIds || []).includes(id))
    backendStats.value = null
    cleanupVisible.value = false
    ElMessage.success(response.message)
    await refreshTasks()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error?.message || '清理失败')
  } finally {
    cleanupLoading.value = false
  }
}
const editFailedItems = async (task) => {
  const current = () => pagedTasks.value.some((row) => row.id === task.id && row.status === task.status && !row.retriedBy && !row.latestRetryId)
  const res = await recover(task, undefined, current)
  if (res.canceled) return
  if (res.ok) ElMessage.success(res.message)
  else ElMessage.warning(res.message)
}
const exportTasks = async (format) => {
  if (!exportable.value) return
  const scope = selectedIds.value.length ? 'selected' : 'filtered'
  const ids = (scope === 'selected' ? selectedTasks.value : filteredTasks.value).map((task) => task.id)
  const options = { ids, format, filters: { scope, status: statusFilter.value, tool: toolFilter.value, query: query.value, taskId: focusedId.value } }
  exporting.value = true
  try {
    const outputDir = await callApiRaw('system_pySelectDirDialog', '')
    if (!outputDir) return
    const response = await callApi('task_export', { ...options, outputDir })
    if (!response.ok) throw new Error(response.message)
    lastExport.value = response.data
    ElMessage.success('已导出 ' + response.data.taskCount + ' 条任务记录')
  } catch (error) {
    ElMessage.error(error.message || '导出任务记录失败')
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div class="task-page">
    <header class="page-head">
      <div>
        <span class="eyebrow">处理记录</span>
        <h1>任务中心</h1>
        <p>查看排队进度、核对文件或修正失败项。</p>
      </div>
      <div class="head-actions">
        <el-button v-if="queueView || waitingCount > 1" :disabled="moving" @click="resetFilters(queueView ? 'all' : 'queued')">{{ queueView ? '全部任务' : '排队顺序 · ' + waitingCount }}</el-button>
        <el-button :type="queuePaused ? 'success' : 'warning'" plain @click="toggleQueue"
          ><el-icon><VideoPlay v-if="queuePaused" /><VideoPause v-else /></el-icon>{{ queuePaused ? '继续队列' : '暂停队列' }}</el-button
        >
        <el-button :loading="refreshing" @click="refreshTasks(true)"
          ><el-icon><RefreshRight /></el-icon>刷新</el-button
        >
        <el-dropdown :disabled="!exportable" @command="exportTasks">
          <el-button :disabled="!exportable" :loading="exporting"
            ><el-icon><Download /></el-icon>导出{{ selectedIds.length ? `已选 ${selectedIds.length} 条` : '当前结果' }}</el-button
          >
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="json">JSON 完整记录</el-dropdown-item>
              <el-dropdown-item command="csv">CSV 表格摘要</el-dropdown-item>
              <el-dropdown-item command="csv-items">CSV 逐文件核对明细</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
        <el-button :disabled="!allRecords.length || !scopeReady" @click="openCleanup">清理</el-button>
      </div>
    </header>

    <el-alert v-if="refreshError" type="warning" show-icon :closable="false" :title="refreshError" description="记录可能有延迟，请刷新后再导出或清理。" />
    <div v-if="lastExport" class="export-note" role="status">
      <span :title="lastExport.output">已导出 {{ lastExport.taskCount }} 个任务，共 {{ lastExport.rowCount }} 条记录 · {{ lastExport.output }}</span>
      <el-button text size="small" @click="revealAsset({ path: lastExport.output })">定位文件</el-button>
      <el-button text size="small" @click="lastExport = null">关闭</el-button>
    </div>

    <section v-if="!focusedId" class="stats" aria-label="任务统计">
      <button type="button" class="stat-card" @click="resetFilters('active')">
        <el-icon><Loading /></el-icon>
        <div>
          <b>{{ taskStats.active }}</b
          ><span>排队或处理中</span>
        </div>
      </button>
      <div class="stat-card success">
        <el-icon><CircleCheck /></el-icon>
        <div>
          <b>{{ taskStats.successRate }}%</b><span>任务成功率</span>
        </div>
      </div>
      <div class="stat-card">
        <el-icon><Clock /></el-icon>
        <div>
          <b>{{ formatAverage(taskStats.averageDurationSeconds) }}</b
          ><span>平均处理耗时</span>
        </div>
      </div>
      <button type="button" class="stat-card danger" @click="resetFilters('attention')">
        <el-icon><WarningFilled /></el-icon>
        <div>
          <b>{{ taskStats.attention }}</b
          ><span>需要关注</span>
        </div>
      </button>
    </section>

    <section v-if="showInsights && !focusedId && allRecords.length" class="insights" aria-label="近七天任务洞察">
      <article class="insight-card trend-card">
        <header>
          <div>
            <strong>近 7 天处理趋势</strong><span>历史累计 {{ outputCount }} 个文件结果</span>
          </div>
          <el-tag effect="plain">本地统计</el-tag>
        </header>
        <div class="day-bars">
          <div v-for="day in dailyInsights" :key="day.date" class="day-column" :title="`${day.date}：${day.total} 个任务，${day.success} 个成功`">
            <div class="bar-track">
              <div class="bar-total" :style="{ height: `${Math.max(day.total ? 8 : 2, (Number(day.total || 0) / maxDailyTotal) * 78)}px` }">
                <span v-if="day.total" :style="{ height: `${(Number(day.success || 0) / Number(day.total || 1)) * 100}%` }" />
              </div>
            </div>
            <b>{{ day.total }}</b
            ><small>{{ shortDate(day.date) }}</small>
          </div>
          <el-empty v-if="!dailyInsights.length" :image-size="42" description="等待统计数据" />
        </div>
      </article>
      <article class="insight-card method-card">
        <header>
          <div><strong>需要关注的方法</strong><span>按异常数与处理量排序</span></div>
        </header>
        <div v-if="methodInsights.length" class="method-list">
          <div v-for="item in methodInsights" :key="item.method" class="method-row">
            <div>
              <strong>{{ methodLabel(item.method) }}</strong
              ><small>{{ item.total }} 次 · 平均 {{ formatAverage(item.averageDurationSeconds) }}</small>
            </div>
            <el-progress :percentage="Number(item.successRate || 0)" :status="item.attention ? 'exception' : 'success'" :stroke-width="6" />
          </div>
        </div>
        <el-empty v-else :image-size="42" description="暂无方法统计" />
      </article>
    </section>

    <div v-if="focusedId" class="focus-note">
      <span>正在查看首页选中的任务</span>
      <el-button type="primary" text size="small" @click="resetFilters()">返回全部任务</el-button>
    </div>
    <section v-else class="filters">
      <el-input v-model="query" clearable placeholder="搜索任务名称、输入输出路径或错误"
        ><template #prefix
          ><el-icon><Search /></el-icon></template
      ></el-input>
      <el-select v-model="statusFilter" style="width: 150px"><el-option label="全部状态" value="all" /><el-option label="排队或处理中" value="active" /><el-option label="需要关注" value="attention" /><el-option v-for="(meta, key) in statusMeta" :key="key" :label="meta.label" :value="key" /></el-select>
      <el-select v-model="toolFilter" style="width: 170px"><el-option label="全部工具" value="all" /><el-option v-for="item in toolOptions" :key="item.value" :label="item.label" :value="item.value" /></el-select>
    </section>

    <p v-if="queueView && waitingCount > 1" class="queue-note">按实际执行顺序排列。成组移动保留组内顺序，正在运行的任务不受影响。</p>
    <section class="batch-bar">
      <el-checkbox :model-value="allVisibleSelected" @change="toggleVisibleSelection">选择本页</el-checkbox>
      <span>已选 {{ selectedIds.length }} / {{ filteredTasks.length }} 项</span>
      <el-button v-if="!focusedId && filteredTasks.length > pagedTasks.length" size="small" text :disabled="!scopeReady || executingBatch" @click="selectedIds = filteredTasks.map((task) => task.id)">全选匹配任务</el-button>
      <template v-if="queueView && selectedIds.length > 1 && selectedIds.length < waitingCount">
        <el-button size="small" :disabled="!canMove" @click="moveInQueue('first', selectedIds)">移到队首</el-button>
        <el-button size="small" :disabled="!canMove" @click="moveInQueue('last', selectedIds)">移到队尾</el-button>
      </template>
      <el-button size="small" :disabled="executingBatch || moving || !scopeReady || !selectedActive.length" @click="runBatchAction('cancel')">批量取消（{{ selectedActive.length }}）</el-button>
      <el-button v-if="!queueView" size="small" type="primary" plain :disabled="executingBatch || retrying.size > 0 || !scopeReady || !selectedRetryable.length" @click="runBatchAction('retry')">批量重试（{{ selectedRetryable.length }}）</el-button>
      <span v-if="executingBatch" role="status">{{ batchProgress }}</span>
      <el-button v-if="selectedIds.length" size="small" text @click="selectedIds = []">取消选择</el-button>
      <el-button v-if="!focusedId && allRecords.length" size="small" text :aria-expanded="showInsights" @click="showInsights = !showInsights">{{ showInsights ? '收起趋势' : '查看趋势' }}</el-button>
    </section>

    <section class="task-list" aria-live="polite">
      <el-empty v-if="!pagedTasks.length" :description="tasks.length ? '没有符合筛选条件的任务' : '完成一次文件处理后，任务会显示在这里'"><el-button v-if="allRecords.length" type="primary" @click="resetFilters()">清除筛选</el-button><el-button v-else type="primary" @click="emit('open', 'home')">返回首页选择任务</el-button></el-empty>
      <article v-for="task in pagedTasks" v-else :key="task.id" class="task-card" :class="{ selected: selectedIds.includes(task.id) }">
        <el-checkbox :model-value="selectedIds.includes(task.id)" :aria-label="`选择任务 ${task.label}`" @change="toggleTaskSelection(task, $event)" />
        <div class="status-icon" :class="task.status">
          <el-icon><component :is="statusMeta[task.status]?.icon || Clock" /></el-icon>
        </div>
        <div class="task-main">
          <div class="task-title-row">
            <h3>{{ task.label }}</h3>
            <el-tag :type="statusMeta[task.status]?.type || 'info'" effect="plain" size="small">{{ statusMeta[task.status]?.label || task.status }}</el-tag>
            <span v-if="task.status === 'queued' && task.queuePosition" class="position">第 {{ task.queuePosition }} / {{ waitingCount }} 位</span>
          </div>
          <p class="task-meta">{{ taskLocation(task) }} · {{ formatTime(task.startedAt) }} · {{ duration(task) }}</p>
          <p v-if="task.status === 'queued' && task.queueExample" class="task-message waiting-source" :title="task.queueExample">{{ task.queueFileCount > 1 ? task.queueFileCount + ' 个输入文件，含 ' : '' }}{{ task.queueExample }}</p>
          <p v-else class="task-message">{{ task.message }}</p>
          <div v-if="queueView && task.status === 'queued' && task.queuePosition && waitingCount > 1" class="reorder-actions">
            <el-button-group size="small">
              <el-button :disabled="!canMove || task.queuePosition <= 1" @click="moveInQueue('first', [task.id])">移到队首</el-button>
              <el-button :disabled="!canMove || task.queuePosition <= 1" @click="moveInQueue('up', [task.id])">上移</el-button>
              <el-button :disabled="!canMove || task.queuePosition >= waitingCount" @click="moveInQueue('down', [task.id])">下移</el-button>
              <el-button :disabled="!canMove || task.queuePosition >= waitingCount" @click="moveInQueue('last', [task.id])">移到队尾</el-button>
            </el-button-group>
          </div>
          <el-alert v-if="task.persistenceWarning" type="warning" :title="task.persistenceWarning" :closable="false" />
          <small v-if="task.total && ['queued', 'running', 'canceling'].includes(task.status)">已处理 {{ task.current || 0 }} / {{ task.total }}</small>
          <TaskItemResults :task="task" @inspect="cancelEdit" />
          <TaskOrigins :task="task" @inspect="cancelEdit" />
          <el-alert v-if="task.diagnosis" class="task-diagnosis" :title="task.diagnosis.title" :description="task.diagnosis.suggestion" :type="task.diagnosis.category === 'canceled' ? 'info' : 'warning'" :closable="false" show-icon />
          <el-progress v-if="['running', 'canceling'].includes(task.status)" :percentage="task.progress === null ? 100 : Number(task.progress || 0)" :indeterminate="task.progress === null" :stroke-width="5" :show-text="false" class="task-progress" />
          <div v-if="task.outputs?.length" class="task-assets">
            <div v-for="asset in task.outputs.slice(0, 4)" :key="asset.path" class="asset-row">
              <el-icon><FolderOpened /></el-icon>
              <span class="asset-path" :title="asset.path">{{ asset.name || asset.path }}</span>
              <small v-if="asset.size !== null && asset.size !== undefined">{{ formatBytes(asset.size) }}</small>
              <el-tag v-if="asset.exists === false" type="danger" size="small" effect="plain">已移动或删除</el-tag>
              <el-button text type="primary" :disabled="asset.exists === false" @click="openAsset(asset)">打开</el-button>
              <el-button text :disabled="asset.exists === false" @click="revealAsset(asset)">定位</el-button>
              <el-button text @click="copyPath(asset)"
                ><el-icon><CopyDocument /></el-icon>复制路径</el-button
              >
            </div>
            <ResultActions :assets="task.outputs" :source-task-id="task.id" @inspect="cancelEdit" />
          </div>
        </div>
        <div class="task-actions">
          <el-button v-if="['queued', 'running', 'canceling'].includes(task.status)" :disabled="moving || executingBatch" text type="danger" @click="cancelTask(task)">取消</el-button>
          <el-button v-else-if="task.latestRetryId" text type="primary" @click="focusTask(task.latestRetryId)">查看最新重试</el-button>
          <el-button v-else-if="['partial', 'failed', 'interrupted', 'canceled'].includes(task.status) && task.retryable !== false" text type="primary" :loading="retrying.has(task.id)" :disabled="executingBatch" @click="retryTask(task)"
            ><el-icon><RefreshRight /></el-icon>重试</el-button
          >
          <el-button v-if="editingTask?.id === task.id" text @click="cancelEdit">核对中，取消带入</el-button>
          <el-button v-else-if="['partial', 'failed'].includes(task.status) && extractFailedTaskFiles(task).length" text type="warning" @click="editFailedItems(task)">带失败项修正</el-button>
          <el-button text @click="openTask(task)"
            ><el-icon><RefreshRight /></el-icon>{{ webResult(task) ? '核对并导出记录' : '打开工具' }}</el-button
          >
        </div>
      </article>
    </section>
    <div v-if="filteredTasks.length > pageSize" class="pagination-wrap">
      <el-pagination v-model:current-page="page" v-model:page-size="pageSize" background layout="total, sizes, prev, pager, next" :page-sizes="[10, 20, 50, 100]" :total="filteredTasks.length" />
    </div>
    <el-alert v-if="queuePaused" title="队列已暂停，当前任务会继续处理。如需停止当前任务，请点击取消。" type="info" :closable="false" />

    <el-dialog v-model="cleanupVisible" title="可控历史清理" width="min(560px, 92vw)" destroy-on-close>
      <el-alert title="清理只影响本机任务历史，不会删除已生成的输出文件。建议清理前先导出 JSON 留档。" type="warning" :closable="false" show-icon />
      <el-form label-position="top" class="cleanup-form">
        <el-form-item label="清理范围">
          <el-radio-group v-model="cleanupForm.scope">
            <el-radio-button label="all">全部历史</el-radio-button>
            <el-radio-button label="filtered">当前筛选（{{ filteredTasks.length }}）</el-radio-button>
            <el-radio-button label="selected" :disabled="!selectedIds.length">已选（{{ selectedIds.length }}）</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="结束状态">
          <el-checkbox-group v-model="cleanupForm.statuses">
            <el-checkbox label="success">已完成</el-checkbox>
            <el-checkbox label="partial">部分成功</el-checkbox>
            <el-checkbox label="failed">失败</el-checkbox>
            <el-checkbox label="interrupted">已中断</el-checkbox>
            <el-checkbox label="canceled">已取消</el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="仅清理多少天以前的记录（0 表示不限）">
          <el-input-number v-model="cleanupForm.olderThanDays" :min="0" :max="3650" />
        </el-form-item>
      </el-form>
      <div class="cleanup-preview">
        <strong>{{ cleanupCandidates.length }}</strong
        ><span>条记录符合当前条件</span>
      </div>
      <template #footer>
        <el-button @click="cleanupVisible = false">取消</el-button>
        <el-button type="danger" :loading="cleanupLoading" :disabled="!cleanupCandidates.length || !cleanupForm.statuses.length" @click="clearTasks">预览并清理</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.focus-note,
.export-note {
  display: flex;
  max-width: 1080px;
  margin: 0 auto 14px;
  padding: 10px 14px;
  gap: 10px;
  align-items: center;
  background: var(--ppx-bg-active);
  border-radius: var(--ppx-radius-sm);
  font-size: 13px;
  color: var(--ppx-text-primary);
}
.focus-note span,
.export-note span {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
button.stat-card {
  font: inherit;
  text-align: left;
  cursor: pointer;
}
button.stat-card:hover {
  border-color: var(--accent);
}
.task-page {
  height: 100%;
  overflow-y: auto;
  padding: 22px clamp(16px, 3vw, 36px) 48px;
  box-sizing: border-box;
}
.page-head {
  max-width: 1080px;
  margin: 0 auto 22px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
}
.head-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 7px;
}
.eyebrow {
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1 {
  margin: 5px 0 7px;
  color: var(--ppx-text-primary);
  font-size: 30px;
}
.page-head p {
  max-width: 650px;
  margin: 0;
  color: var(--ppx-text-muted);
}
.stats {
  max-width: 1080px;
  margin: 0 auto 14px;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.stat-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px 18px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-surface);
  color: var(--accent);
}
.stat-card.success {
  color: var(--el-color-success);
}
.stat-card.danger {
  color: var(--el-color-danger);
}
.stat-card > .el-icon {
  font-size: 22px;
}
.stat-card div {
  display: flex;
  flex-direction: column;
}
.stat-card b {
  color: var(--ppx-text-primary);
  font-size: 22px;
  line-height: 1;
}
.stat-card span {
  margin-top: 5px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.insights {
  max-width: 1080px;
  margin: 0 auto 14px;
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(320px, 0.65fr);
  gap: 12px;
}
.insight-card {
  min-width: 0;
  padding: 16px 18px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-surface);
}
.insight-card header,
.insight-card header > div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
}
.insight-card header > div {
  flex-direction: column;
  gap: 3px;
}
.insight-card header span,
.method-row small {
  color: var(--ppx-text-muted);
  font-size: 11px;
}
.day-bars {
  min-height: 116px;
  display: flex;
  align-items: flex-end;
  justify-content: space-around;
  gap: 8px;
  padding-top: 10px;
}
.day-column {
  flex: 1;
  min-width: 34px;
  display: grid;
  justify-items: center;
  gap: 3px;
  color: var(--ppx-text-muted);
}
.day-column b {
  color: var(--ppx-text-primary);
  font-size: 11px;
}
.day-column small {
  font-size: 10px;
}
.bar-track {
  height: 80px;
  display: flex;
  align-items: flex-end;
}
.bar-total {
  position: relative;
  width: 18px;
  min-height: 2px;
  overflow: hidden;
  border-radius: 6px 6px 2px 2px;
  background: color-mix(in srgb, var(--el-color-danger) 60%, var(--ppx-bg-active));
}
.bar-total span {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  background: var(--el-color-success);
}
.method-list {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.method-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 130px;
  align-items: center;
  gap: 10px;
}
.method-row > div:first-child {
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.method-row strong {
  overflow: hidden;
  color: var(--ppx-text-primary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.filters {
  max-width: 1080px;
  margin: 0 auto 14px;
  display: flex;
  gap: 10px;
}
.filters .el-input {
  flex: 1;
}
.queue-note {
  max-width: 1080px;
  margin: 0 auto 8px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.reorder-actions {
  margin-top: 10px;
}
.waiting-source {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.position {
  color: var(--accent);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.batch-bar {
  max-width: 1080px;
  min-height: 36px;
  margin: 0 auto 12px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.task-list {
  max-width: 1080px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.task-card {
  display: grid;
  grid-template-columns: 24px 42px minmax(0, 1fr) auto;
  gap: 14px;
  align-items: start;
  padding: 16px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-surface);
}
.task-card.selected {
  border-color: color-mix(in srgb, var(--accent) 60%, var(--ppx-glass-border));
  background: color-mix(in srgb, var(--accent) 6%, var(--ppx-bg-surface));
}
.status-icon {
  width: 38px;
  height: 38px;
  display: grid;
  place-items: center;
  border-radius: 11px;
  background: var(--ppx-bg-active);
  color: var(--accent);
}
.status-icon.success {
  color: var(--el-color-success);
}
.status-icon.failed {
  color: var(--el-color-danger);
}
.status-icon.interrupted {
  color: var(--el-color-warning);
}
.status-icon.running .el-icon {
  animation: spin 1.2s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.task-main {
  min-width: 0;
}
.task-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.task-title-row h3 {
  margin: 0;
  color: var(--ppx-text-primary);
  font-size: 15px;
}
.task-meta,
.task-message,
.task-output {
  margin: 4px 0 0;
  font-size: 12px;
}
.task-meta {
  color: var(--ppx-text-muted);
}
.task-message {
  color: var(--ppx-text-secondary);
}
.task-progress {
  margin-top: 8px;
}
.task-diagnosis {
  margin-top: 9px;
}
.task-assets {
  margin-top: 9px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.asset-row {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 8px;
  background: var(--ppx-bg-base);
  color: var(--accent);
}
.asset-path {
  min-width: 80px;
  flex: 1;
  overflow: hidden;
  color: var(--ppx-text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.asset-row small,
.more-assets {
  color: var(--ppx-text-muted);
  font-size: 11px;
}
.more-assets {
  padding-left: 8px;
}
.task-output {
  overflow: hidden;
  color: var(--accent);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.cleanup-form {
  margin-top: 16px;
}
.cleanup-preview {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 13px 16px;
  border-radius: 10px;
  background: var(--ppx-bg-base);
  color: var(--ppx-text-muted);
}
.cleanup-preview strong {
  color: var(--el-color-danger);
  font-size: 24px;
}
.pagination-wrap {
  max-width: 1080px;
  margin: 18px auto 0;
  display: flex;
  justify-content: flex-end;
}
@media (max-width: 900px) {
  .page-head {
    flex-direction: column;
  }
  .head-actions {
    justify-content: flex-start;
  }
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .insights {
    grid-template-columns: 1fr;
  }
  .task-card {
    grid-template-columns: 24px 40px minmax(0, 1fr);
  }
  .task-actions {
    grid-column: 3;
    justify-content: flex-start;
  }
  .filters {
    flex-direction: column;
  }
  .filters .el-select {
    width: 100% !important;
  }
  .pagination-wrap {
    justify-content: flex-start;
    overflow-x: auto;
  }
  .asset-row {
    flex-wrap: wrap;
  }
  .asset-path {
    flex-basis: calc(100% - 28px);
  }
}
</style>
