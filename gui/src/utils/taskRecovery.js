import { onBeforeUnmount, onDeactivated, shallowRef, watch } from 'vue'
import { fileIdentity, getDraft, restoreDraft, toFileObjects, returnIncomingToHome, incomingRouteId, workspaceTool } from './workspace'
import { callApi } from './pyapi'
import { planResultHandoff, userOutputs } from './resultRouting.mjs'

// Only panels with a known input shape can receive an edited retry. Operations
// on directories, page ids, URLs or a pair of related inputs stay in the log.
const receivers = {
  format_center_convert: ['conversion/universal', 'conversion/parts/UniversalConvertPanel/form', 'files'],
  image_batch_compress: ['image/compress', 'image/parts/CompressPanel/form', 'files'],
  image_crop: ['image/crop', 'image/parts/CropPanel/form', 'file'],
  image_batch_rename: ['image/rename', 'image/parts/BatchRenamePanel/form', 'files'],
  image_add_watermark: ['image/watermark', 'image/parts/WatermarkPanel/form', 'files'],
  image_rotate_flip: ['image/rotate', 'image/parts/RotateFlipPanel/form', 'files'],
  pdf_caj_to_pdf: ['pdf/caj', 'pdf/parts/CajPanel/form', 'files'],
  word_batch_replace: ['word/replace', 'word/parts/ReplacePanel/form', 'files'],
  word_split: ['word/split', 'word/parts/SplitPanel/form', 'filePath'],
  word_cut: ['word/cut', 'word/parts/CutPanel/form', 'filePath'],
  pdf_compress: ['pdf/compress', 'pdf/parts/CompressPanel/form', 'filePath'],
  pdf_split: ['pdf/split', 'pdf/parts/SplitPanel/form', 'filePath'],
  pdf_cut: ['pdf/cut', 'pdf/parts/CutPanel/form', 'filePath'],
  pdf_multi_cut: ['pdf/cut', 'pdf/parts/CutPanel/form', 'filePath'],
  pdf_extract_text: ['pdf/text', 'pdf/parts/ExtractTextPanel/form', 'filePath'],
  pdf_extract_images: ['pdf/images', 'pdf/parts/ExtractImagesPanel/form', 'filePath'],
  ocr_pdf: ['pdf/ocr', 'pdf/ocr/form', 'filePath'],
  ocr_image: ['image/ocr', 'image/ocr/form', 'filePath'],
  ocr_table: ['document/table', 'document/DocumentTool/tableForm', 'filePath'],
  document_index_build: ['document/index', 'document/DocumentTool/indexForm', 'files'],
  video_compress: ['video/compress', 'video/parts/CompressPanel/form', 'filePath'],
  video_cut: ['video/cut', 'video/parts/CutPanel/form', 'filePath'],
  video_extract_audio: ['video/audio', 'video/parts/AudioPanel/form', 'filePath']
}

const validPath = (path) => typeof path === 'string' && /^(?:[a-z]:[\\/]|\/|\\\\)/i.test(path) && !/[\0\r\n]|#page=\d+$|\[(REDACTED|DEPTH_LIMIT|TRUNCATED)\]/i.test(path) && path.length <= 4096

export function taskItemRows(task) {
  const detailed = task?.itemResults?.length ? task.itemResults : task?.result?.itemResults
  const rows = Array.isArray(detailed) && detailed.length ? detailed : task?.result?.failures || []
  if (!Array.isArray(rows)) return []
  return rows
    .filter((item) => item && typeof item === 'object')
    .map((item) => {
      const outputs = userOutputs(item.outputs || item.outputAssets, task.method)
      return {
        input: item.input || item.path || item.url || '',
        status: item.status || (item.error ? 'failed' : 'pending'),
        message: item.message || item.error || '',
        outputs: Array.isArray(outputs) ? outputs.map((asset) => (typeof asset === 'string' ? { path: asset, kind: 'file' } : asset)) : []
      }
    })
}

export function extractFailedTaskFiles(task) {
  if (task?.retriedBy) return []
  const receiver = receivers[task?.method]
  if (!Array.isArray(receiver) || !['failed', 'partial'].includes(task.status)) return []
  const [route, , key] = receiver
  const primary = task.args?.[0]?.[key]
  const values = task.method === 'format_center_convert' && !primary?.length ? task.args?.[0]?.fileList : primary
  const candidates = (Array.isArray(values) ? values : [values]).map((item) => (typeof item === 'string' ? item : item?.path)).filter(validPath)
  const details = taskItemRows(task)
  const failures = new Set(details.filter((item) => item.status === 'failed').map((item) => fileIdentity(item.input)))
  const completed = new Set(details.filter((item) => ['success', 'skipped'].includes(item.status)).map((item) => fileIdentity(item.input)))
  const singleFailure = !details.length && candidates.length === 1 && task.status === 'failed'
  const paths = candidates.filter((path) => (singleFailure || failures.has(fileIdentity(path))) && !completed.has(fileIdentity(path)))
  return planResultHandoff(toFileObjects(paths), route).assets.map((file) => file.path)
}

// The conversion queue also needs to re-resolve current engine capabilities.
export const pendingConversion = shallowRef(null)

function attachOrigins(task, files) {
  const origins = new Map((task.inputOrigins || []).filter((origin) => origin.validation === 'primary-path-output-v1' && origin.sourceAvailable !== false).map((origin) => [fileIdentity(origin.inputPath), origin]))
  for (const file of files) {
    const origin = origins.get(fileIdentity(file.path))
    if (origin && fileIdentity(origin.sourceAssetPath) === fileIdentity(file.path)) {
      file.origin = { sourceTaskId: origin.sourceTaskId, sourceAssetPath: origin.sourceAssetPath }
    }
  }
}

