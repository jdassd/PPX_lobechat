<script setup>
import { onMounted, reactive, ref } from 'vue'
import { Files, InfoFilled, Picture, Refresh } from '@element-plus/icons-vue'

import ToolWorkspace from '@/components/shared/ToolWorkspace.vue'
import { useInitialTab } from '@/composables/useInitialTab'
import { callApi } from '@/utils/pyapi'
import EngineInfoPanel from './parts/EngineInfoPanel.vue'
import PdfBatchPanel from './parts/PdfBatchPanel.vue'
import UniversalConvertPanel from './parts/UniversalConvertPanel.vue'

const TABS = [
  { name: 'universal', label: '通用转换', icon: Refresh },
  { name: 'images-pdf', label: '图片合成 PDF', icon: Picture },
  { name: 'merge-pdf', label: '整份 PDF 合并', icon: Files },
  { name: 'engine', label: '引擎与说明', icon: InfoFilled }
]

const props = defineProps({ initialTab: { type: String, default: '' } })
const activeTab = useInitialTab(TABS, () => props.initialTab, 'universal')

const engine = reactive({
  loading: true,
  available: false,
  nativePdfWord: false,
  pdfTargets: [],
  officePdfInputs: [],
  missingOfficeComponents: {},
  nativeImages: {},
  localOcr: {},
  detail: '正在检测本地转换引擎…',
  runtime: {},
  groups: {},
  optional: [],
  metadata: {
    name: 'FlyingMouse Format',
    author: '牢蜂（LaoFeng）'
  }
})

let detecting = false
const loadEngine = async () => {
  if (detecting) return
  detecting = true
  engine.loading = true
  engine.detail = '正在检测本地转换引擎…'
  try {
    const { ok, data, message } = await callApi('format_center_capabilities')
    engine.available = Boolean(ok && data?.available)
    engine.nativePdfWord = Boolean(ok && data?.nativePdfWord)
    engine.pdfTargets = Array.isArray(data?.pdfTargets) ? data.pdfTargets : engine.nativePdfWord ? ['docx'] : []
    engine.officePdfInputs = Array.isArray(data?.officePdfInputs) ? data.officePdfInputs : []
    engine.missingOfficeComponents = data?.missingOfficeComponents || {}
    engine.nativeImages = data?.nativeImages || {}
    engine.localOcr = data?.localOcr || {}
    engine.detail = data?.detail || message || (engine.available ? '转换引擎已就绪' : '转换引擎未就绪')
    engine.runtime = data?.runtime || {}
    engine.groups = data?.groups || {}
    engine.optional = data?.optional || []
    engine.metadata = { ...engine.metadata, ...(data?.engine || {}) }
  } catch (error) {
    engine.available = false
    engine.nativePdfWord = false
    engine.pdfTargets = []
    engine.officePdfInputs = []
    engine.missingOfficeComponents = {}
    engine.nativeImages = {}
    engine.localOcr = {}
    engine.detail = error?.message || '转换引擎检测失败'
  } finally {
    detecting = false
    engine.loading = false
  }
}

const converter = ref(null)
const useDirection = (source, target) => {
  if (converter.value?.applyDirection(source, target)) activeTab.value = 'universal'
}

const showEngine = () => {
  activeTab.value = 'engine'
}

onMounted(loadEngine)
</script>

<template>
  <ToolWorkspace v-model="activeTab" :tabs="TABS" accent="#0c9c8f" content-width="980px">
    <UniversalConvertPanel v-show="activeTab === 'universal'" ref="converter" :engine="engine" @open-engine="showEngine" />
    <PdfBatchPanel v-show="activeTab === 'images-pdf'" mode="images" :engine="engine" @open-engine="showEngine" />
    <PdfBatchPanel v-show="activeTab === 'merge-pdf'" mode="pdf" :engine="engine" @open-engine="showEngine" />
    <EngineInfoPanel v-show="activeTab === 'engine'" :engine="engine" @use-direction="useDirection" @refresh="loadEngine" />
  </ToolWorkspace>
</template>
