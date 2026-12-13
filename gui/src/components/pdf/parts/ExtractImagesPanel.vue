<script setup>
import { useDraft } from '@/utils/workspace'
import { extractionPages, usePdfOperation } from './usePdfOperation'
import PdfSource from './PdfSource.vue'
import PdfDestination from './PdfDestination.vue'
import PdfPageChoice from './PdfPageChoice.vue'
import PdfResults from './PdfResults.vue'

const form = useDraft('pdf/parts/ExtractImagesPanel/form', {
  file: null,
  password: '',
  pageMode: 'legacy',
  startPage: 1,
  endPage: 1,
  pageSpec: '',
  format: 'png',
  minWidth: 0,
  minHeight: 0,
  deduplicateImages: false,
  outputDir: ''
})
const { shared, result, error, applyPages, run } = usePdfOperation(() => ({
  method: 'pdf_extract_images',
  inputAssets: [form.file],
  options: {
    filePath: form.file?.path,
    password: form.password,
    ...extractionPages(form),
    format: form.format,
    minWidth: form.minWidth || 0,
    minHeight: form.minHeight || 0,
    deduplicateImages: form.deduplicateImages,
    outputDir: form.outputDir
  }
}))
</script>

<template>
  <section class="panel">
    <header>
      <h4>导出 PDF 内嵌图片</h4>
      <p>按选中页面的绘制顺序提取位图，包含行内图片。原图可能包含被裁切或遮挡的区域。需要页面可见效果时，请在转换中心整页转图。</p>
    </header>
    <el-form :model="form" label-width="110px">
      <PdfSource :form="form" route="pdf/images" />
      <PdfPageChoice :form="form" :disabled="shared.loading" @apply="applyPages(form, $event)" />
      <el-form-item label="图片格式">
        <el-radio-group v-model="form.format">
          <el-radio-button label="png">PNG</el-radio-button>
          <el-radio-button label="jpg">JPG</el-radio-button>
          <el-radio-button label="webp">WebP</el-radio-button>
          <el-radio-button label="tiff">TIFF</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="最小宽高">
        <div class="field-row pdf-range">
          <el-input-number v-model="form.minWidth" :min="0" :precision="0" aria-label="最小宽度（像素）" />
          <span>×</span>
          <el-input-number v-model="form.minHeight" :min="0" :precision="0" aria-label="最小高度（像素）" />
        </div>
        <span class="pdf-note">像素，0 表示不限</span>
      </el-form-item>
      <el-form-item label="重复图片">
        <el-checkbox v-model="form.deduplicateImages">同一图片在所选页面重复出现时只导出一次</el-checkbox>
      </el-form-item>
      <PdfDestination :form="form" directory-hint="留空在原位置新建图片目录" />
      <el-form-item>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.file" @click="run">开始提取</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <PdfResults :result="result">
      <p v-if="result?.filtered || result?.duplicates" class="pdf-note">已跳过 {{ result.filtered }} 张尺寸过小的图片、{{ result.duplicates }} 次重复引用。</p>
      <p v-if="result?.inlineCount" class="pdf-note">其中 {{ result.inlineCount }} 张通过页面图像块读取，包含行内图片或没有独立引用的位图。</p>
      <p v-if="result?.outsidePage" class="pdf-note">已排除 {{ result.outsidePage }} 张完全位于页面裁切范围外的图片。</p>
    </PdfResults>
  </section>
</template>
