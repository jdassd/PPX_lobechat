import { computed, reactive, ref, watch } from 'vue'
import { planResultHandoff } from './resultRouting.mjs'
import { fileIdentity } from './inputOrigins.mjs'

export { fileIdentity } from './inputOrigins.mjs'

const drafts = new Map()
export const draftKeys = ref([])
export const incomingAssets = ref([])
export const workspaceTool = ref('home')
const incomingRoute = ref('')
export const incomingRouteId = computed(() => incomingRoute.value)
export const currentIncomingAssets = computed(() => (incomingRoute.value.split('/')[0] === workspaceTool.value ? incomingAssets.value : []))
export function clearIncomingFiles() {
  incomingAssets.value = []
  incomingRoute.value = ''
}
export function mergeFileQueue(current, incoming) {
  const result = [...current]
  const seen = new Set(current.map((file) => fileIdentity(typeof file === 'string' ? file : file.path)))
  for (const file of incoming) {
    const identity = fileIdentity(typeof file === 'string' ? file : file.path)
    if (!seen.has(identity)) {
      result.push(file)
      seen.add(identity)
    }
  }
  return result
}

export function consumeIncomingFiles(routeId) {
  // A handoff is intentionally consumed only by its declared primary input.
  // This prevents hidden/kept-alive panels and auxiliary pickers from stealing it.
  if (!routeId || routeId !== incomingRoute.value || routeId.split('/')[0] !== workspaceTool.value) return []
  const files = currentIncomingAssets.value.map((asset) => {
    const filename = asset.path.split(/[\\/]/).pop()
    return { path: asset.path, filename, ext: filename.includes('.') ? '.' + filename.split('.').pop() : '', dir: asset.path.slice(0, -filename.length), ...(asset.origin ? { origin: { ...asset.origin } } : {}) }
  })
  if (files.length) clearIncomingFiles()
  return files
}
const CONFIG_PREFIX = 'ppx-workspace-v1:'
const PRIVATE_OR_RUNTIME = /password|passwd|secret|token|cookie|authorization|api.?key|^files?$|filePath|^source$|^input$|^text$|^origin$|^inputOrigins$|^inputOriginWarnings$|^sourceTaskId$|content|preview|result|output$|outputs$|generated|loading|busy|logs|schema$|sheets|groups|summary|profiles|operations|skipped|history|dataUrl|base64|^left$|^right$/i

export function safeConfiguration(value, depth = 0) {
  if (depth > 5 || !value || typeof value !== 'object') return {}
  const output = {}
  Object.entries(value || {}).forEach(([key, item]) => {
    if (PRIVATE_OR_RUNTIME.test(key) || /file(Path|s|List)$|^archiveFile$/i.test(key) || ['__proto__', 'constructor', 'prototype', 'targetsByFile'].includes(key)) return
    if (['string', 'number', 'boolean'].includes(typeof item) && String(item).length < 4096 && !String(item).startsWith('data:')) output[key] = item
    else if (Array.isArray(item) && item.length <= 128 && item.every((entry) => ['string', 'number', 'boolean'].includes(typeof entry) && String(entry).length < 4096)) output[key] = [...item]
    else if (item && typeof item === 'object' && !Array.isArray(item)) output[key] = safeConfiguration(item, depth + 1)
  })
  return output
}

export function applyConfiguration(target, saved) {
  Object.entries(safeConfiguration(saved)).forEach(([key, value]) => {
    if (Array.isArray(value)) target[key] = [...value]
    else if (value && typeof value === 'object') {
      if (!target[key] || typeof target[key] !== 'object' || Array.isArray(target[key])) target[key] = {}
      applyConfiguration(target[key], value)
    } else if (!(key in target) || typeof target[key] === typeof value) target[key] = value
  })
  return target
}

export function useDraft(key, defaults) {
  if (drafts.has(key)) return drafts.get(key)
  let saved = {}
  try {
    saved = JSON.parse(localStorage.getItem(CONFIG_PREFIX + key) || '{}')
  } catch {
    /* A corrupt preference must not block a tool. */
  }
  const valid = Object.fromEntries(Object.entries(safeConfiguration(saved)).filter(([name, value]) => name in defaults && typeof defaults[name] === typeof value))
  const draft = reactive(applyConfiguration({ ...defaults }, valid))
  drafts.set(key, draft)
  draftKeys.value = [...drafts.keys()]
  watch(
    draft,
    () => {
      try {
        localStorage.setItem(CONFIG_PREFIX + key, JSON.stringify(safeConfiguration(draft)))
      } catch {
        /* The in-memory draft remains available. */
      }
    },
    { deep: true }
  )
  return draft
}

