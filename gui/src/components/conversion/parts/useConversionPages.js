import { computed, reactive, ref, watch } from 'vue'
import { fileIdentity } from '@/utils/workspace'
import { parseSelection } from '@/utils/pdfSelection'
import { extensionOf, fileName, filePath } from './useConversionTargets'

const officeSources = new Set(['doc', 'docx', 'odt', 'rtf', 'wps', 'wpt', 'wpd', 'ofd', 'xls', 'xlsx', 'xlsm', 'ods', 'et', 'ett', 'ppt', 'pptx', 'odp', 'dps', 'dpt'])

export function useConversionPages(files, targetFor, engine) {
  const common = ref('')
  // Per-source selections and signatures are session data, never reusable presets.
  const overrides = reactive(new Map())
  const passwords = reactive(new Map())
  const clearPasswords = () => passwords.clear()
  const eligible = computed(() =>
    files.value.flatMap((file) => {
      const source = extensionOf(file)
      const target = targetFor(file)
      if (source === 'pdf' ? target === 'zip' : !(target === 'pdf' && officeSources.has(source))) return []
      return [{ path: filePath(file), name: fileName(file), source, target, officePreview: engine.officePdfInputs.includes(source) }]
    })
  )
  const rows = computed(() =>
    eligible.value.map((file) => {
      const local = overrides.get(file.path)
      const spec = local?.pageSpec ?? common.value
      return { ...file, spec, password: passwords.get(file.path) || '', individual: local != null, pageCount: local?.pageCount, error: parseSelection(spec, local?.pageCount).error }
    })
  )
  const pdfTargets = computed(() => new Set(eligible.value.filter((row) => row.source === 'pdf').map((row) => row.target)))
  const hasOfficePdf = computed(() => eligible.value.some((item) => item.officePreview))
  const standardOfficeTypes = computed(() => [...new Set(eligible.value.filter((row) => row.source !== 'pdf' && !row.officePreview).map((row) => row.source))])
  const issue = computed(() => rows.value.find((row) => row.error))
  const active = computed(() => new Set(eligible.value.map((item) => item.path)))
  watch(active, (paths) => {
    for (const path of passwords.keys()) if (!paths.has(path)) passwords.delete(path)
  })
  const update = (path, patch) => {
    if (!path) overrides.clear()
    else if (patch === null) overrides.delete(path)
    else if (active.value.has(path)) {
      if (typeof patch.password === 'string') {
        if (patch.password) passwords.set(path, patch.password)
        else passwords.delete(path)
      } else overrides.set(path, { ...overrides.get(path), ...patch })
    }
  }
  watch(
    files,
    (items) => {
      const present = new Set(items.map(filePath))
      for (const path of overrides.keys()) if (!present.has(path)) overrides.delete(path)
      for (const path of passwords.keys()) if (!present.has(path)) passwords.delete(path)
      if (!items.length) common.value = ''
    },
    { flush: 'sync' }
  )
  function submitFile(path) {
    if (!active.value.has(path)) return path
    const entry = overrides.get(path)
    const password = passwords.get(path)
    if (!entry && !password) return path
    return { path, ...(entry ? { pageSpec: entry.pageSpec ?? common.value } : {}), ...(entry?.sourceSignature ? { sourceSignature: entry.sourceSignature } : {}), ...(password ? { password } : {}) }
  }
  function restore(recovery) {
    overrides.clear()
    clearPasswords()
    common.value = typeof recovery.pdfPageSpec === 'string' ? recovery.pdfPageSpec : ''
    const previous = new Map((recovery.pageChoices || []).filter((row) => row?.path).map((row) => [fileIdentity(row.path), row]))
    for (const file of recovery.files) {
      const choice = previous.get(fileIdentity(file.path))
      if (choice) overrides.set(file.path, { pageSpec: choice.pageSpec ?? common.value, sourceSignature: choice.sourceSignature })
    }
  }
  return { common, rows, pdfTargets, hasOfficePdf, standardOfficeTypes, issue, update, submitFile, restore, clearPasswords }
}
