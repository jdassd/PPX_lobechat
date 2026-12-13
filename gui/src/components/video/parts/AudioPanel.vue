<script setup>
import { computed, shallowRef } from 'vue'

import VideoInspection from '@/components/shared/VideoInspection.vue'
import { callTaskApi, selectInputFiles } from '@/utils/pyapi'
import { useDraft } from '@/utils/workspace'
import { asTrack, clipSettings, pickVideo, useVideoOperation, videoFilter, videoPath } from '../videoMedia'
import VideoDestination from './VideoDestination.vue'
import VideoRange from './VideoRange.vue'
import VideoResult from './VideoResult.vue'

defineProps({ active: { type: Boolean, default: true } })
const info = shallowRef(null)
const initial = { start: '00:00:00', end: '', audioTrack: 0 }
const form = useDraft('video/parts/AudioPanel/form', {
  file: null,
  ...initial,
  audioFormat: 'mp3',
  quality: 'medium',
  sampleRate: 0,
  channels: 0,
  outputDir: '',
  outputName: ''
})
const { loading, result, run } = useVideoOperation(form)
const selectVideo = () => pickVideo(form, () => selectInputFiles('video/audio', videoFilter), initial)
const tracks = computed(() => info.value?.streams?.filter((stream) => stream.codec_type === 'audio') || [])
const selection = computed(() => clipSettings(form, info.value?.summary?.duration))
const lossy = computed(() => ['mp3', 'aac', 'm4a'].includes(form.audioFormat))
const rates = computed(() => {
  const max = { mp3: 48000, aac: 96000, m4a: 96000 }[form.audioFormat] || 192000
  return [8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 88200, 96000, 176400, 192000].filter((rate) => rate <= max)
})

const error = computed(() => {
  if (info.value && !tracks.value.length) return '当前视频没有音轨，请选择包含声音的视频。'
  if (info.value && form.audioTrack > tracks.value.length) return '所选音轨不存在，请重新选择。'
  if (form.sampleRate && !rates.value.includes(form.sampleRate)) return '所选采样率与输出格式不匹配，请选择其他采样率或自动。'
  return ''
})

function extract() {
  if (!tracks.value.length || error.value || selection.value.error) return
  run(() =>
    callTaskApi(
      'video_extract_audio',
      {
        filePath: videoPath(form.file),
        start: selection.value.start,
        end: selection.value.end,
        audioFormat: form.audioFormat,
        quality: form.quality,
        audioTrack: form.audioTrack,
        sampleRate: form.sampleRate,
        channels: form.channels,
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
      <h4>提取视频音轨</h4>
      <p>按语言或轨道选择声音，可导出整条音轨或一段选区。预览播放所选轨道。</p>
    </header>
    <VideoInspection :file="form.file" :active="active" @inspected="info = $event">
      <el-button :disabled="loading" @click="selectVideo">{{ form.file ? '更换视频' : '选择视频' }}</el-button>
    </VideoInspection>
    <el-form :model="form" :disabled="loading" label-width="106px">
      <el-form-item v-if="tracks.length" label="源音轨">
        <el-select v-model="form.audioTrack" style="width: 100%">
          <el-option :value="0" label="自动选择默认音轨" />
          <el-option v-for="(track, index) in tracks" :key="track.index" :label="asTrack(track, index)" :value="index + 1" />
        </el-select>
      </el-form-item>
    </el-form>
    <VideoRange v-model:start="form.start" v-model:end="form.end" :file="form.file" :active="active" :selection="selection" :audio-track="form.audioTrack" require-audio :disabled="loading || (!!info && !tracks.length)" />
    <el-form :model="form" :disabled="loading" label-width="106px">
      <el-form-item label="音频格式">
        <el-select v-model="form.audioFormat" style="width: 220px">
          <el-option label="MP3" value="mp3" />
          <el-option label="AAC" value="aac" />
          <el-option label="M4A · AAC 音频" value="m4a" />
          <el-option label="WAV · 16 位 PCM" value="wav" />
          <el-option label="FLAC · 无损压缩" value="flac" />
        </el-select>
      </el-form-item>
      <el-form-item v-if="lossy" label="目标码率">
        <el-radio-group v-model="form.quality">
          <el-radio-button value="low">128 kb/s</el-radio-button>
          <el-radio-button value="medium">192 kb/s</el-radio-button>
          <el-radio-button value="high">320 kb/s</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="采样率">
        <el-select v-model="form.sampleRate" style="width: 220px">
          <el-option :value="0" label="自动" />
          <el-option v-for="rate in rates" :key="rate" :label="rate + ' Hz'" :value="rate" />
        </el-select>
      </el-form-item>
      <el-form-item label="声道">
        <el-radio-group v-model="form.channels">
          <el-radio-button :value="0">自动</el-radio-button>
          <el-radio-button :value="1">单声道</el-radio-button>
          <el-radio-button :value="2">立体声</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <VideoDestination :form="form" folder="audio" :extension="form.audioFormat" />
      <el-form-item v-if="error">
        <el-alert type="warning" :closable="false" :title="error" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="loading" :disabled="!tracks.length || !!error || !!selection.error" @click="extract">提取音频</el-button>
      </el-form-item>
    </el-form>
    <VideoResult :result="result" />
  </section>
</template>
