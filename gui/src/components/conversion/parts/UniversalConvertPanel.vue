<script setup>
import { computed, onBeforeUnmount, onDeactivated, onMounted, toRef, ref, watch } from 'vue'
import { ArrowRight, Delete, FolderOpened, Loading, Plus } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

import { fileIdentity, pendingConversionDirection, mergeFileQueue, initialConversionFiles, registerDraftGuard, useDraft } from '@/utils/workspace'
import { conversionDirections, directionFor } from '@/utils/conversionDirections'
import { staticImageDefaults } from '@/utils/parameters'
import { pendingConversion } from '@/utils/taskRecovery'
import { CONVERSION_EXTENSIONS } from '@/utils/resultRouting.mjs'
import { callTaskApi, callApiRaw, hasPyApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '@/components/shared/FileSelector.vue'
import ResultActions from '@/components/shared/ResultActions.vue'
import { useConversionTargets, fileName, filePath, extensionOf } from './useConversionTargets'
import { useConversionPages } from './useConversionPages'
import { useConversionHandoff } from './useConversionHandoff'
import { usePdfConversionModes } from './usePdfConversionModes'
import { useStaticImageOptions } from './useStaticImageOptions'
import PdfConversionOptions from './PdfConversionOptions.vue'
import { conversionOutputs, labelFor, outputLabel, isPageArchive } from './formats'

const props = defineProps({ engine: { type: Object, required: true } })
const emit = defineEmits(['open-engine'])

const FILE_FILTER = ['可转换文件 (' + CONVERSION_EXTENSIONS.map((value) => '*.' + value).join(';') + ')', '全部文件 (*.*)']
const results = ref([])
const failures = ref([])
const warnings = ref([])
const loading = ref(false)
const resultDirectory = ref('')
const targetPage = ref(1)
const resultPage = ref(1)
const resultFilter = ref('all')
let revision = 0
const form = useDraft('conversion/parts/UniversalConvertPanel/form', {
  files: [],
  targetFormat: '',
  targetScope: 'common',
  targetsByExtension: {},
  targetsByFile: {},
  outputDir: '',
  compressionLevel: '6',
  videoCodec: 'h264',
  pdfWordMode: 'editable',
  pdfOcrForce: false,
  pdfExcelMode: 'tables',
  pdfImageMode: 'render',
  pdfImageDpi: 150,
  officePdfMode: 'auto',
  ...staticImageDefaults,
  advanced: false
})
const files = toRef(form, 'files')
const unregisterGuard = registerDraftGuard(form, () => (loading.value ? '转换进行中，请等当前批次结束后再更改配置' : ''))
onBeforeUnmount(unregisterGuard)

const direction = ref(null)
const officeMissing = computed(() => props.engine.optional?.some((item) => item.name === 'LibreOffice' && item.enabled === false))
const quickPairs = computed(() =>
  conversionDirections.filter(({ source, target }) => {
    if (source === 'pdf' && props.engine.pdfTargets.includes(target)) return true
    if (target === 'pdf' && props.engine.officePdfInputs.includes(source)) return true
    if (!props.engine.available || ((officeMissing.value || props.engine.missingOfficeComponents?.[source]) && target === 'pdf')) return false
    return Object.values(props.engine.groups || {}).some((group) => group?.inputs?.includes(source) && group?.targets?.includes(target))
  })
)
const applyDirection = (source, target) => {
  if (loading.value) {
    ElMessage.info('当前批次仍在转换，已保留队列和输出格式。')
    return false
  }
  direction.value = { ...directionFor(source, target), confirm: files.value.length > 0 }
  return true
}
defineExpose({ applyDirection })
watch(
  pendingConversionDirection,
  (choice) => {
    if (!choice) return
    applyDirection(choice.source, choice.target)
    pendingConversionDirection.value = null
  },
  { immediate: true }
)

const { analysis, analyzeFiles, sourceExtensions, targets, optionsFor, targetFor, summary, unsupported, unsupportedCount, rememberTargets, recover, unassigned } = useConversionTargets(props.engine, files, form)
const { common: pdfPageSpec, rows: pageRows, pdfTargets, hasOfficePdf, standardOfficeTypes, issue: pageIssue, update: updatePages, submitFile, restore: restorePages, clearPasswords } = useConversionPages(files, targetFor, props.engine)
onDeactivated(clearPasswords)
const { modes, issue: modeIssue, options: pdfOptions } = usePdfConversionModes(props.engine, analysis, pdfTargets, form)
const hasConverter = computed(() => props.engine.available || summary.value.staticImages > 0 || hasOfficePdf.value || pdfTargets.value.size > 0)
const needsOffice = computed(() => analysis.items.some((item) => ['doc', 'docx', 'odt', 'rtf', 'wps', 'wpt', 'wpd', 'xls', 'xlsx', 'xlsm', 'ods', 'et', 'ett', 'ppt', 'pptx', 'odp', 'dps', 'dpt'].includes(item.extension) && !item.targets.includes('pdf')))
const missingOfficeParts = computed(() => [...new Set(analysis.items.map(({ extension }) => props.engine.missingOfficeComponents?.[extension]).filter((part) => typeof part === 'string'))])
const compatibleDirection = computed(() => {
  const choice = direction.value
  return choice && analysis.items.filter((group) => choice.sources.includes(group.extension) && group.targets.includes(choice.target))
})
const useSuggestedFormat = () => {
  const choice = direction.value
  if (!choice || loading.value || analysis.loading || !analysis.items.length) return
  const compatible = compatibleDirection.value
  if (compatible.length === analysis.items.length) {
    form.targetScope = 'common'
    form.targetFormat = choice.target
    for (const group of compatible) form.targetsByExtension[group.extension] = choice.target
  } else if (compatible.length) {
    const matching = new Set(compatible.map((group) => group.extension))
    // A deliberate change of direction must not reset unrelated file overrides.
    form.targetsByFile = Object.fromEntries(files.value.map((file) => [filePath(file), matching.has(extensionOf(file)) ? choice.target : choice.confirm ? targetFor(file) : '']))
    form.targetScope = 'file'
    if (!choice.confirm) unassigned.value = true
  } else {
    ElMessage.info(analysis.items.some((group) => choice.sources.includes(group.extension)) ? '本机暂不支持这一组合，请重新选择目标格式' : '文件与预选的源格式不同，请按实际文件选择目标格式')
    if (!choice.confirm) {
      form.targetFormat = ''
      form.targetScope = targets.value.length ? 'common' : 'file'
      form.targetsByFile = Object.fromEntries(files.value.map((file) => [filePath(file), '']))
    }
  }
  direction.value = null
}
watch(
  () => analysis.items,
  (groups) => {
    if (groups.length && !direction.value?.confirm) useSuggestedFormat()
  }
)
const sourceSummary = computed(() => {
  if (!files.value.length) return '等待文件'
  if (analysis.loading) return '正在识别'
  return sourceExtensions.value.length + ' 种格式 · ' + files.value.length + ' 个文件'
})
const targetSummary = computed(() => {
  const selected = summary.value.selected
  if (!selected.length) return '选择目标格式'
  return selected.length === 1 ? outputLabel(selected[0], sourceExtensions.value) : selected.length + ' 种目标格式'
})
const targetOptions = computed(() => targets.value.map((value) => ({ value, label: outputLabel(value, sourceExtensions.value) })))
const showCompression = computed(() => summary.value.selected.includes('zip'))
const showVideoCodec = computed(() => summary.value.selected.some((value) => ['mp4', 'mov', 'mkv'].includes(value)))
const images = useStaticImageOptions(summary, form)
const hasAdvancedOptions = computed(() => showCompression.value || showVideoCodec.value || images.value.adjustable)
const optionIssue = computed(() => modeIssue.value || images.value.issue || '')
const canRun = computed(() => hasConverter.value && !direction.value?.confirm && !optionIssue.value && !pageIssue.value && !props.engine.loading && files.value.length > 0 && summary.value.ready === files.value.length && !analysis.loading && !loading.value)
const unsupportedReason = computed(() =>
  unsupported.value
    .slice(0, 4)
    .map((item) => (item.extension ? '.' + item.extension : '无扩展名') + ' · ' + item.error)
    .join('，')
)
const targetCandidates = computed(() => (unassigned.value ? files.value.filter((file) => !optionsFor(extensionOf(file)).includes(targetFor(file))) : files.value))
const targetFiles = computed(() => targetCandidates.value.slice((targetPage.value - 1) * 20, targetPage.value * 20))
const needsReview = (item) => Boolean(item.path && (item.markdownReview || item.ocrFailedPages?.length || item.lowConfidencePages?.length || item.noTablePages?.length || item.markedCells || item.unplaced || (item.pdfWordMode && item.pdfWordMode !== 'pageImages' && item.imagePages?.length)))
const reviewItems = computed(() => results.value.filter(needsReview))
const resultItems = computed(() => {
  if (resultFilter.value === 'failed') return failures.value
  if (resultFilter.value === 'review') return reviewItems.value
  return [...failures.value, ...results.value]
})
const visibleResults = computed(() => resultItems.value.slice((resultPage.value - 1) * 20, resultPage.value * 20))
const succeeded = computed(() => new Set(results.value.map((item) => item.input || item.path)).size)

watch(unassigned, () => {
  targetPage.value = 1
})
watch(resultFilter, () => {
  resultPage.value = 1
})
watch(
  () => targetCandidates.value.length,
  (count) => {
    targetPage.value = Math.max(1, Math.min(targetPage.value, Math.ceil(count / 20)))
  }
)

const clearResults = () => {
  results.value = []
  failures.value = []
  warnings.value = []
  resultDirectory.value = ''
  resultPage.value = 1
  resultFilter.value = 'all'
}
const replaceQueue = (items) => {
  revision++
  files.value = items
  if (!items.length && direction.value) direction.value.confirm = false
  clearResults()
  targetPage.value = 1
  unassigned.value = false
  const paths = new Set(items.map(filePath))
  form.targetsByFile = Object.fromEntries(Object.entries(form.targetsByFile).filter(([path]) => paths.has(path)))
  analyzeFiles()
}
const addFiles = (items) => {
  const next = mergeFileQueue(files.value, items)
  const updated = files.value.reduce((sum, file, index) => sum + Number(next[index] !== file), 0)
  if (next !== files.value) replaceQueue(next)
  else if (items.length) ElMessage.info('所选文件已在队列中')
  if (updated) ElMessage.info('已更新 ' + updated + ' 个已有文件的任务来源，保留原顺序和目标格式')
}
const selectFiles = async () => {
  if (loading.value) return
  if (incoming.value) return acceptHandoff()
  try {
    const choice = direction.value
    const filters = choice && !files.value.length ? [(choice.label?.split(' 转 ')[0] || choice.source.toUpperCase()) + ' 文件 (' + choice.sources.map((ext) => '*.' + ext).join(';') + ')', '全部文件 (*.*)'] : FILE_FILTER
    const picked = await selectInputFiles('conversion/universal', filters)
    if (picked?.length && !loading.value) addFiles(picked)
  } catch (error) {
    ElMessage.error(error.message || '选择文件失败')
  }
}
const removeUnsupported = () => {
  const blocked = new Set(unsupported.value.map((item) => item.extension))
  replaceQueue(files.value.filter((file) => !blocked.has(extensionOf(file))))
}
const keepFailures = () => {
  const failed = new Set(failures.value.map((item) => fileIdentity(item.input)))
  const retry = files.value.filter((file) => failed.has(fileIdentity(file.path)))
  if (!retry.length) return ElMessage.info('无法匹配原始文件，请从任务中心核对')
  replaceQueue(retry)
  ElMessage.info('队列已保留 ' + retry.length + ' 个失败文件，核对后再转换')
}

const selectOutputDir = async () => {
  if (!hasPyApi()) return
  const directory = await callApiRaw('system_pySelectDirDialog', form.outputDir)
  if (directory) form.outputDir = directory
}

const reveal = (path) => {
  if (path && hasPyApi()) callApiRaw('system_revealFile', path)
}

const openFile = (path) => {
  if (path && hasPyApi()) callApiRaw('system_pyOpenFile', path)
}

const runConversion = async () => {
  if (!canRun.value) return
  const current = revision
  const submitted = files.value.map((file) => ({ path: filePath(file), target: targetFor(file) }))
  loading.value = true
  clearResults()
  try {
    const { ok, data, message } = await callTaskApi(
      'format_center_convert',
      {
        files: submitted.map((file) => submitFile(file.path)),
        pdfPageSpec: pageRows.value.length ? pdfPageSpec.value.trim() : '',
        ...pdfOptions.value,
        officePdfMode: hasOfficePdf.value ? form.officePdfMode : 'auto',
        ...(hasOfficePdf.value && form.officePdfMode !== 'auto' && standardOfficeTypes.value.length ? { officePdfStandardTypes: standardOfficeTypes.value } : {}),
        ...images.value.options,
        targetFormat: form.targetScope === 'common' ? form.targetFormat : '',
        targets: Object.fromEntries(submitted.map((file) => [file.path, file.target])),
        outputDir: form.outputDir,
        compressionLevel: form.compressionLevel,
        videoCodec: form.videoCodec
      },
      files.value
    )
    if (current !== revision) return
    const payload = data || {}
    failures.value = Array.isArray(payload.failures) ? payload.failures : (payload.itemResults || []).filter((row) => row?.status === 'failed' && row.error)
    resultDirectory.value = payload.outputDir || form.outputDir
    results.value = conversionOutputs(payload)
    warnings.value = payload.warnings?.length ? payload.warnings : [...new Set(results.value.flatMap((item) => item.warnings))]
    if (!ok) {
      if (results.value.length) ElMessage.warning((message || '转换已停止') + '。已保留 ' + results.value.length + ' 个输出，剩余项可在任务中心核对。')
      else ElMessage.error(message || '转换失败')
      return
    }
    rememberTargets(submitted, new Set(results.value.map((item) => fileIdentity(item.input || ''))))
    if (failures.value.length || payload.workbooksWithFailedPages || payload.documentsWithFailedPages) ElMessage.warning(message || '部分文件转换失败或需要核对')
    else if (reviewItems.value.length) ElMessage.warning(`${message || '转换完成'}，其中 ${reviewItems.value.length} 个文件待核对`)
    else ElMessage.success(message || '转换完成')
  } catch (error) {
    if (current === revision) ElMessage.error(error?.message || '转换失败')
  } finally {
    clearPasswords()
    loading.value = false
  }
}
watch(
  pendingConversion,
  (recovery) => {
    if (!recovery) return
    direction.value = null
    recover(recovery)
    replaceQueue(recovery.files)
    restorePages(recovery)
    pendingConversion.value = null
  },
  { immediate: true }
)
const { incoming, accept: acceptHandoff } = useConversionHandoff({ files, form, direction, loading, targetFor, replaceQueue })
onMounted(() => {
  const received = initialConversionFiles.value
  if (!received.length) return
  initialConversionFiles.value = []
  addFiles(received)
})
</script>

<template>
  <section class="convert-page">
    <header class="page-intro">
      <div>
        <span class="eyebrow">转换中心</span>
        <h2>批量转换格式</h2>
        <p>可统一设置或分别选择目标格式。转换在本机完成，同名输出自动编号，保留源文件。</p>
      </div>
      <el-tag :type="engine.available ? 'success' : 'warning'" effect="plain">{{ engine.loading ? '检测引擎' : engine.available ? '本地引擎已就绪' : engine.nativePdfWord ? '本机转换可用' : '需要连接引擎' }}</el-tag>
    </header>

    <el-alert v-if="!engine.loading && !engine.available" class="engine-alert" type="warning" :closable="false" show-icon>
      <template #title>{{ engine.detail }}</template>
      <p v-if="engine.nativePdfWord">
        仍可将 PDF 转为 Word、Excel 表格或逐页图片。<template v-if="Object.keys(engine.nativeImages).length">可转换静态图片。</template><template v-if="engine.officePdfInputs.length">可用 LibreOffice 导出 PDF 的格式包括 {{ engine.officePdfInputs.join('、').toUpperCase() }}。</template>
      </p>
      <el-button text type="primary" size="small" @click="emit('open-engine')">查看连接方式</el-button>
    </el-alert>

    <div class="flow">
      <section class="step-block source-step">
        <div class="step-head">
          <span class="step-index">01</span>
          <div><b>添加源文件</b><small>可混合选择，分别指定目标格式</small></div>
          <div class="step-actions">
            <el-button v-if="files.length" text :disabled="loading" @click="replaceQueue([])"
              ><el-icon><Delete /></el-icon>清空</el-button
            >
            <el-button type="primary" :disabled="loading" @click="selectFiles"
              ><el-icon><Plus /></el-icon>{{ incoming ? '接收并设置为' + incoming.label : '添加文件' }}</el-button
            >
          </div>
        </div>
        <div v-if="direction?.confirm" class="quick-pairs" role="status">
          <span>已保留原队列。{{ direction.label || direction.source.toUpperCase() + ' → ' + outputLabel(direction.target, direction.source) }}{{ !analysis.loading && !compatibleDirection.length ? ' · 没有匹配的文件' : '' }}</span>
          <el-button text type="primary" size="small" :disabled="loading || analysis.loading || !compatibleDirection.length" @click="useSuggestedFormat">应用到匹配文件</el-button>
          <el-button text size="small" @click="direction = null">忽略</el-button>
        </div>
        <div v-else-if="!engine.loading && (engine.available || engine.nativePdfWord) && !files.length" class="quick-pairs">
          <template v-if="direction">
            <span>已选 {{ direction.label || direction.source.toUpperCase() + ' → ' + outputLabel(direction.target, direction.source) }}</span>
            <el-button text size="small" @click="direction = null">取消预选</el-button>
          </template>
          <template v-else>
            <el-button v-for="pair in quickPairs" :key="pair.id" size="small" @click="applyDirection(pair.source, pair.target)">{{ pair.label }}</el-button>
          </template>
          <el-button text size="small" type="primary" @click="emit('open-engine')">查询可用格式</el-button>
        </div>
        <FileSelector :files="files" :incoming-route="incoming ? '' : 'conversion/universal'" :disabled="loading" hide-picker analyze-dropped-files @update:files="replaceQueue">
          <template #empty>
            <button class="drop-zone" :disabled="loading" type="button" @click="selectFiles">
              <span class="drop-plus"
                ><el-icon :size="22"><Plus /></el-icon
              ></span>
              <b>{{ direction ? '选择或拖入 ' + (direction.label?.split(' 转 ')[0] || direction.source.toUpperCase()) + ' 文件' : '选择或拖入要转换的文件' }}</b>
              <small>支持混合添加图片、文档、音视频和压缩包</small>
            </button>
          </template>
          <template #options="{ file }">
            <el-tag v-if="analysis.items.length && !optionsFor(extensionOf(file)).length" type="warning" size="small">无法转换</el-tag>
            <el-tag v-else-if="analysis.items.length && targetFor(file)" effect="plain" size="small">{{ String(targetFor(file)).toUpperCase() }}{{ isPageArchive(extensionOf(file), targetFor(file)) ? ' · ZIP' : '' }}</el-tag>
          </template>
        </FileSelector>
      </section>

      <div class="route-line" aria-label="转换路径">
        <div>
          <small>输入</small><b>{{ sourceSummary }}</b>
        </div>
        <span
          ><el-icon><ArrowRight /></el-icon
        ></span>
        <div>
          <small>输出</small><b>{{ targetSummary }}</b>
        </div>
      </div>

      <section class="step-block target-step">
        <div class="step-head">
          <span class="step-index">02</span>
          <div><b>设置输出</b><small>先选择目标格式，再按需展开相关高级选项</small></div>
        </div>

        <el-alert v-if="analysis.error" class="analysis-alert" type="warning" :closable="false" :title="analysis.error">
          <el-button :disabled="loading" type="primary" text @click="analyzeFiles(true)">重新分析</el-button>
        </el-alert>
        <el-alert v-else-if="unsupportedCount" class="analysis-alert" type="warning" :closable="false" :title="unsupportedCount + ' 个文件暂无可用目标，请重新分析或从队列移除'">
          <div>{{ unsupportedReason }}</div>
          <el-button :disabled="loading" text @click="analyzeFiles(true)">重新分析</el-button>
          <el-button :disabled="loading" text type="primary" @click="removeUnsupported">移除不支持的 {{ unsupportedCount }} 个文件</el-button>
        </el-alert>
        <el-alert v-else-if="analysis.items.length && !targets.length" class="analysis-alert" type="info" :closable="false" title="所选文件没有共同的目标格式，请按源格式或逐个文件设置。" />
        <div class="option-grid">
          <label class="option-field">
            <span>目标设置方式</span>
            <el-radio-group v-model="form.targetScope" :disabled="loading || analysis.loading">
              <el-radio-button label="common" :disabled="!targets.length">统一</el-radio-button>
              <el-radio-button label="extension">按格式分组</el-radio-button>
              <el-radio-button label="file">逐文件</el-radio-button>
            </el-radio-group>
          </label>
          <label v-if="form.targetScope === 'common'" class="option-field">
            <span>目标格式</span>
            <el-select v-model="form.targetFormat" filterable :loading="analysis.loading" :disabled="loading || !targets.length" placeholder="选择共同目标格式">
              <el-option v-for="item in targetOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
            <small v-if="sourceExtensions.length > 1">仅列出各组都支持的目标格式</small>
          </label>
          <label class="option-field output-field">
            <span>输出目录</span>
            <div class="path-field">
              <el-input v-model="form.outputDir" :disabled="loading" clearable placeholder="默认保存到 下载/PPX转换结果" />
              <el-button :disabled="loading" @click="selectOutputDir"
                ><el-icon><FolderOpened /></el-icon>选择</el-button
              >
            </div>
          </label>
        </div>

        <div v-if="form.targetScope === 'extension'" class="option-grid">
          <label v-for="group in analysis.items.filter((item) => item.targets.length)" :key="group.extension" class="option-field">
            <span>{{ group.extension.toUpperCase() }} 文件的目标</span>
            <el-select v-model="form.targetsByExtension[group.extension]" :disabled="loading" filterable placeholder="选择目标格式">
              <el-option v-for="target in group.targets" :key="target" :value="target" :label="outputLabel(target, group.extension)" />
            </el-select>
          </label>
        </div>
        <template v-if="form.targetScope === 'file' && files.length">
          <el-checkbox v-model="unassigned">只看待设置的文件（{{ files.length - summary.ready }}）</el-checkbox>
          <el-table :data="targetFiles" row-key="path" :empty-text="unassigned ? '所有文件都已设置目标' : '尚未添加文件'">
            <el-table-column prop="path" label="文件路径" min-width="240" show-overflow-tooltip />
            <el-table-column label="目标格式" width="200">
              <template #default="{ row }">
                <el-select :model-value="targetFor(row)" :disabled="loading || !optionsFor(extensionOf(row)).length" filterable placeholder="选择目标格式" @update:model-value="form.targetsByFile[row.path] = $event">
                  <el-option v-for="target in optionsFor(extensionOf(row))" :key="target" :value="target" :label="outputLabel(target, extensionOf(row))" />
                </el-select>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination v-if="targetCandidates.length > 20" v-model:current-page="targetPage" :page-size="20" :total="targetCandidates.length" layout="prev, pager, next, total" />
        </template>
        <PdfConversionOptions v-model:common="pdfPageSpec" v-model:word-mode="form.pdfWordMode" v-model:pdf-ocr-force="form.pdfOcrForce" v-model:excel-mode="form.pdfExcelMode" v-model:image-mode="form.pdfImageMode" v-model:image-dpi="form.pdfImageDpi" v-model:office-mode="form.officePdfMode" :modes="modes" :standard-office-types="standardOfficeTypes" :ocr="engine.localOcr" :disabled="loading" :rows="pageRows" @set-pages="updatePages" @forget-passwords="clearPasswords" />
        <el-alert v-if="optionIssue" class="analysis-alert" type="warning" :closable="false" :title="optionIssue" />
        <el-alert v-if="pageIssue" class="analysis-alert" type="error" :closable="false" :title="pageIssue.name + ' · ' + pageIssue.error" />
        <div v-if="summary.archived || summary.needsReview || summary.externalImages || needsOffice || images.count" class="conversion-notes" role="status">
          <div v-if="images.count">
            {{ images.count }} 个文件将使用 PPX 静态转换。<template v-if="images.matte">JPG 和 BMP 的透明区域填充 {{ images.background }}。</template>动图和多帧图片会单独报错。
          </div>
          <div v-if="missingOfficeParts.length">部分文件无法转为 PDF，请补装 LibreOffice {{ missingOfficeParts.join('、') }} 组件，再重新检测。</div>
          <div v-else-if="needsOffice">部分办公文档无法转为 PDF。请在引擎与说明中检查 LibreOffice 是否可用。</div>
          <div v-if="summary.archived">其中 {{ summary.archived }} 份文档将按页导出，每份源文件生成一个 ZIP 压缩包。</div>
          <div v-if="modes.excel || (modes.word && form.pdfWordMode === 'engine')">转换后请对照原件核对表头和数字。</div>
          <div v-if="summary.externalImages">转换引擎生成配图时，Markdown 和 images 子目录一并保存。移动或分享时请保留整个文件夹。</div>
        </div>
        <button v-if="hasAdvancedOptions" class="advanced-toggle" type="button" :aria-expanded="form.advanced" @click="form.advanced = !form.advanced">
          <span>{{ form.advanced ? '收起高级选项' : '高级选项' }}</span>
          <small>{{ [showCompression && 'ZIP 压缩', showVideoCodec && '视频编码', images.adjustable && '静态图片'].filter(Boolean).join(' · ') }}</small>
        </button>
        <el-collapse-transition>
          <div v-if="hasAdvancedOptions && form.advanced" class="advanced-grid">
            <div v-if="images.canChoose" class="option-field">
              <span>静态图片转换方式</span>
              <el-radio-group v-model="form.staticImageMode" :disabled="loading" aria-label="静态图片转换方式">
                <el-radio-button value="auto">优先使用引擎</el-radio-button>
                <el-radio-button value="native">PPX 静态转换</el-radio-button>
              </el-radio-group>
              <small v-if="form.staticImageMode === 'auto'">选择 PPX 后可按目标格式调整编码参数。</small>
            </div>
            <div v-if="images.webp" class="option-field">
              <span>WebP 编码</span>
              <el-checkbox v-model="form.staticWebpLossless" :disabled="loading">使用无损编码</el-checkbox>
            </div>
            <div v-if="images.quality" class="option-field">
              <span>JPG 和有损 WebP 质量</span>
              <el-input-number v-model="form.staticImageQuality" aria-label="静态图片质量" :min="1" :max="100" :precision="0" :disabled="loading" />
              <small>范围 1 到 100，数值越大通常越清晰。</small>
            </div>
            <div v-if="images.matte" class="option-field">
              <span>JPG 和 BMP 透明区域底色</span>
              <div class="matte-row">
                <el-color-picker :model-value="images.background" color-format="hex" aria-label="透明区域底色" :disabled="loading" @update:model-value="form.staticImageBackground = $event || staticImageDefaults.staticImageBackground" />
                <code>{{ images.background }}</code>
                <el-button text size="small" :disabled="loading" @click="form.staticImageBackground = staticImageDefaults.staticImageBackground">恢复白底</el-button>
              </div>
            </div>
            <label v-if="showCompression" class="option-field">
              <span>ZIP 压缩级别</span>
              <el-radio-group v-model="form.compressionLevel" :disabled="loading">
                <el-radio-button label="0">仅打包</el-radio-button>
                <el-radio-button label="1">快速</el-radio-button>
                <el-radio-button label="6">均衡</el-radio-button>
                <el-radio-button label="9">更小</el-radio-button>
              </el-radio-group>
            </label>
            <label v-if="showVideoCodec" class="option-field">
              <span>视频编码</span>
              <el-radio-group v-model="form.videoCodec" :disabled="loading">
                <el-radio-button label="h264">H.264</el-radio-button>
                <el-radio-button label="h265">H.265</el-radio-button>
                <el-radio-button label="av1">AV1</el-radio-button>
              </el-radio-group>
            </label>
          </div>
        </el-collapse-transition>
      </section>

      <section class="run-row">
        <div>
          <b>{{ files.length ? '已就绪 ' + summary.ready + ' / ' + files.length + ' 个文件' : '等待文件' }}</b>
          <small>{{ direction?.confirm ? '请先在文件列表上方应用或忽略预选方向' : optionIssue ? optionIssue : pageIssue ? '请修正页码范围后继续' : files.length && !analysis.loading && summary.ready !== files.length ? '请先处理不支持的文件，并为每个文件选择目标格式' : '转换期间可在任务中心查看进度或取消任务' }}</small>
        </div>
        <el-button type="primary" size="large" :loading="loading" :disabled="!canRun" @click="runConversion">开始转换</el-button>
      </section>

      <div v-if="loading" class="running-note">
        <el-icon class="spin"><Loading /></el-icon>
        <span><b>正在本机处理文件</b><small>请保持应用运行，完成后结果会自动写入任务中心</small></span>
      </div>

      <section v-if="resultItems.length" class="result-section">
        <div class="result-head">
          <div>
            <span class="step-index">03</span>
            <div>
              <b>转换结果</b><small>{{ succeeded }} 个已生成 · {{ failures.length }} 个失败</small>
            </div>
          </div>
          <div>
            <ResultActions v-if="results.length" :assets="results" />
            <el-button v-if="resultDirectory" text type="primary" @click="reveal(resultDirectory)">打开输出目录</el-button>
          </div>
        </div>
        <div v-if="failures.length || reviewItems.length" class="result-head result-filters">
          <el-radio-group v-model="resultFilter" size="small" aria-label="按转换状态筛选">
            <el-radio-button value="all">全部</el-radio-button>
            <el-radio-button v-if="reviewItems.length" value="review">待核对 {{ reviewItems.length }}</el-radio-button>
            <el-radio-button v-if="failures.length" value="failed">失败 {{ failures.length }}</el-radio-button>
          </el-radio-group>
          <el-button v-if="failures.length" size="small" :disabled="loading" @click="keepFailures">队列仅保留失败项</el-button>
        </div>
        <div class="result-list">
          <article v-for="item in visibleResults" :key="item.path || item.input" :class="{ failed: !item.path, review: needsReview(item) }">
            <span class="result-status">{{ !item.path ? '失败' : needsReview(item) ? '待核对' : '完成' }}</span>
            <div>
              <b :title="item.input"> {{ item.input ? fileName(item.input) : '转换结果' }} → {{ item.path ? item.fileName || fileName(item.path) : labelFor(item.targetFormat) }} </b>
              <small :title="item.path || item.error">{{ item.path || item.error }}</small>
              <small v-if="item.imageEncoding" class="conversion-summary">PPX · {{ item.width }} × {{ item.height }} 像素 · {{ item.imageEncoding }}</small>
              <small v-if="item.markdownImages" class="conversion-summary">已保存 {{ item.markdownImages }} 张配图 · 与 Markdown 一起保存在独立文件夹中</small>
              <small v-if="item.selectedPages" class="conversion-summary"
                >选中 {{ item.selectedPages }} 页
                <template v-if="item.pdfOcrForce"> · 逐页重新识别</template>
                <template v-else-if="['editable', 'ocr'].includes(item.pdfWordMode)"> · {{ item.tableCount || 0 }} 个表格 · {{ item.imageCount || 0 }} 张图片</template>
                <template v-else-if="item.pdfWordMode === 'pageImages'"> · 整页图片</template>
                <template v-else-if="item.pdfExcelMode"> · {{ item.tableCount }} 个表格 · {{ item.sheetCount }} 张数据表 · {{ item.rowCount }} 行</template>
                <template v-else-if="item.imageFormat"> · {{ item.imageCount }} 张 {{ item.imageFormat.toUpperCase() }} · {{ item.dpi }} DPI</template>
                <template v-if="item.noTablePages?.length"> · {{ item.noTablePages.length }} 页未找到表格</template>
                <template v-if="item.stackedTableCount"> · 已并入 {{ item.stackedTableCount }} 个同表头表格</template>
                <template v-if="item.pageBlockCount"> · 同页追加 {{ item.pageBlockCount }} 个表格</template>
                <template v-if="item.ocrPages?.length"> · OCR 已处理 {{ item.ocrPages.length }} 页</template>
                <template v-if="item.reusedPages?.length"> · 沿用原文字层 {{ item.reusedPages.length }} 页</template>
                <template v-if="item.ocrFailedPages?.length"> · {{ item.ocrFailedPages.length }} 页识别失败，{{ item.pdfExcelMode ? '请查看提取记录' : '请查看转换说明' }}</template>
                <template v-if="item.markedCells"> · {{ item.markedCells }} 格标黄待核对</template>
                <template v-else-if="item.lowConfidencePages?.length"> · 待核对 {{ item.lowConfidencePages.length }} 页</template>
                <template v-if="item.unplaced"> · {{ item.unplaced }} 处文字未能定位</template>
                <template v-if="['editable', 'ocr'].includes(item.pdfWordMode) && item.imagePages?.length"> · 保留整页图片 {{ item.imagePages.length }} 页</template>
              </small>
              <details v-if="item.warnings?.length" class="file-warnings">
                <summary>查看此文件的转换说明</summary>
                <p v-for="(warning, i) in item.warnings" :key="i">{{ warning }}</p>
              </details>
            </div>
            <template v-if="item.path">
              <el-button text @click="openFile(item.path)">打开</el-button>
              <el-button text @click="reveal(item.path)">定位</el-button>
            </template>
          </article>
        </div>
        <el-pagination v-if="resultItems.length > 20" v-model:current-page="resultPage" :page-size="20" :total="resultItems.length" layout="prev, pager, next, total" />
        <el-alert v-if="warnings.length" class="warning-list" type="warning" :closable="false" :title="warnings.slice(0, 3).join('。') + (warnings.length > 3 ? ' 等 ' + warnings.length + ' 项提示，请查看各文件的转换说明' : '')" />
      </section>
    </div>
  </section>
</template>

<style scoped>
.quick-pairs {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  font-size: 13px;
}
.quick-pairs .el-button {
  margin: 0;
}
.conversion-notes {
  margin-top: 12px;
  padding: 10px 12px;
  border-left: 2px solid var(--accent);
  background: var(--ppx-bg-inset);
  font-size: 13px;
  line-height: 1.6;
}
.file-warnings {
  font-size: 12px;
  color: var(--el-color-warning);
  line-height: 1.6;
  white-space: normal;
  overflow-wrap: anywhere;
}
.file-warnings summary {
  cursor: pointer;
}
.file-warnings p {
  margin: 4px 0;
}
.convert-page {
  color: var(--ppx-text-secondary);
}
.page-intro {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 20px;
}
.eyebrow {
  color: var(--accent);
  font-size: 11px;
  font-weight: 750;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.page-intro h2 {
  margin: 5px 0 7px;
  color: var(--ppx-text-primary);
  font-size: clamp(22px, 3vw, 29px);
  letter-spacing: -0.025em;
}
.page-intro p {
  max-width: 680px;
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 12.5px;
  line-height: 1.6;
}
.engine-alert {
  margin-bottom: 16px;
}
.flow {
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-lg);
  background: var(--ppx-bg-surface);
  box-shadow: var(--ppx-shadow-sm);
  overflow: hidden;
}
.step-block {
  padding: clamp(17px, 2.5vw, 24px);
}
.step-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.step-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 31px;
  height: 25px;
  flex: 0 0 auto;
  border-radius: 7px;
  background: color-mix(in srgb, var(--accent) 12%, var(--ppx-bg-inset));
  color: var(--accent);
  font-size: 10px;
  font-weight: 800;
}
.step-head > div:nth-child(2),
.run-row > div,
.result-head > div > div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.step-head b,
.run-row b,
.result-head b {
  color: var(--ppx-text-primary);
  font-size: 13.5px;
}
.step-head small,
.run-row small,
.result-head small {
  color: var(--ppx-text-muted);
  font-size: 11px;
}
.step-actions {
  display: flex;
  gap: 7px;
  margin-left: auto;
}
.drop-zone {
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 16px;
  background: transparent;
  border: 0;
  cursor: pointer;
}
.drop-zone:hover,
.drop-zone:focus-visible {
  background: var(--ppx-bg-inset);
}
.drop-plus {
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  margin-bottom: 10px;
  border-radius: 13px;
  background: color-mix(in srgb, var(--accent) 12%, var(--ppx-bg-inset));
  color: var(--accent);
}
.drop-zone b {
  color: var(--ppx-text-primary);
  font-size: 13.5px;
}
.drop-zone small {
  margin: 5px 0 0;
  color: var(--ppx-text-muted);
  font-size: 11.5px;
}
.route-line {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 34px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 11px clamp(17px, 2.5vw, 24px);
  border-top: 1px solid var(--ppx-glass-border);
  border-bottom: 1px solid var(--ppx-glass-border);
  background: var(--ppx-bg-inset);
}
.route-line > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.route-line > div:last-child {
  text-align: right;
}
.route-line small {
  color: var(--ppx-text-muted);
  font-size: 9.5px;
  font-weight: 700;
  text-transform: uppercase;
}
.route-line b {
  overflow: hidden;
  color: var(--ppx-text-primary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.route-line > span {
  display: grid;
  place-items: center;
  color: var(--accent);
}
.analysis-alert {
  margin-bottom: 14px;
}
.option-grid,
.advanced-grid {
  display: grid;
  grid-template-columns: minmax(0, 0.85fr) minmax(0, 1.4fr);
  gap: 16px;
}
.option-field {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.option-field > span {
  color: var(--ppx-text-secondary);
  font-size: 11.5px;
  font-weight: 650;
}
.option-field > small {
  color: var(--ppx-text-muted);
  font-size: 10px;
}
.option-field :deep(.el-select) {
  width: 100%;
}
.matte-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--ppx-text-secondary);
  font-size: 12px;
}
.path-field {
  display: flex;
  gap: 8px;
}
.advanced-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 16px;
  padding: 9px 11px;
  border: none;
  border-radius: var(--ppx-radius-sm);
  background: var(--ppx-bg-inset);
  color: var(--ppx-text-secondary);
  cursor: pointer;
  font: inherit;
  font-size: 11.5px;
}
.advanced-toggle small {
  color: var(--accent);
  font: 10px var(--ppx-font-mono);
}
.advanced-grid {
  margin-top: 14px;
  padding: 15px;
  border-radius: var(--ppx-radius-sm);
  background: var(--ppx-bg-base);
}
.run-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 16px clamp(17px, 2.5vw, 24px);
  border-top: 1px solid var(--ppx-glass-border);
  background: var(--ppx-bg-base);
}
.running-note {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 13px clamp(17px, 2.5vw, 24px);
  border-top: 1px solid var(--ppx-glass-border);
  color: var(--accent);
}
.running-note span {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.running-note b {
  color: var(--ppx-text-primary);
  font-size: 12px;
}
.running-note small {
  color: var(--ppx-text-muted);
  font-size: 10.5px;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.result-section {
  padding: clamp(17px, 2.5vw, 24px);
  border-top: 1px solid var(--ppx-glass-border);
}
.result-head,
.result-head > div {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.result-list {
  margin-top: 13px;
  border-top: 1px solid var(--ppx-glass-border);
}
.result-list article {
  display: grid;
  grid-template-columns: 52px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 9px;
  min-height: 54px;
  border-bottom: 1px solid var(--ppx-glass-border);
}
.result-list article > div {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.result-list article b {
  overflow: hidden;
  color: var(--ppx-text-primary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.result-list article small {
  overflow: hidden;
  color: var(--ppx-text-muted);
  font: 10px var(--ppx-font-mono);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.result-list article .conversion-summary {
  font-family: inherit;
  font-size: 12px;
  line-height: 1.6;
  white-space: normal;
  overflow-wrap: anywhere;
}
.result-filters {
  margin-top: 12px;
}
.review .result-status {
  color: var(--el-color-warning);
}
.result-status {
  color: var(--el-color-success);
  font-size: 10.5px;
  font-weight: 700;
}
.result-list article.failed {
  grid-template-columns: 52px minmax(0, 1fr);
}
.failed .result-status {
  color: var(--el-color-danger);
}
.warning-list {
  margin-top: 12px;
}
@media (max-width: 700px) {
  .page-intro,
  .run-row {
    align-items: stretch;
    flex-direction: column;
  }
  .step-head {
    align-items: flex-start;
    flex-wrap: wrap;
  }
  .step-actions {
    width: 100%;
    margin-left: 43px;
  }
  .option-grid,
  .advanced-grid {
    grid-template-columns: 1fr;
  }
  .result-list article {
    grid-template-columns: 46px minmax(0, 1fr);
  }
  .result-list article .el-button {
    grid-column: 2;
    justify-self: start;
  }
}
</style>
