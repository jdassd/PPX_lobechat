<script setup>
import { computed, onDeactivated, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { extractFailedTaskFiles, useFailedTaskRecovery, taskItemRows } from '../../utils/taskRecovery'
import { fileIdentity } from '../../utils/inputOrigins.mjs'
import ResultActions from './ResultActions.vue'

const props = defineProps({ task: { type: Object, required: true } })
const emit = defineEmits(['inspect'])
const visible = ref(false)
const { pending, cancel, recover } = useFailedTaskRecovery()
const page = ref(1)
const filter = ref('all')
const query = ref('')
const checked = ref(new Set())
const labels = { success: '成功', failed: '失败', skipped: '跳过', canceled: '已取消', interrupted: '已中断', pending: '待处理' }
const rows = computed(() => taskItemRows(props.task))
const counts = computed(() => {
  const result = {}
  for (const row of rows.value) result[row.status] = (result[row.status] || 0) + 1
  return result
})
const failedFiles = computed(() => extractFailedTaskFiles(props.task))
const recoverable = computed(() => new Set(failedFiles.value.map(fileIdentity)))
const canRecover = (row) => row.status === 'failed' && recoverable.value.has(fileIdentity(row.input))
const filtered = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return rows.value.filter((row) => (filter.value === 'all' || row.status === filter.value) && (!keyword || [row.input, row.message, ...row.outputs.map((item) => item?.path)].join(' ').toLowerCase().includes(keyword)))
})
const paged = computed(() => filtered.value.slice((page.value - 1) * 25, page.value * 25))
const matching = computed(() => new Set(filtered.value.filter(canRecover).map((row) => fileIdentity(row.input))))
// Keep the task's input order across pages and searches, including when the
// backend reports a Windows path with a different case or slash convention.
const selected = computed(() => failedFiles.value.filter((path) => checked.value.has(fileIdentity(path))))
const hidden = computed(() => selected.value.filter((path) => !matching.value.has(fileIdentity(path))).length)
watch([filter, query], () => {
  page.value = 1
})
const show = () => {
  emit('inspect')
  visible.value = true
}
const close = () => {
  cancel()
  visible.value = false
  checked.value.clear()
  page.value = 1
  filter.value = 'all'
  query.value = ''
}
onDeactivated(close)
watch(() => props.task.id, close, { flush: 'sync' })
const selectMatching = () => {
  checked.value = new Set([...checked.value, ...matching.value])
}
const toggle = (path, value) => {
  const key = fileIdentity(path)
  if (value) checked.value.add(key)
  else checked.value.delete(key)
}
const recoverFailed = async () => {
  const files = selected.value
  if (!visible.value || !files.length || pending.value) return
  const res = await recover(props.task, files, () => visible.value && files.every((path) => recoverable.value.has(fileIdentity(path))))
  if (res.canceled) return
  if (!res.ok) return ElMessage.warning(res.message)
  close()
  ElMessage.success(res.message)
}
</script>

<template>
  <el-button v-if="rows.length" text @click="show">逐项检查（{{ rows.length }}）</el-button>
  <el-dialog v-model="visible" title="逐项处理结果" width="min(1000px, 92vw)" top="6vh" append-to-body destroy-on-close @close="close">
    <div class="item-tools">
      <el-select v-model="filter" aria-label="逐项状态" style="width: 160px">
        <el-option :label="'全部结果（' + rows.length + '）'" value="all" />
        <el-option v-for="(label, status) in labels" :key="status" :label="label + '（' + (counts[status] || 0) + '）'" :value="status" :disabled="!counts[status]" />
      </el-select>
      <el-input v-model="query" clearable placeholder="搜索输入、错误或产物" aria-label="搜索逐项记录" />
    </div>
    <template v-if="failedFiles.length">
      <div class="item-tools">
        <el-button size="small" :disabled="!!pending || !matching.size" @click="selectMatching">勾选全部匹配的失败文件（{{ matching.size }}）</el-button>
        <el-button size="small" text :disabled="!!pending || !checked.size" @click="checked.clear()">清空勾选</el-button>
        <el-button type="primary" size="small" :disabled="!selected.length" :loading="!!pending" @click="recoverFailed">带所选失败项修正（{{ selected.length }}）</el-button>
      </div>
      <p class="item-hint" role="status">
        翻页和筛选保留勾选。<strong v-if="hidden">当前筛选外还有 {{ hidden }} 个已选文件。</strong>修正会替换原工具的输入并恢复可用参数，需手动运行。
      </p>
    </template>
    <el-table :data="paged" max-height="50vh" empty-text="没有匹配的记录">
      <el-table-column v-if="failedFiles.length" width="48">
        <template #default="{ row }">
          <el-checkbox v-if="canRecover(row)" :disabled="!!pending" :aria-label="'选择失败文件 ' + row.input" :model-value="checked.has(fileIdentity(row.input))" @change="toggle(row.input, $event)" />
        </template>
      </el-table-column>
      <el-table-column prop="input" label="输入" min-width="200" show-overflow-tooltip />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : 'info'">{{ labels[row.status] || row.status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="message" label="说明" min-width="200" show-overflow-tooltip />
      <el-table-column label="结果" width="190">
        <template #default="{ row }"><ResultActions v-if="row.outputs.length && !pending" :assets="row.outputs" :source-task-id="task.id" @sent="close" /></template>
      </el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" :page-size="25" :total="filtered.length" :pager-count="5" layout="total, prev, pager, next" />
  </el-dialog>
</template>

<style scoped>
.item-tools {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
  margin-bottom: 12px;
}
.item-tools .el-input {
  flex: 1 1 180px;
}
.item-tools .el-button + .el-button {
  margin-left: 0;
}
.item-hint {
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--ppx-text-secondary);
}
</style>
