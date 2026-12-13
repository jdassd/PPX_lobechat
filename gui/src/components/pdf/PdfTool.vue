<template>
  <ToolWorkspace v-model="activeTab" class="pdf-workspace" :tabs="TABS" accent="#e0533d">
    <ScanPanel v-show="activeTab === 'scan'" />
    <CompressPanel v-show="activeTab === 'compress'" />
    <MergePanel v-show="activeTab === 'merge'" />
    <SplitPanel v-show="activeTab === 'split'" @switch-tab="continueWith" />
    <CutPanel v-show="activeTab === 'cut'" @switch-tab="continueWith" />
    <ExtractTextPanel v-show="activeTab === 'text'" />
    <OcrPanel v-show="activeTab === 'ocr'" source-type="pdf" />
    <ExtractImagesPanel v-show="activeTab === 'images'" />
    <PageWorkbenchPanel v-show="activeTab === 'pages'" />
    <SecurityPanel v-show="activeTab === 'security'" />
    <CajPanel v-show="activeTab === 'caj'" />

    <details v-if="shared.logs.length" class="log-panel">
      <summary>最近操作（{{ shared.logs.length }}）</summary>
      <el-timeline>
        <el-timeline-item v-for="item in shared.logs" :key="item.id" :timestamp="item.time" :type="item.type" size="large">
          <div class="log-entry">
            <strong>{{ item.message }}</strong>
            <p class="log-sub">{{ item.action }}</p>
            <el-link v-if="item.detail?.output" type="primary" @click="openPath(item.detail.output)"> 打开输出 </el-link>
          </div>
        </el-timeline-item>
      </el-timeline>
    </details>
  </ToolWorkspace>
</template>

<script setup>
import { provide, reactive } from 'vue'
import OcrPanel from '@/components/shared/OcrPanel.vue'
import ToolWorkspace from '@/components/shared/ToolWorkspace.vue'
import { useInitialTab } from '@/composables/useInitialTab'
import { getDraft } from '@/utils/workspace'
import { usePdfApi } from './parts/usePdfApi'
import ScanPanel from './parts/ScanPanel.vue'
import CompressPanel from './parts/CompressPanel.vue'
import MergePanel from './parts/MergePanel.vue'
import SplitPanel from './parts/SplitPanel.vue'
import CutPanel from './parts/CutPanel.vue'
import ExtractTextPanel from './parts/ExtractTextPanel.vue'
import ExtractImagesPanel from './parts/ExtractImagesPanel.vue'
import PageWorkbenchPanel from './parts/PageWorkbenchPanel.vue'
import SecurityPanel from './parts/SecurityPanel.vue'
import CajPanel from './parts/CajPanel.vue'

const TABS = [
  { name: 'compress', label: 'PDF 压缩' },
  { name: 'merge', label: '合并 PDF' },
  { name: 'pages', label: '页面工作台' },
  { name: 'ocr', label: '扫描件 OCR' },
  { name: 'split', label: '拆分 PDF' },
  { name: 'cut', label: '页码切割' },
  { name: 'text', label: '提取文本' },
  { name: 'images', label: '提取图片' },
  { name: 'security', label: '安全副本' },
  { name: 'caj', label: 'CAJ 转 PDF' },
  { name: 'scan', label: 'PDF → 扫描件' }
]

const props = defineProps({ initialTab: { type: String, default: '' } })
const activeTab = useInitialTab(TABS, () => props.initialTab, 'compress')

// Only an explicit cross-panel action carries the selected file and its origin.
const continueWith = (tab, file) => {
  const target = getDraft(tab === 'cut' ? 'pdf/parts/CutPanel/form' : 'pdf/parts/SplitPanel/form')
  if (file && target) {
    target.file = file
    target.password = ''
  }
  activeTab.value = tab
}

const shared = reactive({
  loading: false,
  logs: []
})

const pdfApi = usePdfApi(shared)
const { openPath } = pdfApi

provide('pdfApi', pdfApi)
provide('pdfShared', shared)
</script>

<style scoped>
.pdf-workspace :deep(.form-inner) {
  container-type: inline-size;
}
.pdf-workspace :deep(.panel-header-flex) {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.pdf-workspace :deep(.pdf-note) {
  font-size: 13px;
  line-height: 1.55;
  color: var(--ppx-text-secondary);
}
.pdf-workspace :deep(.pdf-range) {
  display: flex;
  width: 100%;
  min-width: 0;
  max-width: 360px;
  gap: 8px;
  align-items: center;
}
.pdf-workspace :deep(.pdf-range .el-input-number) {
  min-width: 0;
  flex: 1 1 0;
}
.pdf-workspace :deep(.el-form-item__content) {
  row-gap: 6px;
  min-width: 0;
}
.pdf-workspace :deep(.el-radio-group) {
  max-width: 100%;
  row-gap: 6px;
}
@container (max-width: 540px) {
  .pdf-workspace :deep(.panel .el-form-item) {
    display: block;
  }
  .pdf-workspace :deep(.panel .el-form-item__label) {
    display: block;
    width: auto !important;
    height: auto;
    padding: 0 0 5px;
    line-height: 1.4;
  }
  .pdf-workspace :deep(.panel .el-form-item__label:empty) {
    display: none;
  }
  .pdf-workspace :deep(.panel .el-form-item__content) {
    margin-left: 0 !important;
  }
}
.log-panel {
  margin-top: 20px;
  padding-top: 20px;
  border-top: 1px solid var(--ppx-glass-border);
}
.log-panel summary {
  cursor: pointer;
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.log-panel[open] summary {
  margin-bottom: 14px;
}
.log-entry {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.log-entry .log-sub {
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
</style>
