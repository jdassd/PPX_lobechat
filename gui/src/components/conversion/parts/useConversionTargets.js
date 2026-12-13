import { computed, reactive, ref, watch } from 'vue'
import { callApi } from '@/utils/pyapi'
import { fileIdentity } from '@/utils/workspace'
import { isPageArchive, normalizeTarget, localTargets } from './formats'

const PREFERENCE_KEY = 'ppx-conversion-target-by-source'
const readPreferences = () => {
  try {
    const value = JSON.parse(localStorage.getItem(PREFERENCE_KEY) || '{}')
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
  } catch {
    return {}
  }
}

export const filePath = (file) => file?.path || String(file || '')
export const fileName = (file) => file?.filename || filePath(file).split(/[\\/]/).pop()
export const extensionOf = (file) =>
  fileName(file)
    .toLowerCase()
    .match(/^.+\.([^.]+)$/)?.[1] || ''

export function useConversionTargets(engine, files, form) {
  const cache = new Map()
  let sequence = 0
  const analysis = reactive({ loading: false, error: '', items: [] })
  const index = computed(() => new Map(analysis.items.map((item) => [item.extension, item])))
  const optionsFor = (ext) => index.value.get(ext)?.targets || []
  const sourceExtensions = computed(() => [...new Set(files.value.map(extensionOf))])
  const unsupported = computed(() => analysis.items.filter((item) => !item.targets.length))
  const unsupportedCount = computed(() => {
    const blocked = new Set(unsupported.value.map((item) => item.extension))
    return files.value.filter((file) => blocked.has(extensionOf(file))).length
  })
  const targets = computed(() => {
    const groups = analysis.items.filter((item) => item.targets.length)
    return groups.length ? groups[0].targets.filter((target) => groups.every((group) => group.targets.includes(target))) : []
  })
  const defaultTarget = (ext) => {
    const options = optionsFor(ext)
    const group = form.targetsByExtension[ext]
    if (options.includes(group)) return group
    if (options.includes(form.targetFormat)) return form.targetFormat
    return options.length === 1 && options[0] !== 'zip' ? options[0] : ''
  }
  const targetFor = (file) => {
    const ext = extensionOf(file)
    if (form.targetScope === 'common') return form.targetFormat
    if (form.targetScope === 'extension') return form.targetsByExtension[ext]
    return form.targetsByFile[filePath(file)] ?? defaultTarget(ext)
  }
  const summary = computed(() => {
    const selected = new Set()
    let ready = 0
    let archived = 0
    let needsReview = false
    let externalImages = false
    let staticImages = 0
    let requiredNativeImages = 0
    const staticTargets = new Set()
    for (const file of files.value) {
      const target = targetFor(file)
      if (optionsFor(extensionOf(file)).includes(target)) {
        ready++
        selected.add(target)
        const ext = extensionOf(file)
        if (isPageArchive(ext, target)) archived++
        if (Array.isArray(engine.nativeImages?.[ext]) && engine.nativeImages[ext].includes(target)) {
          staticImages++
          staticTargets.add(target)
          if (!index.value.get(ext)?.engineTargets?.includes(target)) requiredNativeImages++
        }
        if (ext === 'pdf' && ['docx', 'xlsx'].includes(target)) needsReview = true
        if (target === 'md' && index.value.get(ext)?.category === 'document') externalImages = true
      }
    }
    return { ready, selected: [...selected], archived, needsReview, externalImages, staticImages, requiredNativeImages, staticTargets }
  })

  const analyzeFiles = async (refresh = false) => {
    const current = ++sequence
    analysis.items = []
    analysis.error = ''
    analysis.loading = false
    if (refresh) cache.clear()
    if (!files.value.length || (!engine.available && !engine.nativePdfWord) || engine.loading) return
    if (files.value.length > 10000 || sourceExtensions.value.length > 200) {
      analysis.error = '每批最多处理 10000 个文件和 200 种源格式，请移除部分文件后再转换。'
      return
    }
    analysis.loading = true
    try {
      // Query a single representative per input type. Reordering and removing
      // entries need no CLI calls. Errors are never cached.
      const missing = new Map()
      for (const file of files.value) {
        const ext = extensionOf(file)
        if (!cache.has(ext) && !missing.has(ext)) missing.set(ext, filePath(file))
      }
      const fresh = new Map()
      if (!engine.available && engine.nativePdfWord) {
        for (const extension of missing.keys()) {
          const targets = localTargets(engine, extension)
          fresh.set(extension, { extension, engineTargets: [], targets, error: targets.length ? '' : '需要 FlyingMouse 转换引擎' })
        }
      } else if (missing.size) {
        const { ok, data, message } = await callApi('format_center_targets', { files: [...missing.values()] })
        if (current !== sequence) return
        if (!ok) throw new Error(message || '无法分析目标格式')
        for (const item of data.items || []) {
          const formats = Array.isArray(item.targets) ? item.targets.filter((target) => typeof target === 'string' && target) : []
          const group = { ...item, targets: formats }
          fresh.set(group.extension, group)
          if (formats.length) cache.set(group.extension, group)
        }
      }
      analysis.items = sourceExtensions.value.map((ext) => cache.get(ext) || fresh.get(ext) || { extension: ext, targets: [], error: '未识别此格式' })
      const preferences = readPreferences()
      for (const { extension, targets: options } of analysis.items) {
        if (!options.length || options.includes(form.targetsByExtension[extension])) continue
        form.targetsByExtension[extension] = options.includes(preferences[extension]) ? preferences[extension] : defaultTarget(extension)
      }
      if (!targets.value.length && form.targetScope === 'common') form.targetScope = 'extension'
      if (!targets.value.includes(form.targetFormat)) {
        const remembered = [...new Set(sourceExtensions.value.map((ext) => preferences[ext]).filter(Boolean))]
        form.targetFormat = remembered.length === 1 && targets.value.includes(remembered[0]) ? remembered[0] : targets.value.length === 1 && targets.value[0] !== 'zip' ? targets.value[0] : ''
      }
      // A previous engine may have supported a different format. A recovered
      // file with an unavailable target needs an explicit new choice.
      for (const file of files.value) {
        const path = filePath(file)
        const chosen = form.targetsByFile[path]
        const available = optionsFor(extensionOf(file))
        if (chosen && available.length && !available.includes(chosen)) form.targetsByFile[path] = ''
      }
    } catch (error) {
      if (current === sequence) analysis.error = error.message || '格式分析失败'
    } finally {
      if (current === sequence) analysis.loading = false
    }
  }

  function rememberTargets(submitted, succeeded) {
    const groups = new Map()
    for (const file of submitted) {
      if (!succeeded.has(fileIdentity(file.path))) continue
      const ext = extensionOf(file)
      if (!groups.has(ext)) groups.set(ext, new Set())
      groups.get(ext).add(file.target)
    }
    const preferences = readPreferences()
    for (const [ext, choices] of groups) {
      if (choices.size === 1) preferences[ext] = [...choices][0]
    }
    try {
      localStorage.setItem(PREFERENCE_KEY, JSON.stringify(preferences))
    } catch {
      // 可选偏好不影响已生成的文件。
    }
  }

  function recover(recovery) {
    const entries = Object.entries(recovery.targets || {})
    const paths = new Map(entries.map(([path, target]) => [fileIdentity(path), normalizeTarget(target)]))
    const byType = new Map(entries.map(([key, target]) => [key.trim().toLowerCase().replace(/^\.+/, ''), normalizeTarget(target)]))
    form.targetScope = 'file'
    form.targetsByFile = Object.fromEntries(recovery.files.map((file) => [file.path, paths.get(fileIdentity(file.path)) ?? byType.get(extensionOf(file)) ?? normalizeTarget(recovery.targetFormat)]))
  }

  const unassigned = ref(false)
  watch(
    () => [engine.available, engine.pdfTargets, engine.officePdfInputs, engine.nativeImages, engine.loading],
    () => analyzeFiles(true)
  )
  watch(
    () => form.targetScope,
    (scope) => {
      unassigned.value = false
      if (scope !== 'extension') return
      for (const ext of sourceExtensions.value) {
        if (!form.targetsByExtension[ext] && optionsFor(ext).includes(form.targetFormat)) form.targetsByExtension[ext] = form.targetFormat
      }
    },
    { flush: 'sync' }
  )
  return { analysis, analyzeFiles, sourceExtensions, targets, optionsFor, targetFor, summary, unsupported, unsupportedCount, rememberTargets, recover, unassigned }
}
