import { computed, inject, onBeforeUnmount, ref, shallowRef, toRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw } from '@/utils/pyapi'

export async function readPdf(method, options) {
  const response = await callApiRaw(method, options)
  if (response?.code !== 0) throw new Error(response?.msg || '无法读取 PDF')
  return response
}

// Requests are built from current fields, never from a saved task or an earlier
// preview. Editing a field invalidates both visible results and late responses.
export function usePdfOperation(buildRequest) {
  const shared = inject('pdfShared')
  const { callApiDetailed, ensurePyReady } = inject('pdfApi')
  const request = computed(buildRequest)
  const plan = shallowRef(null)
  const result = shallowRef(null)
  const error = ref('')
  const checking = ref(false)
  let sequence = 0
  let sourceSignature = ''
  let pickedPages = null
  const mergeSignatures = new WeakMap()

  const reset = () => {
    sequence++
    plan.value = null
    error.value = ''
    result.value = null
    checking.value = false
  }
  watch(request, reset, { flush: 'sync' })
  // Changing the destination or switching from preview to save must not
  // authorize reading a different revision of the same file.
  watch(
    [() => request.value.options.filePath, () => request.value.inputAssets?.[0], () => request.value.options.redactions],
    () => {
      sourceSignature = ''
      pickedPages = null
    },
    { flush: 'sync' }
  )
  onBeforeUnmount(reset)

  const applyPages = (form, choice) => {
    reset()
    form.pageSpec = choice.pageSpec || (choice.pageCount > 1 ? '1-' + choice.pageCount : '1')
    sourceSignature = choice.sourceSignature || ''
    pickedPages = { spec: form.pageSpec, signature: sourceSignature }
  }
  const withSelection = (options) => (pickedPages && options.pageSpec === pickedPages.spec ? { ...options, sourceSignature: pickedPages.signature } : { ...options })

  const inspect = async () => {
    if (checking.value || shared.loading || !ensurePyReady()) return
    const { method, options, inputAssets = [] } = request.value
    const id = ++sequence
    checking.value = true
    error.value = ''
    result.value = null
    plan.value = null
    try {
      const input = method === 'pdf_secure' ? { filePath: options.filePath, sourcePassword: options.sourcePassword, redactText: options.redactText, redactLines: options.redactLines, redactions: options.redactions, sourceSignature: options.sourceSignature } : withSelection(options)
      const preview = await readPdf('pdf_plan_preview', { method, ...input })
      if (id !== sequence) return
      plan.value = preview
      if (preview.sourceSignature) sourceSignature = preview.sourceSignature
      if (method === 'pdf_merge' && preview.sourceSignatures) {
        inputAssets.forEach((asset, index) => {
          if (asset && typeof asset === 'object') {
            mergeSignatures.set(asset, { path: asset.path, signature: preview.sourceSignatures[index] })
          }
        })
      }
    } catch (cause) {
      if (id === sequence) error.value = cause.message || '检查失败'
    } finally {
      if (id === sequence) checking.value = false
    }
  }

  const submit = async (previewText) => {
    if (checking.value || shared.loading) return
    const { method, options, inputAssets = [] } = request.value
    const payload = withSelection(options)
    if (method === 'pdf_extract_text' && (previewText || !options.saveFile)) {
      payload.dryRun = true
      payload.saveFile = false
      payload.outputDir = ''
    } else if (sourceSignature && !payload.sourceSignature) {
      payload.sourceSignature = sourceSignature
    }
    if (method === 'pdf_cut' && plan.value?.suggestedName && !payload.outputName?.trim()) payload.outputName = plan.value.suggestedName
    if (method === 'pdf_merge') {
      payload.files = options.files.map((file, index) => {
        const checked = mergeSignatures.get(inputAssets[index])
        return checked && checked.path === file.path && !file.sourceSignature ? { ...file, sourceSignature: checked.signature } : file
      })
    }
    const id = ++sequence
    error.value = ''
    result.value = null
    const response = await callApiDetailed(method, payload, inputAssets)
    if (id !== sequence) return
    plan.value = null
    if (response?.ok) {
      result.value = response.data
      if (payload.dryRun && response.data?.sourceSignature) sourceSignature = response.data.sourceSignature
    } else {
      error.value = response?.message || '处理未完成，请检查输入和设置'
      // Cancellation can leave complete, already published pages. Never infer
      // these files from the source paths or from a proposed output name.
      const assets = response?.data?.outputAssets || []
      const failures = response?.data?.failures || []
      if (!payload.dryRun && (assets.length || failures.length)) {
        result.value = {
          taskId: response.data.taskId,
          outputAssets: assets,
          failures,
          outputDir: response.data.outputDir,
          warnings: response.data.warnings,
          msg: assets.length ? '已保留 ' + assets.length + ' 个已生成的文件' : '未生成文件'
        }
      }
    }
  }

  return { shared, plan, result, error, checking, inspect, applyPages, run: () => submit(false), previewText: () => submit(true) }
}

// Old drafts store startPage/endPage and may have a custom list but no mode.
export function extractionPages(form) {
  let pageMode = form.pageMode
  if (!pageMode || pageMode === 'legacy') {
    pageMode = form.pageSpec?.trim() ? 'custom' : form.startPage !== 1 || form.endPage !== 1 ? 'range' : 'all'
  }
  return {
    pageMode,
    pageSpec: pageMode === 'custom' ? form.pageSpec : '',
    startPage: pageMode === 'range' ? form.startPage : undefined,
    endPage: pageMode === 'range' ? form.endPage : undefined
  }
}

export async function singlePdf(pickPdf, route) {
  const files = await pickPdf(route)
  if (files.length > 1) {
    ElMessage.warning('此操作一次处理一份 PDF，请只选一个文件')
    return null
  }
  return files[0] || null
}

// Editable paths lose their incoming origin and password as soon as the user
// changes the path. Origins are submitted separately from operation parameters.
export function usePdfPath(form, route, suffix, passwordKey = 'password') {
  const { pickPdf, pickDir } = inject('pdfApi')
  const inputFile = toRef(form, 'file')
  watch(
    () => form.filePath,
    () => {
      form[passwordKey] = ''
      inputFile.value = null
    },
    { flush: 'sync' }
  )
  const choosePdf = async () => {
    const file = await singlePdf(pickPdf, route)
    if (!file) return
    form.filePath = file.path
    inputFile.value = file
    form.outputDir = file.dir || ''
    form.outputName = file.filename.replace(/\.pdf$/i, '') + '_' + suffix + '.pdf'
    return file
  }
  const chooseOutput = async () => {
    const directory = await pickDir(form.outputDir)
    if (directory) form.outputDir = directory
  }
  return { inputFile, choosePdf, chooseOutput }
}
