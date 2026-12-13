<template>
  <section class="panel">
    <header class="panel-header-flex">
      <div>
        <h4>切割 Word 文档（保留指定页码）</h4>
        <p>按本机 LibreOffice 的分页保留整段文字和表格行。输出新文档后，页码可能随排版调整。</p>
      </div>
      <el-button link type="primary" @click="emit('switch-tab', 'split')">按章节/页数拆分为多文件 →</el-button>
    </header>
    <el-form :model="form" label-width="120px">
      <el-form-item label="源 Word">
        <div class="field-row">
          <el-button @click="selectDocx">{{ incomingRouteId === 'word/cut' ? '接收上一步的 Word' : '选择 Word' }}</el-button>
          <span v-if="form.file" class="file-chip">{{ form.file.filename }}</span>
          <el-tag v-else type="info" effect="plain">尚未选择</el-tag>
          <el-tag v-if="counting" type="info" effect="plain">正在读取页数</el-tag>
          <el-tag v-else-if="totalPages" type="success" effect="plain">共 {{ totalPages }} 页</el-tag>
        </div>
      </el-form-item>
      <el-form-item label="切割方式">
        <el-radio-group v-model="form.mode">
          <el-radio-button value="range">连续范围</el-radio-button>
          <el-radio-button value="custom">自定义页码</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.mode === 'range'" label="保留页码">
        <div class="field-row">
          <el-input-number v-model="form.startPage" :min="1" :max="totalPages || 9999" :disabled="counting" />
          <span>至</span>
          <el-input-number v-model="form.endPage" :min="1" :max="totalPages || 9999" :disabled="counting" />
          <el-button v-if="totalPages" text @click="selectAll">全部页</el-button>
        </div>
      </el-form-item>
      <el-form-item v-else label="保留页码">
        <el-input v-model="form.pageSpec" placeholder="如 1-3,5,8" />
        <span class="hint">支持中文逗号和顿号。重复页只保留一次，按原文档顺序输出。</span>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="留空则与源文件同级" readonly />
          <el-button @click="selectDir">选择目录</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item label="输出文件名">
        <el-input v-model="form.outputName" placeholder="可选，例如：节选.docx" />
      </el-form-item>
      <el-form-item>
        <el-button :loading="checking" :disabled="!form.file || counting || shared.loading" @click="previewPlan">检查页码范围</el-button>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.file || counting || checking" @click="runCut">开始切割</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error || countError" type="error" :title="error || countError" :closable="false" />
    <el-alert v-if="tableWarning || plan?.tableWarning" type="warning" :title="tableWarning || plan?.tableWarning" :closable="false" />
    <el-alert v-if="plan && !form.output" type="success" :title="plan.msg" :closable="false" />
    <div v-if="form.output" class="result-block">
      <p class="result-title">输出文件</p>
      <ResultActions :assets="form.resultAssets" />
      <el-scrollbar max-height="120px">
        <div class="result-list">
          <el-tag type="success" effect="light" @click="openPath(form.output)">{{ form.output }}</el-tag>
        </div>
      </el-scrollbar>
    </div>
    <WordPreview :file="form.file" />
  </section>
</template>

<script setup>
import WordPreview from '../../shared/WordPreview.vue'
import ResultActions from '../../shared/ResultActions.vue'
import { incomingRouteId, useDraft } from '../../../utils/workspace'
import { callApiRaw } from '@/utils/pyapi'
import { computed, inject, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useWordPlan } from './useWordApi'

const emit = defineEmits(['switch-tab'])
const { callApi, openPath, pickDocx, pickDir } = inject('wordApi')
const shared = inject('wordShared')

const form = useDraft('word/parts/CutPanel/form', {
  file: null,
  mode: 'range',
  startPage: 1,
  endPage: 1,
  pageSpec: '',
  outputDir: '',
  outputName: '',
  resultAssets: [],
  output: ''
})
const totalPages = ref(0)
const counting = ref(false)
const countError = ref('')
const tableWarning = ref('')
const payload = computed(() => ({
  filePath: form.file?.path,
  mode: form.mode,
  startPage: form.startPage,
  endPage: form.endPage,
  pageSpec: form.pageSpec,
  outputDir: form.outputDir,
  outputName: form.outputName
}))
const clearResult = () => {
  tableWarning.value = ''
  form.output = ''
  form.resultAssets = []
}
const { plan, checking, error, previewPlan } = useWordPlan('word_cut_preview', payload, clearResult)

const selectAll = () => {
  form.startPage = 1
  form.endPage = totalPages.value || 1
}

watch(
  () => form.file,
  async (file) => {
    totalPages.value = 0
    countError.value = ''
    counting.value = Boolean(file)
    if (!file) return
    try {
      const res = await callApiRaw('word_page_count', { filePath: file.path })
      if (file !== form.file) return
      if (res?.code !== 0) throw new Error(res?.msg || '读取页数失败')
      totalPages.value = res.pages
    } catch (cause) {
      if (file === form.file) countError.value = cause.message || '读取页数失败'
    } finally {
      if (file === form.file) counting.value = false
    }
  }
)
watch(plan, (value) => {
  if (value) {
    totalPages.value = value.totalPages
    countError.value = ''
  }
})

const selectDocx = async () => {
  const result = await pickDocx('word/cut')
  if (!result.length) return
  form.file = result[0]
}

const selectDir = async () => {
  const dir = await pickDir(form.outputDir || '')
  if (dir) {
    form.outputDir = dir
  }
}

const runCut = async () => {
  if (!form.file) {
    ElMessage.warning('请选择 Word 文件')
    return
  }
  if (form.mode === 'custom' && !form.pageSpec.trim()) {
    ElMessage.warning('请填写要保留的页码')
    return
  }
  clearResult()
  error.value = ''
  const current = payload.value
  const options = plan.value?.sourceSignature ? { ...current, sourceSignature: plan.value.sourceSignature } : current
  const res = await callApi('word_cut', options, [form.file])
  if (res && current === payload.value) {
    tableWarning.value = res.tableWarning || ''
    countError.value = ''
    totalPages.value = res.totalPages
    form.output = res.output
    form.resultAssets = res.outputAssets || []
  }
}
</script>

<style scoped>
.panel-header-flex {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.hint {
  margin-left: 10px;
  font-size: 12px;
  color: var(--ppx-text-muted);
}
</style>
