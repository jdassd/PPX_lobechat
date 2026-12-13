<script setup>
import { computed, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { callApiRaw, callTaskApi, selectInputFiles } from '@/utils/pyapi'
import { fileIdentity, incomingRouteId, mergeFileQueue } from '@/utils/workspace'
import { formatBytes, lastModified } from './format'

const props = defineProps({
  form: { type: Object, required: true },
  status: { type: Object, required: true },
  checking: Boolean
})
const emit = defineEmits(['refresh', 'changed', 'prepare'])
const busy = ref(false)
const error = ref('')
const report = ref(null)
const hasInput = computed(() => props.form.directories.length || props.form.files.length)
const staleReason = { changed: '内容已变化', missing: '文件缺失', unavailable: '无法访问' }
const filter = ['支持的文档 (*.pdf;*.docx;*.xlsx;*.xlsm;*.txt;*.md;*.markdown;*.csv;*.json;*.log)']

const chooseDirectory = async () => {
  try {
    const path = await callApiRaw('system_pySelectDirDialog', props.form.directories[0] || '')
    if (path && !props.form.directories.some((dir) => fileIdentity(dir) === fileIdentity(path))) props.form.directories.push(path)
  } catch (cause) {
    ElMessage.error(cause.message || '添加目录失败')
  }
}
const chooseFiles = async () => {
  try {
    const files = await selectInputFiles('document/index', filter)
    if (files?.length) props.form.files = mergeFileQueue(props.form.files, files)
  } catch (cause) {
    ElMessage.error(cause.message || '添加文件失败')
  }
}
const build = async () => {
  if (busy.value || !hasInput.value) return
  busy.value = true
  error.value = ''
  report.value = null
  try {
    const { files, directories, extensions, recursive, rebuild, prune, ocr } = props.form
    const options = {
      files: files.map((file) => file?.path || file),
      directories: [...directories],
      extensions: [...extensions],
      recursive,
      rebuild,
      prune: Boolean(directories.length && prune),
      ocr
    }
    const response = await callTaskApi('document_index_build', options, files)
    report.value = response.data || null
    if (!response.ok) throw new Error(response.message || '索引未完成')
    if (response.data?.partial) ElMessage.warning(response.message)
    else ElMessage.success(response.message || '索引已更新')
  } catch (cause) {
    error.value = cause.message || '索引失败'
  } finally {
    busy.value = false
    emit('changed')
  }
}
const removeMissing = async (item) => {
  try {
    const response = await callApiRaw('document_index_remove', { path: item.path })
    if (response?.code !== 0) throw new Error(response?.msg || '移除失败')
    emit('changed')
  } catch (cause) {
    ElMessage.error(cause.message || '移除失败')
  }
}
const clearIndex = async () => {
  try {
    await ElMessageBox.confirm('将清除全部本机文档索引，保留原始文件。', '清空文档索引', {
      type: 'warning',
      confirmButtonText: '清空索引',
      cancelButtonText: '取消'
    })
    busy.value = true
    const response = await callApiRaw('document_index_clear')
    if (response?.code !== 0) throw new Error(response?.msg || '清空失败')
    report.value = null
    error.value = ''
    ElMessage.success('本机索引已清空')
    emit('changed')
  } catch (cause) {
    if (cause !== 'cancel' && cause !== 'close') ElMessage.error(cause.message || '清空失败')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="panel index-panel">
    <header class="toolbar">
      <h4>本机文档索引</h4>
      <el-button size="small" :loading="checking" :disabled="busy" @click="emit('refresh')">检查源文件</el-button>
    </header>
    <p>已索引 {{ status.documents }} 份文档，源文件 {{ formatBytes(status.sourceBytes) }}，本地索引 {{ formatBytes(status.databaseBytes) }}。上次更新 {{ lastModified(status.updatedAt) }}。</p>
    <el-collapse v-if="status.staleDocuments" class="stale">
      <el-collapse-item name="stale">
        <template #title>
          <span>有 {{ status.staleDocuments }} 份文档需要处理，其中缺失 {{ status.missingDocuments }} 份，无法访问 {{ status.unavailableDocuments }} 份</span>
        </template>
        <p>以下列出前 20 份。将上次开启 OCR 的 PDF 加入更新时，会自动勾选扫描页识别。请核对范围后点击“更新索引”。</p>
        <div v-for="item in status.staleSamples" :key="item.path" class="entry">
          <el-tag size="small" type="warning">{{ staleReason[item.reason] }}</el-tag>
          <el-tag v-if="item.ocr" size="small" type="info">上次开启 OCR</el-tag>
          <span>{{ item.path }}</span>
          <el-button v-if="item.reason === 'changed'" link type="primary" :disabled="busy" @click="emit('prepare', item)">加入更新</el-button>
          <el-popconfirm v-if="item.reason === 'missing'" title="移除这条失效索引记录？" @confirm="removeMissing(item)">
            <template #reference><el-button link type="danger" :disabled="busy">移除记录</el-button></template>
          </el-popconfirm>
        </div>
      </el-collapse-item>
    </el-collapse>
    <div class="toolbar sources">
      <strong>本次更新范围</strong>
      <el-button :disabled="busy" @click="chooseDirectory">添加目录</el-button>
      <el-button :disabled="busy" @click="chooseFiles">{{ incomingRouteId === 'document/index' ? '接收上一步的文件' : '添加文件' }}</el-button>
    </div>
    <p v-if="!hasInput">添加文档或目录后，系统会提取可搜索文字，并跳过内容未变的文件。</p>
    <div v-for="key in ['directories', 'files']" :key="key">
      <template v-if="form[key].length">
        <div class="toolbar list-head">
          <strong>{{ key === 'files' ? '单独文件' : '目录' }}（{{ form[key].length }}）</strong>
          <el-button text type="danger" size="small" :disabled="busy" @click="form[key].splice(0)">移除这组输入</el-button>
        </div>
        <el-scrollbar max-height="160px">
          <div v-for="(item, index) in form[key]" :key="item.path || item" class="entry">
            <span>{{ item.path || item }}</span>
            <el-button text type="danger" size="small" :disabled="busy" @click="form[key].splice(index, 1)">移除</el-button>
          </div>
        </el-scrollbar>
      </template>
    </div>
    <el-form :disabled="busy" label-position="top" class="options">
      <el-form-item label="只处理以下文件类型">
        <el-select v-model="form.extensions" multiple clearable collapse-tags collapse-tags-tooltip :max-collapse-tags="5" placeholder="默认全部受支持的文件类型">
          <el-option v-for="ext in status.extensions" :key="ext" :label="ext" :value="ext" />
        </el-select>
      </el-form-item>
      <div v-if="form.directories.length">
        <el-checkbox v-model="form.recursive">包含子目录</el-checkbox>
        <el-checkbox v-model="form.prune">清理所选目录及文件类型中已缺失的记录</el-checkbox>
      </div>
      <el-checkbox v-model="form.rebuild">重新提取所选文件，即使文件未变</el-checkbox>
      <el-checkbox v-model="form.ocr">对 PDF 中没有文字层的页面使用本机 OCR</el-checkbox>
      <p>增量更新按修改时间和文件大小判断。扫描件 OCR 设置变更时会重新读取对应 PDF。每份文档最多索引 200 万个字符，纯文本仅读取前 8 MB。</p>
    </el-form>
    <div class="toolbar">
      <el-button type="primary" :disabled="!hasInput" :loading="busy" @click="build">更新索引</el-button>
      <el-button text type="danger" :disabled="!status.documents || busy" @click="clearIndex">清空全部索引</el-button>
    </div>
    <el-alert v-if="error" type="error" :closable="false" :title="error" show-icon />
    <section v-if="report && report.scanned != null" class="report" aria-live="polite">
      <strong>上次任务</strong>
      <p>新增或更新 {{ report.indexed }} 份，未变化 {{ report.skipped }} 份，按类型排除单独文件 {{ report.filtered }} 份，清理 {{ report.pruned }} 条记录。</p>
      <p v-if="report.empty || report.truncated">本次提取中有 {{ report.empty }} 份未读出文字，{{ report.truncated }} 份达到内容上限。以下列出前 20 份。</p>
      <p v-for="item in report.warnings" :key="item.path">{{ item.reason === 'truncated' ? '部分内容未索引' : '未读出文字' }} · {{ item.path }}</p>
      <el-table v-if="report.failures?.length" :data="report.failures" size="small" max-height="300">
        <el-table-column prop="path" :label="'未完成（' + report.failures.length + '）'" min-width="170" show-overflow-tooltip />
        <el-table-column prop="error" label="原因" min-width="170" />
      </el-table>
    </section>
  </section>
</template>

<style scoped>
.toolbar,
.entry {
  display: flex;
  align-items: center;
  gap: 6px 12px;
}
.toolbar {
  flex-wrap: wrap;
}
.toolbar > strong,
.toolbar > h4,
.entry > span:not(.el-tag) {
  margin-right: auto;
}
.toolbar .el-button {
  margin-left: 0;
}
.entry {
  padding: 4px 0;
  font-size: 13px;
}
.entry > span,
.index-panel p {
  overflow-wrap: anywhere;
}
.index-panel p {
  color: var(--ppx-text-muted);
  margin: 6px 0 10px;
  font-size: 13px;
  line-height: 1.65;
}
.stale :deep(.el-collapse-item__header) {
  color: var(--el-color-warning-dark-2);
}
.sources,
.options,
.report {
  border-top: 1px solid var(--ppx-glass-border);
  margin: 20px 0 12px;
  padding-top: 16px;
}
.list-head,
.el-alert {
  margin-top: 14px;
}
.options .el-checkbox {
  min-height: 32px;
  height: auto;
  white-space: normal;
}
</style>
