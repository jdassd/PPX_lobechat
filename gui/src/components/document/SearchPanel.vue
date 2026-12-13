<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useDraft } from '@/utils/workspace'
import { callApiRaw } from '@/utils/pyapi'
import DocumentExcerpt from './DocumentExcerpt.vue'
import { formatBytes, lastModified, locationLabel, openLocal } from './format'

const props = defineProps({
  status: { type: Object, required: true },
  checking: Boolean,
  revision: { type: Number, required: true }
})
const emit = defineEmits(['prepare', 'removed'])
const defaults = { query: '', matchMode: 'all', scope: 'all', exclude: '', extension: '', directory: '', wholeWord: false, caseSensitive: false, modifiedFrom: '', modifiedTo: '', sortBy: 'relevance', limit: 20 }
const form = useDraft('document/DocumentTool/searchForm', { ...defaults })
const advancedCount = computed(() => [form.exclude, form.directory, form.extension, form.wholeWord, form.caseSensitive, form.modifiedFrom, form.modifiedTo].filter(Boolean).length)
const expanded = ref(advancedCount.value > 0)
const results = ref(null)
const page = ref(1)
const searching = ref(false)
const error = ref('')
const hit = ref(null)
const locationIndex = ref(0)
const activeLocation = computed(() => hit.value?.locations?.[locationIndex.value])
const pagePreview = ref('')
const previewError = ref('')
const loadingPreview = ref(false)
let requestId = 0
let previewId = 0

const resetSearch = () => {
  requestId += 1
  searching.value = false
  error.value = ''
  hit.value = null
  results.value = null
  page.value = 1
}
watch(form, resetSearch, { deep: true, flush: 'sync' })
watch(() => props.revision, resetSearch)
const clearConditions = () => {
  for (const key of ['exclude', 'extension', 'directory', 'wholeWord', 'caseSensitive', 'modifiedFrom', 'modifiedTo']) form[key] = defaults[key]
}
const chooseDirectory = async () => {
  try {
    const path = await callApiRaw('system_pySelectDirDialog', form.directory || '')
    if (path) form.directory = path
  } catch (cause) {
    ElMessage.error(cause.message || '选择目录失败')
  }
}
const search = async (number = 1) => {
  if (!form.query.trim()) return ElMessage.warning('请输入搜索关键词')
  if (form.modifiedFrom && form.modifiedTo && form.modifiedFrom > form.modifiedTo) return ElMessage.warning('开始日期不能晚于结束日期')
  const request = ++requestId
  searching.value = true
  error.value = ''
  hit.value = null
  try {
    const response = await callApiRaw('document_index_search', { ...form, offset: (number - 1) * form.limit })
    if (request !== requestId) return
    if (response?.code !== 0) throw new Error(response?.msg || '搜索失败')
    if (number > 1 && !response.results.length && response.total) return search(Math.ceil(response.total / form.limit))
    page.value = response.total ? number : 1
    results.value = response
  } catch (cause) {
    if (request === requestId) {
      results.value = null
      error.value = cause.message || '搜索失败'
    }
  } finally {
    if (request === requestId) searching.value = false
  }
}
const updateResultView = (key, value) => {
  form[key] = value
  search()
}
const removeResult = async (item) => {
  const request = requestId
  try {
    const response = await callApiRaw('document_index_remove', { path: item.path })
    if (response?.code !== 0) throw new Error(response?.msg || '移除失败')
    emit('removed')
    if (request === requestId) search(page.value)
  } catch (cause) {
    ElMessage.error(cause.message || '移除失败')
  }
}
const locate = (item, index) => {
  hit.value = item
  locationIndex.value = index
}
watch(activeLocation, async (location) => {
  const request = ++previewId
  pagePreview.value = ''
  previewError.value = ''
  loadingPreview.value = false
  if (!location?.page || !hit.value) return
  loadingPreview.value = true
  try {
    const data = await callApiRaw('pdf_page_preview', { filePath: hit.value.path, sourceSignature: hit.value.sourceSignature, pageNumbers: [location.page], width: 480 })
    if (request !== previewId) return
    if (data?.code !== 0 || !data.pages?.[0]?.preview) throw new Error(data?.msg || '该页无法预览')
    pagePreview.value = data.pages[0].preview
  } catch (cause) {
    if (request === previewId) previewError.value = cause.message || '该页无法预览'
  } finally {
    if (request === previewId) loadingPreview.value = false
  }
})
</script>

