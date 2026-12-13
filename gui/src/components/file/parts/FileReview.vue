<script setup>
import { computed, ref, watch } from 'vue'
import { openPath, readableSize } from './useFileBatch'

const props = defineProps({
  rows: { type: Array, required: true },
  selected: { type: Set, required: true },
  previewing: Boolean,
  disabled: Boolean,
  skippedLinks: { type: Number, default: 0 },
  skippedInternal: { type: Number, default: 0 },
  hideTarget: Boolean,
  title: { type: String, default: '' },
  sourceLabel: { type: String, default: '原文件' },
  targetLabel: { type: String, default: '目标文件' },
  allowOpen: { type: Boolean, default: true }
})
const emit = defineEmits(['update:selected'])
const keyword = ref('')
const filter = ref('all')
const page = ref(1)
const pageSize = 40
const labels = { pending: '可执行', skipped: '跳过', failed: '失败', done: '完成' }
const types = { pending: 'primary', skipped: 'info', failed: 'danger', done: 'success' }
const name = (path) => path?.split(/[\\/]/).pop() || '—'
const parent = (path) => path?.slice(0, -name(path).length) || ''
const isSelected = (row) => props.selected.has(row.index)
const count = (status) => props.rows.filter((row) => row.status === status).length
const counts = computed(() => ({ pending: count('pending'), skipped: count('skipped'), failed: count('failed'), done: count('done') }))
const totalSize = computed(() => props.rows.reduce((sum, row) => sum + ((props.previewing ? isSelected(row) : row.status === 'done') ? row.size || 0 : 0), 0))
const hasSize = computed(() => props.rows.some((row) => Number.isFinite(row.size)))
const filtered = computed(() => {
  const search = keyword.value.trim().toLocaleLowerCase()
  return props.rows.filter((row) => {
    if (filter.value === 'active' && !(props.previewing ? row.fingerprint : row.status === 'done')) return false
    if (filter.value === 'issues' && !['skipped', 'failed'].includes(row.status)) return false
    if (filter.value === 'selected' && !isSelected(row)) return false
    return !search || [row.from, row.to, row.reason, row.category].some((part) => part?.toLocaleLowerCase().includes(search))
  })
})
const eligible = computed(() => filtered.value.filter((row) => row.fingerprint))
const checkedCount = computed(() => eligible.value.reduce((sum, row) => sum + Number(isSelected(row)), 0))
const visible = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const update = (items, checked) => {
  const next = new Set(props.selected)
  for (const row of items) {
    if (!row.fingerprint) continue
    if (checked) next.add(row.index)
    else next.delete(row.index)
  }
  emit('update:selected', next)
}
watch(
  () => props.rows,
  () => {
    keyword.value = ''
    filter.value = 'all'
    page.value = 1
  }
)
watch([keyword, filter], () => {
  page.value = 1
})
watch(
  () => filtered.value.length,
  (length) => {
    page.value = Math.min(page.value, Math.max(1, Math.ceil(length / pageSize)))
  }
)
</script>

