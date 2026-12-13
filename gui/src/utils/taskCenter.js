import { computed, ref } from 'vue'
import { userOutputs } from './resultRouting.mjs'
import { sanitizeTaskValue as sanitizeValue } from './taskSanitizer.mjs'

const STORAGE_KEY = 'ppx-v25-tasks'
const LEGACY_STORAGE_KEYS = ['ppx-v24-tasks', 'ppx-v23-tasks', 'ppx-v2-tasks']
const MAX_TASKS = 200
const MIGRATION_KEY = 'ppx-task-migration-v1'
const terminal = new Set(['success', 'partial', 'failed', 'canceled', 'interrupted'])
const phase = { queued: 1, running: 2, canceling: 3 }
const keepRecent = (items) => items.filter((task, index) => index < MAX_TASKS || Boolean(phase[task.status]))

/* global __PPX_TASK_METHODS__ */
// 接口完成初始化前也要走同一任务队列。轻量路由表来自后端操作目录。
export const TASK_METHODS = Object.assign(Object.create(null), typeof __PPX_TASK_METHODS__ === 'undefined' ? {} : __PPX_TASK_METHODS__)

const readTasks = () => {
  try {
    if (window.pywebview?.api?.task_submit && localStorage.getItem(MIGRATION_KEY) === 'done') return []
    const current = localStorage.getItem(STORAGE_KEY)
    const legacy = LEGACY_STORAGE_KEYS.map((key) => localStorage.getItem(key)).find(Boolean)
    const list = JSON.parse(current || legacy || '[]')
    if (!Array.isArray(list)) return []
    return list
      .filter((item) => item && item.id && typeof item.method === 'string')
      .map((item) => {
        const safe = sanitizeValue(item, '', 0, item.method === 'format_center_convert')
        const record = { ...safe.value, id: String(item.id), legacyRecord: true }
        if (!safe.retryable) record.retryable = false
        if (record.method === 'ocr_table' && record.args?.[0]?.tables != null) {
          record.args[0].tables = '[REDACTED]'
          record.retryable = false
        }
        if (record.method.startsWith('ocr_') && (record.args?.[0]?.tables != null || record.args?.[0]?.reviewedPages)) {
          record.result = { outputAssets: record.result?.outputAssets || record.outputs || [] }
        }
        return phase[record.status] ? { ...record, status: 'interrupted', message: '应用在任务完成前退出' } : record
      })
  } catch {
    return []
  }
}

export const tasks = ref(readTasks())
export const queuePaused = ref(false)
export const runningTasks = computed(() => tasks.value.filter((item) => ['queued', 'running', 'canceling'].includes(item.status)))
export const recentTasks = computed(() => tasks.value.slice(0, 6))

const persist = () => {
  if (window.pywebview?.api?.task_submit) return
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks.value.slice(0, MAX_TASKS)))
  } catch {
    // 任务记录是增强能力，写入失败不应影响实际文件处理。
  }
}

const OUTPUT_KEYS = ['output', 'outputPath', 'outputDir', 'path', 'archive', 'file']
const OUTPUT_LIST_KEYS = ['outputs', 'files', 'created', 'items']

const isPathLike = (value) => {
  if (typeof value !== 'string') return false
  const raw = value.trim()
  return Boolean(raw && raw.length <= 4096 && !/[\r\n]/.test(raw) && (/^(?:[a-z]:[\\/]|[\\/])/i.test(raw) || raw.includes('/') || raw.includes('\\')))
}

export const extractOutputs = (data) => {
  if (!data || typeof data !== 'object') return []
  if (Array.isArray(data.outputAssets)) return data.outputAssets
  const paths = []
  const add = (value) => {
    if (isPathLike(value)) {
      paths.push(value.trim())
      return
    }
    if (Array.isArray(value)) {
      value.slice(0, 200).forEach(add)
      return
    }
    if (value && typeof value === 'object') OUTPUT_KEYS.forEach((key) => key in value && add(value[key]))
  }
  const candidateKeys = [...OUTPUT_KEYS, ...OUTPUT_LIST_KEYS]
  candidateKeys.forEach((key) => key in data && add(data[key]))
  return [...new Set(paths)].map((path) => {
    const normalized = path.replace(/[\\/]+$/, '')
    const name = normalized.split(/[\\/]/).pop() || path
    return { path, name, kind: path.endsWith('/') || path.endsWith('\\') ? 'directory' : 'file', exists: null, size: null }
  })
}

