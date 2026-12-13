<script setup>
import { computed, shallowRef } from 'vue'

import VideoInspection from '@/components/shared/VideoInspection.vue'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import { useDraft } from '@/utils/workspace'
import { asSize, pickVideo, useVideoOperation, videoFilter, videoPath } from '../videoMedia'
import VideoDestination from './VideoDestination.vue'
import VideoResult from './VideoResult.vue'

defineProps({ active: { type: Boolean, default: true } })
const info = shallowRef(null)
const form = useDraft('video/parts/CompressPanel/form', {
  file: null,
  mode: 'preset',
  bitrate: '1500k',
  targetSizeMB: 20,
  preset: 'balanced',
  ffPreset: 'medium',
  maxHeight: 0,
  mute: false,
  audioBitrateKbps: 128,
  outputDir: '',
  outputName: ''
})

const { loading, result, run } = useVideoOperation(form)
const selectVideo = () => pickVideo(form, () => selectInputFiles('video/compress', videoFilter))
const audioKbps = computed(() => (!form.mute && info.value?.summary?.audioTracks ? form.audioBitrateKbps : 0))
const plan = computed(() => {
  const media = info.value?.summary
  if (!media) return {}
  if (!media.width) return { error: '当前文件没有视频画面' }
  if (!form.mute && media.audioTracks && !audioKbps.value) return { error: '请设置音频码率' }
  if (form.mode === 'preset') return { message: '固定质量编码，成片体积取决于画面复杂度。' }
  if (form.mode === 'bitrate') {
    const parsed = String(form.bitrate)
      .trim()
      .match(/^([0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*([kmg]?)(?:b(?:it)?(?:ps|\/s)?)?$/i)
    const bps = parsed && Number(parsed[1]) * { '': 1, k: 1e3, m: 1e6, g: 1e9 }[parsed[2].toLowerCase()]
    if (!bps || bps < 1000 || bps > 2e9) return { error: '请输入有效码率，例如 1500k 或 2.5M' }
    if (!media.duration) return { message: '时长未知，暂时无法估算体积。' }
    const estimate = ((bps + audioKbps.value * 1000) * media.duration) / 8
    return { message: '音视频数据预计约 ' + asSize(estimate) + '，不含封装开销。' }
  }
  if (!media.duration) return { error: '无法读取原片时长，请改用预设或码率模式' }
  if (!form.targetSizeMB) return { error: '请输入正数目标体积' }
  // Match the backend's decimal MB budget and 2% container allowance.
  const bps = Math.floor((form.targetSizeMB * 8e6 * 0.98) / media.duration) - audioKbps.value * 1000
  if (bps < 64000) {
    const minimum = Math.ceil((((64 + audioKbps.value) * media.duration) / (8000 * 0.98)) * 100) / 100
    return { error: '目标过小，请提高至至少 ' + minimum + ' MB 或降低音频码率' }
  }
  if (bps > 2e9) return { error: '按原片时长计算的码率过高，请减小目标体积' }
  return {
    message: '视频约 ' + Math.round(bps / 1000) + ' kb/s，' + (audioKbps.value ? '音频 ' + audioKbps.value + ' kb/s' : '无音轨') + '。预留 2% 封装空间，先分析再编码。实际体积可能偏离目标。'
  }
})

function compress() {
  if (!form.file || !info.value || plan.value.error) return
  run(() =>
    callTaskApi(
      'video_compress',
      {
        filePath: videoPath(form.file),
        mode: form.mode,
        bitrate: form.bitrate,
        targetSizeMB: form.targetSizeMB,
        preset: form.preset,
        ffPreset: form.ffPreset,
        maxHeight: form.maxHeight,
        mute: form.mute,
        audioBitrateKbps: form.audioBitrateKbps,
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
      <h4>压缩视频</h4>
      <p>导出 H.264 视频和默认音轨为 MP4，可限制分辨率或去掉声音。</p>
    </header>
    <VideoInspection :file="form.file" :active="active" @inspected="info = $event">
      <el-button :disabled="loading" @click="selectVideo">{{ form.file ? '更换视频' : '选择视频' }}</el-button>
    </VideoInspection>
    <el-form :model="form" :disabled="loading" label-width="106px">
      <el-form-item label="压缩模式">
        <el-radio-group v-model="form.mode">
          <el-radio-button value="preset">质量预设</el-radio-button>
          <el-radio-button value="bitrate">视频码率</el-radio-button>
          <el-radio-button value="size">目标体积</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.mode === 'bitrate'" label="视频码率">
        <el-input v-model="form.bitrate" placeholder="例如 1500k 或 2.5M" />
      </el-form-item>
      <el-form-item v-else-if="form.mode === 'size'" label="目标体积">
        <div class="field-row">
          <el-input-number v-model="form.targetSizeMB" :min="0.01" :precision="2" />
          <span>MB · 两遍编码</span>
        </div>
      </el-form-item>
      <el-form-item v-else label="画质">
        <el-radio-group v-model="form.preset">
          <el-radio-button value="high">高清</el-radio-button>
          <el-radio-button value="balanced">均衡</el-radio-button>
          <el-radio-button value="small">小体积</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="最大高度">
        <el-select v-model="form.maxHeight" style="width: 220px">
          <el-option :value="0" label="保持原尺寸" />
          <el-option v-for="height in [2160, 1440, 1080, 720, 480, 360]" :key="height" :value="height" :label="height + ' 像素 · 不放大'" />
        </el-select>
      </el-form-item>
      <el-form-item label="编码速度">
        <el-select v-model="form.ffPreset" style="width: 220px">
          <el-option label="极快" value="ultrafast" />
          <el-option label="很快" value="superfast" />
          <el-option label="快速" value="fast" />
          <el-option label="均衡" value="medium" />
          <el-option label="慢速 · 优先压缩效率" value="slow" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="info?.summary?.audioTracks !== 0" label="声音">
        <div class="field-row">
          <el-checkbox v-model="form.mute">静音</el-checkbox>
          <template v-if="!form.mute">
            <el-input-number v-model="form.audioBitrateKbps" :min="32" :max="320" :precision="0" :step="16" aria-label="音频码率" />
            <span>kb/s · AAC</span>
          </template>
        </div>
      </el-form-item>
      <VideoDestination :form="form" folder="compress" extension="mp4" />
      <el-form-item v-if="plan.error || plan.message">
        <el-alert :type="plan.error ? 'warning' : 'info'" :title="plan.error || plan.message" :closable="false" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="loading" :disabled="!info || !!plan.error" @click="compress">开始压缩</el-button>
      </el-form-item>
    </el-form>
    <VideoResult :result="result" />
  </section>
</template>
