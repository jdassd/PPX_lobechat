<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '../../shared/FileSelector.vue'
import ImageEffectPreview from '../../shared/ImageEffectPreview.vue'
import ImageResults from './ImageResults.vue'
import { useImageBatch } from './useImageBatch'

const props = defineProps({ supportedFormats: { type: Object, required: true } })
const form = useDraft('image/parts/RotateFlipPanel/form', {
  files: [],
  operation: 'rotate90',
  angle: 0,
  flipHorizontal: false,
  flipVertical: false,
  background: '',
  outputDir: ''
})
const custom = computed(() => form.operation === 'custom')
const valid = computed(() => !custom.value || Boolean(form.angle % 360 || form.flipHorizontal || form.flipVertical))
const { options, busy, activity, result, error, appendFiles, chooseDir, process } = useImageBatch(form, () => ({
  operation: form.operation,
  ...(custom.value ? { angle: form.angle || 0, flipHorizontal: form.flipHorizontal, flipVertical: form.flipVertical, background: form.background || '' } : {})
}))
const selectFiles = () => appendFiles(() => selectInputFiles('image/rotate', props.supportedFormats.imageFilter))
const run = () => process('run', () => callTaskApi('image_rotate_flip', options.value, form.files))
</script>

<template>
  <section class="panel rotate-panel">
    <header>
      <h4>旋转与翻转</h4>
      <p>先按相机记录的方向摆正图片，再应用旋转或翻转。原图保留，动图或多页图片只处理首帧。</p>
    </header>
    <FileSelector v-model:files="form.files" label="待处理图片" incoming-route="image/rotate" removable :disabled="busy" @select="selectFiles" />
    <el-form :model="form" label-width="110px" class="form-block" :disabled="busy" @submit.prevent>
      <el-form-item label="处理方式">
        <el-radio-group v-model="form.operation">
          <el-radio-button value="rotate90">顺时针 90°</el-radio-button>
          <el-radio-button value="rotate270">逆时针 90°</el-radio-button>
          <el-radio-button value="rotate180">旋转 180°</el-radio-button>
          <el-radio-button value="mirror">水平镜像</el-radio-button>
          <el-radio-button value="flip">垂直翻转</el-radio-button>
          <el-radio-button value="custom">自定义</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <template v-if="custom">
        <el-form-item label="旋转角度">
          <div class="field-row">
            <el-input-number v-model="form.angle" :min="-360" :max="360" :step="1" :precision="2" />
            <span>°，正值逆时针，负值顺时针</span>
          </div>
        </el-form-item>
        <el-form-item label="旋转后翻转">
          <el-checkbox v-model="form.flipHorizontal">水平</el-checkbox>
          <el-checkbox v-model="form.flipVertical">垂直</el-checkbox>
        </el-form-item>
        <el-form-item v-if="form.angle % 90" label="边角填充">
          <div class="field-row">
            <el-color-picker v-model="form.background" aria-label="边角填充颜色" />
            <el-button v-if="form.background" text @click="form.background = ''">改用自动填充</el-button>
            <span v-else>默认透明，JPEG 等不支持透明的格式使用白色。</span>
          </div>
        </el-form-item>
      </template>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" :title="form.outputDir" readonly placeholder="默认在原图旁创建 image_rotate" />
          <el-button @click="chooseDir">选择</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="activity === 'run'" :disabled="!form.files.length || !valid" @click="run">开始处理</el-button>
        <small v-if="!valid">请填写角度或选择翻转方式</small>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <ImageEffectPreview v-if="form.files.length && valid" :disabled="busy" method="image_rotate_flip" :options="options" />
    <ImageResults v-if="result" :result="result" />
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.rotate-panel .field-row {
  flex-wrap: wrap;
  min-width: 0;
}
.rotate-panel .field-row > .el-input {
  flex: 1 1 170px;
}
.rotate-panel small,
.field-row span {
  color: var(--ppx-text-muted);
  font-size: 12px;
  margin-left: 6px;
}
</style>
