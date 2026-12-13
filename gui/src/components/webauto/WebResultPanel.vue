<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApi, callApiRaw } from '@/utils/pyapi'
import { useDraft } from '@/utils/workspace'
import ResultActions from '../shared/ResultActions.vue'

const props = defineProps({ initialId: { type: String, default: '' } })
const emit = defineEmits(['back'])
const records = ref([])
const resultId = ref('')
const selected = computed(() => records.value.find((item) => item.id === resultId.value))
const columns = ref([])
const options = reactive({ trim: false, removeBlank: false, query: '', uniqueBy: [] })
const page = ref(1)
const pageSize = 30
const preview = ref(null)
const busy = ref(false)
const rendering = ref(false)
const exporting = ref(false)
const error = ref('')
const output = ref('')
const outputTaskId = ref('')
const exportCfg = useDraft('webauto/WebAutoTool/exportCfg', { format: 'excel', outputDir: '', fileName: '采集结果' })
const formats = { excel: 'Excel', word: 'Word', csv: 'CSV', json: 'JSON' }
const suffix = computed(() => ({ excel: '.xlsx', word: '.docx', csv: '.csv', json: '.json' })[exportCfg.format])
const chosen = computed(() => columns.value.filter((item) => item.enabled))
const view = computed(() => ({
  columns: chosen.value.map(({ source, label }) => ({ source, label })),
  query: options.query.trim(),
  trim: options.trim,
  removeBlank: options.removeBlank,
  uniqueBy: [...options.uniqueBy]
}))
const canExport = computed(() => !busy.value && !rendering.value && !exporting.value && !error.value && preview.value?.total > 0 && formats[exportCfg.format] && exportCfg.outputDir.trim() && exportCfg.fileName.trim())
const label = (item) => (item.updatedAt ? new Date(item.updatedAt * 1000).toLocaleString() : '旧版记录') + ' · ' + item.total + ' 行 · ' + item.columns.length + ' 列' + (item.partial ? ' · 部分完成' : '') + ' · ' + item.columns.slice(0, 3).join(' / ')
const resetView = () => {
  columns.value = (selected.value?.columns || []).map((source) => ({ source, label: source, enabled: true }))
  Object.assign(options, { query: '', trim: false, removeBlank: false, uniqueBy: [] })
  output.value = ''
  outputTaskId.value = ''
  page.value = 1
}
let generation = 0
let listRevision = 0
let timer
onBeforeUnmount(() => {
  clearTimeout(timer)
  listRevision++
  generation++
})
const schedulePreview = () => {
  clearTimeout(timer)
  const current = ++generation
  preview.value = null
  rendering.value = false
  if (!selected.value) return
  error.value = ''
  if (!chosen.value.length) {
    error.value = '请至少选择一列'
    return
  }
  rendering.value = true
  timer = setTimeout(async () => {
    try {
      const response = await callApi('webauto_result_preview', {
        resultId: resultId.value,
        view: view.value,
        revision: selected.value.revision,
        offset: (page.value - 1) * pageSize,
        limit: pageSize
      })
      if (generation !== current) return
      if (!response.ok) throw new Error(response.message || '读取预览失败')
      const lastPage = Math.max(1, Math.ceil(response.data.total / pageSize))
      if (page.value > lastPage) {
        page.value = lastPage
        return
      }
      preview.value = response.data
    } catch (exception) {
      if (generation === current) error.value = exception.message || '读取预览失败'
    } finally {
      if (generation === current) rendering.value = false
    }
  }, 240)
}
watch(
  view,
  () => {
    page.value = 1
    output.value = ''
    outputTaskId.value = ''
    schedulePreview()
  },
  { deep: true }
)
watch(page, schedulePreview)
watch(chosen, (items) => {
  const kept = new Set(items.map((item) => item.source))
  if (options.uniqueBy.some((name) => !kept.has(name))) options.uniqueBy = options.uniqueBy.filter((name) => kept.has(name))
})
const loadRecords = async (requested = '') => {
  const current = ++listRevision
  busy.value = true
  error.value = ''
  clearTimeout(timer)
  generation++
  rendering.value = false
  try {
    const response = await callApi('webauto_results')
    if (current !== listRevision) return
    if (!response.ok) throw new Error(response.message || '读取采集历史失败')
    const previous = selected.value
    records.value = response.data.items || []
    const match = records.value.find((item) => item.id === requested)
    if (requested && !match) {
      resultId.value = ''
      preview.value = null
      columns.value = []
      throw new Error('原任务没有可用的本机结果，请从列表选择其他记录')
    }
    resultId.value = match?.id || records.value[0]?.id || ''
    if (previous && previous.id === resultId.value && JSON.stringify(previous.columns) === JSON.stringify(selected.value?.columns)) {
      if (previous.revision !== selected.value.revision) {
        output.value = ''
        outputTaskId.value = ''
      }
      schedulePreview()
    } else resetView()
  } catch (exception) {
    if (current === listRevision) error.value = exception.message || '读取采集记录失败'
  } finally {
    if (current === listRevision) busy.value = false
  }
}
const move = (index, delta) => {
  const destination = index + delta
  if (destination < 0 || destination >= columns.value.length) return
  columns.value.splice(destination, 0, columns.value.splice(index, 1)[0])
}
const chooseFolder = async () => {
  try {
    const path = await callApiRaw('system_pySelectDirDialog', exportCfg.outputDir)
    if (path) exportCfg.outputDir = path
  } catch (exception) {
    ElMessage.error(exception.message || '选择输出目录失败')
  }
}
const save = async () => {
  if (!canExport.value) return
  exporting.value = true
  try {
    const response = await callApi('webauto_export', {
      resultId: resultId.value,
      revision: preview.value.revision,
      view: view.value,
      format: exportCfg.format,
      outputDir: exportCfg.outputDir.trim(),
      fileName: exportCfg.fileName.trim()
    })
    if (!response.ok || !response.data.outputPath) throw new Error(response.message || '导出失败')
    output.value = response.data.outputPath
    outputTaskId.value = response.data.taskId || ''
    ElMessage.success('已导出 ' + response.data.total + ' 行数据')
  } catch (exception) {
    ElMessage.error(exception.message || '导出失败')
  } finally {
    exporting.value = false
  }
}
watch(
  () => props.initialId,
  (id) => loadRecords(id)
)
onMounted(() => loadRecords(props.initialId))
</script>

