<script setup>
import { inject } from 'vue'
import { useDraft, mergeFileQueue } from '@/utils/workspace'
import FileSelector from '../../shared/FileSelector.vue'
import PdfPagePicker from '../../shared/PdfPagePicker.vue'
import { usePdfOperation } from './usePdfOperation'
import PdfDestination from './PdfDestination.vue'
import PdfPlan from './PdfPlan.vue'
import PdfResults from './PdfResults.vue'

const { pickPdf } = inject('pdfApi')
const form = useDraft('pdf/parts/MergePanel/form', {
  files: [],
  outputDir: '',
  outputName: '合并结果.pdf',
  addBookmarks: false
})

const selectPdf = async () => {
  const picked = await pickPdf('pdf/merge')
  if (picked.length) form.files = mergeFileQueue(form.files, picked)
}
const { shared, checking, error, plan, result, inspect, run } = usePdfOperation(() => ({
  method: 'pdf_merge',
  inputAssets: form.files,
  options: {
    files: form.files.map(({ path, pageSpec, password, sourceSignature }) => ({ path, pageSpec: pageSpec || '', password: password || '', sourceSignature })),
    outputDir: form.outputDir,
    outputName: form.outputName,
    addBookmarks: form.addBookmarks
  }
}))
</script>

<template>
  <section class="panel">
    <header>
      <h4>将多个 PDF 合并</h4>
      <p>拖动文件调整顺序。检查后可核对每份文件在合并结果中的起止页。</p>
    </header>
    <FileSelector v-model:files="form.files" incoming-route="pdf/merge" label="待合并 PDF" button-text="添加 PDF" description="页码留空表示全部页面。指定页码按输入顺序合并，重复页只取一次。" @select="selectPdf">
      <template #options="{ file }">
        <div class="merge-options">
          <div class="merge-pages">
            <el-input v-model="file.pageSpec" size="small" placeholder="页码：1-3,5,8" :aria-label="file.filename + ' 页码'" />
            <PdfPagePicker :file-path="file.path" :password="file.password" :page-spec="file.pageSpec" :disabled="checking || shared.loading" @apply="Object.assign(file, $event)" />
          </div>
          <el-input v-model="file.password" size="small" type="password" show-password autocomplete="new-password" placeholder="打开密码（可选）" :aria-label="file.filename + ' 打开密码'" />
        </div>
      </template>
    </FileSelector>
    <p v-if="form.files.some((file) => file.password)" class="pdf-note">合并结果不继承各文件的打开密码。</p>
    <el-form label-width="110px" class="merge-form">
      <el-form-item label="目录书签">
        <el-checkbox v-model="form.addBookmarks">以每份文件名创建一级书签</el-checkbox>
      </el-form-item>
      <PdfDestination :form="form" name-label="输出文件名" name-hint="例如：合并结果.pdf" directory-hint="留空使用第一份文件所在目录" />
      <el-form-item>
        <el-button :loading="checking" :disabled="form.files.length < 2 || shared.loading" @click="inspect">检查页码与顺序</el-button>
        <el-button type="primary" :loading="shared.loading" :disabled="form.files.length < 2 || checking" @click="run">合并 PDF</el-button>
      </el-form-item>
    </el-form>
    <PdfPlan :plan="plan" :error="error" />
    <PdfResults :result="result" />
  </section>
</template>

<style scoped>
.merge-form {
  margin-top: 16px;
}
.merge-options {
  display: grid;
  grid-template-columns: minmax(110px, 1fr);
  gap: 6px;
  width: min(220px, 100%);
  flex: 1 1 180px;
  min-width: 0;
}
.merge-pages {
  display: flex;
  align-items: center;
  gap: 6px;
}
:deep(.queue-row) {
  flex-wrap: wrap;
}
</style>
