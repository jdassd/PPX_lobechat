<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useDraft } from '@/utils/workspace'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import OcrDestination from './OcrDestination.vue'
import OcrGrid from './OcrGrid.vue'
import OcrSettings from './OcrSettings.vue'
import { useOcrSession } from './useOcrSession'

const form = useDraft('document/DocumentTool/tableForm', {
  file: null,
  outputDir: '',
  outputName: '',
  outputFormat: 'xlsx',
  pageSpec: '',
  dpi: 220,
  columnTolerance: 0,
  autoRotate: false,
  rotation: 0,
  confidenceThreshold: 0.8,
  firstRowHeader: false,
  safeCsv: true
})
const grid = ref(null)
const { filePath, busy, error, recognition, exported, dirty, edited, chooseDirectory, allowDiscard, remove, discardEdits, run, sourceOptions } = useOcrSession(form)
const selectFile = async () => {
  if (!(await allowDiscard())) return
  try {
    const files = await selectInputFiles('document/table', ['图片或 PDF (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff;*.pdf)'])
    if (files?.length) form.file = { ...files[0] }
  } catch (cause) {
    ElMessage.error(cause.message || '选择文件失败')
  }
}
const perform = (action) =>
  run(action, () => {
    const options = {
      ...sourceOptions(),
      outputFormat: form.outputFormat,
      outputDir: form.outputDir,
      outputName: form.outputName,
      columnTolerance: form.columnTolerance,
      firstRowHeader: form.firstRowHeader,
      safeCsv: form.safeCsv,
      saveFile: action === 'export'
    }
    if (action === 'export') {
      if (!grid.value) throw new Error('校对表格尚未载入')
      options.tables = grid.value.reviewedTables()
      options.sourceVersion = recognition.value.sourceVersion
    } else options.dryRun = true
    return callTaskApi('ocr_table', options, [form.file])
  })
</script>

<template>
  <section class="panel table-panel">
    <header>
      <h4>图片与 PDF 表格识别</h4>
      <p>根据文字位置重建规则表格，逐页对照原图修改单元格后导出。复杂表头和合并单元格需人工整理。</p>
    </header>
    <OcrSettings :form="form" route="document/table" :file-path="filePath" :busy="!!busy" :dirty="dirty" @select="selectFile" @remove="remove" @discard="discardEdits" />
    <el-button :type="recognition ? 'default' : 'primary'" :disabled="!filePath || !!busy" :loading="busy === 'preview'" @click="perform('preview')">{{ recognition ? '重新识别' : '识别并检查表格' }}</el-button>
    <el-alert v-if="error" class="error" type="error" :title="error" :closable="false" show-icon />
    <OcrGrid v-if="recognition" :key="recognition.reviewKey" ref="grid" :result="recognition" :file-path="filePath" :threshold="form.confidenceThreshold" :busy="!!busy" @edit="edited" />
    <OcrDestination :form="form" :busy="!!busy" :output="exported" @choose="chooseDirectory">
      <el-form-item label="导出格式">
        <el-select v-model="form.outputFormat">
          <el-option value="xlsx" label="Excel（每页一张表）" />
          <el-option value="csv" label="CSV（每个非空页一份）" />
          <el-option value="json" label="JSON" />
          <el-option value="all" label="全部格式" />
        </el-select>
        <p v-if="['xlsx', 'all'].includes(form.outputFormat)" class="format-note">Excel 会保留文本编号的前导零，并用浅黄色标出待核对的单元格。</p>
        <p v-if="['json', 'all'].includes(form.outputFormat)" class="format-note">JSON 包含待核对的文字及其在校对后表格中的行列位置。</p>
        <p v-if="['csv', 'all'].includes(form.outputFormat)" class="format-note">CSV 不含核对标记。用 Excel 直接打开可能丢失前导零或转换日期，可将编号列按文本导入。</p>
      </el-form-item>
      <template #actions>
        <el-checkbox v-if="['xlsx', 'all'].includes(form.outputFormat)" v-model="form.firstRowHeader" :disabled="!!busy">Excel 首行作为表头，冻结并启用筛选</el-checkbox>
        <el-checkbox v-if="['csv', 'all'].includes(form.outputFormat)" v-model="form.safeCsv" :disabled="!!busy">为 CSV 中的公式样式文本添加单引号</el-checkbox>
        <el-button type="primary" :loading="busy === 'export'" :disabled="!recognition || !!busy" @click="perform('export')">导出当前表格</el-button>
      </template>
    </OcrDestination>
  </section>
</template>

<style scoped>
.format-note {
  margin: 5px 0 0;
}
.table-panel p {
  color: var(--ppx-text-muted);
  font-size: 13px;
  line-height: 1.65;
}
.error {
  margin-top: 14px;
}
</style>
