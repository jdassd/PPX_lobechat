<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import { callApiRaw, callTaskApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '../../shared/FileSelector.vue'
import ImageEffectPreview from '../../shared/ImageEffectPreview.vue'
import ImageResults from './ImageResults.vue'
import { pathOf, useImageBatch } from './useImageBatch'

const props = defineProps({ supportedFormats: { type: Object, required: true } })
const form = useDraft('image/parts/WatermarkPanel/form', {
  files: [],
  watermarkType: 'text',
  text: '',
  fontSize: 32,
  fontPath: '',
  textScalePercent: 0,
  color: '#ffffff',
  opacity: 60,
  position: 'bottom-right',
  insetX: 24,
  insetY: 24,
  tile: false,
  tileSpacing: 80,
  rotation: 0,
  watermarkImage: null,
  scalePercent: 30,
  outputDir: ''
})
const positions = [
  ['top-left', '左上'],
  ['top-center', '上中'],
  ['top-right', '右上'],
  ['center-left', '左中'],
  ['center', '居中'],
  ['center-right', '右中'],
  ['bottom-left', '左下'],
  ['bottom-center', '下中'],
  ['bottom-right', '右下']
]
const textMode = computed(() => form.watermarkType === 'text')
const ready = computed(() => Boolean(form.files.length && (textMode.value ? form.text.trim() : pathOf(form.watermarkImage))))
const { options, busy, activity, result, error, guarded, appendFiles, chooseDir, process } = useImageBatch(form, () => ({
  watermarkType: form.watermarkType,
  ...(textMode.value ? { text: form.text, color: form.color, fontPath: pathOf(form.fontPath), fontSize: form.fontSize, textScalePercent: form.textScalePercent } : { watermarkImage: pathOf(form.watermarkImage), scalePercent: form.scalePercent }),
  tile: form.tile,
  ...(form.tile ? { tileSpacing: form.tileSpacing } : { position: form.position, insetX: form.insetX, insetY: form.insetY }),
  rotation: form.rotation,
  opacity: form.opacity
}))
const selectImages = () => appendFiles(() => selectInputFiles('image/watermark', props.supportedFormats.imageFilter))
const chooseOverlay = async (font) => {
  const filter = font ? ['字体 (*.ttf;*.ttc;*.otf)'] : props.supportedFormats.imageFilter
  const files = await guarded('overlay', () => callApiRaw('system_pyCreateFileDialog', filter, '', false))
  if (!files?.length) return
  if (font) form.fontPath = pathOf(files[0])
  else form.watermarkImage = files[0]
}
const run = () => process('run', () => callTaskApi('image_add_watermark', options.value, form.files))
</script>

<template>
  <section class="panel watermark-panel">
    <header>
      <h4>批量添加水印</h4>
      <p>按原图宽度调整标记大小，可指定位置或平铺。新图片另存，动图和多页图片只处理首帧。</p>
    </header>
    <FileSelector v-model:files="form.files" label="待处理图片" incoming-route="image/watermark" removable :disabled="busy" @select="selectImages" />
    <el-form :model="form" label-width="108px" class="form-block" :disabled="busy" @submit.prevent>
      <el-form-item label="水印类型">
        <el-radio-group v-model="form.watermarkType">
          <el-radio-button value="text">文字</el-radio-button>
          <el-radio-button value="image">图片</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <template v-if="textMode">
        <el-form-item label="文字内容">
          <el-input v-model="form.text" placeholder="输入水印文字，可换行" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" />
        </el-form-item>
        <el-form-item label="字体与颜色">
          <div class="field-row">
            <el-color-picker v-model="form.color" aria-label="水印文字颜色" />
            <el-input :model-value="pathOf(form.fontPath)" placeholder="使用系统字体" readonly />
            <el-button @click="chooseOverlay(true)">选择字体</el-button>
            <el-button v-if="form.fontPath" text @click="form.fontPath = ''">恢复默认</el-button>
          </div>
        </el-form-item>
        <el-form-item label="文字大小">
          <div class="field-row">
            <el-switch :model-value="!!form.textScalePercent" active-text="按图片宽度" @change="form.textScalePercent = $event ? 25 : 0" />
            <template v-if="form.textScalePercent"> <el-input-number v-model="form.textScalePercent" :min="1" :max="100" controls-position="right" aria-label="文字宽度占原图的百分比" /> % </template>
            <template v-else> <el-input-number v-model="form.fontSize" :min="8" :max="2048" :precision="0" controls-position="right" aria-label="水印字号" /> px </template>
          </div>
        </el-form-item>
      </template>
      <template v-else>
        <el-form-item label="水印图片">
          <div class="field-row">
            <el-input :model-value="pathOf(form.watermarkImage)" placeholder="可选择透明 PNG 图标" readonly />
            <el-button @click="chooseOverlay(false)">选择水印图</el-button>
            <el-button v-if="form.watermarkImage" text @click="form.watermarkImage = null">清除</el-button>
          </div>
        </el-form-item>
        <el-form-item label="宽度占比 (%)">
          <el-slider v-model="form.scalePercent" :min="1" :max="100" show-input />
        </el-form-item>
      </template>
      <el-form-item label="不透明度 (%)"><el-slider v-model="form.opacity" :min="1" :max="100" show-input /></el-form-item>
      <el-form-item label="旋转角度 (°)">
        <el-slider v-model="form.rotation" :min="-180" :max="180" :step="1" show-input />
        <small>正值逆时针，负值顺时针。水印超过画面时会等比缩小。</small>
      </el-form-item>
      <el-form-item label="排列">
        <div class="field-row">
          <el-switch v-model="form.tile" active-text="平铺" inactive-text="单个水印" />
          <template v-if="form.tile">
            <span>间距</span>
            <el-input-number v-model="form.tileSpacing" :min="0" :max="2000" :step="10" :precision="0" aria-label="平铺间距" /> px
          </template>
        </div>
      </el-form-item>
      <el-form-item v-if="!form.tile" label="位置和边距">
        <div class="placement">
          <div class="anchors" role="group" aria-label="水印位置">
            <button v-for="[value, label] in positions" :key="value" type="button" :aria-pressed="form.position === value" :disabled="busy" @click="form.position = value">{{ label }}</button>
          </div>
          <div class="insets">
            <label>水平 <el-input-number v-model="form.insetX" :min="0" :max="100000" :precision="0" size="small" controls-position="right" :disabled="!/(left|right)/.test(form.position)" /> px</label>
            <label>垂直 <el-input-number v-model="form.insetY" :min="0" :max="100000" :precision="0" size="small" controls-position="right" :disabled="!/(top|bottom)/.test(form.position)" /> px</label>
          </div>
        </div>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" :title="form.outputDir" placeholder="默认在原图旁创建 image_watermark" readonly />
          <el-button @click="chooseDir">选目录</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="activity === 'run'" :disabled="!ready" @click="run">开始处理</el-button>
        <small v-if="form.files.length && !ready">{{ textMode ? '请先输入水印文字' : '请先选择水印图片' }}</small>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <ImageEffectPreview v-if="ready" :disabled="busy" method="image_add_watermark" :options="options" />
    <ImageResults v-if="result" :result="result" />
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.watermark-panel .field-row,
.placement {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  min-width: 0;
  gap: 10px;
}
.watermark-panel .field-row > .el-input {
  flex: 1 1 160px;
}
.watermark-panel .field-row :deep(.el-button) {
  margin-left: 0;
}
.anchors {
  display: grid;
  grid-template-columns: repeat(3, 54px);
  gap: 3px;
}
.anchors button {
  background: var(--el-fill-color-blank);
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  color: var(--el-text-color-regular);
  padding: 6px 0;
  cursor: pointer;
}
.anchors button[aria-pressed='true'] {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  border-color: currentColor;
}
.anchors button:disabled {
  opacity: 0.6;
  cursor: default;
}
.insets {
  display: grid;
  gap: 5px;
}
.insets label {
  white-space: nowrap;
}
.watermark-panel small {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.65;
  width: 100%;
  margin-top: 6px;
}
</style>
