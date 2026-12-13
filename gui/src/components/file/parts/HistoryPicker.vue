<script setup>
import { onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { callApi } from '@/utils/pyapi'
import { ready } from './useFileBatch'

const props = defineProps({
  kind: { type: String, required: true },
  directory: { type: String, default: '' },
  disabled: Boolean
})
const emit = defineEmits(['choose'])
const open = ref(false)
const loading = ref(false)
const rows = shallowRef([])
const error = ref('')
const actions = { copy: '复制', rename: '改名', move: '移动' }
let revision = 0

function reset() {
  revision += 1
  open.value = false
  loading.value = false
  rows.value = []
  error.value = ''
}
watch(() => props.directory, reset)
onDeactivated(reset)
onBeforeUnmount(reset)

async function show() {
  if (props.disabled || loading.value || !ready()) return
  open.value = true
  loading.value = true
  rows.value = []
  error.value = ''
  const current = ++revision
  try {
    const response = await callApi('file_history_list', { kind: props.kind, directory: props.directory })
    if (current !== revision || !open.value) return
    if (!response.ok) throw new Error(response.message || '读取处理历史失败')
    rows.value = response.data.records || []
    if (response.data.errors?.length) error.value = response.data.errors.length + ' 个批次暂时无法读取。' + response.data.errors[0].error
  } catch (failure) {
    if (current === revision) error.value = failure.message || '读取处理历史失败'
  } finally {
    if (current === revision) loading.value = false
  }
}

function pick(row) {
  if (!open.value || props.disabled || !row.completed) return
  emit('choose', { directory: props.directory, transactionId: row.transactionId })
  reset()
}
</script>

<template>
  <el-button text :disabled="disabled || (kind !== 'image-rename' && !directory)" @click="show">撤销历史批次</el-button>
  <el-dialog v-model="open" append-to-body title="选择要撤销的批次" width="min(760px, 94vw)" @close="reset">
    <div v-loading="loading" class="history">
      <p>最近 20 个尚未全部撤销的批次。只撤销已完成且内容未变的项目，复制生成的副本会先与原件核对。</p>
      <el-alert v-if="error" :title="error" type="warning" :closable="false" show-icon />
      <el-table :data="rows" max-height="420" size="small" row-key="transactionId" empty-text="没有可以撤销的历史批次">
        <el-table-column label="处理时间" width="171">
          <template #default="{ row }">
            <div>{{ new Date(row.createdAt * 1000).toLocaleString() }}</div>
            <el-tag v-if="row.interrupted" type="warning" effect="plain" size="small">曾中断</el-tag>
            <small>{{ actions[row.operation] || '处理' }} · 已完成 {{ row.completed }} 项</small>
            <small v-if="row.pending || row.failed">待核对 {{ row.pending }} 项，失败 {{ row.failed }} 项</small>
          </template>
        </el-table-column>
        <el-table-column label="原路径和处理后的位置（最多 3 项）" min-width="240">
          <template #default="{ row }">
            <div v-for="item in row.examples" :key="item.from" class="example">
              <span>{{ item.from }}</span>
              <span>→ {{ item.to }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column width="84" align="center">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="disabled || !row.completed" @click="pick(row)">撤销批次</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </el-dialog>
</template>

<style scoped>
.history {
  min-height: 130px;
}
.history p {
  margin: 0 0 12px;
  line-height: 1.65;
  color: var(--ppx-text-muted);
}
.history small {
  display: block;
  font-size: 12px;
}
.example {
  white-space: normal;
  overflow-wrap: anywhere;
}
.example + .example {
  margin-top: 8px;
}
.example span {
  display: block;
}
.example span:first-child {
  color: var(--ppx-text-muted);
}
</style>