const toMilliseconds = (value) => {
  if (!value) return null
  return Number(value) < 10_000_000_000 ? Number(value) * 1000 : Number(value)
}

export const isTaskMethod = (method) => Boolean(TASK_METHODS[method])

export const beginApiTask = (method, args = [], id = '') => {
  const meta = TASK_METHODS[method]
  if (!meta || args[0]?.dryRun) return null
  const [tool, feature, label] = meta
  const editedTable = method === 'ocr_table' && args[0]?.tables != null
  const safe = sanitizeValue(editedTable ? [{ ...args[0], tables: '[REDACTED]' }] : args, '', 0, method === 'format_center_convert')
  if (editedTable) safe.retryable = false
  const task = {
    id: id || `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    schemaVersion: 2,
    method,
    args: safe.value,
    retryable: safe.retryable,
    tool,
    feature,
    label,
    status: 'queued',
    progress: 0,
    startedAt: Date.now(),
    endedAt: null,
    message: '等待执行',
    output: '',
    outputs: []
  }
  tasks.value = keepRecent([task, ...tasks.value.filter((item) => item.id !== task.id)])
  persist()
  return task.id
}

export const updateApiTask = (id, patch = {}) => {
  if (!id) return
  tasks.value = tasks.value.map((item) => (item.id === id ? { ...item, ...patch } : item))
  persist()
}

export const settleApiTask = (id, result, error) => {
  if (!id) return
  const current = tasks.value.find((item) => item.id === id)
  if (!current) return
  const ok = !error && result?.ok
  const outputs = ok ? userOutputs(extractOutputs(result?.data), current.method) : []
  updateApiTask(id, {
    status: ok ? 'success' : 'failed',
    progress: 100,
    endedAt: Date.now(),
    message: error?.message || result?.message || (ok ? '处理完成' : '处理失败'),
    output: outputs[0]?.path || '',
    outputs
  })
}

export const mapBackendTasks = (backendTasks = []) =>
  backendTasks.map((task) => {
    const meta = TASK_METHODS[task.method] || ['advanced', '', task.method]
    const [tool, feature, label] = meta
    const outputs = userOutputs(Array.isArray(task.outputs) && task.outputs.length ? task.outputs : extractOutputs(task.result), task.method)
    return {
      ...task,
      tool,
      feature,
      label,
      startedAt: toMilliseconds(task.startedAt || task.createdAt),
      endedAt: toMilliseconds(task.endedAt),
      output: outputs[0]?.path || '',
      outputs,
      progress: task.progress === null ? null : Number(task.progress || 0)
    }
  })
const creationTime = (task) => toMilliseconds(task.createdAt) || task.startedAt || 0

export const hydrateBackendTasks = (backendTasks = [], paused) => {
  if (!Array.isArray(backendTasks)) return []
  if (paused !== undefined) queuePaused.value = Boolean(paused)
  const prior = new Map(tasks.value.map((item) => [item.id, item]))
  const mapped = mapBackendTasks(
    backendTasks.map((item) => {
      const existing = prior.get(item.id)
      if (existing && !existing.legacyRecord && !terminal.has(item.status)) {
        if (terminal.has(existing.status) || phase[existing.status] > phase[item.status]) return existing
      }
      return item.statusOnly ? { ...existing, ...item } : item
    })
  )
  const backendIds = new Set(mapped.map((item) => item.id))
  tasks.value = keepRecent([...mapped, ...tasks.value.filter((item) => !backendIds.has(item.id))].sort((left, right) => creationTime(right) - creationTime(left)))
  persist()
  return mapped
}

export const clearFinishedTasks = () => {
  tasks.value = tasks.value.filter((item) => ['queued', 'running', 'canceling'].includes(item.status))
  persist()
}

export const removeTasksByIds = (ids = []) => {
  const removed = new Set(ids)
  tasks.value = tasks.value.filter((item) => !removed.has(item.id))
  persist()
}

const observers = new Map()
let syncTimer = null
let syncing = false
let syncFailures = 0

// Jobs resubmitted from the task center need status updates even if the
// initiating tool isn't open. A Set keeps these out of the promise registry.
const monitored = new Set()
export function followTasks(ids) {
  for (const id of ids) if (id) monitored.add(id)
  if (!syncTimer && !syncing && monitored.size) syncTimer = setTimeout(syncObservedTasks, 0)
}

async function syncObservedTasks() {
  if (syncing) return
  const api = window.pywebview?.api
  syncTimer = null
  if (!observers.size && !monitored.size) return
  syncing = true
  try {
    if (!api) throw new Error('桌面端暂时不可用')
    const ids = [...new Set([...observers.keys(), ...monitored])]
    const response = api.task_sync ? await api.task_sync({ ids, compact: true }) : await api.task_list({ limit: 1000 })
    if (response.code !== 0) throw new Error(response.msg || '任务同步失败')
    syncFailures = 0
    hydrateBackendTasks(response.tasks, response.paused)
    for (const id of response.missingIds || []) {
      for (const listener of observers.get(id) || []) listener.reject(new Error('此任务记录已清理，请检查输出目录'))
      observers.delete(id)
      monitored.delete(id)
    }
    if (response.missingIds?.length) removeTasksByIds(response.missingIds)
    for (const task of response.tasks || []) {
      if (!terminal.has(task.status)) {
        if (api.task_sync) monitored.add(task.id)
        continue
      }
      monitored.delete(task.id)
      for (const listener of observers.get(task.id) || []) listener.resolve(task)
      observers.delete(task.id)
    }
  } catch (error) {
    syncFailures += 1
    if (syncFailures >= 10) {
      for (const listeners of observers.values()) for (const listener of listeners) listener.reject(new Error(`暂时无法同步任务，请在任务中心检查：${error.message}`))
      observers.clear()
      monitored.clear()
    }
  } finally {
    syncing = false
    if (observers.size || monitored.size) syncTimer = setTimeout(syncObservedTasks, 500)
    else syncTimer = null
  }
}

export function observeTask(id) {
  return new Promise((resolve, reject) => {
    observers.set(id, [...(observers.get(id) || []), { resolve, reject }])
    if (!syncTimer && !syncing) syncTimer = setTimeout(syncObservedTasks, 0)
  })
}

const catalogs = new WeakMap()
const historyLoads = new WeakMap()

async function readCatalog(api) {
  const response = await api.operations_list()
  if (response.code !== 0 || !Array.isArray(response.operations)) throw new Error('读取操作目录失败')
  for (const item of response.operations) TASK_METHODS[item.id] = [item.tool, item.feature, item.label]
  return response.operations
}

async function loadInitialHistory(api) {
  const legacy = readTasks()
  if (legacy.length && api.task_import_legacy) {
    try {
      const migrated = await api.task_import_legacy({ tasks: legacy })
      if (migrated.code === 0) localStorage.setItem(MIGRATION_KEY, 'done')
    } catch {
      // Keep the old browser records available for a future import.
    }
  }
  const history = await api.task_list({ pageSize: 50 })
  if (history.code !== 0) throw new Error('读取任务记录失败')
  const mapped = hydrateBackendTasks(history.tasks, history.paused)
  followTasks(mapped.filter((item) => !terminal.has(item.status)).map((item) => item.id))
}

// Workflow refreshes share the static operation catalogue. They must not
// clear the queue or replace in-flight tasks with an earlier history response.
export async function loadOperationCatalog() {
  const api = window.pywebview?.api
  if (!api?.operations_list) return []
  if (!catalogs.has(api)) {
    catalogs.set(
      api,
      readCatalog(api).catch(() => {
        catalogs.delete(api)
        return []
      })
    )
  }
  const catalog = await catalogs.get(api)
  if (api.task_list && !historyLoads.has(api)) {
    historyLoads.set(
      api,
      loadInitialHistory(api).catch(() => historyLoads.delete(api))
    )
  }
  return catalog
}
