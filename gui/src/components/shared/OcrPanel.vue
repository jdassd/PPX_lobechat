<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useDraft } from '@/utils/workspace'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import OcrSettings from '@/components/document/OcrSettings.vue'
import OcrTextReview from '@/components/document/OcrTextReview.vue'
import OcrDestination from '@/components/document/OcrDestination.vue'
import { useOcrSession } from '@/components/document/useOcrSession'

const props = defineProps({
  sourceType: { type: String, required: true, validator: (value) => ['image', 'pdf'].includes(value) }
})
const isPdf = props.sourceType === 'pdf'
const route = isPdf ? 'pdf/ocr' : 'image/ocr'
const form = useDraft(route + '/form', {
  file: null,
  outputDir: '',
  outputName: '',
  pageSpec: '',
  dpi: 220,
  outputMode: isPdf ? 'both' : 'text',
  reuseTextLayer: true,
  autoRotate: false,
  rotation: 0,
  confidenceThreshold: 0.8
})
const reviewer = ref(null)
const { filePath, busy, error, recognition, exported, dirty, edited, chooseDirectory, allowDiscard, remove, discardEdits, run, sourceOptions } = useOcrSession(form)
const selectFile = async () => {
  if (!(await allowDiscard())) return
  try {
    const files = isPdf ? await selectInputFiles('pdf/ocr', ['PDF 文件 (*.pdf)']) : await selectInputFiles('image/ocr', ['图片 (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff)'])
    if (files?.length) form.file = { ...files[0] }
  } catch (cause) {
    ElMessage.error(cause.message || '选择文件失败')
  }
}
const perform = (action) =>
  run(action, () => {
    const preview = action === 'preview'
    const options = {
      ...sourceOptions(),
      outputDir: form.outputDir,
      outputName: form.outputName,
      ...(isPdf ? { outputMode: form.outputMode, reuseTextLayer: form.reuseTextLayer } : {}),
      ...(preview ? { dryRun: true } : {}),
      saveFile: !preview
    }
    if (action === 'export') {
      if (!reviewer.value) throw new Error('校对视图尚未载入')
      options.sourceVersion = recognition.value.sourceVersion
      options.reviewedPages = reviewer.value.reviewedPages()
    }
    return callTaskApi(isPdf ? 'ocr_pdf' : 'ocr_image', options, [form.file])
  })
</script>

<template>
  <section class="panel ocr-panel">
    <header>
      <h4>{{ isPdf ? '扫描 PDF 文字识别' : '图片文字识别' }}</h4>
      <p>{{ isPdf ? '提取选中页面的文字。可搜索 PDF 会保留原文件的所有页面，只对所选扫描页添加不可见文字层。' : '识别图片中的文字，可按行核对并导出 UTF-8 文本。' }}</p>
    </header>
    <OcrSettings :form="form" :route="route" :file-path="filePath" :busy="!!busy" :dirty="dirty" @select="selectFile" @remove="remove" @discard="discardEdits" />
    <el-alert v-if="error" :title="error" show-icon type="error" :closable="false" />
    <OcrTextReview v-if="recognition" :key="recognition.reviewKey" ref="reviewer" :result="recognition" :file-path="filePath" :threshold="form.confidenceThreshold" :busy="!!busy" @edit="edited" />
    <OcrDestination :form="form" :busy="!!busy" :output="exported" @choose="chooseDirectory">
      <el-form-item v-if="isPdf" label="导出内容">
        <el-select v-model="form.outputMode">
          <el-option value="both" label="文本和可搜索 PDF" />
          <el-option value="searchable_pdf" label="仅可搜索 PDF" />
          <el-option value="text" label="仅文本" />
        </el-select>
      </el-form-item>
      <template #actions>
        <el-button :loading="busy === 'preview'" :disabled="!filePath || !!busy" @click="perform('preview')">{{ recognition ? '重新识别' : '先识别并校对' }}</el-button>
        <el-button v-if="recognition" type="primary" :loading="busy === 'export'" :disabled="!!busy || !recognition.lineCount" @click="perform('export')">导出当前校对结果</el-button>
        <el-button v-else type="primary" :loading="busy === 'direct'" :disabled="!filePath || !!busy" @click="perform('direct')">识别并直接导出</el-button>
      </template>
    </OcrDestination>
  </section>
</template>

<style scoped>
.ocr-panel header p {
  color: var(--ppx-text-muted);
  font-size: 13px;
  line-height: 1.65;
}
.ocr-panel > .el-alert {
  margin-bottom: 10px;
}
</style>
