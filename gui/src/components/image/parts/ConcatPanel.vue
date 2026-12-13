<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import { callApi, callTaskApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '../../shared/FileSelector.vue'
import ResultActions from '../../shared/ResultActions.vue'
import { openPath } from '../../file/parts/useFileBatch'
import { useImageBatch } from './useImageBatch'

const props = defineProps({ supportedFormats: { type: Object, required: true } })
const form = useDraft('image/parts/ConcatPanel/form', {
  files: [],
  direction: 'horizontal',
  columns: 2,
  order: 'row',
  spacing: 0,
  margin: 0,
  sizeMode: 'original',
  cellWidth: 640,
  cellHeight: 480,
  align: 'center',
  background: '#ffffff',
  transparent: false,
  outputFormat: 'png',
  quality: 90,
  outputName: '',
  outputDir: ''
})
const grid = computed(() => form.direction === 'grid')
const showWidth = computed(() => form.sizeMode === 'cover' || (form.sizeMode === 'fit' && form.direction !== 'horizontal'))
const showHeight = computed(() => form.sizeMode === 'cover' || (form.sizeMode === 'fit' && form.direction !== 'vertical'))
const fitLabel = computed(() => (grid.value ? '完整放入格内' : form.direction === 'vertical' ? '等宽缩放' : '等高缩放'))
const alpha = computed(() => ['png', 'webp', 'tiff'].includes(form.outputFormat))
const quality = computed(() => ['jpg', 'webp', 'avif'].includes(form.outputFormat))
const valid = computed(() => form.files.length >= 2 && (!showWidth.value || form.cellWidth > 0) && (!showHeight.value || form.cellHeight > 0))
const { options, busy, activity, result, error, appendFiles, chooseDir, process } = useImageBatch(form, () => ({
  direction: form.direction,
  ...(grid.value ? { columns: form.columns, order: form.order } : {}),
  sizeMode: form.sizeMode,
  ...(showWidth.value ? { cellWidth: form.cellWidth } : {}),
  ...(showHeight.value ? { cellHeight: form.cellHeight } : {}),
  spacing: form.spacing,
  margin: form.margin,
  align: form.align,
  background: form.background,
  transparent: alpha.value && form.transparent,
  outputFormat: form.outputFormat,
  ...(quality.value ? { quality: form.quality } : {}),
  outputName: form.outputName.trim()
}))
const selectFiles = () => appendFiles(() => selectInputFiles('image/concat', props.supportedFormats.imageFilter))
const preview = () => process('preview', () => callApi('image_concat', { ...options.value, dryRun: true }))
const run = () => {
  const reviewed = result.value?.dryRun ? { fingerprint: result.value.fingerprint } : {}
  return process('run', () => callTaskApi('image_concat', { ...options.value, ...reviewed }, form.files))
}
</script>

<template>
  <section class="panel concat-panel">
    <header>
      <h4>图片拼接</h4>
      <p>至少选择两张图片，拖动文件调整顺序。预览按实际画布比例缩小，导出时使用原始分辨率排版。</p>
    </header>
    <FileSelector v-model:files="form.files" label="图片列表" incoming-route="image/concat" removable :disabled="busy" @select="selectFiles" />
    <el-form :model="form" label-width="110px" class="form-block" :disabled="busy" @submit.prevent>
      <el-form-item label="布局">
        <el-radio-group v-model="form.direction">
          <el-radio-button value="horizontal">横向</el-radio-button>
          <el-radio-button value="vertical">纵向</el-radio-button>
          <el-radio-button value="grid">网格</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="grid" label="网格">
        <div class="field-row">
          <el-input-number v-model="form.columns" :min="1" :max="100" :precision="0" controls-position="right" aria-label="网格列数" />
          <span>列</span>
          <el-radio-group v-model="form.order" size="small">
            <el-radio-button value="row">先横后竖</el-radio-button>
            <el-radio-button value="column">先竖后横</el-radio-button>
          </el-radio-group>
        </div>
      </el-form-item>
      <el-form-item label="图片尺寸">
        <el-radio-group v-model="form.sizeMode">
          <el-radio-button value="original">保留原尺寸</el-radio-button>
          <el-radio-button value="fit">{{ fitLabel }}</el-radio-button>
          <el-radio-button value="cover">填满并裁边</el-radio-button>
        </el-radio-group>
        <div v-if="showWidth || showHeight" class="field-row sizes">
          <label v-if="showWidth">宽 <el-input-number v-model="form.cellWidth" :min="1" :max="50000" :precision="0" controls-position="right" size="small" /> px</label>
          <label v-if="showHeight">高 <el-input-number v-model="form.cellHeight" :min="1" :max="50000" :precision="0" controls-position="right" size="small" /> px</label>
        </div>
        <small v-if="form.sizeMode === 'cover'">按比例填满每格，超出部分会裁掉。可以在下方调整保留哪一侧。</small>
      </el-form-item>
      <el-form-item label="间距和留白">
        <div class="field-row">
          <label>间距 <el-input-number v-model="form.spacing" :min="0" :max="10000" :precision="0" size="small" controls-position="right" /> px</label>
          <label>外边距 <el-input-number v-model="form.margin" :min="0" :max="10000" :precision="0" size="small" controls-position="right" /> px</label>
        </div>
      </el-form-item>
      <el-form-item v-if="form.sizeMode !== 'fit' || grid" :label="form.sizeMode === 'cover' ? '裁边时保留' : '对齐'">
        <el-radio-group v-model="form.align">
          <el-radio-button value="start">{{ grid || form.sizeMode === 'cover' ? '左上' : form.direction === 'vertical' ? '靠左' : '靠上' }}</el-radio-button>
          <el-radio-button value="center">居中</el-radio-button>
          <el-radio-button value="end">{{ grid || form.sizeMode === 'cover' ? '右下' : form.direction === 'vertical' ? '靠右' : '靠下' }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="格式与背景">
        <div class="field-row">
          <el-select v-model="form.outputFormat" aria-label="拼接输出格式">
            <el-option v-for="item in supportedFormats.raster" :key="item.value" :label="item.label" :value="item.value" />
          </el-select>
          <el-color-picker v-model="form.background" :disabled="alpha && form.transparent" aria-label="背景色" />
          <el-checkbox v-if="alpha" v-model="form.transparent">透明背景</el-checkbox>
        </div>
      </el-form-item>
      <el-form-item v-if="quality" label="输出质量"><el-slider v-model="form.quality" :min="1" :max="100" show-input /></el-form-item>
      <el-form-item label="输出名称"><el-input v-model="form.outputName" placeholder="默认使用首图文件名，自动补扩展名" clearable /></el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" :title="form.outputDir" readonly placeholder="默认在首图旁创建 image_concat" />
          <el-button @click="chooseDir">选择</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item>
        <el-button :loading="activity === 'preview'" :disabled="!valid" @click="preview">预览拼接效果</el-button>
        <el-button type="primary" :loading="activity === 'run'" :disabled="!valid" @click="run">生成拼接图</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <section v-if="result" aria-label="拼接结果" class="collage">
      <strong>{{ result.dryRun ? '拼接预览' : '已生成拼接图' }} · {{ result.width }} × {{ result.height }} px</strong>
      <span>{{ result.count }} 张 · {{ result.rows }} 行 × {{ result.columns }} 列 · {{ result.outputFormat?.toUpperCase() }}</span>
      <el-alert v-for="warning in result.warnings" :key="warning" type="warning" :closable="false" :title="warning" />
      <img v-if="result.preview" :src="result.preview" alt="按文件顺序生成的拼接预览" />
      <template v-if="result.file">
        <div class="field-row">
          <el-button text type="primary" @click="openPath(result.file)">打开成品</el-button>
          <el-button text @click="openPath(result.outputDir)">打开目录</el-button>
          <span>{{ result.file }}</span>
        </div>
        <ResultActions v-if="result.outputAssets?.length" :assets="result.outputAssets" :source-task-id="result.taskId || ''" />
      </template>
    </section>
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.concat-panel .field-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  min-width: 0;
}
.concat-panel .field-row > .el-input {
  flex: 1 1 160px;
}
.concat-panel .field-row .el-select {
  width: 138px;
}
.field-row label {
  white-space: nowrap;
}
.sizes {
  width: 100%;
  margin-top: 8px;
}
.concat-panel small,
.collage span {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.concat-panel small {
  width: 100%;
  margin-top: 4px;
}
.collage {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}
.collage img {
  justify-self: center;
  max-width: 100%;
  max-height: 460px;
  background: repeating-conic-gradient(var(--el-fill-color-light) 0 25%, var(--el-fill-color-blank) 0 50%) 50% / 16px 16px;
}
</style>
