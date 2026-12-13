<template>
  <ToolWorkspace v-model="activeTab" :tabs="TABS" accent="#1f9d55">
    <section v-if="activeTab !== 'compare'" class="panel">
      <el-form inline>
        <el-form-item label="表头所在行"><el-input-number :model-value="rules.headerRow" :min="1" :max="1048576" :precision="0" @update:model-value="rules.headerRow = $event || 1" /></el-form-item>
        <el-form-item label="公式处理"
          ><el-select v-model="rules.formulaPolicy" style="width: 200px"><el-option label="保留本行相对引用" value="preserve" /><el-option label="使用已保存的缓存值" value="values" /></el-select
        ></el-form-item>
        <el-form-item v-if="['process', 'merge'].includes(activeTab)"><el-checkbox v-model="rules.trimText">去除文本首尾空格</el-checkbox></el-form-item>
      </el-form>
      <p class="scope-note">保留公式仅支持本行相对引用。缓存值需先在 Excel 中计算并保存。处理结果另存为 .xlsx 数据表，不保留宏。</p>
      <p v-if="['structure', 'process', 'merge'].includes(activeTab)" class="scope-note">整数样本会显示 00000 这类格式的前导零。排序、去重和分组仍使用原值。编号中的零有实际含义时，请将源列存为文本。</p>
    </section>
    <el-alert v-if="error && ['structure', 'process', 'merge'].includes(activeTab)" :title="error" type="error" show-icon :closable="false" class="excel-error" />
    <StructurePanel v-show="activeTab === 'structure'" :preview="state.preview" :dirty="schemaEdited" :loading="loading" :select-excel="selectExcel" :load-preview="loadPreview" :clear-input="clearInput" @process="activeTab = 'process'" />
    <ProfilePanel v-show="activeTab === 'profile'" :rules="rules" />
    <ProcessPanel
      v-show="activeTab === 'process'"
      :preview="state.preview"
      :process="state.process"
      :schema-fields="schemaFields"
      :loading="loading"
      :select-excel="selectExcel"
      :select-dir="selectDir"
      :remove-file="removeFile"
      :clear-list="clearList"
      :open-path="openPath"
      :run-process="runProcess"
      :clear-input="clearInput"
      :load-preview="loadPreview"
      :default-header="rules.headerRow"
      :load-table-columns="loadTableColumns"
      :move-file="moveFile"
      :issue="processIssue"
      :source-issue="processTableIssue"
    >
      <DeduplicateOptions :rules="rules" :fields="schemaFields" />
      <template #comparison>
        <p class="scope-note">预览只比较主文件前 30 行。执行时会先追加分表，再对全部数据进行清洗和排序。</p>
        <el-button :disabled="!state.preview.file || !schemaFields.length || !!processIssue" :loading="loading" @click="previewProcess">比较处理前后样本</el-button>
        <p v-if="comparison">{{ comparison.msg }}。样本中去重 {{ comparison.sampleRemovedDuplicates }} 行。</p>
        <div v-if="comparison" class="comparison-grid">
          <el-table v-for="side in ['before', 'after']" :key="side" :data="comparison[side] || []" max-height="260" size="small">
            <el-table-column label="原行号" width="80" fixed>
              <template #default="{ $index }">{{ comparison[side + 'RowNumbers'][$index] }}</template>
            </el-table-column>
            <el-table-column v-for="field in schemaFields" :key="field" :label="(side === 'before' ? '处理前 · ' : '处理后 · ') + field" min-width="120" show-overflow-tooltip>
              <template #default="{ row }"
                ><span class="cell-text">{{ row[field] }}</span></template
              >
            </el-table-column>
          </el-table>
        </div>
        <el-collapse v-if="comparison?.duplicatePairs?.length">
          <el-collapse-item title="查看样本重复行及保留位置">
            <p v-for="pair in comparison.duplicatePairs" :key="pair.removed" class="scope-note">移除第 {{ pair.removed }} 行，保留第 {{ pair.kept }} 行</p>
          </el-collapse-item>
        </el-collapse>
      </template>
    </ProcessPanel>
    <SplitPanel v-show="activeTab === 'split'" :rules="rules" />
    <MergePanel v-show="activeTab === 'merge'" :merge="state.merge" :schema-fields="mergeSchema" :default-header="rules.headerRow" :loading="loading" :select-excel="selectExcel" :select-dir="selectDir" :remove-file="removeFile" :move-file="moveFile" :clear-list="clearList" :open-path="openPath" :run-merge-tables="runMergeTables" :load-table-columns="loadTableColumns" :add-sheets="addSheets" :issue="mergeIssue" />
    <ComparePanel v-show="activeTab === 'compare'" @log="pushLog" />
    <section v-if="state.logs.length" class="panel log-panel">
      <header>
        <h4>操作日志</h4>
        <p>最近执行记录；当前文件的结果显示在上方</p>
      </header>
      <el-timeline
        ><el-timeline-item v-for="item in state.logs" :key="item.id" :type="item.type" :timestamp="item.time" placement="top"
          ><p>{{ item.message }}</p>
          <p class="scope-note">{{ item.action }}</p></el-timeline-item
        ></el-timeline
      >
    </section>
  </ToolWorkspace>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { fileIdentity, mergeFileQueue, useDraft } from '../../utils/workspace'
