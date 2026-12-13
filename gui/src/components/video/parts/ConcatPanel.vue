<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'

import FileSelector from '@/components/shared/FileSelector.vue'
import { callApi, callTaskApi, selectInputFiles } from '@/utils/pyapi'
import { mergeFileQueue, useDraft } from '@/utils/workspace'
import { asFrameRate, asTime, useVideoOperation, videoFilter, videoPath } from '../videoMedia'
import VideoDestination from './VideoDestination.vue'
import VideoResult from './VideoResult.vue'

const form = useDraft('video/parts/ConcatPanel/form', {
  files: [],
  reencode: false,
  targetFormat: 'mp4',
  preset: 'medium',
  crf: '22',
  outputDir: '',
  outputName: ''
})
const { loading, result, run } = useVideoOperation(form)
const inspection = shallowRef(null)
const inspecting = ref(false)
const files = computed(() => form.files.map(videoPath))
const rows = computed(() => new Map((inspection.value?.files || []).map((row, index) => [files.value[index], row])))
const first = computed(() => inspection.value?.files?.[0]?.summary)
const incompatible = computed(() => !form.reencode && inspection.value?.compatible === false)
const headline = computed(() => {
  if (!inspection.value) return ''
  const duration = form.reencode ? (inspection.value.reencodeDuration ?? inspection.value.totalDuration) : inspection.value.totalDuration
  const prefix = form.files.length + ' 段 · ' + (duration ? '预计总长 ' + asTime(duration) : '部分时长未知')
  if (form.reencode) {
    const info = first.value
    return prefix + ' · 以首段为准，输出 ' + (info.width - (info.width % 2)) + ' × ' + (info.height - (info.height % 2)) + ' · ' + (asFrameRate(info.frameRate) || '30 fps')
  }
  return prefix + ' · ' + inspection.value.msg
})

async function selectFiles() {
  try {
    const selected = await selectInputFiles('video/concat', videoFilter)
    if (!selected?.length) return
    const next = mergeFileQueue(form.files, selected)
    const skipped = selected.length + form.files.length - next.length
    if (skipped) ElMessage.info('跳过 ' + skipped + ' 个重复文件')
    form.files = next
  } catch (error) {
    ElMessage.error(error.message || '添加文件失败')
  }
}

let version = 0
watch(
  [files, () => form.targetFormat],
  () => {
    version++
    inspection.value = null
    inspecting.value = false
  },
  { flush: 'sync' }
)

async function inspect() {
  if (form.files.length < 2 || inspecting.value) return
  inspecting.value = true
  inspection.value = null
  const request = version
  try {
    const response = await callApi('video_concat_preview', { files: files.value, targetFormat: form.targetFormat })
    if (request !== version) return
    if (!response.ok) throw new Error(response.message)
    inspection.value = response.data
  } catch (error) {
    if (request === version) ElMessage.error(error.message || '兼容性检查失败')
  } finally {
    if (request === version) inspecting.value = false
  }
}

function describe(row) {
  const info = row.summary
  const start = form.reencode ? (row.reencodeOffset ?? row.offset) : row.offset
  const duration = form.reencode ? (row.reencodeDuration ?? info.duration) : info.duration
  let alignment = ''
  if (form.reencode && Number.isFinite(row.audioOffset) && Math.abs(row.audioOffset) >= 0.001) {
    const seconds = Number(Math.abs(row.audioOffset).toFixed(3))
    alignment = row.audioOffset > 0 ? '音轨延后 ' + seconds + ' 秒，补静音' : '音轨提前 ' + seconds + ' 秒，裁去开头'
  }
  return [start == null ? '' : asTime(start) + ' 起', duration ? '时长 ' + asTime(duration) : '时长未知', info.width + ' × ' + info.height, info.videoCodec?.toUpperCase(), asFrameRate(info.frameRate), info.audioTracks ? info.audioTracks + ' 条音轨' : '无音轨', alignment].filter(Boolean).join(' · ')
}

function concat() {
  if (form.files.length < 2 || incompatible.value) return
  run(() =>
    callTaskApi(
      'video_concat',
      {
        files: files.value,
        reencode: form.reencode,
        targetFormat: form.targetFormat,
        preset: form.preset,
        crf: form.crf,
        outputDir: form.outputDir,
        outputName: form.outputName
      },
      form.files
    )
  )
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>按顺序合并视频</h4>
      <p>可拖放排序。合成主画面和默认音轨，其他音轨与字幕不随片段导出。</p>
    </header>
    <FileSelector v-model:files="form.files" incoming-route="video/concat" label="待拼接视频" button-text="选择视频" description="首段决定重新编码的画面尺寸和帧率" :disabled="loading" @select="selectFiles">
      <template #options="{ file }">
        <div v-if="rows.has(videoPath(file))" class="clip">
          <span>{{ describe(rows.get(videoPath(file))) }}</span>
          <strong v-if="rows.get(videoPath(file)).differences.length"> 直接复制限制 · {{ rows.get(videoPath(file)).differences.join('、') }} </strong>
        </div>
      </template>
    </FileSelector>

    <el-form :model="form" :disabled="loading" label-width="106px" class="form-block">
      <el-form-item label="输出格式">
        <div class="field-row">
          <el-select v-model="form.targetFormat" style="width: 140px">
            <el-option label="MP4" value="mp4" />
            <el-option label="MOV" value="mov" />
            <el-option label="MKV" value="mkv" />
          </el-select>
          <el-button :loading="inspecting" :disabled="form.files.length < 2" @click="inspect">检查拼接兼容性</el-button>
        </div>
      </el-form-item>
      <el-form-item v-if="inspection">
        <el-alert :type="incompatible ? 'warning' : 'info'" :closable="false" :title="headline">
          <el-button v-if="incompatible" size="small" @click="form.reencode = true">改为重新编码</el-button>
        </el-alert>
      </el-form-item>
      <el-form-item label="拼接方式">
        <el-radio-group v-model="form.reencode">
          <el-radio-button :value="false">直接复制</el-radio-button>
          <el-radio-button :value="true">重新编码</el-radio-button>
        </el-radio-group>
        <small>{{ form.reencode ? '等比缩放并补边，缺失音轨的片段补静音。' : '速度快，要求各段编码、画面参数及音轨匹配。' }}</small>
      </el-form-item>
      <el-form-item v-if="form.reencode" label="画质与速度">
        <div class="field-row">
          <el-select v-model="form.crf" style="width: 170px" aria-label="画质">
            <el-option label="高清" value="18" />
            <el-option label="均衡" value="22" />
            <el-option label="小体积" value="28" />
          </el-select>
          <el-select v-model="form.preset" style="width: 170px" aria-label="编码速度">
            <el-option label="慢速" value="slow" />
            <el-option label="标准速度" value="medium" />
            <el-option label="快速" value="fast" />
          </el-select>
        </div>
      </el-form-item>
      <VideoDestination :form="form" folder="concat" :extension="form.targetFormat" />
      <el-form-item>
        <el-button type="primary" :loading="loading" :disabled="form.files.length < 2 || incompatible || inspecting" @click="concat">开始合成</el-button>
      </el-form-item>
    </el-form>
    <VideoResult :result="result" />
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.clip {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
  gap: 3px;
  color: var(--ppx-text-secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
.clip strong {
  color: var(--el-color-warning);
}
small {
  width: 100%;
  margin-top: 6px;
  color: var(--ppx-text-muted);
  line-height: 1.6;
}
</style>
