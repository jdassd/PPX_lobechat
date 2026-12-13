<script setup>
import { computed, watch } from 'vue'
import { fileIdentity, useDraft } from '@/utils/workspace'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '../../shared/FileSelector.vue'
import ImageEffectPreview from '../../shared/ImageEffectPreview.vue'
import ImageResults from './ImageResults.vue'
import { pathOf, useImageBatch } from './useImageBatch'

const props = defineProps({ supportedFormats: { type: Object, required: true } })
const form = useDraft('image/parts/CompressPanel/form', {
  files: [],
  mode: 'quality',
  quality: 80,
  targetSizeKB: 512,
  minQuality: 30,
  allowDownscale: false,
  resizeEnabled: false,
  maxWidth: 1920,
  maxHeight: 1920,
  outputDir: ''
})
const bySize = computed(() => form.mode === 'size')
const { options, busy, activity, result, error, appendFiles, chooseDir, process } = useImageBatch(form, () => ({
  mode: form.mode,
  quality: form.quality,
  ...(bySize.value ? { targetSizeKB: form.targetSizeKB, minQuality: form.minQuality, allowDownscale: form.allowDownscale } : {}),
  maxWidth: form.resizeEnabled ? form.maxWidth : 0,
  maxHeight: form.resizeEnabled ? form.maxHeight : 0
}))
const invalid = computed(() => {
  if (bySize.value && !(form.targetSizeKB > 0)) return '请填写目标大小'
  if (bySize.value && !(form.minQuality > 0 && form.minQuality <= form.quality)) return '最低质量需要在 1 与首选质量之间'
  if (form.resizeEnabled && !(form.maxWidth > 0 || form.maxHeight > 0)) return '请至少填写一个尺寸上限'
  return ''
})
watch(
  () => form.quality,
  (value) => {
    if (form.minQuality > value) form.minQuality = value
  }
)
const selectImages = () => appendFiles(() => selectInputFiles('image/compress', props.supportedFormats.imageFilter))
const setMax = (size) => {
  form.maxWidth = size
  form.maxHeight = size
}
const retry = (paths) => {
  const originals = new Set(paths.map(fileIdentity))
  form.files = form.files.filter((item) => originals.has(fileIdentity(pathOf(item))))
}
const run = () => process('run', () => callTaskApi('image_batch_compress', options.value, form.files))
</script>

<template>
  <section class="panel compress-panel">
    <header>
      <h4>体积压缩</h4>
      <p>按质量另存，或为每张图片指定体积上限。原图保留，结果按实际文件大小核对。</p>
    </header>
    <FileSelector v-model:files="form.files" label="图片列表" incoming-route="image/compress" removable :disabled="busy" @select="selectImages" />
    <el-form :model="form" label-width="110px" class="form-block" :disabled="busy" @submit.prevent>
      <el-form-item label="压缩模式">
        <el-radio-group v-model="form.mode">
          <el-radio-button value="quality">按质量</el-radio-button>
          <el-radio-button value="size">目标体积</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="bySize" label="目标大小">
        <div class="field-row">
          <el-input-number v-model="form.targetSizeKB" :min="1" :max="1048576" :precision="0" controls-position="right" aria-label="目标大小（KB）" />
          <span>KB</span>
          <el-button v-for="size in [100, 200, 500, 1024]" :key="size" text size="small" @click="form.targetSizeKB = size">{{ size }} KB</el-button>
        </div>
        <small>已达标且无需调整的静态 JPEG、PNG、WebP 会原样另存。其他图片转为 JPEG，透明图片优先用 WebP，动图只处理首帧。</small>
      </el-form-item>
      <el-form-item :label="bySize ? '首选质量' : '质量'">
        <el-slider v-model="form.quality" :min="30" :max="100" show-input />
        <small v-if="!bySize">PNG 使用无损压缩，质量值对 PNG 不生效。动图或多页图片只处理首帧。</small>
      </el-form-item>
      <el-form-item v-if="bySize" label="最低质量">
        <div class="field-row">
          <el-input-number v-model="form.minQuality" :min="1" :max="form.quality" :precision="0" controls-position="right" />
          <el-checkbox v-model="form.allowDownscale">仍超出目标时，允许等比缩小</el-checkbox>
        </div>
        <small>无法达到目标时保留尝试中最小的副本，并列出超出的大小。</small>
      </el-form-item>
      <el-form-item label="尺寸上限">
        <el-switch v-model="form.resizeEnabled" active-text="先按最大宽高等比缩小" />
        <div v-if="form.resizeEnabled" class="field-row dimensions">
          <label>宽 <el-input-number v-model="form.maxWidth" :min="0" :max="100000" :precision="0" controls-position="right" size="small" /></label>
          <label>高 <el-input-number v-model="form.maxHeight" :min="0" :max="100000" :precision="0" controls-position="right" size="small" /></label>
          <span>px，0 表示不限</span>
          <el-button v-for="size in [1920, 1280]" :key="size" text size="small" @click="setMax(size)">{{ size }} px</el-button>
        </div>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" :title="form.outputDir" placeholder="默认在原图旁创建 image_compress" readonly />
          <el-button @click="chooseDir">选目录</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="activity === 'run'" :disabled="!form.files.length || !!invalid" @click="run">开始压缩</el-button>
        <small v-if="invalid">{{ invalid }}</small>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <ImageEffectPreview v-if="form.files.length && !invalid" :disabled="busy" method="image_batch_compress" :options="options" />
    <ImageResults v-if="result" compressed :result="result" :disabled="busy" @retry="retry" />
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.compress-panel .field-row {
  flex: 1 1 100%;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.compress-panel .field-row > .el-input-number {
  flex: 0 0 150px;
}
.compress-panel .field-row :deep(.el-button) {
  margin-left: 0;
}
.compress-panel .field-row > .el-input {
  flex: 1 1 160px;
}
.compress-panel small {
  width: 100%;
  color: var(--ppx-text-muted);
  line-height: 1.65;
  margin-top: 5px;
}
.dimensions {
  margin-top: 6px;
  width: 100%;
}
.dimensions label {
  white-space: nowrap;
}
</style>
