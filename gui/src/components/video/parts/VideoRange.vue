<script setup>
import { computed, onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { callApi } from '@/utils/pyapi'
import { asTime, videoPath } from '../videoMedia'

const props = defineProps({
  file: { type: [Object, String], default: null },
  active: { type: Boolean, default: true },
  start: { type: String, default: '' },
  end: { type: String, default: '' },
  selection: { type: Object, required: true },
  audioTrack: { type: Number, default: 0 },
  requireAudio: Boolean,
  disabled: Boolean
})
const emit = defineEmits(['update:start', 'update:end'])
const player = ref(null)
const preview = shallowRef(null)
const playhead = ref(0)
const busy = ref(false)
const durationMs = computed(() => Math.round((props.selection.duration || 0) * 1000))
const previewEnd = computed(() => {
  if (!preview.value) return 0
  const end = preview.value.previewStart + preview.value.previewDuration
  return props.selection.duration ? Math.min(end, props.selection.duration) : end
})
const range = computed(() => {
  const { start, end } = props.selection
  const low = Number.isFinite(start) ? Math.min(durationMs.value, Math.round(start * 1000)) : 0
  const high = Number.isFinite(end) ? Math.min(durationMs.value, Math.round(end * 1000)) : durationMs.value
  return [low, Math.max(low, high)]
})
const asMs = (ms) => asTime(ms / 1000)

function setRange(values) {
  if (!Array.isArray(values)) return
  const changed = values[0] !== range.value[0] ? values[0] : values[1]
  emit('update:start', asMs(values[0]))
  emit('update:end', values[1] >= durationMs.value ? '' : asMs(values[1]))
  if (player.value && preview.value && changed / 1000 >= preview.value.previewStart && changed / 1000 <= previewEnd.value) {
    player.value.currentTime = changed / 1000 - preview.value.previewStart
  }
}

let version = 0
function resetPreview() {
  version++
  player.value?.pause()
  preview.value = null
  busy.value = false
  playhead.value = 0
}
watch([() => props.file, () => props.audioTrack], resetPreview)
watch(
  () => props.active,
  (active) => {
    if (!active) player.value?.pause()
  }
)
onDeactivated(() => player.value?.pause())
onBeforeUnmount(resetPreview)

async function previewAtEnd(atEnd) {
  if (!props.file || busy.value) return
  const selection = props.selection
  const start = atEnd ? Math.max(selection.start, (selection.end ?? selection.duration) - 15) : selection.start
  if (!Number.isFinite(start) || (selection.duration && start >= selection.duration)) return
  const stop = selection.end ?? selection.duration
  const duration = stop > start ? Math.min(15, stop - start) : 15
  resetPreview()
  const request = version
  busy.value = true
  try {
    const response = await callApi('video_preview', {
      filePath: videoPath(props.file),
      start,
      duration,
      audioTrack: props.audioTrack,
      requireAudio: props.requireAudio
    })
    if (request !== version) return
    if (!response.ok || !response.data?.preview) throw new Error(response.message || '预览失败')
    preview.value = response.data
    playhead.value = response.data.previewStart
  } catch (error) {
    if (request === version) ElMessage.error(error.message || '预览失败')
  } finally {
    if (request === version) busy.value = false
  }
}

function syncPlayhead() {
  if (!player.value || !preview.value) return
  playhead.value = Math.min(previewEnd.value, preview.value.previewStart + player.value.currentTime)
}

function mark(side) {
  syncPlayhead()
  player.value?.pause()
  emit(side === 'start' ? 'update:start' : 'update:end', asTime(playhead.value))
}

function resetRange() {
  emit('update:start', '00:00:00')
  emit('update:end', '')
}
</script>

<template>
  <section class="range">
    <div class="toolbar">
      <strong>{{ selection.length ? '已选 ' + asTime(selection.length) : '选取片段' }}</strong>
      <el-button size="small" text :disabled="disabled" @click="resetRange">选取全片</el-button>
    </div>
    <el-slider v-if="durationMs" class="timeline" range :min="0" :max="durationMs" :step="1" :model-value="range" :format-tooltip="asMs" :disabled="disabled" aria-label="完整视频时间轴" @update:model-value="setRange" />
    <div class="time-fields">
      <el-input :model-value="start" placeholder="00:00:00.000" :disabled="disabled" aria-label="开始时间" @update:model-value="emit('update:start', $event)">
        <template #prepend>入点</template>
      </el-input>
      <el-input :model-value="end" placeholder="留空至片尾" :disabled="disabled" clearable aria-label="结束时间" @update:model-value="emit('update:end', $event)">
        <template #prepend>出点</template>
      </el-input>
    </div>
    <p v-if="selection.error" class="error" role="alert">{{ selection.error }}</p>
    <p v-else>可输入秒数或时分秒，如 12.5 或 00:00:12.500。滑块始终对应完整视频。</p>
    <div v-if="file" class="toolbar controls">
      <el-button size="small" :loading="busy" :disabled="disabled || !!selection.error" @click="previewAtEnd(false)">从入点预览</el-button>
      <el-button size="small" :disabled="disabled || busy || !!selection.error || !selection.length" @click="previewAtEnd(true)">预览出点前片段</el-button>
      <span v-if="preview">当前预览 {{ asTime(preview.previewStart) }} 至 {{ asTime(previewEnd) }}</span>
      <span v-else>每次最多生成 15 秒预览</span>
    </div>
    <template v-if="preview">
      <video ref="player" :src="preview.preview" controls preload="metadata" @seeked="syncPlayhead" @timeupdate="syncPlayhead" @error="ElMessage.error('当前系统播放器无法播放预览，可直接输入时间导出')" />
      <div class="toolbar controls">
        <span>原片位置 {{ asTime(playhead) }}</span>
        <el-button size="small" :disabled="disabled" @click="mark('start')">设为入点</el-button>
        <el-button size="small" :disabled="disabled" @click="mark('end')">设为出点</el-button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.range {
  margin-bottom: 20px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}
.toolbar strong {
  color: var(--ppx-text-primary);
}
.toolbar :deep(.el-button + .el-button) {
  margin-left: 0;
}
.controls {
  justify-content: flex-start;
}
.timeline {
  width: calc(100% - 24px);
  margin: 4px auto;
}
.time-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr));
  gap: 10px;
  margin-top: 8px;
}
p {
  margin: 6px 0 12px;
  font-size: 12px;
}
.error {
  color: var(--el-color-danger);
}
video {
  display: block;
  width: 100%;
  max-height: 285px;
  margin: 12px 0 8px;
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-ink);
}
</style>