<template>
  <section class="panel search-panel">
    <header>
      <h4>本地文档搜索</h4>
      <p>在 {{ status.documents }} 份已索引文档中查找。内容和搜索记录保留在本机。</p>
    </header>
    <div class="search-box">
      <el-input v-model="form.query" size="large" clearable :placeholder="form.matchMode === 'phrase' ? '输入要连续匹配的文字，空格也会参与匹配' : '输入关键词，多个词用空格分隔'" @keyup.enter="search()">
        <template #prepend>
          <el-select v-model="form.scope" class="scope" aria-label="搜索范围">
            <el-option label="文件名和正文" value="all" />
            <el-option label="仅文件名" value="title" />
            <el-option label="仅正文" value="content" />
          </el-select>
        </template>
      </el-input>
      <el-button type="primary" size="large" :loading="searching" @click="search()">搜索</el-button>
    </div>
    <div class="toolbar">
      <el-radio-group v-model="form.matchMode" size="small" aria-label="关键词匹配方式">
        <el-radio-button value="all">包含所有词</el-radio-button>
        <el-radio-button value="any">包含任一词</el-radio-button>
        <el-radio-button value="phrase">完整短语</el-radio-button>
      </el-radio-group>
      <el-button text :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起筛选' : '高级筛选' }}{{ advancedCount ? '（' + advancedCount + '）' : '' }}</el-button>
      <el-button v-if="advancedCount" text @click="clearConditions">清除筛选</el-button>
    </div>
    <el-form v-if="expanded" label-position="top" class="filters">
      <el-form-item label="文件类型">
        <el-select v-model="form.extension" clearable placeholder="全部类型">
          <el-option v-for="ext in status.extensions" :key="ext" :label="ext" :value="ext" />
        </el-select>
      </el-form-item>
      <el-form-item label="目录及其子目录">
        <el-input v-model="form.directory" clearable placeholder="不限目录">
          <template #append><el-button @click="chooseDirectory">选择</el-button></template>
        </el-input>
      </el-form-item>
      <el-form-item label="排除含任一词的文档">
        <el-input v-model="form.exclude" clearable placeholder="多个排除词用空格分隔" @keyup.enter="search()" />
      </el-form-item>
      <el-form-item label="源文件修改日期">
        <div class="dates">
          <el-date-picker v-model="form.modifiedFrom" type="date" value-format="YYYY-MM-DD" placeholder="开始日期" aria-label="最早修改日期" />
          <span>至</span>
          <el-date-picker v-model="form.modifiedTo" type="date" value-format="YYYY-MM-DD" placeholder="结束日期" aria-label="最晚修改日期" />
        </div>
      </el-form-item>
      <el-form-item class="case-options">
        <el-checkbox v-model="form.caseSensitive">区分大小写</el-checkbox>
        <el-checkbox v-model="form.wholeWord">全字匹配</el-checkbox>
        <p v-if="form.wholeWord">命中词两侧不能紧接汉字、字母、数字或下划线。搜索连续中文中的一部分时可关闭。</p>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div v-if="results" class="toolbar result-heading">
      <strong>找到 {{ results.total }} 份文档</strong>
      <el-select :model-value="form.sortBy" aria-label="结果排序" style="width: 146px" @change="updateResultView('sortBy', $event)">
        <el-option label="按相关度" value="relevance" />
        <el-option label="最近修改优先" value="modified" />
        <el-option label="最近索引优先" value="indexed" />
        <el-option label="按文件名" value="title" />
      </el-select>
      <el-select :model-value="form.limit" aria-label="每页结果数" style="width: 128px" @change="updateResultView('limit', $event)">
        <el-option v-for="size in [10, 20, 50, 100, 200]" :key="size" :label="'每页 ' + size + ' 份'" :value="size" />
      </el-select>
    </div>
    <article v-for="item in results?.results || []" :key="item.path" class="result">
      <div class="toolbar">
        <el-tag size="small" type="info">{{ item.extension.slice(1).toUpperCase() }}</el-tag>
        <strong><DocumentExcerpt :parts="item.titleParts" /></strong>
        <el-tag v-if="item.missing || item.unavailable" type="danger" size="small">{{ item.missing ? '源文件缺失' : '源文件无法访问' }}</el-tag>
        <el-tag v-else-if="item.stale" type="warning" size="small">索引已过期</el-tag>
        <el-tag v-if="item.truncated" type="warning" size="small">内容仅索引了一部分</el-tag>
        <el-tag v-if="!item.hasLocationIndex" type="info" size="small">旧索引，可重新提取位置</el-tag>
      </div>
      <p v-if="item.excerpt" class="excerpt"><DocumentExcerpt :parts="item.excerptParts" /></p>
      <div v-if="item.locations.length" class="locations">
        <el-button v-for="(location, index) in item.locations.slice(0, 4)" :key="location.start" link type="primary" :disabled="item.stale" @click="locate(item, index)">{{ locationLabel(location) }}</el-button>
        <el-button v-if="item.locations.length > 4" text :disabled="item.stale" @click="locate(item, 4)">{{ item.moreLocations ? '查看前 20 处' : '查看全部 ' + item.locations.length + ' 处' }}</el-button>
      </div>
      <p class="file-path">{{ item.path }}</p>
      <div class="toolbar">
        <small>{{ formatBytes(item.size) }} · 索引时的修改日期 {{ lastModified(item.modifiedAt) }}</small>
        <el-button text type="primary" :disabled="item.missing || item.unavailable" @click="openLocal(item.path)">打开</el-button>
        <el-button v-if="!item.missing && !item.unavailable && (item.stale || !item.hasLocationIndex)" text @click="emit('prepare', item)">加入更新</el-button>
        <el-popconfirm title="只移除索引记录，保留源文件。确认移除？" @confirm="removeResult(item)">
          <template #reference><el-button text type="danger">移出索引</el-button></template>
        </el-popconfirm>
      </div>
    </article>
    <el-pagination v-if="results && results.total > form.limit" :current-page="page" :page-size="form.limit" :total="results.total" :disabled="searching" :pager-count="5" layout="prev, pager, next, jumper" @current-change="search" />
    <el-empty v-if="!searching && !checking && !error && !status.documents" description="尚未建立索引，先添加需要搜索的文件或目录。">
      <el-button type="primary" @click="emit('prepare')">建立索引</el-button>
    </el-empty>
    <el-empty v-else-if="results && !results.total" description="未找到匹配文档。可减少关键词、清除筛选或更新索引。" />
    <el-dialog :model-value="Boolean(hit)" :title="hit?.title || '命中位置'" width="min(740px, 90vw)" @close="hit = null">
      <template v-if="hit && activeLocation">
        <el-select v-model="locationIndex" aria-label="查看命中位置">
          <el-option v-for="(location, index) in hit.locations" :key="location.start" :value="index" :label="locationLabel(location)" />
        </el-select>
        <p class="excerpt"><DocumentExcerpt :parts="activeLocation.parts" /></p>
        <p v-if="loadingPreview">正在读取原页…</p>
        <el-alert v-if="previewError" :title="previewError" type="warning" :closable="false" />
        <el-image v-if="pagePreview" :src="pagePreview" :preview-src-list="[pagePreview]" alt="源文件命中页" />
        <p v-if="activeLocation.paragraph">正文段落编号包含表格内的段落。</p>
        <p class="file-path">{{ hit.path }}</p>
        <el-button type="primary" @click="openLocal(hit.path)">打开源文件</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.search-panel {
  container-type: inline-size;
}
.search-panel p,
.search-panel small {
  color: var(--ppx-text-muted);
  font-size: 13px;
  line-height: 1.65;
}
.scope {
  width: 144px;
}
.search-box,
.dates,
.toolbar,
.locations {
  display: flex;
  align-items: center;
  gap: 10px;
}
.search-box,
.result-heading {
  margin: 18px 0 10px;
}
.toolbar,
.locations {
  flex-wrap: wrap;
  gap: 4px 10px;
}
.toolbar .el-button,
.locations .el-button {
  margin-left: 0;
}
.toolbar strong,
.toolbar small {
  margin-right: auto;
  overflow-wrap: anywhere;
}
.filters {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
  column-gap: 18px;
  margin: 14px 0;
}
.case-options {
  grid-column: 1 / -1;
}
.dates {
  width: 100%;
}
.dates :deep(.el-date-editor) {
  min-width: 0;
  flex: 1;
}
.result {
  border-top: 1px solid var(--ppx-glass-border);
  padding: 16px 0;
}
.search-panel .excerpt {
  margin: 9px 0;
  color: var(--ppx-text-primary);
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.file-path {
  overflow-wrap: anywhere;
  margin: 6px 0;
}
.el-image {
  display: block;
  text-align: center;
}
@container (max-width: 700px) {
  .filters {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
