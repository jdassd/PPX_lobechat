<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw, selectInputFiles } from '@/utils/pyapi'
import { incomingRouteId, useDraft } from '@/utils/workspace'
import { useExcelRequest } from '../useExcelRequest'
import { useSheetHeader } from '../useSheetHeader'
import { comparisonColumns } from '../columnRules'
import ComparisonResults from './ComparisonResults.vue'

const emit = defineEmits(['log'])
const form = useDraft('excel/parts/ComparePanel/form', {
  filePath: '',
  sheetName: '',
  headerRow: 1,
  compareFilePath: '',
  compareSheetName: '',
  compareHeaderRow: 1,
  input: { base: null, other: null },
  keyColumns: [],
  compareColumns: [],
  fieldMapping: {},
  trimText: true,
  ignoreCase: false,
  numberTolerance: 0,
  formulaPolicy: 'preserve',
  outputDir: '',
  outputName: ''
})
const sides = [
  { id: 'base', label: '主表', path: 'filePath', sheet: 'sheetName', header: 'headerRow' },
  { id: 'other', label: '对照表', path: 'compareFilePath', sheet: 'compareSheetName', header: 'compareHeaderRow' }
]
const result = ref(null)
const action = ref('')
const mappingPage = ref(1)
const mappingSearch = ref('')
const { loading, error, request, safely } = useExcelRequest()
const confirmKeysOnly = ref(false)
let revision = 0
let pickerId = 0
const invalidate = () => {
  revision += 1
  result.value = null
  error.value = ''
}
const headers = {}
const state = {}
for (const side of sides) {
  headers[side.id] = useSheetHeader(
    () => ({ file: form.input[side.id], filePath: form[side.path], sheetName: form[side.sheet], headerRow: form[side.header] }),
    () => {
      confirmKeysOnly.value = false
      invalidate()
    }
  )
  state[side.id] = headers[side.id].sheet
}
const ready = computed(() => sides.every(({ id }) => headers[id].ready.value))
const columns = computed(() => comparisonColumns(state.base.schema, state.other.schema, form))
const suggestedKey = computed(() => columns.value.available.find(({ column }) => !form.compareColumns.includes(column)))
const keysOnly = computed(() => ready.value && form.keyColumns.length > 0 && !columns.value.problems.length && !columns.value.fields.length)
const filtered = computed(() => {
  const search = mappingSearch.value.trim().toLowerCase()
  return columns.value.pairs.filter((row) => !search || row.column.toLowerCase().includes(search) || row.target.toLowerCase().includes(search))
})
const mappingRows = computed(() => filtered.value.slice((mappingPage.value - 1) * 12, mappingPage.value * 12))
const labelFor = (row) => (row.column === row.target ? row.column : row.column + ' → ' + row.target)
const enabled = computed(() => ready.value && form.keyColumns.length > 0 && !columns.value.problems.length && (!keysOnly.value || confirmKeysOnly.value) && !loading.value)
watch(form, invalidate, { deep: true, flush: 'sync' })
watch(
  [() => form.keyColumns, () => form.compareColumns, () => form.fieldMapping],
  () => {
    confirmKeysOnly.value = false
  },
  { deep: true, flush: 'sync' }
)
watch(confirmKeysOnly, invalidate, { flush: 'sync' })
watch(mappingSearch, () => {
  mappingPage.value = 1
})
watch(filtered, (rows) => {
  mappingPage.value = Math.min(mappingPage.value, Math.max(1, Math.ceil(rows.length / 12)))
})

const resetPairs = () => {
  form.fieldMapping = {}
  mappingPage.value = 1
  mappingSearch.value = ''
}
const removeInvalidPairs = () => {
  const invalid = columns.value.invalid
  form.fieldMapping = Object.fromEntries(Object.entries(form.fieldMapping).filter(([name]) => !invalid.has(name)))
}
const assign = (column, target) => {
  form.fieldMapping = { ...form.fieldMapping, [column]: target || '' }
}
const selectExcel = async (side) => {
  const sequence = ++pickerId
  const filter = ['Excel 文件 (*.xlsx;*.xlsm;*.xltx;*.xltm)']
  const files = await safely(() => (side.id === 'base' ? selectInputFiles('excel/compare', filter) : callApiRaw('system_pyCreateFileDialog', filter, '', false)))
  if (sequence !== pickerId || !files?.length) return
  const targets = side.id === 'base' && files.length > 1 ? sides : [side]
  if (files.length > targets.length) return ElMessage.warning('最多选择 ' + targets.length + ' 份工作簿，原有选择已保留')
  targets.forEach((target, index) => {
    form.input[target.id] = files[index]
    form[target.path] = files[index].path
  })
}

