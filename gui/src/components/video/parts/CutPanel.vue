<script setup>
import { computed, shallowRef } from 'vue'

import VideoInspection from '@/components/shared/VideoInspection.vue'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import { useDraft } from '@/utils/workspace'
import { clipSettings, pickVideo, useVideoOperation, videoFilter, videoPath } from '../videoMedia'
import VideoDestination from './VideoDestination.vue'
import VideoRange from './VideoRange.vue'
import VideoResult from './VideoResult.vue'

defineProps({ active: { type: Boolean, default: true } })
const info = shallowRef(null)
const initial = { start: '00:00:00', end: '' }
const form = useDraft('video/parts/CutPanel/form', {
  file: null,
  ...initial,
  fastCopy: false,
  outputDir: '',
  outputName: ''
})

const { loading, result, run } = useVideoOperation(form)
const selectVideo = () => pickVideo(form, () => selectInputFiles('video/cut', videoFilter), initial)
const selection = computed(() => clipSettings(form, info.value?.summary?.duration))
const extension = computed(() => (form.fastCopy && form.file ? videoPath(form.file).split('.').pop().toLowerCase() : 'mp4'))
const available = computed(() => info.value?.summary?.width > 0 && !selection.value.error)

function cut() {
  if (!available.value) return
  run(() =>
    callTaskApi(
      'video_cut',
      {
        filePath: videoPath(form.file),
        start: selection.value.start,
        end: selection.value.end,
        fastCopy: form.fastCopy,
        outputDir: form.outputDir,
        outputName: form.outputName
      },
      [form.file]
    )
  )
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>截取视频片段</h4>
      <p>在完整时间轴上选段，也可以预览片段，用播放位置标记入点和出点。</p>
    </header>
    <VideoInspection :file="form.file" :active="active" @inspected="info = $event">
      <el-button :disabled="loading" @click="selectVideo">{{ form.file ? '更换视频' : '选择视频' }}</el-button>
    </VideoInspection>
    <VideoRange v-model:start="form.start" v-model:end="form.end" :file="form.file" :active="active" :selection="selection" :disabled="loading" />
    <el-form :model="form" :disabled="loading" label-width="106px">
      <el-form-item label="截取方式">
        <el-radio-group v-model="form.fastCopy">
          <el-radio-button :value="false">精确截取</el-radio-button>
          <el-radio-button :value="true">快速复制</el-radio-button>
        </el-radio-group>
        <small>{{ form.fastCopy ? '保留原编码和封装格式，起止位置可能受关键帧影响。' : '重新编码为 MP4，适合严格控制片段起止时间。' }}</small>
      </el-form-item>
      <VideoDestination :form="form" folder="clip" :extension="extension" />
      <el-form-item>
        <el-button type="primary" :loading="loading" :disabled="!available" @click="cut">导出片段</el-button>
      </el-form-item>
    </el-form>
    <VideoResult :result="result" />
  </section>
</template>

<style scoped>
small {
  width: 100%;
  margin-top: 6px;
  color: var(--ppx-text-muted);
  line-height: 1.6;
}
</style>
