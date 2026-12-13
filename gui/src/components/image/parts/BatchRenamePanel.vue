<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { fileIdentity, toFileObjects, useDraft } from '@/utils/workspace'
import { callApi, callTaskApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '../../shared/FileSelector.vue'
import ResultActions from '../../shared/ResultActions.vue'
import FileReview from '../../file/parts/FileReview.vue'
import HistoryPicker from '../../file/parts/HistoryPicker.vue'
import { openPath } from '../../file/parts/useFileBatch'
import { pathOf, useImageBatch } from './useImageBatch'

const props = defineProps({ supportedFormats: { type: Object, required: true } })
const form = useDraft('image/parts/BatchRenamePanel/form', {
  files: [],
  mode: 'sequence',
  prefix: 'img_',
  suffix: '',
  digits: 3,
  startIndex: 1,
  increment: 1,
  pattern: '{name}_{index}',
  dateSource: 'now',
  timestampFormat: '%Y%m%d_%H%M%S',
  copyMode: true,
  conflictPolicy: 'skip',
  outputDir: ''
})
const transactionId = ref('')
const selected = shallowRef(new Set())
const { options, busy, activity, result, error, guarded, appendFiles, chooseDir, process } = useImageBatch(form, () => ({
  mode: form.mode,
  ...(form.mode === 'custom' ? { pattern: form.pattern } : { prefix: form.prefix, suffix: form.suffix }),
  ...(form.mode !== 'sequence' ? { dateSource: form.dateSource, timestampFormat: form.timestampFormat } : {}),
  digits: form.digits,
  startIndex: form.startIndex,
  increment: form.increment,
  copyMode: form.copyMode,
  conflictPolicy: form.conflictPolicy
}))
const rows = computed(() => result.value?.previewRows || [])
const previewing = computed(() => !!result.value?.dryRun)
const valid = computed(() => form.files.length && [form.startIndex, form.increment, form.digits].every(Number.isInteger) && (form.mode !== 'custom' || form.pattern.trim()))
watch(
  result,
  () => {
    selected.value = new Set(previewing.value ? rows.value.filter((row) => row.fingerprint).map((row) => row.index) : [])
  },
  { flush: 'sync' }
)
const selectFiles = () => appendFiles(() => selectInputFiles('image/rename', props.supportedFormats.imageFilter))
const preview = () =>
  process('preview', () =>
    callApi('image_batch_rename', {
      ...options.value,
      outputDir: form.copyMode ? form.outputDir : '',
      dryRun: true
    })
  )

// Follow the actual names after an in-place operation without carrying origins
// for the retired paths into a future task.
function followRenames(data) {
  const changes = new Map((data.previewRows || []).filter((row) => row.status === 'done' && row.to).map((row) => [fileIdentity(row.from), row.to]))
  if (!changes.size) return
  form.files = form.files.map((file) => {
    const next = changes.get(fileIdentity(pathOf(file)))
    return next ? toFileObjects([next])[0] : file
  })
  result.value = data
}

const confirmAction = (message, title, action) =>
  guarded('confirm', async () => {
    try {
      await ElMessageBox.confirm(message, title, { confirmButtonText: action, cancelButtonText: '取消', type: 'warning' })
      return true
    } catch {
      return false
    }
  })

async function execute() {
  if (!previewing.value || !selected.value.size || busy.value) return
  const approved = rows.value.filter((row) => row.fingerprint && selected.value.has(row.index))
  const files = approved.map((row) => form.files[row.index])
  const copy = form.copyMode
  if (!copy && !(await confirmAction('将更改 ' + files.length + ' 张原图的文件名。可以通过历史批次撤销。', '确认原地改名', '更改原名'))) return
  const payload = {
    ...options.value,
    files: files.map(pathOf),
    outputDir: copy ? result.value.outputDir : '',
    dryRun: false,
    review: {
      moment: result.value.moment,
      count: form.files.length,
      selected: approved.map((row) => [row.index, row.fingerprint]),
      names: Object.fromEntries(approved.map((row) => [row.index, row.to.split(/[\\/]/).pop()]))
    }
  }
  const data = await process('run', () => callTaskApi('image_batch_rename', payload, files))
  if (data?.transactionId) transactionId.value = data.transactionId
  if (data && !copy) followRenames(data)
}

async function undo(record) {
  const id = record?.transactionId || transactionId.value
  if (!id || busy.value) return
  const accepted = await confirmAction('原地改名会恢复原名，复制操作仅移除仍有相同原件的副本。已修改或冲突的文件会保留。', '确认撤销该批次', '撤销')
  if (!accepted) return
  const data = await process('undo', () => callApi('image_batch_rename_undo', { transactionId: id }))
  if (!data) return
  if (!data.skipped?.length && transactionId.value === id) transactionId.value = ''
  followRenames(data)
}
</script>

<template>
  <section class="panel image-rename">
    <header>
      <h4>图片批量命名</h4>
      <p>按文件队列顺序编号。拖动改变顺序，预览后可逐张取消勾选，其余图片保留预览编号。</p>
    </header>
    <FileSelector v-model:files="form.files" label="图片列表" incoming-route="image/rename" removable :disabled="busy" @select="selectFiles" />
    <el-form :model="form" label-width="112px" class="form-block" :disabled="busy" @submit.prevent>
      <el-form-item label="命名方式">
        <el-radio-group v-model="form.mode">
          <el-radio-button value="sequence">序号</el-radio-button>
          <el-radio-button value="timestamp">时间戳</el-radio-button>
          <el-radio-button value="custom">自定义</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.mode !== 'custom'" label="前缀和后缀">
        <div class="field-row">
          <el-input v-model="form.prefix" placeholder="前缀（可留空）" clearable />
          <el-input v-model="form.suffix" placeholder="后缀（可留空）" clearable />
        </div>
      </el-form-item>
      <el-form-item v-else label="名称模板">
        <el-input v-model="form.pattern" placeholder="{name}_{index}" />
        <small>原名 {name}，文件夹 {folder}，序号 {index}，日期 {date}，完整时间 {datetime}。自动保留扩展名。</small>
        <div class="field-row examples">
          <el-button v-for="value in ['{name}_{index}', '{folder}_{index:03}', '{date}_{name}']" :key="value" text type="primary" size="small" @click="form.pattern = value">{{ value }}</el-button>
        </div>
      </el-form-item>
      <el-form-item v-if="form.mode !== 'sequence'" label="日期取自">
        <div class="field-row">
          <el-radio-group v-model="form.dateSource">
            <el-radio-button value="now">预览时间</el-radio-button>
            <el-radio-button value="modified">文件修改时间</el-radio-button>
          </el-radio-group>
          <el-select v-if="form.mode === 'timestamp' || form.pattern.includes('{datetime}')" v-model="form.timestampFormat" aria-label="时间戳格式">
            <el-option label="年月日_时分秒" value="%Y%m%d_%H%M%S" />
            <el-option label="年-月-日" value="%Y-%m-%d" />
            <el-option label="年月日" value="%Y%m%d" />
          </el-select>
        </div>
      </el-form-item>
      <el-form-item label="序号">
        <div class="field-row">
          <label>起始 <el-input-number v-model="form.startIndex" :min="0" :max="1000000000000" :precision="0" size="small" controls-position="right" /></label>
          <label>增量 <el-input-number v-model="form.increment" :min="1" :max="1000000000" :precision="0" size="small" controls-position="right" /></label>
          <label>位数 <el-input-number v-model="form.digits" :min="1" :max="12" :precision="0" size="small" controls-position="right" /></label>
        </div>
      </el-form-item>
      <el-form-item label="输出方式">
        <el-radio-group v-model="form.copyMode">
          <el-radio-button :value="true">复制并命名</el-radio-button>
          <el-radio-button :value="false">原地改名</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.copyMode" label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" :title="form.outputDir" readonly placeholder="默认在首图旁创建 image_rename" />
          <el-button @click="chooseDir">选择</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item label="遇到同名">
        <el-radio-group v-model="form.conflictPolicy">
          <el-radio-button value="skip">跳过</el-radio-button>
          <el-radio-button value="rename">保留两份，追加编号</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item>
        <el-button :loading="activity === 'preview'" :disabled="!valid" @click="preview">预览名称</el-button>
        <el-button type="primary" :loading="activity === 'run'" :disabled="!previewing || !selected.size" @click="execute">{{ form.copyMode ? '复制并命名' : '确认原地改名' }}{{ previewing ? '（' + selected.size + '）' : '' }}</el-button>
        <el-button v-if="transactionId" plain type="warning" @click="undo()">撤销本次重命名</el-button>
        <HistoryPicker kind="image-rename" :disabled="busy" @choose="undo" />
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" show-icon :closable="false" />
    <FileReview v-model:selected="selected" :previewing="previewing" :rows="rows" :disabled="busy" target-label="新文件" />
    <div v-if="!previewing && result?.outputAssets?.length" class="field-row">
      <el-button v-if="result.outputDir" text type="primary" @click="openPath(result.outputDir)">打开目录</el-button>
      <ResultActions :assets="result.outputAssets" :source-task-id="result.taskId || ''" />
    </div>
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 18px;
}
.image-rename .field-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.field-row > .el-input {
  flex: 1 1 150px;
}
.field-row .el-select {
  width: 165px;
}
.field-row label {
  white-space: nowrap;
}
.examples :deep(.el-button) {
  margin-left: 0;
}
.image-rename small {
  width: 100%;
  color: var(--ppx-text-muted);
  line-height: 1.65;
  margin-top: 4px;
}
</style>
