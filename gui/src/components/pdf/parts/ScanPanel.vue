<script setup>
import { useDraft } from '@/utils/workspace'
import { usePdfOperation } from './usePdfOperation'
import PdfSource from './PdfSource.vue'
import PdfDestination from './PdfDestination.vue'
import PdfResults from './PdfResults.vue'

const form = useDraft('pdf/parts/ScanPanel/form', {
  file: null,
  password: '',
  outputDir: '',
  outputName: '',
  outputType: 'pdf',
  dpi: 200,
  format: 'jpg',
  tilt: true,
  texture: true,
  noise: 6
})
const { shared, result, error, run } = usePdfOperation(() => ({
  method: 'pdf_convert_to_scan',
  inputAssets: [form.file],
  options: {
    filePath: form.file?.path,
    password: form.password,
    outputDir: form.outputDir,
    outputName: form.outputType === 'pdf' ? form.outputName : '',
    outputType: form.outputType,
    dpi: form.dpi,
    format: form.format,
    tilt: form.tilt,
    texture: form.texture,
    noise: form.noise
  }
}))
</script>

<template>
  <section class="panel">
    <header>
      <h4>模拟扫描件效果</h4>
      <p>将页面转成带有纸纹、倾斜和噪点的图像。副本不保留文字层和原加密设置。</p>
    </header>
    <el-form :model="form" label-width="110px">
      <PdfSource :form="form" route="pdf/scan" />
      <el-form-item label="导出方式">
        <el-radio-group v-model="form.outputType">
          <el-radio-button label="pdf">合成 PDF</el-radio-button>
          <el-radio-button label="images">逐页图片</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="分辨率 (DPI)">
        <el-input-number v-model="form.dpi" :min="120" :max="400" :precision="0" />
      </el-form-item>
      <el-form-item label="图片格式">
        <el-radio-group v-model="form.format">
          <el-radio-button label="jpg">JPG</el-radio-button>
          <el-radio-button label="png">PNG</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="纸张效果">
        <el-checkbox v-model="form.texture">纸张纹理</el-checkbox>
        <el-checkbox v-model="form.tilt">轻微倾斜</el-checkbox>
      </el-form-item>
      <el-form-item label="噪点强度">
        <el-slider v-model="form.noise" :min="0" :max="10" :step="0.5" show-input />
      </el-form-item>
      <PdfDestination :form="form" :name-label="form.outputType === 'pdf' ? '输出文件名' : ''" :directory-hint="form.outputType === 'pdf' ? '留空使用源文件所在目录' : '留空在原位置新建扫描件目录'" />
      <el-form-item>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.file || !form.dpi" @click="run">生成扫描件</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <PdfResults :result="result" />
  </section>
</template>
