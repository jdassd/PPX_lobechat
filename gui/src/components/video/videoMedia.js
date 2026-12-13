import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'

export const videoFilter = ['视频文件 (*.mp4;*.mov;*.avi;*.mkv;*.webm)']

export const videoPath = (file) => (typeof file === 'string' ? file : file?.path || '')

export function asTime(value) {
  if (!Number.isFinite(value) || value < 0) return '未知'
  const ms = Math.round(value * 1000)
  const whole = Math.floor(ms / 1000)
  const clock = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60]
  return clock.map((part) => String(part).padStart(2, '0')).join(':') + (ms % 1000 ? '.' + String(ms % 1000).padStart(3, '0') : '')
}

export function asSize(value) {
  const bytes = Number(value)
  if (!Number.isFinite(bytes) || bytes < 0) return ''
  if (bytes >= 1e9) return (bytes / 1e9).toFixed(2) + ' GB'
  if (bytes >= 1e6) return (bytes / 1e6).toFixed(2) + ' MB'
  if (bytes >= 1000) return (bytes / 1000).toFixed(1) + ' KB'
  return bytes + ' B'
}

export function asFrameRate(value) {
  const [num, den = 1] = String(value || '')
    .split('/')
    .map(Number)
  return den && num > 0 ? Number((num / den).toFixed(3)) + ' fps' : ''
}

export function asTrack(stream, index) {
  return ['音轨 ' + (index + 1), stream.tags?.language === 'und' ? '' : stream.tags?.language, stream.tags?.title, stream.codec_name?.toUpperCase(), stream.channels ? stream.channels + ' 声道' : '', stream.sample_rate ? stream.sample_rate + ' Hz' : '', stream.disposition?.default ? '默认' : ''].filter(Boolean).join(' · ')
}

export function parseSeconds(value) {
  const text = String(value ?? '').trim()
  if (!text) return 0
  if (!/^(?:[0-9]+:){0,2}(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$/.test(text)) return NaN
  const parts = text.split(':').map(Number)
  if (parts.slice(1).some((part) => part >= 60)) return NaN
  return parts.reduce((total, part) => total * 60 + part, 0)
}

export function clipSettings(form, duration) {
  const start = parseSeconds(form.start)
  const end = String(form.end ?? '').trim() ? parseSeconds(form.end) : null
  let error = ''
  if (!Number.isFinite(start) || (end !== null && !Number.isFinite(end))) error = '时间请填写非负秒数或 时:分:秒.毫秒，分、秒须小于 60'
  else if (end !== null && end <= start) error = '结束时间应晚于开始时间，留空表示到片尾'
  else if (duration > 0 && (start >= duration || (end !== null && end > duration + 0.001))) error = '选定范围超出视频时长'
  const length = (end ?? duration) - start
  return { start, end, duration, error, length: !error && length > 0 ? length : 0 }
}

export async function pickVideo(form, picker, defaults = {}) {
  try {
    const files = await picker()
    if (!files?.length) return
    if (files.length > 1) ElMessage.info('当前操作只处理一个视频，已使用第一个文件')
    Object.assign(form, defaults, { file: files[0] })
  } catch (error) {
    ElMessage.error(error.message || '选择视频失败')
  }
}

export function useVideoOperation(form) {
  const loading = ref(false)
  const result = shallowRef(null)
  let version = 0
  const reset = () => {
    version++
    result.value = null
  }
  watch(form, reset, { flush: 'sync' })
  onBeforeUnmount(reset)

  const run = async (submit) => {
    if (loading.value) return
    const request = version
    loading.value = true
    result.value = null
    try {
      const response = await submit()
      if (request !== version) return
      if (!response.ok) {
        const assets = response.data?.outputAssets
        if (assets?.length) result.value = { taskId: response.data.taskId, outputAssets: assets }
        throw new Error(response.message || '处理失败')
      }
      result.value = response.data
      ElMessage.success(response.message || '处理完成')
    } catch (error) {
      if (request === version) ElMessage.error(error.message || '处理失败')
    } finally {
      loading.value = false
    }
  }
  return { loading, result, run }
}