function setRecoveryFields(method, draft, options, files) {
  if (method === 'format_center_convert') {
    const targets = options.targets && typeof options.targets === 'object' ? options.targets : {}
    const sources = options.files?.length ? options.files : options.fileList
    pendingConversion.value = { files, targets, targetFormat: options.targetFormat || '', pdfPageSpec: options.pdfPageSpec, pageChoices: Array.isArray(sources) ? sources.filter((item) => item?.path) : [] }
    return
  }
  if (Array.isArray(draft.files)) draft.files = files
  else draft.file = files[0]
  if (method === 'word_batch_replace') {
    if (Array.isArray(options.rules) && options.rules.length) {
      draft.rules = options.rules.map(({ search, replace }) => ({ search: String(search || ''), replace: String(replace ?? '') }))
    }
  }
  if (method === 'image_crop') {
    draft.mode = options.outputWidth && options.outputHeight ? 'size' : 'free'
    if (draft.mode === 'size') {
      draft.exactWidth = Number(options.outputWidth)
      draft.exactHeight = Number(options.outputHeight)
      draft.outputDpi = Number(options.outputDpi || 0)
    }
  }
  if (method === 'image_batch_compress') draft.resizeEnabled = Boolean(options.maxWidth || options.maxHeight)
  if (method === 'document_index_build') Object.assign(draft, { directories: [], prune: false, rebuild: false, recursive: false })
  if (method === 'image_add_watermark') {
    draft.text = typeof options.text === 'string' ? options.text : ''
    draft.watermarkImage = validPath(options.watermarkImage) ? toFileObjects([options.watermarkImage])[0] : null
    draft.fontPath = validPath(options.fontPath) ? options.fontPath : ''
    const scale = Number(options.scalePercent ?? options.scale)
    if (scale >= 1 && scale <= 100) draft.scalePercent = scale
  }
  if (method === 'video_cut' || method === 'video_extract_audio') {
    for (const key of ['start', 'end']) {
      if (options[key] != null) draft[key] = key === 'end' && Number(options[key]) === 0 ? '' : String(options[key])
    }
  }
  if (method === 'pdf_extract_text' && options.textMode) draft.mode = options.textMode
  if (method === 'pdf_multi_cut' || method === 'pdf_cut') draft.multi = method === 'pdf_multi_cut'
}

// A task card and its detail dialog can both start a recovery. Only the latest
// request from a still-visible owner may replace a draft after checking paths.
export function useFailedTaskRecovery() {
  const pending = shallowRef(null)
  let stop
  const cancel = () => {
    stop?.()
    stop = undefined
    pending.value = null
  }
  onBeforeUnmount(cancel)
  onDeactivated(cancel)

  const recover = async (task, selectedPaths, current = () => true) => {
    if (workspaceTool.value !== 'tasks') return { ok: false, canceled: true }
    cancel()
    const ticket = { id: task.id }
    pending.value = ticket
    // KeepAlive may deactivate after the outgoing page transition has finished.
    stop = watch(workspaceTool, cancel, { flush: 'sync' })
    try {
      return await recoverFailedTaskToDraft(task, selectedPaths, () => pending.value === ticket && current())
    } finally {
      if (pending.value === ticket) cancel()
    }
  }
  return { pending, cancel, recover }
}

let request = 0
export async function recoverFailedTaskToDraft(task, selectedPaths, current = () => true) {
  const sequence = ++request
  const expired = () => sequence !== request || !current()
  const selected = selectedPaths ? new Set(selectedPaths.map(fileIdentity)) : null
  const paths = extractFailedTaskFiles(task).filter((path) => !selected || selected.has(fileIdentity(path)))
  if (!paths.length) return { ok: false, message: '没有可对应到原任务的失败文件' }
  try {
    const checked = await callApi('task_edit_inputs', { id: task.id, paths })
    if (expired()) return { ok: false, canceled: true }
    if (!checked.ok) return { ok: false, message: checked.message || '无法检查原始输入' }
    const files = toFileObjects(checked.data.existing)
    const missing = checked.data.missing || []
    if (!files.length) return { ok: false, message: '失败文件均已移动或删除，请重新选择。' + (missing[0] || '') }
    attachOrigins(task, files)
    const [route, key] = receivers[task.method]
    const options = task.retryable === false ? {} : task.args[0]
    const target = getDraft(key)
    const hadInputs = target?.files?.length || target?.file
    restoreDraft(key, options, (draft) => setRecoveryFields(task.method, draft, options, files))
    if (incomingRouteId.value === route) returnIncomingToHome(files)
    const [tool, feature] = route.split('/')
    window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool, feature } }))
    const parts = [(hadInputs ? '已替换当前输入，仅带入 ' : '已带入 ') + files.length + ' 个失败文件']
    if (missing.length) parts.push('跳过 ' + missing.length + ' 个已移动或删除的文件')
    if (task.method === 'image_batch_rename') parts.push('编号会按本次选择顺序重算，请先核对改名预览')
    if (task.method === 'document_index_build') parts.push('本次仅处理选中文件，已关闭目录扫描、重建和清理')
    if (task.retryable === false) parts.push('原参数含敏感或超长内容，请重新填写')
    parts.push('请核对参数后手动运行')
    return { ok: true, count: files.length, message: parts.join('。') }
  } catch (error) {
    if (expired()) return { ok: false, canceled: true }
    return { ok: false, message: error.message || '无法恢复失败项' }
  }
}