export const getDraft = (key) => drafts.get(key)
export const draftsForTool = (tool) => computed(() => draftKeys.value.filter((key) => key.startsWith(`${tool}/`)))

const METHOD_DRAFT_KEYS = {
  format_center_convert: 'conversion/parts/UniversalConvertPanel/form',
  format_center_images_to_pdf: 'conversion/parts/PdfBatchPanel/form',
  format_center_merge_pdfs: 'conversion/parts/PdfBatchPanel/form',
  image_batch_compress: 'image/parts/CompressPanel/form',
  image_crop: 'image/parts/CropPanel/form',
  image_add_watermark: 'image/parts/WatermarkPanel/form',
  image_rotate_flip: 'image/parts/RotateFlipPanel/form',
  image_concat: 'image/parts/ConcatPanel/form',
  image_batch_rename: 'image/parts/BatchRenamePanel/form',
  pdf_convert_to_scan: 'pdf/parts/ScanPanel/form',
  pdf_compress: 'pdf/parts/CompressPanel/form',
  pdf_merge: 'pdf/parts/MergePanel/form',
  pdf_split: 'pdf/parts/SplitPanel/form',
  pdf_cut: 'pdf/parts/CutPanel/form',
  pdf_multi_cut: 'pdf/parts/CutPanel/form',
  pdf_extract_text: 'pdf/parts/ExtractTextPanel/form',
  pdf_extract_images: 'pdf/parts/ExtractImagesPanel/form',
  pdf_page_workbench: 'pdf/parts/PageWorkbenchPanel/form',
  pdf_secure: 'pdf/parts/SecurityPanel/form',
  pdf_caj_to_pdf: 'pdf/parts/CajPanel/form',
  word_split: 'word/parts/SplitPanel/form',
  word_cut: 'word/parts/CutPanel/form',
  word_merge: 'word/parts/MergePanel/form',
  word_batch_replace: 'word/parts/ReplacePanel/form',
  excel_column_profile: 'excel/parts/ProfilePanel/form',
  excel_quality_report: 'excel/parts/ProfilePanel/form',
  excel_process: 'excel/ExcelTool/processForm',
  excel_compare: 'excel/parts/ComparePanel/form',
  excel_split_by_column: 'excel/parts/SplitPanel/form',
  excel_merge_tables: 'excel/ExcelTool/mergeForm',
  file_search: 'file/parts/SearchPanel/form',
  file_auto_classify: 'file/parts/ClassifyPanel/form',
  file_batch_copy: 'file/parts/CopyPanel/form',
  file_batch_delete: 'file/parts/DeletePanel/form',
  file_batch_rename: 'file/parts/RenamePanel/form',
  file_deduplicate: 'file/parts/DedupPanel/form',
  file_compress: 'file/parts/ArchivePanel/compressForm',
  file_decompress: 'file/parts/ArchivePanel/decompressForm',
  video_compress: 'video/parts/CompressPanel/form',
  video_cut: 'video/parts/CutPanel/form',
  video_extract_audio: 'video/parts/AudioPanel/form',
  video_concat: 'video/parts/ConcatPanel/form',
  video_format_convert: 'video/parts/ConvertPanel/form'
}