import { columnIssue, defaultSort, sortOptions, tableIssue } from './columnRules'
import { callApiRaw, selectInputFiles } from '@/utils/pyapi'
import { useInitialTab } from '@/composables/useInitialTab'
import ToolWorkspace from '@/components/shared/ToolWorkspace.vue'
import StructurePanel from './parts/StructurePanel.vue'
import ProfilePanel from './parts/ProfilePanel.vue'
import ProcessPanel from './parts/ProcessPanel.vue'
import SplitPanel from './parts/SplitPanel.vue'
import MergePanel from './parts/MergePanel.vue'
import ComparePanel from './parts/ComparePanel.vue'
import DeduplicateOptions from './parts/DeduplicateOptions.vue'
import { useExcelRequest } from './useExcelRequest'

const excelFilter = ['Excel 文件 (*.xlsx;*.xlsm;*.xltx;*.xltm)']
const TABS = [
  { name: 'structure', label: '结构定义' },
  { name: 'profile', label: '数据质检' },
  { name: 'process', label: '清洗与处理' },
  { name: 'split', label: '按列拆分' },
  { name: 'merge', label: '分表合并' },
  { name: 'compare', label: '两表核对' }
]
const props = defineProps({ initialTab: { type: String, default: '' } })
const activeTab = useInitialTab(TABS, () => props.initialTab, 'structure')
const defaultDeduplication = () => ({ deduplicateColumns: [], deduplicateKeep: 'first', deduplicateIgnoreCase: false, deduplicateIgnoreBlank: false })
const rules = useDraft('excel/options', { headerRow: 1, formulaPolicy: 'preserve', trimText: false, ...defaultDeduplication() })
const comparison = ref(null)
const state = useDraft('excel/ExcelTool/state', {
  preview: { file: null, sheet: '', sheets: [], delimiter: '|', schemaText: '', schema: [], sourceSchema: [], headerSignature: '', sample: [], rowCount: 0 },
  process: { groupBy: '', ...defaultSort(), exportGroups: true, exportJson: true, exportCombined: true, outputDir: '', summary: null, groups: [], groupFiles: [], jsonPath: '', combinedPath: '', mergeFiles: [], resultAssets: [] },
  merge: { tables: [], schemaMode: 'first', ...defaultSort(), ...defaultDeduplication(), outputDir: '', outputName: '合并主表.xlsx', result: '', resultSummary: null, resultAssets: [] },
  logs: []
})
const schemaEdited = computed(() => Boolean(state.preview.schema.length && state.preview.schemaText !== state.preview.schema.join(state.preview.delimiter || '|')))
const schemaFields = computed(() => (schemaEdited.value ? [] : state.preview.schema))
const customSchema = computed(() => (state.preview.schemaText === state.preview.sourceSchema.join(state.preview.delimiter || '|') ? '' : state.preview.schemaText))
const mergeSchema = computed(() => {
  if (state.merge.schemaMode !== 'union') return state.merge.tables[0]?.columns || []
  if (state.merge.tables.some((item) => item.reading || !item.columns.length)) return []
  return [...new Set(state.merge.tables.flatMap((item) => item.columns))]
})
const processIssue = computed(() => columnIssue(schemaFields.value, state.process, rules))
const processTableIssue = computed(() => {
  const main = state.preview.file && { path: state.preview.file.path, sheet: state.preview.sheet }
  return tableIssue(state.process.mergeFiles, schemaFields.value, false, main)
})
const mergeIssue = computed(() => tableIssue(state.merge.tables, mergeSchema.value, state.merge.schemaMode === 'union') || columnIssue(mergeSchema.value, state.merge, state.merge))
const pushLog = (type, message, action) => {
  state.logs.unshift({ id: Date.now() + Math.random(), type, message, action, time: new Date().toLocaleTimeString() })
  state.logs.splice(6)
}
const { loading, error, request, safely } = useExcelRequest(pushLog)
let inputVersion = 0
let previewSequence = 0
let processSequence = 0
let mergeSequence = 0
let selectionSequence = 0
let settingSheet = false
const readingRules = () => ({ headerRow: rules.headerRow, formulaPolicy: rules.formulaPolicy, trimText: false, deduplicateColumns: [] })
const deduplication = (options) => ({
  deduplicateColumns: [...options.deduplicateColumns],
  deduplicateKeep: options.deduplicateKeep,
  deduplicateIgnoreCase: options.deduplicateIgnoreCase,
  deduplicateIgnoreBlank: options.deduplicateIgnoreBlank
})
const clearResults = () => {
  processSequence += 1
  comparison.value = null
  Object.assign(state.process, { summary: null, groups: [], groupFiles: [], jsonPath: '', combinedPath: '', resultAssets: [] })
}
const resetPreviewData = (replaceFile = false) => {
  inputVersion += 1
  previewSequence += 1
  clearResults()
  error.value = ''
  Object.assign(state.preview, { schema: [], sourceSchema: [], schemaText: '', headerSignature: '', sample: [], rowCount: 0 })
  // A reusable preset may be selected before the workbook. The column checks
  // above explain mismatches without silently dropping sort or deduplication.
  if (replaceFile) state.process.mergeFiles = []
}
const clearInput = () => {
  selectionSequence += 1
  state.preview.file = null
}
const loadPreview = async () => {
  if (!state.preview.file) return ElMessage.warning('请选择 Excel 文件')
  clearResults()
  const sequence = ++previewSequence
  const version = inputVersion
  const sourceText = state.preview.schemaText
  const delimiter = state.preview.delimiter
  const options = readingRules()
  Object.assign(state.preview, { schema: [], headerSignature: '', sample: [], rowCount: 0 })
  const current = () => sequence === previewSequence && version === inputVersion && sourceText === state.preview.schemaText && delimiter === state.preview.delimiter && options.headerRow === rules.headerRow && options.formulaPolicy === rules.formulaPolicy
  const res = await request(
    'excel_preview',
    {
      filePath: state.preview.file.path,
      sheetName: state.preview.sheet,
      delimiter: state.preview.delimiter || '|',
      schemaText: customSchema.value,
      ...options
    },
    current,
    null,
    (data) => {
      if (data?.sheets) state.preview.sheets = data.sheets
    }
  )
  if (!res) return
  settingSheet = true
  state.preview.sheet = res.sheet || state.preview.sheet
  settingSheet = false
  Object.assign(state.preview, {
    schema: res.schema || [],
    sourceSchema: res.sourceSchema || res.schema || [],
    headerSignature: res.headerSignature,
    delimiter: res.delimiter || '|',
    schemaText: res.schemaText || (res.schema || []).join(res.delimiter || '|'),
    rowCount: res.rowCount || 0,
    sample: res.sample || [],
    sheets: res.sheets || []
  })
}
watch(
  () => state.preview.file,
  () => {
    resetPreviewData(true)
    settingSheet = true
    state.preview.sheet = ''
    settingSheet = false
    state.preview.sheets = []
    if (state.preview.file) loadPreview()
  },
  { flush: 'sync' }
)
watch(
  () => state.preview.sheet,
  () => {
    if (settingSheet) return
    resetPreviewData()
    if (state.preview.file) loadPreview()
  },
  { flush: 'sync' }
)
watch(
  () => state.preview.delimiter,
  (delimiter, previous) => {
    const { schema, schemaText } = state.preview
    // A separator edit alone must not fold an accepted schema into one column.
    if (schema.length && schemaText === schema.join(previous || '|')) state.preview.schemaText = schema.join(delimiter || '|')
  },
  { flush: 'sync' }
)
watch(
  () => [rules.headerRow, rules.formulaPolicy],
  ([header], [previousHeader]) => {
    if (header !== previousHeader) {
      resetPreviewData()
      readTables([...state.merge.tables, ...state.process.mergeFiles].filter((item) => !item.headerRow))
    }
    if (state.preview.file) loadPreview()
  }
)
const tableOptions = (item, union = false) => ({
  path: item.path,
  sheet: item.sheet,
  headerRow: item.headerRow || rules.headerRow,
  headerSignature: item.headerSignature,
  fieldMapping: union ? {} : { ...item.fieldMapping }
})
watch(() => [rules.trimText, rules.formulaPolicy, deduplication(rules), state.process.groupBy, sortOptions(state.process), state.preview.schemaText, state.preview.delimiter, state.process.outputDir, state.process.exportCombined, state.process.exportGroups, state.process.exportJson, state.process.mergeFiles.map((item) => tableOptions(item))], clearResults, { flush: 'sync' })
const clearMerge = () => {
  mergeSequence += 1
  Object.assign(state.merge, { result: '', resultSummary: null, resultAssets: [] })
}
watch(() => [rules.headerRow, rules.formulaPolicy, rules.trimText, state.merge.schemaMode, deduplication(state.merge), sortOptions(state.merge), state.merge.outputDir, state.merge.outputName, state.merge.tables.map((item) => tableOptions(item))], clearMerge, { flush: 'sync' })

