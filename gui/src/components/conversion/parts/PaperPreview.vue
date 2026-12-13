<script setup>
import { computed, reactive, ref, shallowRef, watch } from 'vue'
import { callApi } from '@/utils/pyapi'

const props = defineProps({
  options: { type: Object, required: true },
  disabled: Boolean
})
const page = ref(1)
const result = shallowRef(null)
const busy = ref(false)
const checked = reactive(new Map())
// Only the in-memory queue carries reviewed page versions. A preset or
// workflow can reuse layout settings without inheriting file identities.
defineExpose({ busy, fingerprints: () => Object.fromEntries(checked) })
const problem = ref('')
const total = computed(() => Math.ceil(props.options.files.length / props.options.perPage))
let generation = 0
watch(
  () => props.options,
  () => {
    generation++
    checked.clear()
    result.value = null
    problem.value = ''
    page.value = Math.min(page.value || 1, total.value || 1)
  },
  { flush: 'sync' }
)

const preview = async (number = page.value) => {
  if (busy.value || props.disabled || !total.value) return
  busy.value = true
  page.value = Math.max(1, Math.min(number || 1, total.value))
  const stamp = ++generation
  problem.value = ''
  result.value = null
  try {
    const response = await callApi('image_to_pdf', { ...props.options, dryRun: true, previewPage: page.value })
    if (generation !== stamp) return
    if (!response.ok || !response.data?.preview) throw new Error(response.message || '预览生成失败')
    result.value = response.data
    if (response.data.pageFingerprint) checked.set(response.data.previewPage, response.data.pageFingerprint)
  } catch (error) {
    if (generation === stamp) problem.value = error.message || '预览生成失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="paper-preview">
    <div class="preview-bar">
      <el-button :disabled="disabled || !total" :loading="busy" @click="preview()">{{ result ? '更新预览' : '预览排版' }}</el-button>
      <template v-if="total > 1">
        <el-button text size="small" :disabled="busy || disabled || page <= 1" @click="preview(page - 1)">上一页</el-button>
        <el-input-number v-model="page" aria-label="预览页码" :controls="false" size="small" :min="1" :max="total" :precision="0" :disabled="busy || disabled" @change="preview" />
        <span>/ {{ total }} 页</span>
        <el-button text size="small" :disabled="busy || disabled || page >= total" @click="preview(page + 1)">下一页</el-button>
      </template>
      <small v-else>{{ total ? '共 1 页' : '添加图片后可查看预览' }}</small>
      <small v-if="checked.size" role="status">已预览 {{ checked.size }} 页，导出时将核对这些页面的源图。</small>
    </div>
    <el-alert v-if="problem" :title="problem" type="warning" :closable="false" />
    <figure v-if="result">
      <el-image :src="result.preview" :preview-src-list="[result.preview]" preview-teleported fit="contain" :alt="'第 ' + result.previewPage + ' 页排版预览'" />
      <figcaption>
        <strong>第 {{ result.previewPage }} 页 · {{ result.previewCount }} 张图片</strong>
        <span>{{ +result.pageWidthMm.toFixed(1) }} × {{ +result.pageHeightMm.toFixed(1) }} 毫米</span>
        <span>{{ result.rows }} 行 × {{ result.columns }} 列</span>
        <span>每格 {{ +result.cellWidthMm.toFixed(1) }} × {{ +result.cellHeightMm.toFixed(1) }} 毫米</span>
        <span v-for="warning in result.warnings" :key="warning">{{ warning }}</span>
        <small>图片最高 {{ result.imageDpi }} DPI · {{ result.paperQuality === 'graphics' ? 'PNG' : 'JPEG' }} · 点击可放大</small>
      </figcaption>
    </figure>
  </div>
</template>

<style scoped>
.paper-preview,
.paper-preview figure {
  display: grid;
  gap: 12px;
}
.preview-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
}
.preview-bar .el-input-number {
  width: 68px;
}
.preview-bar .el-button {
  margin: 0;
}
.preview-bar small,
figcaption small {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
figure {
  margin: 0;
  grid-template-columns: minmax(0, 3fr) minmax(140px, 2fr);
  align-items: center;
  background: var(--ppx-bg-inset);
  border-radius: 10px;
  padding: 16px;
}
figure .el-image {
  justify-self: center;
  max-width: 100%;
  width: 100%;
  height: clamp(140px, 30vh, 330px);
}
figcaption {
  display: grid;
  gap: 8px;
  font-size: 13px;
  overflow-wrap: anywhere;
}
figcaption strong {
  color: var(--ppx-text-primary);
}
@media (max-width: 600px) {
  figure {
    grid-template-columns: 1fr;
  }
}
</style>
