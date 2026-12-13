<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useDraft } from '../../../utils/workspace'
import { callApi } from '@/utils/pyapi'
import { ready, useFileBatch } from './useFileBatch'
import FileReview from './FileReview.vue'

const state = useDraft('file/parts/RecyclePanel/state', { directory: '', olderThanDays: 30, conflictPolicy: 'rename' })
const batches = shallowRef([])
const batchId = ref('')
const loading = ref(false)
const listError = ref('')
const loaded = ref(false)
let revision = 0
let disposed = false
const options = () => ({ directory: state.directory, id: batchId.value, conflictPolicy: state.conflictPolicy })
const {
  busy: processing,
  error,
  previewing,
  selected,
  canExecute,
  rows,
  result,
  choose,
  execute
} = useFileBatch('file_recycle_restore', state, options, {
  confirmation: (count) => ({ title: '确认恢复文件', action: '恢复', message: '将按预览位置恢复 ' + count + ' 份文件，其余文件留在回收目录。' })
})
const busy = computed(() => loading.value || processing.value)
const batch = computed(() => batches.value.find((row) => row.id === batchId.value))

watch(
  () => state.directory,
  () => {
    revision += 1
    batches.value = []
    loaded.value = false
    batchId.value = ''
    listError.value = ''
  },
  { flush: 'sync' }
)
onBeforeUnmount(() => {
  disposed = true
  revision += 1
})

async function loadBatches(keepDetails = false) {
  if (!state.directory || busy.value || !ready()) return
  loading.value = true
  if (!keepDetails) batchId.value = ''
  listError.value = ''
  const current = ++revision
  try {
    const response = await callApi('file_recycle_list', { directory: state.directory })
    if (disposed || current !== revision) return
    if (!response.ok) throw new Error(response.message || '读取回收站失败')
    loaded.value = true
    batches.value = (response.data.batches || []).map((item) => ({
      ...item,
      createdText: new Date(item.createdAt * 1000).toLocaleString(),
      filesText: (item.files || []).join('、')
    }))
    if (response.data.errors?.length) {
      listError.value = response.data.errors.length + ' 个批次无法读取。' + response.data.errors[0].error
    }
  } catch (failure) {
    if (!disposed && current === revision) {
      batches.value = []
      listError.value = failure.message || '读取回收站失败'
    }
  } finally {
    loading.value = false
  }
}
async function chooseDirectory() {
  await choose('directory')
  if (!disposed) await loadBatches()
}
async function preview(item) {
  if (busy.value || !item?.count) return
  batchId.value = item.id
  await execute(true)
}
async function showBatch({ directory, id }) {
  if (busy.value) return ElMessage.info('回收站正在处理文件，请稍后再试')
  state.directory = directory
  await loadBatches()
  if (!disposed && directory === state.directory) await preview(batches.value.find((item) => item.id === id))
}
defineExpose({ showBatch })

async function restore() {
  await execute(false)
  if (!disposed && !previewing.value) await loadBatches(true)
}

async function purge(item) {
  if (busy.value || !state.directory || !ready()) return
  const args = { directory: state.directory, id: item?.id || '', olderThanDays: item ? 0 : state.olderThanDays }
  const current = revision
  loading.value = true
  let submitted = false
  try {
    const review = await callApi('file_recycle_purge', { ...args, dryRun: true })
    if (disposed || current !== revision) return
    if (!review.ok) throw new Error(review.message || '无法确认清理范围')
    const protectedCount = review.data.protectedCount || 0
    if (!review.data.count) {
      if (protectedCount) return ElMessage.warning('有 ' + protectedCount + ' 份文件在回收后发生变化，已保留，请先核对恢复预览。')
      return ElMessage.info('没有符合条件的回收批次')
    }
    const scope = item ? '此批次' : args.olderThanDays + ' 天前的 ' + review.data.count + ' 个批次'
    const message = '将永久清理' + scope + '中的 ' + review.data.fileCount + ' 份文件，' + review.data.sizeText + '。清理后无法恢复。' + (protectedCount ? '另有 ' + protectedCount + ' 份文件在回收后发生变化，将继续保留。' : '')
    try {
      await ElMessageBox.confirm(message, '确认永久清理', { confirmButtonText: '永久清理', cancelButtonText: '取消', type: 'error' })
    } catch {
      return
    }
    if (disposed || current !== revision) return
    submitted = true
    const response = await callApi('file_recycle_purge', { ...args, fingerprint: review.data.fingerprint })
    if (!disposed) ElMessage[response.ok ? 'success' : 'error'](response.message || '清理未完成')
  } catch (failure) {
    if (!disposed) ElMessage.error(failure.message || '清理失败')
  } finally {
    loading.value = false
    if (submitted && !disposed) await loadBatches()
  }
}
</script>

