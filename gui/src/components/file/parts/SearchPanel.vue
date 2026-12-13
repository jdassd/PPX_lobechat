<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDraft } from '../../../utils/workspace'
import { callApi, callApiRaw } from '@/utils/pyapi'
import ResultActions from '../../shared/ResultActions.vue'
import { openPath, parseExtensions, readableSize, ready } from './useFileBatch'

const state = useDraft('file/parts/SearchPanel/state', {
  directory: '',
  excludeDirectory: '',
  keyword: '',
  matchMode: 'contains',
  matchPath: false,
  caseSensitive: false,
  extensions: '',
  recursive: true,
  minSize: 0,
  maxSize: 0,
  sizeUnit: 'B',
  modifiedRange: [],
  limit: 500
})
const presets = [
  { label: '办公文档', extensions: 'pdf,doc,docx,xls,xlsx,ppt,pptx,txt,csv,odt,ods' },
  { label: '图片', extensions: 'png,jpg,jpeg,bmp,tif,tiff,webp,heic,gif,svg' },
  { label: '音视频', extensions: 'mp4,mov,mkv,webm,avi,mp3,wav,flac,m4a,ogg' },
  { label: '压缩包', extensions: 'zip,7z,rar,tar,gz,bz2,xz' }
]
const unitBytes = { B: 1, KB: 1024, MB: 1024 ** 2, GB: 1024 ** 3 }
const sizeFactor = computed(() => unitBytes[state.sizeUnit] || 1)
const queryLabel = computed(() => (state.matchPath ? '路径' : '文件名') + (state.matchMode === 'contains' ? '包含' : '匹配'))
const placeholder = computed(() => {
  if (state.matchMode === 'wildcard') return state.matchPath ? '如 */财务/*报表?.xlsx' : '如 报表-202?-*.xlsx'
  if (state.matchMode === 'exact') return state.matchPath ? '输入完整路径，含文件名' : '完整文件名，含扩展名'
  return '按文字匹配，例如 报告[1]'
})
const loading = ref(false)
const picking = ref(false)
const busy = computed(() => loading.value || picking.value)
const result = shallowRef(null)
const error = ref('')
const filter = ref('')
const page = ref(1)
const pageSize = 50
const sort = ref({})
const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })
const filtered = computed(() => {
  const term = filter.value.trim().toLocaleLowerCase()
  const matches = (result.value?.items || []).filter((item) => !term || item.relativePath.toLocaleLowerCase().includes(term))
  const { prop, order } = sort.value
  if (prop && order) {
    matches.sort((a, b) => {
      const difference = typeof a[prop] === 'number' ? a[prop] - b[prop] : collator.compare(a[prop], b[prop])
      return order === 'descending' ? -difference : difference
    })
  }
  return matches
})
const visible = computed(() => filtered.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const assets = computed(() => {
  const paths = new Map((result.value?.outputAssets || []).map((asset) => [asset.path, asset]))
  return filtered.value.map((item) => paths.get(item.path)).filter(Boolean)
})
const totalBytes = computed(() => filtered.value.reduce((sum, item) => sum + item.size, 0))
const setSort = ({ prop, order }) => {
  sort.value = { prop, order }
}
const folder = (path) => path.slice(0, Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1)
const formatTime = (seconds) => new Date(seconds * 1000).toLocaleString()
let revision = 0
let disposed = false
watch(
  state,
  () => {
    revision += 1
    result.value = null
    error.value = ''
  },
  { flush: 'sync' }
)
watch([filter, sort], () => {
  page.value = 1
})
onBeforeUnmount(() => {
  disposed = true
  revision += 1
})

const selectDir = async (field) => {
  if (busy.value || !ready()) return
  const current = revision
  picking.value = true
  try {
    const directory = await callApiRaw('system_pySelectDirDialog', state[field] || state.directory)
    if (!disposed && current === revision && directory) state[field] = directory
  } catch (failure) {
    if (!disposed && current === revision) error.value = failure.message || '目录选择失败'
  } finally {
    picking.value = false
  }
}
const dayBoundary = (value, end) => {
  if (!value) return 0
  const [year, month, day] = value.split('-').map(Number)
  // The desktop's local calendar day may be shorter or longer than 24 hours.
  const midnight = new Date(year, month - 1, day + (end ? 1 : 0)).getTime() / 1000
  return end ? midnight - 0.000001 : midnight
}
const runSearch = async () => {
  if (busy.value || !ready()) return
  if (!state.directory) return ElMessage.warning('请选择目录')
  const current = revision
  const options = {
    directory: state.directory,
    excludeDirectory: state.excludeDirectory,
    keyword: state.keyword,
    matchMode: state.matchMode,
    matchPath: state.matchPath,
    caseSensitive: state.caseSensitive,
    extensions: parseExtensions(state.extensions),
    recursive: state.recursive,
    minSize: Math.round((state.minSize || 0) * sizeFactor.value),
    maxSize: Math.round((state.maxSize || 0) * sizeFactor.value),
    modifiedStart: dayBoundary(state.modifiedRange?.[0], false),
    modifiedEnd: dayBoundary(state.modifiedRange?.[1], true),
    limit: state.limit
  }
  loading.value = true
  result.value = null
  error.value = ''
  filter.value = ''
  page.value = 1
  sort.value = {}
  try {
    const response = await callApi('file_search', options)
    if (disposed || current !== revision) return
    if (response.ok) result.value = response.data
    else error.value = response.message || '搜索失败'
  } catch (failure) {
    if (!disposed && current === revision) error.value = failure.message || '搜索失败'
  } finally {
    loading.value = false
  }
}
const copyPaths = async () => {
  try {
    await navigator.clipboard.writeText(filtered.value.map((item) => item.path).join('\n'))
    ElMessage.success('已复制当前筛选结果的完整路径')
  } catch {
    ElMessage.warning('无法写入剪贴板，可在结果中手动复制路径')
  }
}
</script>

<template>
  <section class="panel search-panel">
    <header>
      <h4>查找文件，再继续处理</h4>
      <p>按名称或完整路径查找，支持通配符、文件大小和修改日期。搜索结果可直接交给下一工具。</p>
    </header>
    <el-form :model="state" label-width="105px" :disabled="busy" @submit.prevent="runSearch">
      <el-form-item label="搜索目录">
        <div class="field-row">
          <el-input v-model="state.directory" placeholder="选择要搜索的目录" readonly :title="state.directory" />
          <el-button :loading="picking" @click="selectDir('directory')">选择目录</el-button>
          <el-checkbox v-model="state.recursive">包含子目录</el-checkbox>
        </div>
      </el-form-item>
      <el-form-item :label="queryLabel">
        <el-input v-model="state.keyword" :placeholder="placeholder" clearable @keydown.enter.prevent="runSearch" />
      </el-form-item>
      <el-form-item label="匹配方式">
        <div class="field-row">
          <el-radio-group v-model="state.matchMode" size="small">
            <el-radio-button value="contains">包含</el-radio-button>
            <el-radio-button value="exact">完全匹配</el-radio-button>
            <el-radio-button value="wildcard">通配符</el-radio-button>
          </el-radio-group>
          <el-checkbox v-model="state.matchPath">完整路径</el-checkbox>
          <el-checkbox v-model="state.caseSensitive">区分大小写</el-checkbox>
        </div>
        <small v-if="state.matchMode === 'wildcard'">匹配整个名称或路径。* 表示任意数量的字符，? 表示一个字符，方括号按原文字匹配。</small>
      </el-form-item>
      <el-form-item label="扩展名">
        <div class="field-row">
          <el-input v-model="state.extensions" placeholder="逗号分隔，如 pdf,docx。留空不限" clearable @keydown.enter.prevent="runSearch" />
          <el-dropdown trigger="click" :disabled="busy" @command="state.extensions = $event">
            <el-button>常用类型</el-button>
            <template #dropdown>
              <el-dropdown-menu
                ><el-dropdown-item v-for="item in presets" :key="item.label" :command="item.extensions">{{ item.label }}</el-dropdown-item></el-dropdown-menu
              >
            </template>
          </el-dropdown>
        </div>
      </el-form-item>
      <el-form-item label="大小范围">
        <div class="size-range">
          <el-input-number v-model="state.minSize" :disabled="busy" :min="0" :precision="sizeFactor === 1 ? 0 : 2" controls-position="right" aria-label="最小大小" />
          <span>至</span>
          <el-input-number v-model="state.maxSize" :disabled="busy" :min="0" :precision="sizeFactor === 1 ? 0 : 2" controls-position="right" aria-label="最大大小" />
          <el-select v-model="state.sizeUnit" aria-label="文件大小单位">
            <el-option v-for="unit in Object.keys(unitBytes)" :key="unit" :label="unit === 'B' ? '字节' : unit" :value="unit" />
          </el-select>
        </div>
        <small>0 表示不限，1 MB 按 1024 KB 计算。</small>
      </el-form-item>
      <el-form-item label="修改日期">
        <el-date-picker v-model="state.modifiedRange" type="daterange" value-format="YYYY-MM-DD" start-placeholder="起始日期" end-placeholder="结束日期" range-separator="至" unlink-panels />
      </el-form-item>
      <el-form-item label="跳过目录">
        <div class="field-row">
          <el-input v-model="state.excludeDirectory" placeholder="可选，例如归档或导出目录" readonly :title="state.excludeDirectory" />
          <el-button @click="selectDir('excludeDirectory')">选择跳过目录</el-button>
          <el-button v-if="state.excludeDirectory" text @click="state.excludeDirectory = ''">清除</el-button>
        </div>
      </el-form-item>
      <el-form-item label="最多结果">
        <div class="field-row">
          <el-input-number v-model="state.limit" :disabled="busy" :min="50" :max="2000" :precision="0" />
          <el-button type="primary" native-type="submit" :loading="loading" :disabled="picking">开始搜索</el-button>
        </div>
      </el-form-item>
    </el-form>
    <p class="search-scope">只检查普通文件，跳过链接、PPX 回收站和历史目录。筛选条件先于数量上限生效。</p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <template v-if="result">
      <el-alert v-if="result.partial" :title="result.msg" description="请缩小范围后重新搜索，或仅处理下方已找到的文件。" type="warning" :closable="false" show-icon />
      <p class="search-summary">
        {{ result.complete ? '搜索完整' : '结果不完整' }} · 已找到 {{ result.items.length }} 个文件 <small>已检查 {{ result.scannedEntries }} 个条目，跳过 {{ result.skippedLinks }} 个链接</small>
        <small v-if="result.skippedInternal">已排除 {{ result.skippedInternal }} 个回收、历史或任务临时项</small>
      </p>
      <details v-if="result.errorCount" class="search-errors">
        <summary>查看 {{ result.errorCount }} 项未完成原因（最多显示 20 项）</summary>
        <ul>
          <li v-for="(issue, index) in result.errors" :key="index">{{ issue.path }} · {{ issue.message }}</li>
        </ul>
      </details>
      <section v-if="result.items.length" class="result-table" aria-label="搜索结果">
        <div class="field-row result-toolbar">
          <el-input v-model="filter" placeholder="在结果路径中再次筛选" aria-label="筛选结果路径" clearable size="small" />
          <span>{{ filtered.length }} 项 · {{ readableSize(totalBytes) }}</span>
          <el-button text type="primary" size="small" :disabled="!filtered.length" @click="copyPaths">复制全部筛选路径</el-button>
          <el-button text type="primary" size="small" @click="openPath(state.directory)">打开搜索目录</el-button>
        </div>
        <el-table :data="visible" max-height="340" border size="small" empty-text="当前筛选中没有匹配文件" @sort-change="setSort">
          <el-table-column label="文件名" prop="name" min-width="154" sortable="custom">
            <template #default="{ row }"
              ><button class="path-link" type="button" :title="row.path" @click="openPath(row.path)">{{ row.name }}</button></template
            >
          </el-table-column>
          <el-table-column label="相对路径" prop="relativePath" min-width="145" sortable="custom" show-overflow-tooltip />
          <el-table-column label="大小" prop="size" width="106" align="right" sortable="custom">
            <template #default="{ row }">{{ row.sizeText }}</template>
          </el-table-column>
          <el-table-column label="修改时间" prop="modified" min-width="155" sortable="custom">
            <template #default="{ row }">{{ formatTime(row.modified) }}</template>
          </el-table-column>
          <el-table-column label="位置" width="65" fixed="right">
            <template #default="{ row }"><el-button link type="primary" :title="folder(row.path)" @click="openPath(folder(row.path))">目录</el-button></template>
          </el-table-column>
        </el-table>
        <div class="result-actions">
          <el-pagination v-if="filtered.length > pageSize" v-model:current-page="page" :page-size="pageSize" :pager-count="5" :total="filtered.length" layout="total, prev, pager, next" small aria-label="搜索结果分页" />
          <ResultActions v-if="assets.length" :assets="assets" />
        </div>
      </section>
      <el-empty v-else :description="result.complete ? '未找到匹配文件，可调整关键词或扩展名' : '尚未返回文件，请查看未完成原因'" :image-size="70" />
    </template>
  </section>
</template>

<style scoped>
.search-scope,
small {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.5;
}
.search-panel .el-form-item small {
  width: 100%;
  margin-top: 5px;
}
.search-summary,
.result-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
}
.search-errors {
  margin: 12px 0;
  overflow-wrap: anywhere;
}
.search-errors summary {
  cursor: pointer;
}
.search-panel .field-row {
  min-width: 0;
  flex-wrap: wrap;
}
.search-panel .field-row > .el-input {
  flex: 1 1 180px;
  min-width: 120px;
}
.search-panel .field-row :deep(.el-checkbox) {
  margin-right: 0;
}
.size-range {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) 95px;
  gap: 8px;
  align-items: center;
  width: 100%;
}
.size-range :deep(.el-input-number),
.search-panel :deep(.el-date-editor) {
  width: 100%;
  min-width: 0;
  max-width: 100%;
}
.result-toolbar {
  margin-bottom: 10px;
  font-size: 12px;
}
.result-toolbar :deep(.el-button) {
  margin-left: 0;
}
.result-actions {
  margin-top: 12px;
  justify-content: space-between;
}
.path-link {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--el-color-primary);
  text-align: left;
  font: inherit;
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.path-link:hover {
  text-decoration: underline;
}
@media (max-width: 850px) {
  .size-range {
    grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  }
  .size-range > .el-select {
    grid-column: 1 / -1;
    width: 100px;
  }
}
</style>