const selectDir = async () => {
  const dir = await safely(() => callApiRaw('system_pySelectDirDialog', form.outputDir))
  if (dir) form.outputDir = dir
}
const run = async (previewOnly) => {
  if (!enabled.value) return
  const current = ++revision
  action.value = previewOnly ? 'preview' : 'export'
  result.value = null
  const payload = {
    filePath: form.filePath,
    sheetName: state.base.activeSheet,
    headerRow: form.headerRow,
    headerSignature: state.base.headerSignature,
    compareFilePath: form.compareFilePath,
    compareSheetName: state.other.activeSheet,
    compareHeaderRow: form.compareHeaderRow,
    compareHeaderSignature: state.other.headerSignature,
    keyColumns: [...form.keyColumns],
    compareColumns: form.compareColumns.length ? [...form.compareColumns] : columns.value.fields.map((row) => row.column),
    fieldMapping: { ...form.fieldMapping },
    trimText: form.trimText,
    ignoreCase: form.ignoreCase,
    numberTolerance: form.numberTolerance ?? 0,
    formulaPolicy: form.formulaPolicy,
    outputDir: form.outputDir,
    outputName: form.outputName
  }
  const assets = sides.map((side) => form.input[side.id]).filter((item, index) => item?.path === form[sides[index].path])
  const data = await request(previewOnly ? 'excel_compare_preview' : 'excel_compare', payload, () => revision === current, previewOnly ? null : assets)
  action.value = ''
  if (!data) return
  result.value = data
  if (!previewOnly) {
    emit('log', data.summary.unresolvedRows ? 'warning' : 'success', data.msg, data.output)
    if (data.summary.unresolvedRows) ElMessage.warning(data.msg)
    else ElMessage.success(data.msg)
  }
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>Excel 两表核对</h4>
      <p>可一次选择两份文件。按同名列自动对应，手工对应优先。选择用于定位每条记录的主键后再核对。</p>
    </header>
    <div class="sources">
      <section v-for="side in sides" :key="side.id" class="source">
        <div class="field-row">
          <strong>{{ side.label }}</strong>
          <el-button size="small" @click="selectExcel(side)">{{ side.id === 'base' && incomingRouteId === 'excel/compare' ? '接收上一步结果' : '选择' + side.label }}</el-button>
          <el-button v-if="form[side.path]" size="small" text :loading="state[side.id].reading" @click="headers[side.id].loadPreview()">读取表头</el-button>
        </div>
        <p class="input-path" :title="form[side.path]">{{ form[side.path] || '尚未选择文件' }}</p>
        <div class="sheet-row">
          <el-select :model-value="form[side.sheet]" :aria-label="side.label + '工作表'" :placeholder="state[side.id].activeSheet ? '默认 · ' + state[side.id].activeSheet : '默认工作表'" clearable filterable :disabled="!form[side.path] && !form[side.sheet]" @update:model-value="form[side.sheet] = $event || ''">
            <el-option v-for="name in state[side.id].sheets" :key="name" :label="name" :value="name" />
          </el-select>
          <span>表头行</span>
          <el-input-number :model-value="form[side.header]" :aria-label="side.label + '表头行'" :min="1" :max="1048576" :precision="0" controls-position="right" @update:model-value="form[side.header] = $event || 1" />
        </div>
        <el-alert v-if="state[side.id].error" type="error" :title="state[side.id].error" :closable="false" />
      </section>
    </div>

    <el-collapse v-if="ready" class="pairs">
      <el-collapse-item name="mapping">
        <template #title>
          <strong>字段对应</strong>
          <span class="note">已对应 {{ columns.available.length }} 列，主表 {{ columns.pairs.length - columns.available.length }} 列、对照表 {{ columns.unmatchedRight.length }} 列未对应</span>
        </template>
        <div class="field-row">
          <el-input v-model="mappingSearch" placeholder="搜索字段名" clearable />
          <el-button @click="resetPairs">恢复同名对应</el-button>
        </div>
        <el-table :data="mappingRows" size="small" max-height="300">
          <el-table-column prop="column" label="主表字段" min-width="125" show-overflow-tooltip />
          <el-table-column label="对照表字段" min-width="180">
            <template #default="{ row }">
              <el-select :model-value="row.target" :aria-label="row.column + ' 对应的字段'" clearable filterable placeholder="暂不对应" @update:model-value="assign(row.column, $event)">
                <el-option v-for="column in state.other.schema" :key="column" :value="column" :label="column" :disabled="columns.targets.has(column) && column !== row.target" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag v-if="row.issue" type="warning" size="small">需修正</el-tag>
              <span v-else>{{ !row.target ? '未对应' : row.explicit ? '手动' : '同名' }}</span>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination v-if="filtered.length > 12" v-model:current-page="mappingPage" :page-size="12" :total="filtered.length" layout="prev, pager, next, total" />
        <p class="note">每列只能对应一次。手动指定的列优先，未对应的列不参与核对。</p>
      </el-collapse-item>
    </el-collapse>
    <el-alert v-if="ready && columns.problems.length" type="warning" title="当前字段与表头不匹配，请修正后再核对" :closable="false">
      <div class="issues">
        <div v-for="item in columns.problems" :key="item">{{ item }}</div>
      </div>
      <el-button v-if="columns.invalid.size" size="small" @click="removeInvalidPairs">移除 {{ columns.invalid.size }} 条失效对应</el-button>
    </el-alert>
    <el-alert v-else-if="ready && !columns.available.length" type="warning" title="没有可用的对应字段，请展开“字段对应”选择主键对应的列。" :closable="false" />
    <p v-else-if="!ready && (form.keyColumns.length || form.compareColumns.length || Object.keys(form.fieldMapping).length)" class="note">已保留当前主键、比对字段和手工对应。两张表的表头读取完成后会检查是否匹配。</p>
    <el-form :model="form" label-width="100px" class="form-block">
      <el-form-item label="主键字段">
        <el-select v-model="form.keyColumns" multiple filterable clearable :disabled="!ready" placeholder="如工号、订单号，可选多列">
          <el-option v-for="row in columns.available" :key="row.column" :label="labelFor(row)" :value="row.column" />
        </el-select>
        <el-button v-if="ready && !form.keyColumns.length && suggestedKey" text type="primary" @click="form.keyColumns = [suggestedKey.column]">用“{{ suggestedKey.column }}”作主键</el-button>
      </el-form-item>
      <el-form-item label="比对字段">
        <el-select v-model="form.compareColumns" multiple filterable clearable :disabled="!ready || (!columns.fields.length && !form.compareColumns.length)" :placeholder="keysOnly ? '当前没有可比对的非主键列' : '留空比对全部已对应的非主键列'">
          <el-option v-for="row in columns.fields" :key="row.column" :label="labelFor(row)" :value="row.column" />
        </el-select>
        <el-checkbox v-if="keysOnly" v-model="confirmKeysOnly" class="keys-only">仅检查主键是否存在，跳过其他字段差异</el-checkbox>
        <span v-else-if="ready && form.keyColumns.length && !columns.problems.length" class="note">将比对 {{ form.compareColumns.length || columns.fields.length }} 列。主键不完整、出错或重复的记录会单独列出。</span>
      </el-form-item>
      <el-form-item label="文字处理">
        <el-checkbox v-model="form.trimText">忽略首尾空格</el-checkbox>
        <el-checkbox v-model="form.ignoreCase">忽略大小写</el-checkbox>
      </el-form-item>
      <el-form-item label="公式比对">
        <el-radio-group v-model="form.formulaPolicy">
          <el-radio-button value="preserve">公式文本</el-radio-button>
          <el-radio-button value="values">已保存的缓存值</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="数值容差">
        <el-input-number :model-value="form.numberTolerance" :min="0" :step="0.01" controls-position="right" @update:model-value="form.numberTolerance = $event ?? 0" />
        <span class="note">非主键的数值差不超过此值即视为一致。0 表示精确比对。核对使用原值，数字 1 即使显示为 001，也与文本“001”不同。</span>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="默认在主表旁建立核对目录" readonly />
          <el-button @click="selectDir">选择目录</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item label="报告名称">
        <el-input v-model="form.outputName" placeholder="默认使用两份工作簿名称" clearable />
      </el-form-item>
      <el-form-item>
        <el-button :disabled="!enabled" :loading="action === 'preview'" @click="run(true)">预览核对结果</el-button>
        <el-button type="primary" :disabled="!enabled" :loading="action === 'export'" @click="run(false)">开始核对并导出报告</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <ComparisonResults v-if="result?.summary" :result="result" />
  </section>
</template>

<style scoped>
.sources {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 310px), 1fr));
}
.source {
  padding: 12px;
  min-width: 0;
  border-radius: var(--ppx-radius-md);
  border: 1px solid var(--ppx-glass-border);
}
.input-path {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ppx-text-secondary);
  font-size: 12px;
  margin: 8px 0;
}
.sheet-row {
  display: grid;
  gap: 8px;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) auto 104px;
  font-size: 12px;
}
.sheet-row .el-input-number {
  width: 100%;
}
.form-block,
.pairs {
  margin-top: 16px;
}
.note {
  margin: 0 0 0 10px;
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
.pairs .field-row {
  margin-bottom: 8px;
}
.issues {
  max-height: 140px;
  overflow: auto;
  overflow-wrap: anywhere;
  margin: 4px 0;
}
.keys-only {
  color: var(--el-color-warning-dark-2);
  white-space: normal;
  height: auto;
  min-height: 32px;
}
</style>
