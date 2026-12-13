<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { callApi } from '../../utils/pyapi'

const props = defineProps({
  method: { type: String, required: true },
  options: { type: Object, required: true },
  disabled: Boolean
})
const loading = ref(false)
const result = shallowRef(null)
const stale = ref(false)
const error = ref('')
const position = ref(1)
const files = computed(() => props.options.files || [props.options.file])
const current = computed(() => files.value[position.value - 1])
const path = computed(() => (typeof current.value === 'string' ? current.value : current.value?.path || ''))
const name = computed(() => path.value.split(/[\\/]/).pop())
const isCrop = computed(() => props.method === 'image_crop')
const action = computed(() => {
  if (isCrop.value) return '预览裁剪成品'
  return position.value === 1 ? '预览第一张图片的处理效果' : '预览第 ' + position.value + ' 张图片的处理效果'
})
const comparison = computed(() =>
  result.value
    ? [
        { label: '处理前', image: result.value.before, bytes: result.value.sourceBytes },
        { label: '处理后', image: result.value.after, bytes: result.value.outputBytes }
      ]
    : []
)
const previews = computed(() => comparison.value.map(({ image }) => image.preview))
const kilobytes = (value) => (value / 1024).toFixed(2) + ' KB'
const note = computed(() => Array.from(new Set([result.value?.item?.note, ...(result.value?.warnings || [])].filter(Boolean))).join('。'))

let version = 0
watch(
  () => files.value.length,
  (count) => {
    position.value = Math.max(1, Math.min(position.value, count))
  }
)
watch(
  () => [props.method, props.options, position.value],
  () => {
    version += 1
    if (result.value || loading.value) stale.value = true
    result.value = null
    error.value = ''
  },
  { deep: true, flush: 'sync' }
)
onBeforeUnmount(() => {
  version += 1
})

const preview = async () => {
  if (loading.value || props.disabled || !path.value) return
  const request = version
  loading.value = true
  result.value = null
  error.value = ''
  stale.value = false
  try {
    // Only the chosen sample enters the preview processor. The actual task
    // retains the complete, unmodified input queue and its original order.
    const options = { ...props.options, files: [path.value] }
    delete options.outputDir
    delete options.outputName
    delete options.outputPath
    const response = await callApi('image_operation_preview', { method: props.method, options })
    if (version !== request) return
    if (!response.ok) throw new Error(response.message || '无法生成预览')
    result.value = response.data
  } catch (reason) {
    if (version === request) error.value = reason?.message || '无法生成预览'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="effect-preview" aria-label="单张效果预览">
    <div class="sample-row">
      <template v-if="files.length > 1">
        <el-input-number v-model="position" size="small" :min="1" :max="files.length" :precision="0" :disabled="disabled || loading" aria-label="预览序号" />
        <span>/ {{ files.length }}</span>
        <span class="sample-name" :title="path">{{ name }}</span>
      </template>
      <el-button :disabled="disabled || !path" :loading="loading" @click="preview">{{ action }}</el-button>
      <span v-if="stale" class="stale">内容或参数已变化，请重新预览</span>
    </div>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <div v-if="result" class="comparison">
      <figure v-for="({ image, label, bytes }, index) in comparison" :key="label">
        <el-image :src="image.preview" :alt="label" fit="contain" :preview-src-list="previews" :initial-index="index" preview-teleported />
        <figcaption>
          {{ label }} {{ image.width }} × {{ image.height }} · {{ kilobytes(bytes) }}
          <span v-if="index && result.item?.quality"> · 质量 {{ result.item.quality }}</span>
        </figcaption>
      </figure>
    </div>
    <div v-if="result?.item?.targetBytes" class="target">
      目标 {{ kilobytes(result.item.targetBytes) }}
      <el-tag :type="result.item.targetMet ? 'success' : 'warning'" size="small" effect="plain">
        {{ result.item.targetMet ? '已达标' : '超出 ' + (result.outputBytes - result.item.targetBytes) + ' 字节' }}
      </el-tag>
    </div>
    <el-alert v-if="note" :title="note" :type="result?.item?.targetMet === false ? 'warning' : 'info'" :closable="false" />
  </section>
</template>

<style scoped>
.effect-preview {
  margin: 16px 0;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}
.sample-row,
.target {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.sample-name {
  min-width: 0;
  max-width: min(45%, 300px);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.stale {
  color: var(--ppx-text-muted);
}
.comparison {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr));
  gap: 12px;
}
.comparison figure {
  margin: 4px 0;
  padding: 8px;
  background: repeating-conic-gradient(#eee 0% 25%, white 0% 50%) 50% / 16px 16px;
}
.comparison :deep(.el-image) {
  width: 100%;
  height: 240px;
}
.comparison figcaption {
  background: var(--ppx-bg-base);
  padding: 8px;
  font-size: 12px;
}
</style>
