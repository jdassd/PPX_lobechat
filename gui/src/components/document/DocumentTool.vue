<script setup>
import { mergeFileQueue, toFileObjects, useDraft } from '../../utils/workspace'
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw } from '@/utils/pyapi'
import { useInitialTab } from '@/composables/useInitialTab'
import ToolWorkspace from '@/components/shared/ToolWorkspace.vue'
import SearchPanel from './SearchPanel.vue'
import IndexPanel from './IndexPanel.vue'
import TablePanel from './TablePanel.vue'

const props = defineProps({ initialTab: { type: String, default: '' } })
const tabs = [
  { name: 'search', label: '全文搜索' },
  { name: 'index', label: '文档索引' },
  { name: 'table', label: '表格 OCR' }
]
const activeTab = useInitialTab(tabs, () => props.initialTab, 'search', 'document')
const status = reactive({ documents: 0, freshDocuments: 0, staleDocuments: 0, missingDocuments: 0, unavailableDocuments: 0, staleSamples: [], sourceBytes: 0, databaseBytes: 0, updatedAt: 0, extensions: [] })
const indexForm = useDraft('document/DocumentTool/indexForm', { directories: [], files: [], extensions: [], recursive: true, rebuild: false, prune: false, ocr: false })
const revision = ref(0)
const checking = ref(false)
const statusError = ref('')
let statusRequest = 0
const refreshStatus = async (full = true) => {
  const request = ++statusRequest
  statusError.value = ''
  checking.value = true
  try {
    const response = await callApiRaw('document_index_status', { summaryOnly: !full })
    if (request !== statusRequest) return
    if (response?.code !== 0) throw new Error(response?.msg || '索引状态读取失败')
    Object.assign(status, response)
  } catch (error) {
    if (request === statusRequest) statusError.value = error.message || '索引状态读取失败'
  } finally {
    if (request === statusRequest) checking.value = false
  }
}
const indexChanged = () => {
  revision.value += 1
  refreshStatus()
}
const prepareUpdate = (item) => {
  if (item?.path) {
    indexForm.files = mergeFileQueue(indexForm.files, toFileObjects([item.path]))
    const extension = '.' + item.path.split('.').pop().toLowerCase()
    if (indexForm.extensions.length && !indexForm.extensions.includes(extension)) indexForm.extensions.push(extension)
    const resumeOcr = extension === '.pdf' && item.ocr && !indexForm.ocr
    if (resumeOcr) indexForm.ocr = true
    ElMessage.success(resumeOcr ? '已加入更新，并沿用上次的 OCR 设置。此选项适用于本次所选的全部 PDF。' : '已加入单独文件列表，请核对索引范围后更新')
  }
  activeTab.value = 'index'
}
watch(
  activeTab,
  (tab) => {
    if (tab === 'index') refreshStatus()
    else if (tab === 'search' && !status.extensions.length) refreshStatus(false)
  },
  { immediate: true }
)
</script>

<template>
  <ToolWorkspace v-model="activeTab" :tabs="tabs" accent="#3275c4" content-width="1150px">
    <el-alert v-if="activeTab !== 'table' && statusError" type="error" :closable="false" show-icon>
      {{ statusError }}
      <el-button text @click="refreshStatus(activeTab === 'index')">重新读取</el-button>
    </el-alert>
    <SearchPanel v-show="activeTab === 'search'" :status="status" :checking="checking" :revision="revision" @prepare="prepareUpdate" @removed="refreshStatus(false)" />
    <IndexPanel v-show="activeTab === 'index'" :status="status" :checking="checking" :form="indexForm" @refresh="refreshStatus()" @changed="indexChanged" @prepare="prepareUpdate" />
    <TablePanel v-show="activeTab === 'table'" />
  </ToolWorkspace>
</template>
