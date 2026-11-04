<template>
  <section class="panel">
    <header class="panel-header-flex">
      <div>
        <h4>按页码摘取页面</h4>
        <p>按页码区间或列表摘取页面，生成一份新 PDF</p>
      </div>
      <el-button link type="primary" @click="emit('switch-tab', 'split')">按固定页数拆分 →</el-button>
    </header>
    <el-form :model="form" label-width="110px" class="cut-form">
      <el-form-item label="源 PDF">
        <div class="field-row">
          <el-button @click="selectPdf">选择 PDF</el-button>
          <span v-if="form.file" class="file-chip">{{ form.file.filename }}</span>
          <el-tag v-else type="info" effect="plain">尚未选择</el-tag>
        </div>
      </el-form-item>
      <el-form-item label="打开密码">
        <el-input v-model="form.password" type="password" show-password autocomplete="new-password" placeholder="加密 PDF 可填写；仅本次运行使用" />
      </el-form-item>
      <el-form-item label="模式">
        <el-radio-group v-model="form.mode">
          <el-radio-button label="range">区间</el-radio-button>
          <el-radio-button label="custom">指定页码</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.mode === 'range'" label="起止页">
        <div class="field-row">
          <el-input-number v-model="form.startPage" :min="1" />
          <span class="range-sep">至</span>
          <el-input-number v-model="form.endPage" :min="1" />
        </div>
      </el-form-item>
      <el-form-item v-else label="页码列表">
        <el-input v-model="form.pageSpec" placeholder="示例：1-3,5,8；支持用分号或换行分隔多个区间" type="textarea" :rows="3" />
      </el-form-item>
      <el-form-item v-if="form.mode === 'custom'">
        <el-checkbox v-model="form.multi"> 按多个区间分别导出多个 PDF 文件 </el-checkbox>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="可选" readonly />
          <el-button @click="selectDir">选择目录</el-button>
        </div>
      </el-form-item>
      <el-form-item label="输出文件名">
        <el-input v-model="form.outputName" placeholder="例如：摘录.pdf" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="shared.loading" @click="runCut"> 生成新 PDF </el-button>
      </el-form-item>
    </el-form>
    <div v-if="form.output || form.outputs.length" class="result-block">
      <p class="result-title">生成文件</p>
      <el-scrollbar max-height="120px">
        <div class="result-list">
          <el-tag v-for="file in form.outputs.length ? form.outputs : [form.output]" :key="file" type="success" effect="light" @click="openPath(file)">
            {{ file }}
          </el-tag>
        </div>
      </el-scrollbar>
    </div>
  </section>
</template>

<script setup>
import { useDraft } from '../../../utils/workspace'
import { inject } from 'vue'
import { ElMessage } from 'element-plus'

const emit = defineEmits(['switch-tab'])
const { callApi, openPath, pickPdf, pickDir } = inject('pdfApi')
const shared = inject('pdfShared')

const form = useDraft('pdf/parts/CutPanel/form', {
  file: null,
  outputDir: '',
  outputName: '摘录.pdf',
  mode: 'range',
  startPage: 1,
  endPage: 1,
  pageSpec: '',
  multi: false,
  output: '',
  outputs: [],
  password: ''
})

const selectPdf = async () => {
  const result = await pickPdf()
  if (!result.length) return
  form.file = result[0]
  form.password = ''
  form.output = ''
  form.outputs = []
}

const selectDir = async () => {
  const dir = await pickDir(form.outputDir || '')
  if (dir) {
    form.outputDir = dir
  }
}

const runCut = async () => {
  if (!form.file) {
    ElMessage.warning('请选择 PDF 文件')
    return
  }
  if (form.mode === 'custom' && !form.pageSpec.trim()) {
    ElMessage.warning('请输入页码集合')
    return
  }
  form.output = ''
  form.outputs = []
  const payload = {
    filePath: form.file.path,
    password: form.password,
    outputDir: form.outputDir,
    outputName: form.outputName,
    mode: form.mode,
    startPage: form.startPage,
    endPage: form.endPage,
    pageSpec: form.pageSpec
  }
  const useMulti = form.mode === 'custom' && form.multi && form.pageSpec.trim().length > 0
  const apiName = useMulti ? 'pdf_multi_cut' : 'pdf_cut'
  const res = await callApi(apiName, payload)
  if (res) {
    if (res.files && Array.isArray(res.files) && res.files.length) {
      form.outputs = res.files
      form.output = res.files[0]
    } else {
      form.outputs = []
      form.output = res.output
    }
  }
}
</script>

<style scoped>
.panel-header-flex {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.range-sep {
  color: var(--ppx-text-muted);
}
@media (max-width: 760px) {
  .cut-form :deep(.el-form-item) {
    display: block;
  }
  .cut-form :deep(.el-form-item__label) {
    display: block;
    width: auto !important;
    height: auto;
    justify-content: initial;
    padding: 0 0 5px;
    margin-bottom: 5px;
    line-height: 1.4;
  }
  .cut-form :deep(.el-form-item__label:empty) {
    display: none;
  }
  .cut-form :deep(.el-form-item__content) {
    margin-left: 0 !important;
    width: 100%;
    min-width: 0;
  }
  .cut-form :deep(.field-row) {
    min-width: 0;
    gap: 8px;
  }
  .cut-form :deep(.field-row > .el-input) {
    flex: 1 1 0;
    min-width: 0;
  }
  .cut-form :deep(.field-row > .el-input-number) {
    width: min(150px, 42%);
    min-width: 0;
    flex: 1 1 0;
  }
}
</style>
