<template>
  <section class="panel">
    <header class="panel-header-flex">
      <div>
        <h4>拆分 Word 文档（输出多个文件）</h4>
        <p>按页数、内容块、分页符或标题生成独立副本。可先核对每份内容的起点和文件名。</p>
      </div>
      <el-button link type="primary" @click="emit('switch-tab', 'cut')">按页码范围截取单文件 →</el-button>
    </header>
    <el-form :model="form" label-width="120px">
      <el-form-item label="源 Word">
        <div class="field-row">
          <el-button @click="selectDocx">{{ incomingRouteId === 'word/split' ? '接收上一步的 Word' : '选择 Word' }}</el-button>
          <span v-if="form.file" class="file-chip">{{ form.file.filename }}</span>
          <el-tag v-else type="info" effect="plain">尚未选择</el-tag>
          <el-tag v-if="plan?.totalPages" type="success" effect="plain">共 {{ plan.totalPages }} 页</el-tag>
        </div>
      </el-form-item>
      <el-form-item label="拆分方式">
        <el-radio-group v-model="form.mode">
          <el-radio-button value="pages">按页数</el-radio-button>
          <el-radio-button value="paragraphs">按内容块</el-radio-button>
          <el-radio-button value="pagebreak">按分页符</el-radio-button>
          <el-radio-button value="heading">按标题</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.mode === 'pages'" label="每个文件页数">
        <el-input-number v-model="form.pagesPerFile" :min="1" :max="500" />
        <span class="hint">按 LibreOffice 排版计算，跨页段落和表格行需完整保留。</span>
      </el-form-item>
      <el-form-item v-if="form.mode === 'paragraphs'" label="每份内容块数">
        <el-input-number v-model="form.paragraphsPerFile" :min="1" :max="500" />
        <span class="hint">每个段落或普通表格行计为一块，内容控件等复合结构作为整体保留。</span>
      </el-form-item>
      <el-form-item v-if="form.mode === 'heading'" label="标题级别">
        <el-select v-model="form.headingLevel" style="width: 140px">
          <el-option v-for="lv in 9" :key="lv" :label="`${lv} 级标题`" :value="lv" />
        </el-select>
        <el-checkbox v-model="form.useHeadingName" class="hint">使用序号和标题命名</el-checkbox>
      </el-form-item>
      <el-form-item v-if="form.mode === 'pagebreak'">
        <el-alert type="info" :closable="false" show-icon title="在文档中手动插入的“分页符 / 分节符”处切割" />
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="默认在源文件旁创建拆分目录" readonly />
          <el-button @click="selectDir">选择目录</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item v-if="form.mode !== 'heading' || !form.useHeadingName" label="文件名前缀">
        <el-input v-model="form.outputName" placeholder="默认使用原文件名" clearable />
      </el-form-item>
      <el-form-item>
        <el-button :loading="checking" :disabled="!form.file || shared.loading" @click="previewPlan">预览拆分</el-button>
        <el-button type="primary" :disabled="!form.file || checking" :loading="shared.loading" @click="runSplit">开始拆分</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert v-if="tableWarning || plan?.tableWarning" type="warning" :title="tableWarning || plan?.tableWarning" :closable="false" />
    <div v-if="plan && !form.result.length" class="result-block">
      <p class="result-title">{{ plan.msg }}</p>
      <el-table :data="plan.parts" max-height="280" size="small">
        <el-table-column label="预计文件名" prop="name" min-width="165" show-overflow-tooltip />
        <el-table-column label="来源范围" prop="range" min-width="140" />
        <el-table-column label="首段内容" prop="firstText" min-width="150" show-overflow-tooltip />
        <el-table-column v-if="plan.tableWarning" label="需复核的表格" prop="tableWarning" min-width="180" />
      </el-table>
    </div>
    <div v-if="form.result.length" class="result-block">
      <p class="result-title">拆分结果</p>
      <ResultActions :assets="form.resultAssets" />
      <el-scrollbar max-height="160px">
        <div class="result-list">
          <el-tag v-for="file in form.result" :key="file" type="info" effect="plain" @click="openPath(file)">
            {{ file }}
          </el-tag>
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
import { computed, inject, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { useWordPlan } from './useWordApi'

const emit = defineEmits(['switch-tab'])
const { callApi, openPath, pickDocx, pickDir } = inject('wordApi')
const shared = inject('wordShared')
const tableWarning = ref('')

const form = useDraft('word/parts/SplitPanel/form', {
  file: null,
  mode: 'pages',
  pagesPerFile: 1,
  paragraphsPerFile: 10,
  headingLevel: 1,
  useHeadingName: false,
  outputDir: '',
  outputName: '',
  resultAssets: [],
  result: []
})
const payload = computed(() => ({
  filePath: form.file?.path,
  mode: form.mode,
  pagesPerFile: form.pagesPerFile,
  paragraphsPerFile: form.paragraphsPerFile,
  headingLevel: form.headingLevel,
  useHeadingName: form.mode === 'heading' && form.useHeadingName,
  outputDir: form.outputDir,
  outputName: form.mode === 'heading' && form.useHeadingName ? '' : form.outputName
}))
const clearResult = () => {
  tableWarning.value = ''
  form.result = []
  form.resultAssets = []
}
const { plan, checking, error, previewPlan } = useWordPlan('word_split_preview', payload, clearResult)

const selectDocx = async () => {
  const result = await pickDocx('word/split')
  if (!result.length) return
  form.file = result[0]
}

const selectDir = async () => {
  const dir = await pickDir(form.outputDir || '')
  if (dir) {
    form.outputDir = dir
  }
}

const runSplit = async () => {
  if (!form.file) {
    ElMessage.warning('请选择 Word 文件')
    return
  }
  clearResult()
  error.value = ''
  const current = payload.value
  const options = plan.value?.sourceSignature ? { ...current, sourceSignature: plan.value.sourceSignature } : current
  const res = await callApi('word_split', options, [form.file])
  if (res && current === payload.value) {
    tableWarning.value = res.tableWarning || ''
    form.result = res.files || []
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