const hasTable = (item) => state.merge.tables.includes(item) || state.process.mergeFiles.includes(item)
const loadTableColumns = async (item) => {
  if (!hasTable(item)) return
  if (state.merge.tables.includes(item)) clearMerge()
  else clearResults()
  const revision = (item.revision || 0) + 1
  item.revision = revision
  item.columns = []
  item.headerSignature = ''
  item.reading = true
  item.error = ''
  const sheet = item.sheet
  const headerRow = item.headerRow || rules.headerRow
  const current = () => item.revision === revision && hasTable(item) && (item.headerRow || rules.headerRow) === headerRow && item.sheet === sheet
  try {
    const result = await callApiRaw('excel_preview', { filePath: item.path, sheetName: sheet, headerOnly: true, headerRow })
    if (!current()) return
    item.sheets = result?.sheets || []
    item.visibleSheets = result?.visibleSheets || []
    if (result?.code !== 0) throw new Error(result?.msg || '读取表头失败')
    item.columns = result.schema || []
    item.headerSignature = result.headerSignature
    item.sheet = result.sheet
  } catch (cause) {
    if (current()) item.error = cause.message || '读取表头失败'
  } finally {
    if (item.revision === revision) item.reading = false
  }
}
const readTables = async (items) => {
  // Invalidate the entire selection before starting sequential reads. A late
  // response from an older header row must not momentarily re-enable export.
  const pending = items.map((item) => {
    const revision = (item.revision || 0) + 1
    Object.assign(item, { reading: true, columns: [], headerSignature: '', error: '', revision })
    return { item, revision }
  })
  for (const { item, revision } of pending) {
    if (hasTable(item) && item.revision === revision) await loadTableColumns(item)
  }
}
const addSheets = async (source, names) => {
  const tables = state.merge.tables
  const index = tables.indexOf(source)
  if (index < 0 || source.reading) return
  const selected = new Set(tables.filter((item) => fileIdentity(item.path) === fileIdentity(source.path)).map((item) => item.sheet))
  const additions = source.visibleSheets.filter((name) => names.includes(name) && !selected.has(name))
  if (!additions.length) return
  tables.splice(index + 1, 0, ...additions.map((sheet) => ({ ...source, sheet, fieldMapping: {}, columns: [], revision: 0, reading: false, error: '' })))
  await readTables(tables.slice(index + 1, index + 1 + additions.length))
}
const selectExcel = async (target, multiple = false) => {
  const sequence = ++selectionSequence
  const version = inputVersion
  const routes = { mergeTables: 'excel/merge', processInput: 'excel/process', preview: 'excel/structure' }
  const result = await safely(() => (routes[target] ? selectInputFiles(routes[target], excelFilter) : callApiRaw('system_pyCreateFileDialog', excelFilter)))
  if (sequence !== selectionSequence || !result?.length) return
  if (target === 'preview' || target === 'processInput') {
    state.preview.file = { ...result[0] }
    return
  }
  if (target === 'processMerge' && version !== inputVersion) return
  const mapped = (multiple ? result : [result[0]]).map((item) => ({ ...item, sheet: '', sheets: [], headerRow: null, fieldMapping: {}, columns: [], reading: false, error: '' }))
  if (target === 'processMerge') state.process.mergeFiles = mergeFileQueue(state.process.mergeFiles, mapped)
  else state.merge.tables = mergeFileQueue(state.merge.tables, mapped)
  const items = target === 'processMerge' ? state.process.mergeFiles : state.merge.tables
  // A fresh handoff may point to the same path with a different workbook,
  // even while the old selection is still loading.
  const selected = new Set(mapped.map((item) => fileIdentity(item.path)))
  await readTables(items.filter((item) => selected.has(fileIdentity(item.path))))
}
const selectDir = async (target) => {
  const form = target === 'process' ? state.process : state.merge
  const dir = await safely(() => callApiRaw('system_pySelectDirDialog', form.outputDir || ''))
  if (dir) form.outputDir = dir
}
const removeFile = (target, index) => {
  const list = target === 'processMerge' ? state.process.mergeFiles : state.merge.tables
  list.splice(index, 1)
}
const moveFile = (target, index, delta) => {
  const list = target === 'processMerge' ? state.process.mergeFiles : state.merge.tables
  if (index + delta < 0 || index + delta >= list.length) return
  list.splice(index + delta, 0, list.splice(index, 1)[0])
}
const clearList = (target) => {
  selectionSequence += 1
  const list = target === 'processMerge' ? state.process.mergeFiles : state.merge.tables
  list.splice(0)
}
const openPath = (path) => path && safely(() => callApiRaw('system_pyOpenFile', path))
const processPayload = () => ({
  filePath: state.preview.file.path,
  sheetName: state.preview.sheet,
  delimiter: state.preview.delimiter || '|',
  schemaText: customSchema.value,
  headerSignature: state.preview.headerSignature,
  headerRow: rules.headerRow,
  formulaPolicy: rules.formulaPolicy,
  trimText: rules.trimText,
  ...deduplication(rules),
  groupBy: state.process.groupBy,
  ...sortOptions(state.process),
  outputDir: state.process.outputDir,
  exportGroups: state.process.exportGroups,
  exportJson: state.process.exportJson,
  exportCombined: state.process.exportCombined,
  mergeFiles: state.process.mergeFiles.map((item) => tableOptions(item))
})
const previewProcess = async () => {
  if (!state.preview.file || !schemaFields.value.length) return ElMessage.warning('请先选择 Excel 并读取工作表')
  if (processIssue.value) return ElMessage.warning(processIssue.value)
  const sequence = ++processSequence
  comparison.value = null
  const res = await request('excel_process_preview', processPayload(), () => sequence === processSequence)
  if (res) comparison.value = res
}
const runProcess = async () => {
  if (!state.preview.file || !schemaFields.value.length) return ElMessage.warning('请先选择 Excel 并读取工作表')
  if (processIssue.value || processTableIssue.value) return ElMessage.warning(processIssue.value || processTableIssue.value)
  if (!state.process.exportCombined && !(state.process.groupBy && (state.process.exportGroups || state.process.exportJson))) return ElMessage.warning('请至少选择一种有效的导出方式')
  clearResults()
  const sequence = processSequence
  const res = await request('excel_process', processPayload(), () => sequence === processSequence, [state.preview.file])
  if (!res) return
  Object.assign(state.process, { summary: res.summary, groups: res.groups || [], groupFiles: res.groupFiles || [], jsonPath: res.jsonPath || '', combinedPath: res.combinedPath || '', resultAssets: res.outputAssets || [] })
  ElMessage.success(res.msg || '完整数据处理完成')
}
const runMergeTables = async (previewOnly = false) => {
  if (!state.merge.tables.length) return ElMessage.warning('请先选择需要合并的分表')
  if (mergeIssue.value) return ElMessage.warning(mergeIssue.value)
  clearMerge()
  const sequence = mergeSequence
  const res = await request(
    previewOnly ? 'excel_merge_tables_preview' : 'excel_merge_tables',
    {
      tables: state.merge.tables.map((item) => tableOptions(item, state.merge.schemaMode === 'union')),
      schemaMode: state.merge.schemaMode,
      delimiter: '|',
      schemaText: '',
      ...readingRules(),
      ...deduplication(state.merge),
      ...sortOptions(state.merge),
      trimText: rules.trimText,
      outputDir: state.merge.outputDir,
      outputName: state.merge.outputName
    },
    () => sequence === mergeSequence,
    previewOnly ? null : state.merge.tables
  )
  if (res) {
    state.merge.resultSummary = res
    state.merge.result = res.output || ''
    state.merge.resultAssets = res.outputAssets || []
    if (!previewOnly) ElMessage.success(res.msg || '合并完成')
  }
}
</script>

<style scoped>
.excel-error {
  margin-bottom: 14px;
}
.comparison-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
  margin-top: 12px;
}
.cell-text {
  white-space: pre-wrap;
}
.scope-note,
.log-panel header p {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
.log-panel header {
  margin-bottom: 14px;
}
@media (max-width: 1100px) {
  .comparison-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
