<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDraft } from '../../../utils/workspace'
import { callApiRaw, selectInputFiles } from '@/utils/pyapi'
import { useExcelRequest } from '../useExcelRequest'
import { useSheetHeader } from '../useSheetHeader'
import ResultActions from '../../shared/ResultActions.vue'

const props = defineProps({ rules: { type: Object, required: true } })
const excelFilter = ['Excel 文件 (*.xlsx;*.xlsm;*.xltx;*.xltm)']
const form = useDraft('excel/parts/ProfilePanel/form', { file: null, sheet: '', columns: [], summary: null, profiles: [], outputDir: '', output: '', resultAssets: [], blankRatioThreshold: 0.1 })
const { loading, error, request, safely } = useExcelRequest()
const problemsOnly = ref(false)
const threshold = computed({
  get: () => Math.round(form.blankRatioThreshold * 10000) / 100,
  set: (percent) => {
    form.blankRatioThreshold = (percent ?? 10) / 100
  }
})
const rows = computed(() =>
  form.profiles
    .map((item) => {
      const blankWarning = item.blanks > 0 && item.blanks / form.summary.totalRows >= form.blankRatioThreshold
      const details = [item.errors && '错误 ' + item.errorCells.join('、'), item.blanks && '空值 ' + item.blankCells.join('、'), item.spaces && '首尾空白 ' + item.spaceCells.join('、'), item.distinctCount === 1 && item.duplicateRows > 0 && '有效值全部相同'].filter(Boolean)
      return {
        ...item,
        problem: blankWarning || item.errors > 0 || item.spaces > 0 || (item.distinctCount === 1 && item.duplicateRows > 0),
        blankWarning,
        blankText: (item.blankRatio * 100).toFixed(2) + '%',
        details: details.join(' · '),
        topText: item.topValues.map((entry) => entry.value + ' (' + entry.count + ')').join('、'),
        rangeText: Object.keys(item.numeric).length ? item.numeric.min + ' ~ ' + item.numeric.max + '，均值 ' + item.numeric.avg : ''
      }
    })
    .filter((item) => !problemsOnly.value || item.problem)
)
let version = 0
let pickSequence = 0
const invalidate = () => {
  version += 1
  Object.assign(form, { summary: null, profiles: [], output: '', resultAssets: [] })
  error.value = ''
}
const { sheet, ready, loadPreview } = useSheetHeader(() => ({ file: form.file, sheetName: form.sheet, headerRow: props.rules.headerRow }), invalidate)
const missing = computed(() => {
  if (!ready.value) return []
  const available = new Set(sheet.schema)
  return form.columns.filter((column) => !available.has(column))
})
const payload = () => ({
  filePath: form.file.path,
  sheetName: sheet.activeSheet,
  headerSignature: sheet.headerSignature,
  columns: [...form.columns],
  headerRow: props.rules.headerRow,
  formulaPolicy: props.rules.formulaPolicy
})
watch(() => [props.rules.formulaPolicy, ...form.columns], invalidate, { flush: 'sync' })
watch(
  () => [form.blankRatioThreshold, form.outputDir],
  () => {
    if (form.summary) version += 1
    form.output = ''
    form.resultAssets = []
  },
  { flush: 'sync' }
)
const selectFile = async () => {
  const sequence = ++pickSequence
  const picked = await safely(() => selectInputFiles('excel/profile', excelFilter))
  if (sequence !== pickSequence || !picked?.length) return
  form.file = { ...picked[0] }
  if (!form.outputDir) form.outputDir = picked[0].dir || ''
}
const clear = () => {
  pickSequence += 1
  form.file = null
}
const chooseOutput = async () => {
  const directory = await safely(() => callApiRaw('system_pySelectDirDialog', form.outputDir || ''))
  if (directory) form.outputDir = directory
}
const exportReport = async () => {
  if (!ready.value || missing.value.length) return ElMessage.warning('请先核对工作表和质检字段')
  const revision = ++version
  form.output = ''
  form.resultAssets = []
  const result = await request('excel_quality_report', { ...payload(), blankRatioThreshold: form.blankRatioThreshold, outputDir: form.outputDir }, () => revision === version, [form.file])
  if (result) {
    form.output = result.output || ''
    form.summary = result.summary
    form.profiles = result.profiles
    form.resultAssets = result.outputAssets || []
    ElMessage.success(result.msg || '报告已生成')
  }
}
const openOutput = () => form.output && safely(() => callApiRaw('system_pyOpenFile', form.output))
const run = async () => {
  if (!ready.value || missing.value.length) return ElMessage.warning('请先核对工作表和质检字段')
  const revision = ++version
  Object.assign(form, { summary: null, profiles: [], output: '', resultAssets: [] })
  const result = await request('excel_column_profile', payload(), () => revision === version, [form.file])
  if (result) {
    form.summary = result.summary || null
    form.profiles = result.profiles || []
    ElMessage.success(result.msg || '数据质检完成')
  }
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>Excel 数据质检</h4>
      <p>检查工作表的全部数据行。不同值按去除首尾空白后的文本统计，空值和 Excel 错误值单独列出。</p>
    </header>
    <div class="profile-input">
      <div><el-button @click="selectFile">选择 / 接收 Excel</el-button><el-button v-if="form.file" text type="danger" @click="clear">移除主文件</el-button></div>
      <p v-if="form.file" class="input-path">{{ form.file.path }}</p>
      <p>接收只替换主文件；确认工作表后手动开始质检。</p>
    </div>
    <el-alert v-if="sheet.error || error" :title="sheet.error || error" type="error" show-icon :closable="false" class="result-table" />
    <el-alert v-if="missing.length" type="warning" :title="'当前工作表缺少质检字段 ' + missing.join('、') + '，请调整选择后再质检。'" :closable="false" />
    <el-form :model="form" label-width="100px" class="form-block">
      <el-form-item v-if="form.sheet || sheet.sheets.length" label="工作表">
        <el-select :model-value="form.sheet" clearable filterable style="width: 240px" :placeholder="sheet.activeSheet ? '默认 · ' + sheet.activeSheet : '默认工作表'" @update:model-value="form.sheet = $event || ''">
          <el-option v-for="name in sheet.sheets" :key="name" :label="name" :value="name" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="ready || form.columns.length" label="质检字段">
        <el-select v-model="form.columns" multiple filterable clearable collapse-tags collapse-tags-tooltip :disabled="!ready" :max-collapse-tags="4" placeholder="默认检查全部字段">
          <el-option v-for="field in sheet.schema" :key="field" :label="field" :value="field" />
        </el-select>
      </el-form-item>
      <el-form-item><el-button type="primary" :disabled="!ready || !!missing.length" :loading="loading" @click="run">开始质检</el-button><el-button v-if="form.file" :loading="sheet.reading" @click="loadPreview">重新读取工作表</el-button></el-form-item>
    </el-form>
    <template v-if="form.summary">
      <el-alert :type="form.summary.errorCount ? 'warning' : 'info'" :closable="false" :title="form.summary.sheet + ' · ' + form.summary.totalRows + ' 行，' + form.summary.columns + ' 列 · 空值 ' + form.summary.blankCount + ' 个，错误 ' + form.summary.errorCount + ' 个，首尾空白 ' + form.summary.spaceCount + ' 个'" />
      <div class="report-row">
        <span>空值警告阈值</span>
        <el-input-number v-model="threshold" :min="0" :max="100" :precision="2" :step="5" size="small" aria-label="空值警告阈值百分比" />
        <span>%</span>
        <el-checkbox v-model="problemsOnly">仅看有问题的字段</el-checkbox>
      </div>
    </template>
    <el-table v-if="form.summary" :data="rows" border size="small" max-height="340" class="result-table" empty-text="当前条件下无问题字段">
      <el-table-column prop="field" label="字段" min-width="130" fixed />
      <el-table-column label="空值 / 空值率" min-width="125">
        <template #default="{ row }"
          ><span :class="{ warning: row.blankWarning }">{{ row.blanks }} / {{ row.blankText }}</span></template
        >
      </el-table-column>
      <el-table-column label="错误" width="75">
        <template #default="{ row }"
          ><span :class="{ warning: row.errors }">{{ row.errors }}</span></template
        >
      </el-table-column>
      <el-table-column prop="details" label="问题位置（每类前 5 处）" min-width="210" show-overflow-tooltip />
      <el-table-column prop="distinctCount" label="不同值" width="90" />
      <el-table-column prop="singleCount" label="仅出现一次" width="110" />
      <el-table-column prop="duplicateRows" label="多余重复行" width="110" />
      <el-table-column label="推断类型" width="90">
        <template #default="{ row }">{{ row.type === 'number' ? '数值' : '文本' }}</template>
      </el-table-column>
      <el-table-column prop="rangeText" label="数值范围" min-width="180" show-overflow-tooltip />
      <el-table-column prop="topText" label="高频值" min-width="220" show-overflow-tooltip />
    </el-table>
    <div v-if="form.summary" class="report-row">
      <el-input v-model="form.outputDir" placeholder="报告输出目录"
        ><template #append><el-button @click="chooseOutput">选择</el-button></template></el-input
      >
      <el-button :loading="loading" @click="exportReport">导出质量报告</el-button><el-button v-if="form.output" type="primary" plain @click="openOutput">打开报告</el-button>
      <ResultActions :assets="form.resultAssets" />
    </div>
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.result-table {
  margin-top: 16px;
}
.report-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 14px;
}
.warning {
  color: var(--el-color-danger);
  font-weight: 600;
}
.report-row > .el-input {
  flex: 1 1 240px;
}
.profile-input p {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
.profile-input .input-path {
  color: var(--ppx-text-primary);
  overflow-wrap: anywhere;
}
</style>
