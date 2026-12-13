<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import { extractionPages, usePdfOperation } from './usePdfOperation'
import PdfSource from './PdfSource.vue'
import PdfDestination from './PdfDestination.vue'
import PdfPageChoice from './PdfPageChoice.vue'
import PdfResults from './PdfResults.vue'

const form = useDraft('pdf/parts/ExtractTextPanel/form', {
  file: null,
  password: '',
  mode: 'plain',
  pageMode: 'legacy',
  startPage: 1,
  endPage: 1,
  pageSpec: '',
  outputDir: '',
  saveFile: false
})
const extension = computed(() => ({ markdown: 'md', html: 'html' })[form.mode] || 'txt')
const { shared, result, error, applyPages, run, previewText } = usePdfOperation(() => ({
  method: 'pdf_extract_text',
  inputAssets: [form.file],
  options: {
    filePath: form.file?.path,
    password: form.password,
    ...extractionPages(form),
    textMode: form.mode,
    saveFile: form.saveFile,
    outputDir: form.saveFile ? form.outputDir : ''
  }
}))
</script>

<template>
  <section class="panel">
    <header>
      <h4>导出 PDF 文本内容</h4>
      <p>从已有文字层提取内容。纯图片页面请先使用扫描件 OCR。</p>
    </header>
    <el-form :model="form" label-width="110px">
      <PdfSource :form="form" route="pdf/text" />
      <PdfPageChoice :form="form" :disabled="shared.loading" @apply="applyPages(form, $event)" />
      <el-form-item label="文本格式">
        <el-radio-group v-model="form.mode">
          <el-radio-button label="plain">纯文本</el-radio-button>
          <el-radio-button label="blocks">按文本块</el-radio-button>
          <el-radio-button label="markdown">Markdown</el-radio-button>
          <el-radio-button label="html">HTML</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="保存文件">
        <el-checkbox v-model="form.saveFile">导出完整 .{{ extension }} 文件</el-checkbox>
        <span v-if="!form.saveFile" class="pdf-note">仅预览前 12,000 个字符</span>
      </el-form-item>
      <PdfDestination v-if="form.saveFile" :form="form" directory-hint="留空在原位置新建文本目录" />
      <el-form-item>
        <el-button v-if="form.saveFile" :disabled="!form.file || shared.loading" @click="previewText">仅预览文本</el-button>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.file" @click="run">{{ form.saveFile ? '提取并保存' : '预览文本' }}</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <PdfResults :result="result">
      <template v-if="result?.preview">
        <p v-if="result.previewTruncated" class="pdf-note">{{ result.output ? '仅展示前 12,000 个字符，完整内容已写入文件。' : '预览仅展示前 12,000 个字符，导出时会保存全文。' }}</p>
        <el-input :model-value="result.preview" type="textarea" aria-label="文本预览" :rows="8" readonly />
      </template>
    </PdfResults>
  </section>
</template>
