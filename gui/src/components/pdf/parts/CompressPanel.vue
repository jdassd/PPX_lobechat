<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import { usePdfOperation } from './usePdfOperation'
import PdfSource from './PdfSource.vue'
import PdfDestination from './PdfDestination.vue'
import PdfResults from './PdfResults.vue'

const form = useDraft('pdf/parts/CompressPanel/form', {
  file: null,
  password: '',
  mode: 'preserve',
  recompressImages: false,
  customDpi: 200,
  outputDir: '',
  outputName: '压缩结果.pdf'
})
const preserve = computed(() => form.mode === 'preserve')
const { shared, result, error, run } = usePdfOperation(() => ({
  method: 'pdf_compress',
  inputAssets: [form.file],
  options: {
    filePath: form.file?.path,
    password: form.password,
    outputDir: form.outputDir,
    outputName: form.outputName,
    mode: form.mode,
    recompressImages: preserve.value && form.recompressImages,
    customDpi: form.mode === 'custom' ? form.customDpi : undefined
  }
}))

const formatSize = (bytes) => {
  if (!Number.isFinite(bytes)) return '未知'
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1024 ** 2).toFixed(2) + ' MB'
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>按需压缩 PDF</h4>
      <p>合同、报告和可搜索的扫描件优先保留文字。纯图片文档可选整页转图。</p>
    </header>
    <el-form :model="form" label-width="110px">
      <PdfSource :form="form" route="pdf/compress" />
      <el-form-item label="压缩方式">
        <el-radio-group v-model="form.mode">
          <el-radio-button label="preserve">保留文字</el-radio-button>
          <el-radio-button label="low">高清图像</el-radio-button>
          <el-radio-button label="medium">均衡图像</el-radio-button>
          <el-radio-button label="high">小体积图像</el-radio-button>
          <el-radio-button label="custom">自定义 DPI</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="preserve" label="图片优化">
        <el-checkbox v-model="form.recompressImages">允许有损重压缩大图</el-checkbox>
        <div class="pdf-note compress-note">清理冗余对象并压缩数据流，保留已有文字层。优化后未变小则输出等大副本。</div>
      </el-form-item>
      <template v-else>
        <el-form-item v-if="form.mode === 'custom'" label="自定义 DPI">
          <el-input-number v-model="form.customDpi" :min="72" :max="400" :precision="0" />
        </el-form-item>
        <el-form-item label="图像副本">
          <el-alert type="warning" :closable="false" show-icon :title="'整页转为 ' + ({ low: 280, medium: 200, high: 130 }[form.mode] || form.customDpi || 200) + ' DPI 图像，文字将无法搜索或复制，链接、表单和原加密设置不会保留。'" />
        </el-form-item>
      </template>
      <PdfDestination :form="form" name-label="输出文件名" name-hint="例如：压缩结果.pdf" />
      <el-form-item>
        <el-button type="primary" :disabled="!form.file || (form.mode === 'custom' && !form.customDpi)" :loading="shared.loading" @click="run">开始压缩</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <PdfResults :result="result">
      <div v-if="result?.originalSize != null && result?.outputSize != null" class="size-summary">
        <span>原文件 {{ formatSize(result.originalSize) }}</span>
        <span>→ 副本 {{ formatSize(result.outputSize) }}</span>
        <span v-if="result.recompressedImages">重压缩 {{ result.recompressedImages }} 张图片</span>
      </div>
    </PdfResults>
  </section>
</template>

<style scoped>
.compress-note {
  flex-basis: 100%;
}
.size-summary {
  display: flex;
  gap: 6px 14px;
  flex-wrap: wrap;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  margin-bottom: 10px;
}
</style>
