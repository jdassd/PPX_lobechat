<script setup>
import { computed, ref, watch } from 'vue'
import ResultActions from '@/components/shared/ResultActions.vue'
import { openPath, readableSize } from '../../file/parts/useFileBatch'

const props = defineProps({ result: { type: Object, required: true }, compressed: Boolean, disabled: Boolean })
const emit = defineEmits(['retry'])
const page = ref(1)
const issuesOnly = ref(false)
const pageSize = 30
const filename = (path) => path?.split(/[\\/]/).pop() || '—'
const outputs = computed(() => props.result.items || [])
const failures = computed(() => props.result.failures || [])
const missed = computed(() => outputs.value.filter((item) => item.targetMet === false))
const target = computed(() => outputs.value[0]?.targetBytes || 0)
const delta = computed(() => outputs.value.reduce((sum, item) => sum + (item.originalBytes || 0) - (item.outputBytes || 0), 0))
const rows = computed(() => [...failures.value.map((item) => ({ source: item.input, error: item.error })), ...(issuesOnly.value ? missed.value : outputs.value)])
const visible = computed(() => rows.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch(
  () => props.result,
  () => {
    issuesOnly.value = false
    page.value = 1
  }
)
watch(issuesOnly, () => {
  page.value = 1
})
</script>

<template>
  <section class="image-results" aria-label="图片处理结果" aria-live="polite">
    <div class="results-heading">
      <strong>已生成 {{ outputs.length }} 张</strong>
      <span v-if="target">目标 {{ readableSize(target) }} · 达标 {{ outputs.length - missed.length }} 张</span>
      <span v-if="compressed && outputs.length">{{ delta >= 0 ? '共减小' : '共增加' }} {{ readableSize(Math.abs(delta)) }}</span>
      <span v-if="missed.length" class="attention">超出目标 {{ missed.length }} 张</span>
      <span v-if="failures.length" class="failure">失败 {{ failures.length }} 张</span>
      <el-checkbox v-if="failures.length || missed.length" v-model="issuesOnly" :disabled="disabled">只看需核对项</el-checkbox>
      <el-button v-if="outputs.length && result.outputDir" text type="primary" @click="openPath(result.outputDir)">打开目录</el-button>
    </div>
    <div v-if="missed.length" class="retry">
      <span>已保留未达标的副本。可调整最低质量，或允许等比缩小。</span>
      <el-button
        size="small"
        :disabled="disabled"
        @click="
          emit(
            'retry',
            missed.map((item) => item.source)
          )
        "
        >队列仅保留未达标原图</el-button
      >
    </div>
    <el-table :data="visible" border size="small" max-height="340" empty-text="没有需核对的图片">
      <el-table-column label="原图与成品" min-width="180">
        <template #default="{ row }">
          <span class="source" :title="row.source">{{ filename(row.source) }}</span>
          <button v-if="row.output" type="button" class="output" :title="row.output" @click="openPath(row.output)">{{ filename(row.output) }}</button>
        </template>
      </el-table-column>
      <el-table-column label="尺寸（像素）" min-width="125">
        <template #default="{ row }">
          <span v-if="row.dimensions">{{ row.dimensions }}</span>
          <span v-else-if="row.width">{{ row.width }} × {{ row.height }}</span>
          <small v-if="row.stampWidth">水印 {{ row.stampWidth }} × {{ row.stampHeight }}</small>
        </template>
      </el-table-column>
      <el-table-column v-if="compressed" label="原图 → 成品" min-width="140">
        <template #default="{ row }">
          <span v-if="row.output">{{ row.originalSize }} → {{ row.compressedSize }}</span>
          <small v-if="row.output">{{ row.outputFormat?.toUpperCase() }} · {{ row.copiedOriginal ? '原样另存' : row.quality ? '质量 ' + row.quality : '无损压缩' }}{{ row.alphaPreserved ? ' · 保留透明' : '' }}</small>
        </template>
      </el-table-column>
      <el-table-column label="处理结果" min-width="125">
        <template #default="{ row }">
          <el-tag v-if="row.error" type="danger" effect="plain" size="small">失败</el-tag>
          <el-tag v-else-if="row.targetMet === false" type="warning" effect="plain" size="small">超出 {{ readableSize(row.outputBytes - row.targetBytes) }}</el-tag>
          <el-tag v-else type="success" effect="plain" size="small">{{ row.targetBytes ? '达标' : '已生成' }}</el-tag>
          <small v-if="row.note || row.error">{{ row.note || row.error }}</small>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="rows.length > pageSize" v-model:current-page="page" small layout="total, prev, pager, next" :total="rows.length" :page-size="pageSize" :pager-count="5" />
    <ResultActions v-if="result.outputAssets?.length" :assets="result.outputAssets" :source-task-id="result.taskId || ''" />
  </section>
</template>

<style scoped>
.image-results {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  min-width: 0;
  margin-top: 12px;
}
.results-heading,
.retry {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
  font-size: 13px;
}
.source,
.output,
small {
  display: block;
  overflow-wrap: anywhere;
}
.source,
small {
  color: var(--ppx-text-muted);
}
small {
  margin-top: 4px;
  font-size: 12px;
}
.output {
  max-width: 100%;
  padding: 0;
  border: 0;
  background: none;
  color: var(--el-color-primary);
  text-align: left;
  cursor: pointer;
}
.output:hover {
  text-decoration: underline;
}
.attention {
  color: var(--el-color-warning-dark-2);
}
.failure {
  color: var(--el-color-danger);
}
</style>
