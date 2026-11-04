<script setup>
import { ref } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw, callTaskApi, hasPyApi, selectInputFiles } from '@/utils/pyapi'
import { mergeFileQueue, useDraft } from '@/utils/workspace'
import FileSelector from '../../shared/FileSelector.vue'
import ResultTable from '../../shared/ResultTable.vue'
import ResultActions from '../../shared/ResultActions.vue'

const emit = defineEmits(['log'])

const form = useDraft('word/parts/ReplacePanel/form', {
  files: [],
  rules: [{ search: '', replace: '' }],
  matchCase: true,
  includeTables: true,
  includeHeadersFooters: true,
  outputDir: ''
})

const loading = ref(false)
const resultItems = ref([])
const generatedDir = ref('')

const ensurePyReady = () => {
  if (!hasPyApi()) {
    ElMessage.warning('该功能需要在桌面客户端中运行')
    return false
  }
  return true
}

const selectDocs = async () => {
  if (!ensurePyReady()) return
  const files = await selectInputFiles('word/replace', 'Word (*.docx)')
  if (files?.length) {
    form.files = mergeFileQueue(form.files, files)
  }
}

const removeFile = (file) => {
  form.files = form.files.filter((item) => item !== file)
}

const addRule = () => {
  form.rules.push({ search: '', replace: '' })
}

const removeRule = (index) => {
  if (form.rules.length <= 1) {
    form.rules[0] = { search: '', replace: '' }
    return
  }
  form.rules.splice(index, 1)
}

const selectDir = async () => {
  if (!ensurePyReady()) return
  const dir = await callApiRaw('system_pySelectDirDialog', form.outputDir)
  if (dir) form.outputDir = dir
}

const openPath = (path) => {
  if (!ensurePyReady() || !path) return
  callApiRaw('system_pyOpenFile', path)
}

const runReplace = async () => {
  if (!ensurePyReady()) return
  if (!form.files.length) {
    ElMessage.warning('请先选择需要处理的 Word(.docx) 文件')
    return
  }
  const validRules = form.rules.filter((r) => String(r?.search || '').trim())
  if (!validRules.length) {
    ElMessage.warning('请至少填写一条查找内容')
    return
  }
  loading.value = true
  try {
    const payload = {
      files: form.files.map((item) => item?.path || item),
      rules: validRules.map((r) => ({ search: String(r.search), replace: String(r.replace ?? '') })),
      matchCase: form.matchCase,
      includeTables: form.includeTables,
      includeHeadersFooters: form.includeHeadersFooters,
      outputDir: form.outputDir
    }
    const { ok, data: res, message } = await callTaskApi('word_batch_replace', payload, form.files)
    if (ok) {
      resultItems.value = res.items || []
      generatedDir.value = res.outputDir || form.outputDir
      emit('log', { title: '批量替换', detail: res.msg, path: generatedDir.value })
      ElMessage.success(message || '批量替换完成')
    } else {
      ElMessage.error(message || '批量替换失败')
    }
  } catch (err) {
    ElMessage.error(err?.message || '批量替换失败')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>多文档批量查找替换</h4>
      <p>一次对多份 .docx 文档的正文、表格与页眉页脚执行批量替换，保留原有排版样式并输出安全新副本</p>
    </header>

    <FileSelector v-model:files="form.files" label="Word 文档队列" description="支持拖入或多选多份 .docx 文件" incoming-route="word/replace" :removable="true" @select="selectDocs" @remove="removeFile" />

    <el-form :model="form" label-width="120px" class="form-block">
      <el-form-item label="替换规则">
        <div class="rules-box">
          <div v-for="(rule, index) in form.rules" :key="index" class="rule-row">
            <el-input v-model="rule.search" placeholder="查找内容（必填）" clearable />
            <span class="arrow-sep">→</span>
            <el-input v-model="rule.replace" placeholder="替换为（留空表示删除匹配文字）" clearable />
            <el-button text type="danger" @click="removeRule(index)">删除</el-button>
          </div>
          <el-button size="small" plain @click="addRule">+ 添加替换规则</el-button>
        </div>
      </el-form-item>

      <el-form-item label="替换范围">
        <div class="field-row">
          <el-checkbox v-model="form.matchCase">区分英文字母大小写</el-checkbox>
          <el-checkbox v-model="form.includeTables">包含表格单元格</el-checkbox>
          <el-checkbox v-model="form.includeHeadersFooters">包含页眉与页脚</el-checkbox>
        </div>
      </el-form-item>

      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="默认保存在源文档同级 replaced 目录" readonly />
          <el-button @click="selectDir">选择目录</el-button>
        </div>
      </el-form-item>

      <el-form-item>
        <el-button type="primary" :loading="loading" @click="runReplace">开始批量替换</el-button>
      </el-form-item>
    </el-form>

    <ResultTable
      v-if="resultItems.length"
      title="批量替换结果"
      :items="resultItems"
      :columns="[
        { label: '原文档', prop: 'source' },
        { label: '输出副本', prop: 'output' },
        { label: '替换处数', prop: 'replaced', width: 110 }
      ]"
    >
      <template #actions>
        <el-button text type="primary" @click="openPath(generatedDir)">打开输出目录</el-button>
        <ResultActions :assets="resultItems.map((item) => ({ path: item.output, name: item.output.split(/[\\\\/]/).pop(), kind: 'file', exists: true }))" />
      </template>
    </ResultTable>
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 16px;
}
.rules-box {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rule-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.arrow-sep {
  color: var(--ppx-text-muted);
  font-weight: 600;
}
</style>
