<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDraft } from '../../../utils/workspace'
import ResultTable from '@/components/shared/ResultTable.vue'
import ResultActions from '@/components/shared/ResultActions.vue'
import { callApiRaw, selectInputFiles } from '@/utils/pyapi'
import { useExcelRequest } from '../useExcelRequest'
import { useSheetHeader } from '../useSheetHeader'

const props = defineProps({ rules: { type: Object, required: true } })
const excelFilter = ['Excel 文件 (*.xlsx;*.xlsm;*.xltx;*.xltm)']
const form = useDraft('excel/parts/SplitPanel/form', { file: null, sheet: '', column: '', minRows: 1, limit: 0, emptyLabel: '未分类', splitTarget: 'workbooks', outputDir: '', result: null })
const { loading, error, request, safely } = useExcelRequest()
const page = ref(1)
const resultRows = computed(() => {
  const result = form.result
  if (!result) return []
  const start = (page.value - 1) * 50
  return result.groups.slice(start, start + 50).map((item, index) => ({ ...item, file: result.dryRun || form.splitTarget === 'sheets' ? item.name : result.files[index + start] }))
})
let version = 0
let pickSequence = 0
const invalidate = () => {
  version += 1
  form.result = null
  error.value = ''
}
const { sheet, ready, loadPreview } = useSheetHeader(() => ({ file: form.file, sheetName: form.sheet, headerRow: props.rules.headerRow }), invalidate)
const missing = computed(() => ready.value && !!form.column && !sheet.schema.includes(form.column))
const canSplit = computed(() => ready.value && !!form.column && !missing.value)
watch(() => [props.rules.formulaPolicy, form.column, form.minRows, form.limit, form.emptyLabel, form.splitTarget, form.outputDir], invalidate, { flush: 'sync' })
const selectFile = async () => {
  const sequence = ++pickSequence
  const picked = await safely(() => selectInputFiles('excel/split', excelFilter))
  if (sequence === pickSequence && picked?.length) form.file = { ...picked[0] }
}
const selectDir = async () => {
  const dir = await safely(() => callApiRaw('system_pySelectDirDialog', form.outputDir))
  if (dir) form.outputDir = dir
}
const clear = () => {
  pickSequence += 1
  form.file = null
}
const run = async (previewOnly) => {
  if (!canSplit.value) return ElMessage.warning('请选择 Excel 文件和有效的拆分列')
  const revision = ++version
  form.result = null
  page.value = 1
  const payload = {
    filePath: form.file.path,
    sheetName: sheet.activeSheet,
    headerSignature: sheet.headerSignature,
    headerRow: props.rules.headerRow,
    formulaPolicy: props.rules.formulaPolicy,
    column: form.column,
    minRows: form.minRows,
    limit: form.limit,
    emptyLabel: form.emptyLabel,
    splitTarget: form.splitTarget,
    outputDir: form.outputDir
  }
  const result = await request(previewOnly ? 'excel_split_by_column_preview' : 'excel_split_by_column', payload, () => revision === version, previewOnly ? null : [form.file])
  if (result) {
    form.result = result
    if (!previewOnly) ElMessage.success(result.msg || '拆分完成')
  }
}
const openOutput = () => form.result?.outputDir && safely(() => callApiRaw('system_pyOpenFile', form.result.outputDir))
</script>

