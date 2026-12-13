<script setup>
import { computed, ref, shallowRef, watch } from 'vue'

import { callApi } from '@/utils/pyapi'
import { asFrameRate, asSize, asTime, asTrack, videoPath } from '../video/videoMedia'

const props = defineProps({
  file: { type: [Object, String], default: null },
  active: { type: Boolean, default: true }
})
const emit = defineEmits(['inspected'])
const report = shallowRef(null)
const busy = ref(false)
const error = ref('')
const path = computed(() => videoPath(props.file))
const summary = computed(() => report.value?.summary)
const details = computed(() => {
  const info = summary.value
  if (!info) return ''
  return [info.duration ? asTime(info.duration) : '时长未知', asSize(report.value.format?.size), info.width ? info.width + ' × ' + info.height : '无视频画面', info.videoCodec?.toUpperCase(), asFrameRate(info.frameRate), info.audioTracks ? info.audioTracks + ' 条音轨' : '无音轨'].filter(Boolean).join(' · ')
})
const tracks = computed(() => report.value?.streams?.filter((stream) => stream.codec_type === 'audio') || [])
let version = 0

async function inspect() {
  if (!path.value || !props.active || busy.value) return
  const request = ++version
  busy.value = true
  error.value = ''
  report.value = null
  emit('inspected', null)
  try {
    const response = await callApi('video_inspect', { filePath: path.value })
    if (request !== version) return
    if (!response.ok) throw new Error(response.message)
    report.value = response.data
    emit('inspected', response.data)
  } catch (reason) {
    if (request === version) error.value = reason.message || '无法读取视频信息'
  } finally {
    if (request === version) busy.value = false
  }
}

watch(
  () => props.file,
  () => {
    version++
    busy.value = false
    error.value = ''
    report.value = null
    emit('inspected', null)
    inspect()
  },
  { immediate: true }
)
watch(
  () => props.active,
  (active) => {
    if (active && !report.value) inspect()
  }
)
</script>

<template>
  <section class="inspection">
    <div class="source-row">
      <div>
        <strong :title="path">{{ file?.filename || path.split(/[\\/]/).pop() || '选择源视频' }}</strong>
        <span v-if="path" :title="path">{{ path }}</span>
        <span v-else>支持 MP4、MOV、AVI、MKV 和 WebM</span>
      </div>
      <slot />
    </div>
    <div v-if="file" class="source-row report" aria-live="polite">
      <span v-if="busy">正在读取编码与时长…</span>
      <span v-else-if="error" class="error">{{ error }}</span>
      <details v-else-if="report">
        <summary>{{ details }}</summary>
        <p>{{ report.format?.format_long_name }}{{ report.format?.bit_rate ? ' · 总码率约 ' + Math.round(report.format.bit_rate / 1000) + ' kb/s' : '' }}</p>
        <p v-for="(stream, index) in tracks" :key="stream.index">{{ asTrack(stream, index) }}</p>
      </details>
      <el-button v-if="!busy" size="small" text @click="inspect">重新检查</el-button>
    </div>
  </section>
</template>

<style scoped>
.inspection {
  margin-bottom: 18px;
  padding: 14px 16px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-base);
}
.source-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.source-row > div {
  min-width: 0;
}
.source-row strong,
.source-row span {
  display: block;
}
.source-row strong {
  color: var(--ppx-text-primary);
  font-size: 14px;
}
.source-row > div > span {
  margin-top: 4px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.report {
  margin-top: 12px;
  border-top: 1px solid var(--ppx-glass-border);
  padding-top: 10px;
  font-variant-numeric: tabular-nums;
}
.report p {
  margin: 8px 0 0;
}
summary {
  cursor: pointer;
}
.error {
  color: var(--el-color-danger);
}
</style>
