<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { callApiRaw } from '@/utils/pyapi'
import { useOcrPdfAccess } from './useOcrSession'

const props = defineProps({
  filePath: { type: String, required: true },
  sourceVersion: { type: String, required: true },
  page: { type: Object, required: true },
  box: { type: Array, default: null },
  label: { type: String, default: '' }
})
const { credentials } = useOcrPdfAccess()
const viewport = ref(null)
const preview = ref('')
const loading = ref(false)
const error = ref('')
const zoom = ref(1)
let sequence = 0
const highlight = computed(() => {
  if (!props.box?.length || !props.page.width || !props.page.height) return null
  const x = props.box.map((point) => point[0] / props.page.width)
  const y = props.box.map((point) => point[1] / props.page.height)
  const left = Math.max(0, Math.min(...x))
  const top = Math.max(0, Math.min(...y))
  return { left, top, width: Math.min(1, Math.max(...x)) - left, height: Math.min(1, Math.max(...y)) - top }
})
const markStyle = computed(() => Object.fromEntries(Object.entries(highlight.value || {}).map(([key, value]) => [key, value * 100 + '%'])))
const center = async () => {
  await nextTick()
  const node = viewport.value
  const region = highlight.value
  if (!node) return
  node.scrollLeft = region ? (region.left + region.width / 2) * node.scrollWidth - node.clientWidth / 2 : 0
  node.scrollTop = region ? (region.top + region.height / 2) * node.scrollHeight - node.clientHeight / 2 : 0
}
const load = async () => {
  const current = ++sequence
  preview.value = ''
  error.value = ''
  loading.value = true
  try {
    const data = await callApiRaw('ocr_page_preview', {
      filePath: props.filePath,
      ...credentials(props.filePath),
      page: props.page.page,
      rotation: props.page.rotation,
      sourceVersion: props.sourceVersion
    })
    if (current !== sequence) return
    if (data?.code !== 0 || !data.preview) throw new Error(data?.msg || '预览失败')
    preview.value = data.preview
  } catch (cause) {
    if (current === sequence) error.value = cause.message || '预览失败'
  } finally {
    if (current === sequence) loading.value = false
  }
}
watch(() => [props.filePath, props.sourceVersion, props.page.page, props.page.rotation], load, { immediate: true })
watch([highlight, zoom], center)
</script>

<template>
  <aside class="source-view">
    <div class="controls">
      <span>{{ label || '原图' }}</span>
      <el-button-group>
        <el-button size="small" :disabled="zoom <= 1" aria-label="缩小" @click="zoom -= 0.5">−</el-button>
        <el-button size="small" aria-label="原图适应宽度" @click="zoom = 1">{{ zoom * 100 }}%</el-button>
        <el-button size="small" :disabled="zoom >= 4" aria-label="放大" @click="zoom += 0.5">+</el-button>
      </el-button-group>
    </div>
    <div ref="viewport" class="viewport">
      <p v-if="loading">正在载入原图…</p>
      <el-alert v-else-if="error" type="warning" :closable="false">{{ error }}<el-button text @click="load">重试</el-button></el-alert>
      <div v-else-if="preview" class="page" :style="{ width: zoom * 100 + '%' }">
        <img :src="preview" :alt="'源文件第 ' + page.page + ' 页'" @load="center" />
        <span v-if="highlight" class="box" :style="markStyle" />
      </div>
    </div>
  </aside>
</template>

<style scoped>
.source-view {
  min-width: 0;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 32px;
  margin-bottom: 8px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.viewport {
  background: var(--ppx-bg-inset);
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-sm);
  overflow: auto;
  max-height: 480px;
  min-height: 120px;
  overscroll-behavior: contain;
}
.viewport p {
  font-size: 13px;
  text-align: center;
  color: var(--ppx-text-muted);
}
.page {
  position: relative;
}
.page img {
  width: 100%;
  display: block;
}
.box {
  position: absolute;
  pointer-events: none;
  outline: 2px solid #0064c8;
  background: rgb(255 208 0 / 24%);
}
</style>