<template>
  <section class="panel">
    <header>
      <h4>按列拆分工作簿</h4>
      <p>按列值分组，按行数从多到少导出。可以生成多个文件，也可以将各组写入同一工作簿。</p>
    </header>
    <div class="split-input"><el-button @click="selectFile">选择 / 接收 Excel</el-button><el-button v-if="form.file" text type="danger" @click="clear">移除主文件</el-button></div>
    <p v-if="form.file" class="input-path">{{ form.file.path }}</p>
    <el-alert v-if="sheet.error || error" :title="sheet.error || error" type="error" show-icon :closable="false" />
    <el-alert v-if="missing" type="warning" :title="'当前表头没有拆分列“' + form.column + '”，请重新选择。'" :closable="false" />
    <el-form :model="form" label-width="110px" class="form-block">
      <el-form-item v-if="form.sheet || sheet.sheets.length" label="工作表">
        <el-select :model-value="form.sheet" clearable filterable style="width: 240px" :placeholder="sheet.activeSheet ? '默认 · ' + sheet.activeSheet : '默认工作表'" @update:model-value="form.sheet = $event || ''">
          <el-option v-for="name in sheet.sheets" :key="name" :label="name" :value="name" />
        </el-select>
      </el-form-item>
      <el-form-item label="拆分列"
        ><el-select v-model="form.column" filterable :disabled="!ready" placeholder="选择用于分组的列" style="width: 240px"><el-option v-for="field in sheet.schema" :key="field" :label="field" :value="field" /></el-select
      ></el-form-item>
      <el-form-item label="拆分到">
        <el-radio-group v-model="form.splitTarget">
          <el-radio-button value="workbooks">多个工作簿</el-radio-button>
          <el-radio-button value="sheets">同一工作簿的多个工作表</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="最少行数"><el-input-number :model-value="form.minRows" :min="1" :precision="0" @update:model-value="form.minRows = $event || 1" /></el-form-item>
      <el-form-item label="最多分组"><el-input-number :model-value="form.limit" :min="0" :precision="0" @update:model-value="form.limit = $event ?? 0" /><span class="hint">0 表示不限</span></el-form-item>
      <el-form-item label="空值分组"><el-input v-model="form.emptyLabel" style="width: 240px" /></el-form-item>
      <el-form-item label="输出目录"
        ><div class="field-row"><el-input v-model="form.outputDir" readonly placeholder="自动创建" /><el-button @click="selectDir">选择</el-button></div></el-form-item
      >
      <el-form-item>
        <el-button :disabled="!canSplit" :loading="loading" @click="run(true)">预览拆分</el-button>
        <el-button type="primary" :disabled="!canSplit" :loading="loading" @click="run(false)">开始拆分</el-button>
        <el-button v-if="form.file" :loading="sheet.reading" @click="loadPreview">重新读取工作表</el-button>
      </el-form-item>
    </el-form>
    <template v-if="form.result?.summary">
      <p>共 {{ form.result.summary.sourceRows }} 行，{{ form.result.summary.groupCount }} 组。{{ form.result.dryRun ? '预计' : '已' }}导出 {{ form.result.summary.outputGroups }} 组、{{ form.result.summary.outputRows }} 行，共 {{ form.result.summary.outputFiles }} 份工作簿。</p>
      <p v-if="form.result.dryRun" class="hint">预览未写入文件。最多显示前 100 组，实际文件名会避让同名文件。</p>
      <el-collapse v-if="form.result.summary.skippedGroups">
        <el-collapse-item :title="'跳过 ' + form.result.summary.skippedGroups + ' 组，共 ' + form.result.summary.skippedRows + ' 行（最多显示 100 组）'">
          <el-table :data="form.result.skipped" size="small" max-height="240">
            <el-table-column prop="label" label="分组" show-overflow-tooltip />
            <el-table-column prop="rows" label="行数" width="90" />
            <el-table-column prop="reason" label="跳过原因" />
          </el-table>
        </el-collapse-item>
      </el-collapse>
      <ResultTable
        :title="form.result.dryRun ? '拆分预览' : '拆分结果'"
        :items="resultRows"
        :columns="[
          { prop: 'label', label: '分组' },
          { prop: 'rows', label: '行数', width: 90 },
          { prop: 'file', label: form.splitTarget === 'sheets' ? '工作表' : form.result.dryRun ? '预计文件名' : '文件' }
        ]"
      >
        <template #actions>
          <el-button v-if="form.result.outputDir" text type="primary" @click="openOutput">打开目录</el-button>
          <ResultActions :assets="form.result.outputAssets || []" />
        </template>
      </ResultTable>
      <el-pagination v-if="form.result.groups.length > 50" v-model:current-page="page" :page-size="50" :total="form.result.groups.length" layout="prev, pager, next, total" />
    </template>
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.hint {
  margin-left: 8px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.input-path {
  overflow-wrap: anywhere;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ppx-text-primary);
}
.split-input {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0;
}
</style>
