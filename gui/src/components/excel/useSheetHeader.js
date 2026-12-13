import { computed, onBeforeUnmount, reactive, shallowRef, watch } from 'vue'
import { callApiRaw } from '@/utils/pyapi'

// A single selection can change path, preferred worksheet and header row at
// once. Coalesce those writes, and only accept the matching read's result.
export function useSheetHeader(source, invalidate) {
  const selection = computed(source)
  const loaded = shallowRef(null)
  const sheet = reactive({ activeSheet: '', sheets: [], schema: [], headerSignature: '', reading: false, error: '' })
  const ready = computed(() => loaded.value === selection.value && sheet.schema.length > 0)
  let lastPath = ''
  let revision = 0

  const loadPreview = async () => {
    const request = ++revision
    const selected = selection.value
    const current = () => revision === request && selection.value === selected
    const filePath = selected.filePath || selected.file?.path || ''
    loaded.value = null
    if (lastPath !== filePath) sheet.sheets = []
    lastPath = filePath
    Object.assign(sheet, { activeSheet: '', schema: [], headerSignature: '', error: '', reading: false })
    invalidate()
    if (!filePath) return
    sheet.reading = true
    try {
      const { sheetName, headerRow } = selected
      if (!Number.isInteger(headerRow) || headerRow < 1) throw new Error('请填写有效的表头行')
      const result = await callApiRaw('excel_preview', { filePath, sheetName, headerRow, headerOnly: true })
      if (!current()) return
      sheet.sheets = result?.sheets || []
      if (result?.code !== 0) throw new Error(result?.msg || '读取表头失败')
      sheet.activeSheet = result.sheet
      sheet.schema = result.schema || []
      sheet.headerSignature = result.headerSignature
      loaded.value = selected
    } catch (cause) {
      if (current()) sheet.error = cause.message || '读取表头失败'
    } finally {
      if (revision === request) sheet.reading = false
    }
  }
  watch(selection, loadPreview, { immediate: true })
  onBeforeUnmount(() => {
    revision += 1
  })
  return { sheet, ready, loadPreview }
}