<template>
  <section v-if="rows.length" class="file-review" :aria-label="title || (previewing ? '预览清单' : '处理明细')">
    <div class="review-counts" aria-live="polite">
      <strong>{{ title || (previewing ? '预览清单' : '处理明细') }} · {{ rows.length }} 项</strong>
      <span v-if="previewing">已选 {{ selected.size }} / {{ counts.pending }} 项</span>
      <span v-else>完成 {{ counts.done }} 项</span>
      <span v-if="hasSize">{{ readableSize(totalSize) }}</span>
      <span v-if="counts.skipped">跳过 {{ counts.skipped }}</span>
      <span v-if="counts.failed" class="danger">失败 {{ counts.failed }}</span>
      <span v-if="skippedLinks">另排除 {{ skippedLinks }} 个链接</span>
      <span v-if="skippedInternal">已排除 {{ skippedInternal }} 个回收、历史或任务临时项</span>
    </div>
    <div class="review-tools">
      <el-input v-model="keyword" size="small" clearable placeholder="在路径或原因中筛选" aria-label="筛选明细" />
      <el-select v-model="filter" size="small" aria-label="按处理状态筛选">
        <el-option value="all" label="全部状态" />
        <el-option value="active" :label="previewing ? '可执行' : '已完成'" />
        <el-option v-if="previewing" value="selected" label="已选中" />
        <el-option value="issues" label="跳过与失败" />
      </el-select>
      <template v-if="previewing">
        <el-checkbox :model-value="eligible.length > 0 && checkedCount === eligible.length" :indeterminate="checkedCount > 0 && checkedCount < eligible.length" :disabled="!eligible.length || disabled" @change="update(eligible, $event)">全选筛选项（{{ eligible.length }}）</el-checkbox>
        <el-button link type="primary" :disabled="!selected.size || disabled" @click="emit('update:selected', new Set())">清空全部选择</el-button>
      </template>
    </div>
    <p v-if="previewing && selected.size > checkedCount" class="outside">另有 {{ selected.size - checkedCount }} 个已选文件被筛选隐藏，执行时仍会处理。</p>
    <p v-else-if="previewing && counts.pending && !selected.size" class="outside">当前没有勾选文件。可逐项勾选，或用“全选筛选项”选择当前范围。</p>
    <el-table :data="visible" max-height="360" size="small" border empty-text="没有符合条件的记录">
      <el-table-column v-if="previewing" width="44" align="center">
        <template #default="{ row }">
          <el-checkbox :model-value="isSelected(row)" :disabled="disabled || !row.fingerprint" :aria-label="'选中 ' + row.from" @change="update([row], $event)" />
        </template>
      </el-table-column>
      <el-table-column :label="sourceLabel" min-width="165">
        <template #default="{ row }">
          <button v-if="allowOpen && previewing" type="button" class="path-text path-action" :title="row.from" @click="openPath(row.from)">{{ name(row.from) }}</button>
          <span v-else class="path-text" :title="row.from">{{ name(row.from) }}</span>
          <small class="path-text" :title="row.from">{{ parent(row.from) }}</small>
        </template>
      </el-table-column>
      <el-table-column v-if="!hideTarget" :label="targetLabel" min-width="165">
        <template #default="{ row }">
          <button v-if="allowOpen && row.to && row.status === 'done'" type="button" class="path-text path-action" :title="row.to" @click="openPath(row.to)">{{ name(row.to) }}</button>
          <span v-else class="path-text" :title="row.to">{{ name(row.to) }}</span>
          <small class="path-text" :title="row.to">{{ row.category || parent(row.to) }}</small>
        </template>
      </el-table-column>
      <el-table-column v-if="hasSize" label="大小" width="95" align="right">
        <template #default="{ row }">{{ readableSize(row.size) }}</template>
      </el-table-column>
      <el-table-column label="状态与原因" min-width="135">
        <template #default="{ row }">
          <el-tag size="small" :type="types[row.status]" effect="plain">{{ labels[row.status] }}</el-tag>
          <small v-if="row.reason" class="reason">{{ row.reason }}</small>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-if="filtered.length > pageSize" v-model:current-page="page" small :total="filtered.length" :page-size="pageSize" :pager-count="5" layout="total, prev, pager, next, jumper" aria-label="明细分页" />
  </section>
</template>

<style scoped>
.file-review {
  min-width: 0;
  margin-top: 16px;
  border-top: 1px solid var(--ppx-glass-border);
  padding-top: 14px;
}
.review-counts,
.review-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  align-items: center;
  margin-bottom: 10px;
  font-size: 13px;
}
.review-counts span,
small {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.review-counts .danger {
  color: var(--el-color-danger);
}
.review-tools :deep(.el-input) {
  max-width: 215px;
}
.review-tools :deep(.el-select) {
  width: 125px;
}
.review-tools :deep(.el-checkbox) {
  margin-right: 0;
}
.outside {
  color: var(--el-color-warning-dark-2);
  font-size: 12px;
}
.path-text {
  display: block;
  width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.path-action {
  color: var(--el-color-primary);
  background: transparent;
  padding: 0;
  font: inherit;
  cursor: pointer;
  border: 0;
  text-align: left;
}
.path-action:hover {
  text-decoration: underline;
}
.reason {
  display: block;
  overflow-wrap: anywhere;
  line-height: 1.5;
}
.file-review :deep(.el-pagination) {
  flex-wrap: wrap;
  margin-top: 10px;
}
</style>
