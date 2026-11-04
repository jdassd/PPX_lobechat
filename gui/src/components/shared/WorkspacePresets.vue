<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { applyConfiguration, draftKeys, getDraft, safeConfiguration } from '../../utils/workspace'

const props = defineProps({
  tool: { type: String, default: '' },
  activeFeature: { type: String, default: '' }
})

const DRAFT_LABELS = {
  'conversion/parts/UniversalConvertPanel/form': '通用格式转换',
  'conversion/parts/PdfBatchPanel/images-pdf': '图片合成 PDF',
  'conversion/parts/PdfBatchPanel/merge-pdf': 'PDF 批量合并',
  'image/parts/CompressPanel/form': '批量压缩与尺寸',
  'image/parts/CropPanel/form': '图片裁剪',
  'image/parts/WatermarkPanel/form': '批量添加水印',
  'image/parts/RotateFlipPanel/form': '旋转与翻转',
  'image/parts/ConcatPanel/form': '图片拼接',
  'image/parts/BatchRenamePanel/form': '图片批量命名',
  'pdf/parts/ScanPanel/form': 'PDF 转扫描件',
  'pdf/parts/CompressPanel/form': '压缩 PDF',
  'pdf/parts/MergePanel/form': '合并 PDF',
  'pdf/parts/SplitPanel/form': '拆分 PDF',
  'pdf/parts/CutPanel/form': '按页码切割 PDF',
  'pdf/parts/ExtractTextPanel/form': '提取 PDF 文本',
  'pdf/parts/ExtractImagesPanel/form': '提取 PDF 图片',
  'pdf/parts/PageWorkbenchPanel/form': '页面工作台',
  'pdf/parts/SecurityPanel/form': '安全与水印',
  'pdf/parts/CajPanel/form': 'CAJ 转 PDF',
  'word/parts/SplitPanel/form': '拆分 Word',
  'word/parts/CutPanel/form': '按页码切割 Word',
  'word/parts/MergePanel/form': '合并 Word',
  'word/parts/ReplacePanel/form': 'Word 批量替换',
  'excel/ExcelTool/structureForm': '数据结构预览',
  'excel/parts/ProfilePanel/form': '数据质检',
  'excel/ExcelTool/processForm': '清洗与分组导出',
  'excel/parts/ComparePanel/form': '两表核对',
  'excel/parts/SplitPanel/form': '按列拆分工作簿',
  'excel/ExcelTool/mergeForm': '合并多表',
  'document/DocumentTool/searchForm': '本地全文搜索',
  'document/DocumentTool/indexForm': '智能收件箱索引',
  ' document/DocumentTool/tableForm': '表格 OCR',
  'document/DocumentTool/tableForm': '表格 OCR',
  'file/parts/SearchPanel/form': '文件搜索',
  'file/parts/ClassifyPanel/form': '自动分类',
  'file/parts/CopyPanel/form': '批量复制',
  'file/parts/DeletePanel/form': '安全批量删除',
  'file/parts/RecyclePanel/form': '回收站管理',
  'file/parts/RenamePanel/form': '批量重命名',
  'file/parts/DedupPanel/form': '重复文件审查',
  'file/parts/ArchivePanel/compressForm': '打包压缩',
  'file/parts/ArchivePanel/decompressForm': '解压归档',
  'text/parts/JsonPanel/form': 'JSON 工具',
  'text/parts/TransformPanel/form': '文本转换',
  'text/parts/DedupPanel/form': '去重与排序',
  'text/parts/ReplacePanel/form': '批量替换',
  'text/parts/DiffPanel/form': '差异对比',
  'text/parts/JwtPanel/form': 'JWT 诊断',
  'video/parts/ConvertPanel/form': '格式转换',
  'video/parts/CompressPanel/form': '视频压缩',
  'video/parts/CutPanel/form': '片段截取',
  'video/parts/AudioPanel/form': '提取音频',
  'video/parts/ConcatPanel/form': '视频合并',
  'seal/SealTool/form': '印章设计',
  'webauto/WebAutoTool/form': '网页采集配置'
}

const formatDraftLabel = (key) => {
  if (DRAFT_LABELS[key]) return DRAFT_LABELS[key]
  if (key.includes('OcrPanel')) return 'OCR 识别参数'
  return key
    .split('/')
    .slice(1)
    .filter((part) => part !== 'parts' && part !== 'form')
    .join(' · ')
}

const available = computed(() => draftKeys.value.filter((key) => key.startsWith(`${props.tool}/`)))
const selected = ref('')
const presetName = ref('')
const presets = ref([])

const load = () => {
  try {
    presets.value = JSON.parse(localStorage.getItem(`ppx-presets:${selected.value}`) || '[]')
  } catch {
    presets.value = []
  }
}

watch(
  [available, () => props.activeFeature],
  ([items, feat]) => {
    if (feat) {
      const matched = items.find((key) => key.toLowerCase().includes(feat.toLowerCase()))
      if (matched) {
        selected.value = matched
        return
      }
    }
    if (!items.includes(selected.value)) selected.value = items[0] || ''
  },
  { immediate: true }
)

watch(selected, load, { immediate: true })

const save = () => {
  const name = presetName.value.trim()
  if (!name || !selected.value) return
  const value = safeConfiguration(getDraft(selected.value))
  presets.value = [...presets.value.filter((item) => item.name !== name), { name, value }]
  localStorage.setItem(`ppx-presets:${selected.value}`, JSON.stringify(presets.value))
  presetName.value = ''
  ElMessage.success('已保存参数预设')
}

const apply = (name) => {
  const preset = presets.value.find((item) => item.name === name)
  if (preset) {
    applyConfiguration(getDraft(selected.value), preset.value)
    ElMessage.success(`已应用预设：${name}`)
  }
}
</script>

<template>
  <el-popover v-if="available.length" placement="bottom-end" width="360" trigger="click">
    <template #reference><el-button size="small" text>参数预设</el-button></template>
    <p style="margin: 0 0 8px; font-size: 12px; color: var(--ppx-text-secondary)">切换页面自动保留草稿；保存常用参数组合以便一键套用（不含文件与密码）。</p>
    <el-select v-model="selected" placeholder="选择功能参数组" style="width: 100%">
      <el-option v-for="key in available" :key="key" :value="key" :label="formatDraftLabel(key)" />
    </el-select>
    <el-input v-model="presetName" placeholder="输入预设名称后保存" maxlength="60" style="margin-top: 8px" @keyup.enter="save">
      <template #append><el-button @click="save">保存</el-button></template>
    </el-input>
    <el-select placeholder="选择已保存预设并套用" style="width: 100%; margin-top: 8px" @change="apply">
      <el-option v-for="preset in presets" :key="preset.name" :label="preset.name" :value="preset.name" />
    </el-select>
  </el-popover>
</template>
