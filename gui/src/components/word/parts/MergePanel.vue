<template>
  <section class="panel">
    <header>
      <h4>合并 Word 文档</h4>
      <p>按队列顺序合并 .docx。首份文档决定主模板，后续文档的独立页眉、页脚不会随正文合并，重名样式也可能变化。</p>
    </header>
    <FileSelector v-model:files="form.files" incoming-route="word/merge" label="待合并 Word" button-text="添加 Word" description="拖动或使用箭头调整顺序，第一份作为模板" :disabled="shared.loading" @select="selectDocx">
      <template #options="{ file }">
        <el-button text size="small" @click="previewFile = previewFile === file ? null : file">{{ previewFile === file ? '收起' : '查看' }}</el-button>
      </template>
    </FileSelector>
    <div v-if="previewFile" class="mt24">
      <strong>{{ previewFile.filename || previewFile.path || previewFile }}</strong>
      <WordPreview :file="previewFile" hide-conversion />
    </div>
    <section v-if="form.files.length" class="mt24" aria-label="版式检查" :aria-busy="checking">
      <div class="check-actions">
        <el-button plain :loading="checking" :disabled="shared.loading" @click="inspect">{{ checking ? '正在检查版式' : requested ? '重新检查版式' : '检查版式' }}</el-button>
        <el-button v-if="requested" text :disabled="checking || shared.loading" @click="clearInspection">清除检查</el-button>
        <span class="hint">可选。对比队列中 {{ form.files.length }} 份文档的纸张、方向、页边距和页眉页脚，不计算实际页数。</span>
      </div>
      <el-alert v-if="inspectionIssue" class="check-message" type="warning" :closable="false" :title="inspectionIssue" description="可重新检查，也可清除检查后按原方式合并。" />
      <MergeLayoutReport v-if="Array.isArray(plan?.items) && plan.items.length" :items="plan.items" />
    </section>
    <el-form label-width="120px" class="mt24" :disabled="shared.loading">
      <el-form-item label="文档间分页">
        <el-switch v-model="form.pageBreak" />
        <span class="hint">在文档间插入分页符，不创建独立分节，也不重置页码。</span>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="可选" readonly />
          <el-button @click="selectDir">选择目录</el-button>
        </div>
      </el-form-item>
      <el-form-item label="输出文件名">
        <el-input v-model="form.outputName" placeholder="例如：合并结果.docx" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :disabled="form.files.length < 2 || checking || !!inspectionIssue" :loading="shared.loading" @click="runMerge">合并 Word</el-button>
      </el-form-item>
    </el-form>
    <div v-if="form.output" class="result-block">
      <p class="result-title">输出文件</p>
      <ResultActions :assets="form.resultAssets" />
      <el-scrollbar max-height="120px">
        <div class="result-list">
          <el-tag type="success" effect="light" @click="openPath(form.output)">{{ form.output }}</el-tag>
        </div>
      </el-scrollbar>
    </div>
  </section>
</template>

<script setup>
import { useDraft, mergeFileQueue } from '../../../utils/workspace'
import FileSelector from '../../shared/FileSelector.vue'
import ResultActions from '../../shared/ResultActions.vue'
import WordPreview from '../../shared/WordPreview.vue'
import { computed, inject, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import MergeLayoutReport from './MergeLayoutReport.vue'
import { useWordPlan } from './useWordApi'

const { callApi, ensurePyReady, openPath, pickDocx, pickDir } = inject('wordApi')
const shared = inject('wordShared')

const form = useDraft('word/parts/MergePanel/form', {
  files: [],
  pageBreak: true,
  outputDir: '',
  outputName: '合并结果.docx',
  resultAssets: [],
  output: ''
})
const previewFile = ref(null)
const queue = computed(() => ({ files: form.files.map((item) => ({ path: typeof item === 'string' ? item : item.path })) }))
const payload = computed(() => ({
  ...queue.value,
  pageBreak: form.pageBreak,
  outputDir: form.outputDir,
  outputName: form.outputName
}))
const clearOutput = () => {
  form.output = ''
  form.resultAssets = []
}
const requested = ref(false)
const { plan, error, checking, previewPlan } = useWordPlan('word_merge_inspect', queue, clearOutput)
const inspectionIssue = computed(() => {
  if (!requested.value || checking.value) return ''
  if (error.value) return error.value
  if (!plan.value) return '文件或顺序已变化，上一次版式检查已失效。'
  const items = plan.value.items
  if (!Array.isArray(items) || items.length !== queue.value.files.length) return '检查结果与当前队列不符。'
  const invalid = items.filter((item, index) => item.error || !item.signature || item.path !== queue.value.files[index].path)
  return invalid.length ? invalid.length + ' 份文档未能完成版式检查，请查看下方说明。' : ''
})
const inspect = async () => {
  if (shared.loading || checking.value || !form.files.length || !ensurePyReady()) return
  requested.value = true
  await previewPlan()
}
const clearInspection = () => {
  requested.value = false
  plan.value = null
  error.value = ''
}
watch(
  payload,
  () => {
    clearOutput()
    if (!form.files.length) clearInspection()
    if (!form.files.includes(previewFile.value)) previewFile.value = null
  },
  { flush: 'sync' }
)

const selectDocx = async () => {
  const result = await pickDocx('word/merge')
  if (!result.length) return
  form.files = mergeFileQueue(form.files, result)
}

const selectDir = async () => {
  const dir = await pickDir(form.outputDir || '')
  if (dir) {
    form.outputDir = dir
  }
}

const runMerge = async () => {
  if (checking.value || shared.loading || inspectionIssue.value) return
  if (form.files.length < 2) {
    ElMessage.warning('请至少选择两个 Word')
    return
  }
  const current = payload.value
  clearOutput()
  const options = { ...current }
  if (plan.value) options.mergeSignatures = plan.value.items.map(({ path, signature }) => ({ path, signature }))
  const res = await callApi('word_merge', options, form.files)
  if (res && current === payload.value) {
    form.output = res.output
    form.resultAssets = res.outputAssets || []
  }
}
</script>

<style scoped>
.mt24 {
  margin-top: 24px;
}
.check-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.check-actions .el-button,
.check-actions .hint {
  margin: 0;
}
.check-message {
  margin-top: 10px;
}
.hint {
  margin-left: 10px;
  font-size: 12px;
  color: var(--ppx-text-muted);
}
</style>