<template>
  <div v-loading="busy" class="result-editor">
    <div class="result-header">
      <div>
        <h3>检查并导出本机记录</h3>
        <p>预览和导出使用同一组条件。筛选与改名不修改原始采集结果。</p>
      </div>
      <el-button :disabled="exporting" @click="emit('back')">返回采集</el-button>
    </div>
    <el-form :disabled="exporting || busy" label-position="top">
      <div class="result-header">
        <el-select v-model="resultId" filterable placeholder="选择本机采集结果" @change="resetView">
          <el-option v-for="item in records" :key="item.id" :label="label(item)" :value="item.id" />
        </el-select>
        <el-button @click="loadRecords(resultId)">刷新记录</el-button>
      </div>
      <el-alert v-if="error" type="warning" :closable="false" :title="error" />
      <el-empty v-if="!busy && !records.length && !error" description="本机尚无可导出的采集结果" />
      <template v-if="selected">
        <el-alert v-if="selected.partial" type="warning" :closable="false" :title="'这批记录未全部完成。仅导出已保存的行。' + (selected.failureCount ? '有 ' + selected.failureCount + ' 条详情读取失败。' : '')" />
        <div class="filter-row">
          <el-input v-model="options.query" clearable placeholder="在选中列中筛选文本" />
          <el-checkbox v-model="options.trim">去除首尾空白</el-checkbox>
          <el-checkbox v-model="options.removeBlank">移除全空行</el-checkbox>
          <el-button text type="primary" @click="resetView">重置视图</el-button>
        </div>
        <el-collapse>
          <el-collapse-item name="columns" :title="'选择、改名和调整列序（已选 ' + chosen.length + ' / ' + columns.length + '）'">
            <div class="columns">
              <div v-for="(item, index) in columns" :key="item.source" class="column">
                <el-checkbox v-model="item.enabled" :title="item.source">{{ item.source }}</el-checkbox>
                <el-input v-model="item.label" :disabled="!item.enabled || exporting" :aria-label="item.source + ' 的导出列名'" placeholder="导出列名" />
                <el-button text :disabled="!index" :aria-label="'上移 ' + item.source" @click="move(index, -1)">↑</el-button>
                <el-button text :disabled="index === columns.length - 1" :aria-label="'下移 ' + item.source" @click="move(index, 1)">↓</el-button>
              </div>
            </div>
          </el-collapse-item>
        </el-collapse>
        <el-form-item label="按所选列组合去重（区分大小写，保留原顺序中的第一行）">
          <el-select v-model="options.uniqueBy" multiple clearable collapse-tags placeholder="留空保留所有重复行">
            <el-option v-for="item in chosen" :key="item.source" :label="item.label || item.source" :value="item.source" />
          </el-select>
        </el-form-item>
        <div v-loading="rendering" class="preview" aria-live="polite">
          <template v-if="preview">
            <p>
              原始 {{ preview.sourceCount }} 行，已过滤 {{ preview.filtered }} 行、移除 {{ preview.blank }} 个空行和 {{ preview.duplicates }} 个重复行。<b>将导出 {{ preview.total }} 行、{{ preview.columns.length }} 列</b>
            </p>
            <el-table :data="preview.rows" height="300" size="small" border empty-text="没有符合条件的数据">
              <el-table-column type="index" width="64" :index="(page - 1) * pageSize + 1" />
              <el-table-column v-for="column in preview.profiles" :key="column.source" min-width="155" show-overflow-tooltip>
                <template #header
                  >{{ column.label }} <small v-if="column.empty">空值 {{ column.empty }}</small></template
                >
                <template #default="{ row }">{{ row[column.label] }}</template>
              </el-table-column>
            </el-table>
            <el-pagination v-if="preview.total > pageSize" v-model:current-page="page" :page-size="pageSize" :total="preview.total" layout="prev, pager, next, total" />
          </template>
        </div>
        <div class="filter-row">
          <el-radio-group v-model="exportCfg.format">
            <el-radio-button v-for="(name, value) in formats" :key="value" :label="value">{{ name }}</el-radio-button>
          </el-radio-group>
          <el-input v-model="exportCfg.fileName" clearable placeholder="文件名"
            ><template #append>{{ suffix }}</template></el-input
          >
        </div>
        <div class="filter-row">
          <el-input v-model="exportCfg.outputDir" placeholder="选择保存目录" clearable
            ><template #append><el-button @click="chooseFolder">选择目录</el-button></template></el-input
          >
          <el-button type="primary" :loading="exporting" :disabled="!canExport" @click="save">导出 {{ preview?.total || 0 }} 行</el-button>
        </div>
      </template>
    </el-form>
    <template v-if="output">
      <p class="output">上次导出 {{ output }}</p>
      <ResultActions :source-task-id="outputTaskId" :assets="[{ path: output, kind: 'file' }]" />
    </template>
  </div>
</template>

<style scoped>
.result-editor {
  padding: 18px;
  background: var(--ppx-bg-surface);
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
}
.result-header,
.filter-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 14px;
}
.result-header {
  justify-content: space-between;
}
.result-header > .el-select,
.filter-row > .el-input {
  flex: 1 1 220px;
}
.filter-row,
.el-form-item {
  margin-top: 14px;
}
.result-editor h3 {
  margin: 0;
  font-size: 17px;
}
.result-editor p,
.result-editor small {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
  margin: 4px 0;
}
.result-editor b {
  color: var(--ppx-text-primary);
}
.output {
  overflow-wrap: anywhere;
}
.columns {
  max-height: 300px;
  overflow-y: auto;
}
.column {
  display: grid;
  grid-template-columns: minmax(100px, 1fr) minmax(130px, 2fr) auto auto;
  gap: 6px;
  align-items: center;
  margin-bottom: 5px;
}
.column .el-button {
  margin-left: 0;
}
.column :deep(.el-checkbox__label) {
  overflow: hidden;
  text-overflow: ellipsis;
}
.preview {
  min-height: 52px;
}
</style>
