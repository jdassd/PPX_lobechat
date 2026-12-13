import { computed, effectScope, inject, provide, reactive, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { callApiRaw } from '@/utils/pyapi'
import { registerDraftGuard } from '@/utils/workspace'
import { trackUnsavedChanges } from '@/composables/useExitNotice'

// The three OCR drafts outlive their panels. Keep one session per live draft,
// and keep editable pages separate from both preferences and task results.
const sessions = new WeakMap()
const sessionScope = effectScope(true)
const editors = new WeakMap()
const pdfAccessKey = Symbol('ocrPdfAccess')
const recognitionSettings = ['autoRotate', 'rotation', 'pageSpec', 'dpi', 'columnTolerance', 'reuseTextLayer']

export function useOcrPdfAccess() {
  return inject(pdfAccessKey)
}

export function useOcrSession(form) {
  if (!sessions.has(form))
    sessions.set(
      form,
      sessionScope.run(() => createSession(form))
    )
  const session = sessions.get(form)
  // Keep credentials in the mounted panel only. The long-lived editing session
  // and the serializable draft must never retain a password.
  const password = ref('')
  const credentials = (path) => (session.pdf.value && path === session.filePath.value && password.value ? { password: password.value } : {})
  provide(pdfAccessKey, { password, credentials })
  watch(
    [() => form.file, session.filePath],
    () => {
      password.value = ''
    },
    { flush: 'sync' }
  )
  return { ...session, sourceOptions: () => ({ ...session.sourceOptions(), ...credentials(session.filePath.value) }) }
}

export function useOcrEditor(result, initialize) {
  if (!editors.has(result)) editors.set(result, reactive(initialize()))
  return editors.get(result)
}

// The recognition is tied to the source and geometry. Changing the destination
// or threshold must leave the reviewed text and grid in memory.
function createSession(form) {
  const filePath = computed(() => form.file?.path || form.file || '')
  const pdf = computed(() => /\.pdf$/i.test(filePath.value))
  const busy = ref('')
  const error = ref('')
  const recognition = shallowRef(null)
  const exported = shallowRef(null)
  const dirty = ref(false)
  trackUnsavedChanges(dirty)
  let revision = 0

  const resetOutput = () => {
    revision += 1
    error.value = ''
    exported.value = null
  }
  const edited = () => {
    dirty.value = true
    resetOutput()
  }
  const resetRecognition = () => {
    resetOutput()
    recognition.value = null
    dirty.value = false
  }
  registerDraftGuard(form, ({ action, options }) => {
    if (busy.value) return 'OCR 正在处理文件，请等处理完成后再更改参数或恢复任务。'
    if (!dirty.value) return
    const changesSource = action === 'restore' || recognitionSettings.some((key) => Object.prototype.hasOwnProperty.call(options, key) && options[key] !== form[key])
    if (changesSource) return '当前有尚未导出的 OCR 校对内容，请先导出或放弃修改。'
  })
  watch([() => form.file, filePath, ...recognitionSettings.map((key) => () => form[key])], resetRecognition, { flush: 'sync' })
  watch(() => [form.outputFormat, form.outputMode, form.outputDir, form.outputName, form.safeCsv, form.firstRowHeader, form.confidenceThreshold], resetOutput, { flush: 'sync' })

  const chooseDirectory = async () => {
    try {
      const path = await callApiRaw('system_pySelectDirDialog', form.outputDir || '')
      if (path) form.outputDir = path
    } catch (cause) {
      ElMessage.error(cause.message || '选择目录失败')
    }
  }

  const allowDiscard = async () => {
    if (!dirty.value) return true
    try {
      await ElMessageBox.confirm('当前校对内容尚未导出，继续会清除这些修改。', '放弃未导出的修改？', {
        type: 'warning',
        confirmButtonText: '放弃修改',
        cancelButtonText: '保留修改'
      })
      return true
    } catch {
      return false
    }
  }

  const remove = async () => {
    if (await allowDiscard()) form.file = null
  }
  const discardEdits = async () => {
    if (await allowDiscard()) resetRecognition()
  }
  const run = async (action, invoke) => {
    if (busy.value) return
    if (!filePath.value) return ElMessage.warning('请先选择源文件')
    if (action !== 'export' && !(await allowDiscard())) return
    if (action === 'export' && !recognition.value) return ElMessage.warning('请先识别并校对')
    if (action === 'export') resetOutput()
    else resetRecognition()
    const current = revision
    busy.value = action
    try {
      const response = await invoke()
      if (current !== revision) return
      if (!response.ok) {
        // A TXT may already be published when the companion PDF cannot be
        // saved. Keep it accessible without marking the edits as fully saved.
        const { textOutput, outputs } = response.data || {}
        if (textOutput && Array.isArray(outputs) && outputs.includes(textOutput)) exported.value = response.data
        throw new Error(response.message || 'OCR 处理失败')
      }
      // A new recognition gets a fresh editor even if the same source is
      // selected again. A reviewed export leaves this editor untouched.
      // Direct exports from protected PDFs contain only summary information.
      const canReview = [response.data.lines, response.data.pages, response.data.tables].some(Array.isArray)
      if (action !== 'export' && canReview) recognition.value = { ...response.data, reviewKey: current }
      if (action !== 'preview') exported.value = response.data
      dirty.value = false
      if (response.data?.omittedLines) ElMessage.warning('部分文字未能写入 PDF 文字层，请查看导出说明')
      else if (response.data?.rowCount === 0) ElMessage.warning('未自动识别出表格。可对照原图手动添加行列，也可调整识别设置后重试。')
      else if (response.data?.lineCount === 0) ElMessage.warning('未找到可识别的文字，请检查图片或扫描件')
      else ElMessage.success(response.message || 'OCR 处理完成')
    } catch (cause) {
      if (current === revision) error.value = cause?.message || 'OCR 处理失败'
    } finally {
      busy.value = ''
    }
  }
  const sourceOptions = () => ({
    filePath: filePath.value,
    autoRotate: form.autoRotate,
    rotation: form.rotation,
    confidenceThreshold: form.confidenceThreshold,
    ...(pdf.value ? { pageSpec: form.pageSpec, dpi: form.dpi } : {})
  })
  return { filePath, pdf, busy, error, recognition, exported, dirty, edited, chooseDirectory, allowDiscard, remove, discardEdits, run, sourceOptions }
}
