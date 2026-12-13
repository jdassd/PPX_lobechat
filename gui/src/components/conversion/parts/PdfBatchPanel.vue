<script setup>
import { handoffAssets, mergeFileQueue, registerDraftGuard, useDraft } from '../../../utils/workspace'
import { IMAGE_EXTENSIONS, PDF_IMAGE_EXTENSIONS, PRINTABLE_IMAGE_EXTENSIONS, planResultHandoff } from '../../../utils/resultRouting.mjs'
import { computed, onBeforeUnmount, ref, toRef } from 'vue'
import { FolderOpened, Loading, Plus } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'

import { callTaskApi, callApiRaw, hasPyApi, selectInputFiles } from '@/utils/pyapi'
import FileSelector from '@/components/shared/FileSelector.vue'
import ResultActions from '@/components/shared/ResultActions.vue'
import { conversionOutputs } from './formats'
import PaperPreview from './PaperPreview.vue'

const props = defineProps({
  engine: { type: Object, required: true },
  mode: { type: String, required: true, validator: (value) => ['images', 'pdf'].includes(value) }
})
const emit = defineEmits(['open-engine'])

const IMAGE_FILTER = ['图片文件 (' + PRINTABLE_IMAGE_EXTENSIONS.map((value) => '*.' + value).join(';') + ')', '全部文件 (*.*)']
const PDF_FILTER = ['PDF 文件 (*.pdf)']

const results = ref([])
const loading = ref(false)
const preview = ref(null)
const resultSummary = ref('')
const isMerge = computed(() => props.mode === 'pdf')
const feature = isMerge.value ? 'merge-pdf' : 'images-pdf'
const route = 'conversion/' + feature
const form = useDraft(
  'conversion/parts/PdfBatchPanel/' + feature,
  {
    files: [],
    outputDir: '',
    outputName: '',
    ...(isMerge.value
      ? {}
      : {
          layout: 'auto',
          pageSize: 'a4',
          paperQuality: 'standard',
          orientation: 'auto',
          perPage: 1,
          marginMm: 8,
          gapMm: 4,
          customWidth: 2480,
          customHeight: 3508
        })
  },
  'conversion/parts/PdfBatchPanel/form'
)
const releaseGuard = registerDraftGuard(form, () => (loading.value ? '正在生成 PDF，请等本批次结束后再更改配置' : ''))
onBeforeUnmount(releaseGuard)
const files = toRef(form, 'files')
const title = isMerge.value ? '整份 PDF 合并' : '图片合成 PDF'
const description = isMerge.value ? '依次合并所有页面，保留原文件。需要选页或输入打开密码时，可将队列带到 PDF 工具。' : '按顺序一图一页，或在统一纸张上排版多张图片。'
const minimum = computed(() => (isMerge.value ? 2 : 1))
const paperSizes = { a4: 'A4', a5: 'A5', a3: 'A3', letter: 'Letter', square: '正方形', slide_16_9: '宽屏 16∶9', custom: '自定义' }
const filePath = (file) => file?.path || String(file || '')
const pathList = computed(() => files.value.map(filePath))
const extensions = computed(() => [...new Set(pathList.value.map((path) => path.split('.').pop().toLowerCase()))])
const incompatiblePaper = computed(() => extensions.value.filter((ext) => !IMAGE_EXTENSIONS.includes(ext)))
const incompatibleOriginal = computed(() => extensions.value.filter((ext) => !PDF_IMAGE_EXTENSIONS.includes(ext)))
const layoutMode = computed({
  get() {
    if (form.layout === 'paper' || form.layout === 'original') return form.layout
    if (incompatiblePaper.value.length) return 'original'
    return incompatibleOriginal.value.length || (!props.engine.loading && !props.engine.available) ? 'paper' : 'original'
  },
  set(value) {
    form.layout = value
  }
})
const paper = computed(() => !isMerge.value && layoutMode.value === 'paper')
const unavailableTypes = computed(() => (isMerge.value ? [] : paper.value ? incompatiblePaper.value : incompatibleOriginal.value))
const ready = computed(() => props.engine.available || paper.value)
const canRun = computed(() => ready.value && !unavailableTypes.value.length && files.value.length >= minimum.value && !loading.value && !preview.value?.busy)
const layoutOptions = computed(() =>
  paper.value
    ? {
        pageSize: form.pageSize,
        paperQuality: form.paperQuality,
        orientation: form.orientation,
        perPage: form.perPage,
        marginMm: form.marginMm ?? 8,
        gapMm: form.gapMm ?? 4,
        ...(form.pageSize === 'custom' ? { customWidth: form.customWidth || 2480, customHeight: form.customHeight || 3508 } : {})
      }
    : {}
)
const previewOptions = computed(() => ({ files: pathList.value, ...layoutOptions.value }))
const resultDir = ref('')
const warnings = ref([])
const pageCount = computed(() => Math.ceil(files.value.length / (paper.value ? form.perPage : 1)))
const replaceQueue = (items) => {
  if (loading.value) return
  files.value = items
  results.value = []
  warnings.value = []
}