const isRecoverableFilePath = (value) => {
  if (typeof value !== 'string') return false
  const raw = value.trim()
  if (!raw || raw.length > 4096 || /^https?:\/\//i.test(raw) || /^\d+$/.test(raw) || /^第\s*\d+\s*页/.test(raw)) return false
  return /[\\/]/.test(raw) || /\.[a-z0-9]{1,8}$/i.test(raw)
}

export function extractFailedTaskFiles(task) {
  if (!task || typeof task !== 'object') return []
  const detailed = task.itemResults?.length ? task.itemResults : task.result?.itemResults || []
  const fromItems = detailed.filter((item) => item && item.status === 'failed' && isRecoverableFilePath(item.input)).map((item) => item.input.trim())
  const fromFailures = (task.result?.failures || [])
    .map((f) => f?.input || f?.path || '')
    .filter(isRecoverableFilePath)
    .map((p) => p.trim())
  const combined = [...new Set([...fromItems, ...fromFailures])]
  if (combined.length) return combined
  if (task.status === 'failed') {
    const rawArgs = task.args?.[0] || {}
    const candidates = [...(Array.isArray(rawArgs.files) ? rawArgs.files.map((item) => (typeof item === 'string' ? item : item?.path || '')) : []), ...(Array.isArray(rawArgs.items) ? rawArgs.items : []), rawArgs.filePath || '', typeof rawArgs.file === 'string' ? rawArgs.file : rawArgs.file?.path || '']
    return [...new Set(candidates.filter(isRecoverableFilePath).map((p) => p.trim()))]
  }
  return []
}

export function toFileObjects(paths = []) {
  return paths.map((rawPath) => {
    const path = typeof rawPath === 'string' ? rawPath : rawPath?.path || ''
    const filename = path.split(/[\\/]/).pop() || path
    return {
      path,
      filename,
      ext: filename.includes('.') ? '.' + filename.split('.').pop() : '',
      dir: path.slice(0, Math.max(0, path.length - filename.length))
    }
  })
}

export function recoverFailedTaskToDraft(task) {
  const paths = extractFailedTaskFiles(task)
  if (!paths.length || !task?.tool || task.tool === 'advanced') return { ok: false, count: 0 }
  const routeId = task.feature ? `${task.tool}/${task.feature}` : task.tool
  const rawOptions = task.args?.[0] && typeof task.args[0] === 'object' ? task.args[0] : {}
  const safeOpts = safeConfiguration(rawOptions)
  const draftKey = METHOD_DRAFT_KEYS[task.method]

  if (draftKey) {
    try {
      const existing = JSON.parse(localStorage.getItem(CONFIG_PREFIX + draftKey) || '{}')
      localStorage.setItem(CONFIG_PREFIX + draftKey, JSON.stringify({ ...existing, ...safeOpts }))
    } catch {
      /* Ignore storage quota errors */
    }
    const activeDraft = drafts.get(draftKey)
    if (activeDraft) {
      applyConfiguration(activeDraft, safeOpts)
      if ('files' in activeDraft && Array.isArray(activeDraft.files)) {
        activeDraft.files = toFileObjects(paths)
      } else if ('filePath' in activeDraft) {
        activeDraft.filePath = paths[0]
      } else if ('file' in activeDraft) {
        activeDraft.file = toFileObjects(paths)[0] || null
      }
    }
  }

  incomingAssets.value = paths.map((path) => ({
    path,
    name: path.split(/[\\/]/).pop() || path,
    kind: 'file',
    exists: true
  }))
  incomingRoute.value = routeId
  window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool: task.tool, feature: task.feature || '' } }))
  return { ok: true, count: paths.length, routeId }
}

export function handoffAssets(assets, routeId, sourceTaskId = '') {
  const plan = planResultHandoff(assets, routeId)
  if (!plan.acceptedCount || plan.acceptedCount < (plan.route.capability?.minimumAssets || 1)) return false
  incomingAssets.value = plan.assets.map((asset) => ({ ...asset, origin: sourceTaskId ? { sourceTaskId, sourceAssetPath: asset.path } : undefined }))
  incomingRoute.value = routeId
  const [tool, feature = ''] = routeId.split('/')
  window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool, feature } }))
  return true
}

// Retired navigation records are removed; this never accesses users' documents.
for (const key of ['ppx-favorite-tools', 'ppx-recents', 'ppx-favorites', 'ppx-recent', 'ppx-v2-favorites', 'ppx-v2-recent']) {
  try {
    const items = JSON.parse(localStorage.getItem(key) || 'null')
    if (Array.isArray(items)) {
      localStorage.setItem(
        key,
        JSON.stringify(
          items.filter((item) => {
            const id = typeof item === 'string' ? item : item?.tool || item?.id || ''
            return !id.startsWith('mindmap') && !id.startsWith('system')
          })
        )
      )
    }
  } catch {
    /* Preserve malformed legacy records for recovery. */
  }
}