<template>
  <section class="panel recycle-panel">
    <header>
      <h4>回收与恢复</h4>
      <p>选择执行过批量删除的目录，按批次查看原路径、同名处理方式和可恢复文件。</p>
    </header>
    <el-form :model="state" label-width="100px" :disabled="busy" @submit.prevent>
      <el-form-item label="原始目录">
        <div class="field-row">
          <el-input v-model="state.directory" readonly placeholder="选择原始目录" />
          <el-button @click="chooseDirectory">选择目录</el-button>
          <el-button :disabled="!state.directory" @click="loadBatches()">刷新</el-button>
        </div>
      </el-form-item>
      <el-form-item label="恢复同名文件">
        <el-radio-group v-model="state.conflictPolicy">
          <el-radio-button value="rename">保留两份，自动编号</el-radio-button>
          <el-radio-button value="skip">跳过并保留在回收目录</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="保留天数">
        <div class="field-row">
          <el-input-number v-model="state.olderThanDays" :min="1" :max="3650" :precision="0" />
          <el-button type="danger" plain :disabled="!state.directory || !state.olderThanDays" @click="purge()">清理过期批次</el-button>
        </div>
        <small>确认后才会清理。缺少操作清单的旧批次只能单独清理。</small>
      </el-form-item>
    </el-form>
    <el-alert v-if="listError" :title="listError" type="warning" :closable="false" show-icon />
    <el-table v-loading="loading" :data="batches" border size="small" max-height="260" :empty-text="loaded ? '该目录没有 PPX 回收批次' : '选择目录或点击刷新查看批次'">
      <el-table-column prop="createdText" label="回收时间" width="167" />
      <el-table-column label="文件数" width="104">
        <template #default="{ row }">
          {{ row.count }}
          <small v-if="row.changedCount">（{{ row.changedCount }} 份有变化）</small>
        </template>
      </el-table-column>
      <el-table-column prop="sizeText" label="大小" width="92" />
      <el-table-column prop="filesText" label="原路径（前 100 项）" min-width="150" show-overflow-tooltip />
      <el-table-column label="操作" width="165" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" :disabled="busy || !row.count" @click="preview(row)">查看并恢复</el-button>
          <el-button link type="danger" :disabled="busy" @click="purge(row)">{{ row.changedCount ? '清理未变项' : '清理整批' }}</el-button>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="batch || result?.restored" class="restore-actions">
      <strong v-if="result?.restored">{{ result.msg }}</strong>
      <span v-else>{{ batch?.createdText }} · {{ batch?.count }} 份文件</span>
      <el-button v-if="batch?.count && !previewing" text type="primary" :disabled="busy" @click="preview(batch)">重新预览剩余文件</el-button>
      <el-button v-if="previewing" type="primary" :disabled="busy || !canExecute" @click="restore">恢复所选（{{ selected.size }}）</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <el-alert v-if="batch?.changedCount" title="部分文件在回收后发生变化，清理时会保留。恢复预览默认不勾选这些文件，确认内容后可手动选择。" type="warning" :closable="false" show-icon />
    <FileReview v-model:selected="selected" :rows="rows" :disabled="busy" :previewing="previewing" source-label="回收文件" target-label="恢复位置" />
  </section>
</template>

<style scoped>
.recycle-panel .field-row,
.restore-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.recycle-panel .field-row > .el-input {
  flex: 1 1 180px;
  min-width: 120px;
}
.restore-actions {
  margin-top: 16px;
  font-size: 13px;
}
.recycle-panel small {
  width: 100%;
  font-size: 12px;
  color: var(--ppx-text-muted);
}
.recycle-panel :deep(.el-alert) {
  margin: 10px 0;
}
</style>