const selectFiles = async () => {
  if (loading.value) return
  try {
    const picked = await selectInputFiles(route, isMerge.value ? PDF_FILTER : IMAGE_FILTER)
    if (!picked?.length) return
    const plan = planResultHandoff(picked, route)
    const next = mergeFileQueue(files.value, plan.assets)
    const added = next.length - files.value.length
    const updated = files.value.reduce((sum, file, index) => sum + Number(next[index] !== file), 0)
    if (next !== files.value) replaceQueue(next)
    const skipped = picked.length - added - updated
    if (updated || skipped) ElMessage.info(['新增 ' + added + ' 个文件', updated && '更新 ' + updated + ' 个文件的来源', skipped && '跳过 ' + skipped + ' 个重复或格式不符的文件'].filter(Boolean).join('，'))
  } catch (error) {
    ElMessage.error(error.message || '选择文件失败')
  }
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

const openPdfMergeWorkbench = () => {
  if (files.value.length && handoffAssets(files.value, 'pdf/merge', '', { allowPartialInput: true })) return
  window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool: 'pdf', feature: 'merge' } }))
}

const run = async () => {
  if (!canRun.value) {
    ElMessage.warning(!ready.value ? '请先连接转换引擎' : `请至少添加 ${minimum.value} 个文件`)
    return
  }
  loading.value = true
  results.value = []
  warnings.value = []
  try {
    const method = isMerge.value ? 'format_center_merge_pdfs' : paper.value ? 'image_to_pdf' : 'format_center_images_to_pdf'
    const request = { ...previewOptions.value, outputDir: form.outputDir, outputName: form.outputName }
    if (paper.value) {
      const checked = preview.value?.fingerprints() || {}
      if (Object.keys(checked).length) request.imagePageFingerprints = checked
    }
    const { ok, data, message } = await callTaskApi(method, request, files.value)
    const payload = data && typeof data === 'object' ? data : {}
    results.value = conversionOutputs(ok ? payload : { outputAssets: payload.outputAssets, taskId: payload.taskId })
    resultDir.value = payload.outputDir || form.outputDir
    resultSummary.value = ok && payload.paperQuality ? `共 ${payload.pages} 页 · ${payload.paperQuality === 'graphics' ? 'PNG' : 'JPEG'} 最高 ${payload.imageDpi} DPI` + (payload.checkedPages ? ` · 已核对 ${payload.checkedPages} 页源图` : '') : ''
    warnings.value = Array.isArray(payload.warnings) ? payload.warnings : []
    if (!ok) {
      if (results.value.length) ElMessage.warning((message || '生成 PDF 已停止') + '。已生成的文件已保留，请核对结果。')
      else ElMessage.error(message || '生成 PDF 失败')
      return
    }
    ElMessage.success(message || 'PDF 已生成')
  } catch (error) {
    ElMessage.error(error?.message || '生成 PDF 失败')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="pdf-page">
    <header class="page-intro">
      <div>
        <span class="eyebrow">转换中心</span>
        <h2>{{ title }}</h2>
        <p>{{ description }}</p>
      </div>
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
        <el-button v-if="isMerge" :disabled="loading" size="small" plain @click="openPdfMergeWorkbench">{{ files.length ? '带入队列并指定页码或密码' : '指定页码或密码' }} →</el-button>
        <el-tag :type="ready ? 'success' : 'warning'" effect="plain">{{ paper ? '内置排版' : engine.loading ? '正在检查引擎' : ready ? '本地处理' : '引擎未连接' }}</el-tag>
      </div>
    </header>

    <el-alert v-if="!engine.loading && !ready" class="engine-alert" type="warning" :closable="false" show-icon>
      <template #title>{{ engine.detail }}</template>
      <el-button text type="primary" size="small" @click="emit('open-engine')">查看连接方式</el-button>
    </el-alert>

    <div class="binding-sheet">
      <section class="source-section">
        <div class="section-head">
          <div>
            <span>01</span>
            <div>
              <b>{{ isMerge ? 'PDF 队列' : '图片页序' }}</b
              ><small>可拖动排序，或按文件名和序号排列</small>
            </div>
          </div>
          <el-button type="primary" :disabled="loading" @click="selectFiles"
            ><el-icon><Plus /></el-icon>添加{{ isMerge ? ' PDF' : '图片' }}</el-button
          >
        </div>
        <FileSelector hide-picker :incoming-route="route" :files="files" :disabled="loading" @update:files="replaceQueue">
          <template #empty>
            <button type="button" class="empty-source" :disabled="loading" @click="selectFiles">
              <span
                ><el-icon :size="22"><Plus /></el-icon
              ></span>
              <b>{{ isMerge ? '选择或拖入两份及以上 PDF' : '选择或拖入一张及以上图片' }}</b>
            </button>
          </template>
        </FileSelector>
      </section>

      <section v-if="!isMerge" class="output-section">
        <div class="section-head layout-head">
          <div>
            <span>02</span>
            <div>
              <b>页面排版</b><small>{{ paper ? '按比例居中，白底输出。动图只取首帧。' : '使用 FlyingMouse Format，支持 HEIC 和部分相机 RAW 文件。' }}</small>
            </div>
          </div>
          <el-radio-group v-model="layoutMode" :disabled="loading" aria-label="图片装订方式">
            <el-radio-button label="original" value="original">一图一页</el-radio-button>
            <el-radio-button label="paper" value="paper">按纸张排版</el-radio-button>
          </el-radio-group>
        </div>
        <el-alert v-if="unavailableTypes.length" type="warning" :closable="false" class="engine-alert" :title="'当前排版方式不支持 ' + unavailableTypes.join('、').toUpperCase() + '，请切换排版方式或先转换格式。'" />
        <template v-if="paper">
          <div class="option-grid paper-grid">
            <label
              ><span>纸张规格</span>
              <el-select v-model="form.pageSize" :disabled="loading">
                <el-option v-for="(label, key) in paperSizes" :key="key" :label="label" :value="key" />
              </el-select>
            </label>
            <label
              ><span>页面方向</span>
              <el-select v-model="form.orientation" :disabled="loading"> <el-option label="按纸张" value="auto" /><el-option label="纵向" value="portrait" /><el-option label="横向" value="landscape" /> </el-select>
            </label>
            <label
              ><span>每页张数</span>
              <el-select v-model="form.perPage" :disabled="loading">
                <el-option v-for="value in [1, 2, 4, 6, 9]" :key="value" :label="value + ' 张'" :value="value" />
              </el-select>
            </label>
            <label
              ><span>页边距（毫米）</span>
              <el-input-number v-model="form.marginMm" :disabled="loading" :min="0" :max="2540" :precision="1" controls-position="right" placeholder="8" />
            </label>
            <label
              ><span>图片间距（毫米）</span>
              <el-input-number v-model="form.gapMm" :disabled="loading || form.perPage === 1" :min="0" :max="2540" :precision="1" controls-position="right" placeholder="4" />
            </label>
            <label>
              <span>图片质量</span>
              <el-select v-model="form.paperQuality" :disabled="loading" aria-label="图片排版质量">
                <el-option label="标准照片" value="standard" />
                <el-option label="较小体积" value="small" />
                <el-option label="清晰图文" value="graphics" />
              </el-select>
            </label>
            <template v-if="form.pageSize === 'custom'">
              <label
                ><span>纸张宽度（像素）</span>
                <el-input-number v-model="form.customWidth" :disabled="loading" :min="300" :max="30000" :precision="0" controls-position="right" placeholder="2480" />
              </label>
              <label
                ><span>纸张高度（像素）</span>
                <el-input-number v-model="form.customHeight" :disabled="loading" :min="300" :max="30000" :precision="0" controls-position="right" placeholder="3508" />
              </label>
              <small>按 300 DPI 换算纸张尺寸</small>
            </template>
            <small class="quality-tip">{{ form.paperQuality === 'graphics' ? '适合截图和线条。按版面缩放至最高 300 DPI，白底合成后使用 PNG 无损编码，文件可能较大。' : form.paperQuality === 'small' ? '适合发送。图片最高 150 DPI，JPEG 质量 80。' : '适合照片。图片最高 300 DPI，JPEG 质量 95。' }}</small>
          </div>
          <PaperPreview ref="preview" :options="previewOptions" :disabled="!canRun" />
        </template>
      </section>

      <section class="output-section">
        <div class="section-head">
          <div>
            <span>{{ isMerge ? '02' : '03' }}</span>
            <div><b>命名与保存</b><small>留空时自动命名，同名文件会保留</small></div>
          </div>
        </div>
        <div class="option-grid">
          <label>
            <span>输出文件名</span>
            <el-input v-model="form.outputName" :disabled="loading" clearable placeholder="例如：资料汇总.pdf" />
          </label>
          <label>
            <span>输出目录</span>
            <div class="path-field">
              <el-input v-model="form.outputDir" :disabled="loading" clearable :placeholder="paper ? '默认保存到首图所在目录下的 image_pdf' : '默认保存到 下载/PPX转换结果'" />
              <el-button :disabled="loading" @click="selectOutputDir"
                ><el-icon><FolderOpened /></el-icon>选择</el-button
              >
            </div>
          </label>
        </div>
      </section>

      <footer class="run-row">
        <div>
          <b>{{ files.length }} 个文件{{ !isMerge && files.length ? ' · 预计 ' + pageCount + ' 页' : '' }}</b
          ><small>{{ files.length >= minimum ? '顺序确认后即可开始' : `还需至少 ${minimum - files.length} 个文件` }}</small>
        </div>
        <el-button type="primary" size="large" :loading="loading" :disabled="!canRun" @click="run">{{ isMerge ? '合并 PDF' : '生成 PDF' }}</el-button>
      </footer>

      <div v-if="loading" class="running-note">
        <el-icon class="spin"><Loading /></el-icon><span>正在生成 PDF，长文档请耐心等待</span>
      </div>

      <section v-if="results.length" class="result-section">
        <div class="section-head">
          <div>
            <span>{{ isMerge ? '03' : '04' }}</span>
            <div>
              <b>已生成</b><small>{{ resultSummary || '输出文件已同步到任务中心' }}</small>
            </div>
          </div>
          <div>
            <ResultActions v-if="results.length" :assets="results" />
            <el-button v-if="resultDir" text type="primary" @click="reveal(resultDir)">打开输出目录</el-button>
          </div>
        </div>
        <el-alert v-for="warning in warnings" :key="warning" :title="warning" type="warning" :closable="false" />
        <article v-for="item in results" :key="item.path" class="result-row">
          <div>
            <b>{{ item.fileName || item.path?.split(/[\\/]/).pop() }}</b
            ><small>{{ item.path }}</small>
          </div>
          <el-button text @click="openFile(item.path)">打开</el-button>
          <el-button text @click="reveal(item.path)">定位</el-button>
        </article>
      </section>
    </div>
  </section>
</template>

<style scoped>
.pdf-page {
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
  font-size: 10.5px;
  font-weight: 750;
  letter-spacing: 0.08em;
}
.page-intro h2 {
  margin: 5px 0 7px;
  color: var(--ppx-text-primary);
  font-size: clamp(22px, 3vw, 29px);
  letter-spacing: -0.025em;
}
.page-intro p {
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 12.5px;
}
.engine-alert {
  margin-bottom: 16px;
}
.binding-sheet {
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-lg);
  background: var(--ppx-bg-surface);
  box-shadow: var(--ppx-shadow-sm);
  overflow: hidden;
}
.source-section,
.output-section,
.result-section {
  padding: clamp(17px, 2.5vw, 24px);
}
.output-section,
.result-section,
.run-row,
.running-note {
  border-top: 1px solid var(--ppx-glass-border);
}
.section-head,
.section-head > div,
.section-head > div > div {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.section-head {
  margin-bottom: 14px;
}
.section-head > div > span {
  display: inline-grid;
  place-items: center;
  width: 31px;
  height: 25px;
  flex: 0 0 auto;
  border-radius: 7px;
  background: color-mix(in srgb, var(--accent) 12%, var(--ppx-bg-inset));
  color: var(--accent);
  font-size: 10px;
  font-weight: 800;
}
.section-head > div > div {
  align-items: flex-start;
  flex-direction: column;
  gap: 3px;
}
.section-head b,
.run-row b,
.result-row b {
  color: var(--ppx-text-primary);
  font-size: 13px;
}
.section-head small,
.run-row small,
.result-row small {
  color: var(--ppx-text-muted);
  font-size: 10.5px;
}
.empty-source {
  width: 100%;
  display: flex;
  flex-direction: column;
  padding: 16px;
  align-items: center;
  border: none;
  background: transparent;
  cursor: pointer;
}
.empty-source:hover,
.empty-source:focus-visible {
  background: var(--ppx-bg-inset);
}
.empty-source > span {
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  margin-bottom: 10px;
  border-radius: 13px;
  background: color-mix(in srgb, var(--accent) 12%, var(--ppx-bg-inset));
  color: var(--accent);
}
.empty-source b {
  color: var(--ppx-text-primary);
  font-size: 13.5px;
}
.option-grid {
  display: grid;
  grid-template-columns: minmax(220px, 0.75fr) minmax(0, 1.25fr);
  gap: 16px;
}
.option-grid label {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 7px;
}
.option-grid label > span {
  color: var(--ppx-text-secondary);
  font-size: 11.5px;
  font-weight: 650;
}
.layout-head {
  flex-wrap: wrap;
}
.paper-grid {
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  margin-bottom: 16px;
  align-items: end;
}
.paper-grid .el-input-number,
.paper-grid .el-select {
  width: 100%;
}
.paper-grid small {
  color: var(--ppx-text-muted);
}
.quality-tip {
  grid-column: 1 / -1;
  font-size: 12px;
  line-height: 1.6;
}
.path-field {
  display: flex;
  gap: 8px;
}
.run-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 16px clamp(17px, 2.5vw, 24px);
  background: var(--ppx-bg-base);
}
.run-row > div {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.running-note {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 12px clamp(17px, 2.5vw, 24px);
  color: var(--accent);
  font-size: 11.5px;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.result-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 8px;
  min-height: 54px;
  border-top: 1px solid var(--ppx-glass-border);
}
.result-row > div {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.result-row b,
.result-row small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.result-row small {
  font-family: var(--ppx-font-mono);
}
@media (max-width: 700px) {
  .page-intro,
  .run-row {
    align-items: stretch;
    flex-direction: column;
  }
  .option-grid:not(.paper-grid) {
    grid-template-columns: 1fr;
  }
  .result-row {
    grid-template-columns: 1fr;
    padding: 10px 0;
  }
}
</style>
