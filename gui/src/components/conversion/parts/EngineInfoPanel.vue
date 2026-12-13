<script setup>
import { computed, ref, watch } from 'vue'
import { CircleCheck, Refresh, WarningFilled } from '@element-plus/icons-vue'
import { callApi } from '@/utils/pyapi'
import { outputLabel, localTargets } from './formats'
import { conversionDirections } from '@/utils/conversionDirections'

const props = defineProps({ engine: { type: Object, required: true } })
const emit = defineEmits(['refresh', 'use-direction'])

const groupLabels = {
  image: '图片',
  text: '文本与电子书',
  document: 'Word / WPS / OFD',
  spreadsheet: 'Excel / WPS 表格',
  presentation: 'PPT / WPS 演示',
  pdf: 'PDF',
  audio: '音频',
  video: '视频',
  any: '任意文件'
}

const groups = computed(() =>
  Object.entries(props.engine.groups || {}).map(([id, group]) => ({
    id,
    label: groupLabels[id] || id,
    inputs: Array.isArray(group?.inputs) ? group.inputs : [],
    targets: Array.isArray(group?.targets) ? group.targets : []
  }))
)
const source = ref('')
const lookup = ref(null)
const lookupError = ref('')
const pending = ref(false)
const nativeOffice = computed(() => conversionDirections.filter(({ source, target }) => target === 'pdf' && props.engine.officePdfInputs.includes(source)))
const missingOfficeParts = computed(() => [...new Set(Object.values(props.engine.missingOfficeComponents || {}))])
const inputOptions = computed(() => {
  const native = props.engine.nativePdfWord ? ['pdf', ...props.engine.officePdfInputs, ...Object.keys(props.engine.nativeImages)] : []
  const additional = props.engine.available ? [...groups.value.flatMap((group) => group.inputs), 'zip'] : []
  return [...new Set([...native, ...additional])].filter((value) => /^[a-z0-9]+$/i.test(value)).sort()
})

let revision = 0
const lookupTargets = async () => {
  const current = ++revision
  pending.value = false
  lookupError.value = ''
  lookup.value = null
  if (!source.value || !inputOptions.value.includes(source.value) || props.engine.loading) return
  if (!props.engine.available) {
    lookup.value = { targets: localTargets(props.engine, source.value) }
    return
  }
  pending.value = true
  try {
    const { ok, data, message } = await callApi('format_center_targets', { extensions: [source.value] })
    if (current !== revision) return
    if (!ok || !data?.items?.length) throw new Error(message || '无法获取当前格式')
    const group = data.items[0]
    if (group.targets?.length) lookup.value = group
    else lookupError.value = group.error || '当前没有可用目标'
  } catch (error) {
    if (current === revision) lookupError.value = error.message || '查询失败'
  } finally {
    if (current === revision) pending.value = false
  }
}
watch([source, () => props.engine.loading, () => props.engine.available], lookupTargets)
</script>

<template>
  <section class="engine-page">
    <header class="engine-head">
      <div>
        <span class="eyebrow">本地转换引擎</span>
        <h2>{{ engine.metadata.name }}</h2>
        <p>转换引擎由 {{ engine.metadata.author }} 开发，PPX 通过其公开 CLI 调用转换能力，文件仍在本机处理。</p>
      </div>
      <el-button :loading="engine.loading" @click="emit('refresh')"
        ><el-icon><Refresh /></el-icon>重新检测</el-button
      >
    </header>

    <div class="status-line" :class="{ ready: engine.available }">
      <el-icon :size="20"><CircleCheck v-if="engine.available" /><WarningFilled v-else /></el-icon>
      <div>
        <b>{{ engine.available ? '引擎已连接' : '引擎未就绪' }}</b>
        <p>{{ engine.detail }}</p>
      </div>
      <el-tag :type="engine.available ? 'success' : 'warning'" effect="plain">{{ engine.runtime?.mode === 'bundled' ? 'PPX 内置' : engine.runtime?.mode === 'source' ? '开发源码' : engine.runtime?.mode === 'installed' ? '外部安装版' : '待修复' }}</el-tag>
    </div>

    <section v-if="engine.nativePdfWord" class="format-section">
      <div class="section-title">
        <h3>PPX 本地转换</h3>
        <p>PDF 转 Word 支持提取文字与表格、识别扫描页，或按整页图片保留版面。{{ engine.localOcr?.available ? '本机 OCR 已就绪。' : engine.localOcr?.detail }}</p>
        <p>PDF 转 Excel 可逐表、逐页或按表头整理文字表格。扫描表格可单独识别并标出待核对单元格。逐页转 PNG 或 JPG 时可指定分辨率，每份 PDF 对应一个 ZIP。</p>
        <p v-if="engine.officePdfInputs.length">可用 LibreOffice 转为 PDF 的本地格式包括 {{ engine.officePdfInputs.join('、').toUpperCase() }}。</p>
        <p v-if="missingOfficeParts.length">部分办公格式无法导出 PDF，请补装 LibreOffice {{ missingOfficeParts.join('、') }} 组件。</p>
        <p v-if="Object.keys(engine.nativeImages).length">静态图片可按本机编码能力转换。请在下方选择源格式查询目标，动图和多页图片需使用支持保留各帧的引擎。</p>
      </div>
      <div class="available-targets">
        <el-button type="primary" plain @click="emit('use-direction', 'pdf', 'docx')">PDF 转 Word</el-button>
        <el-button v-for="format in engine.pdfTargets.filter((entry) => entry !== 'docx')" :key="format" plain @click="emit('use-direction', 'pdf', format)">PDF 转 {{ format === 'xlsx' ? 'Excel' : format.toUpperCase() }}</el-button>
        <el-button v-for="pair in nativeOffice" :key="pair.id" plain @click="emit('use-direction', pair.source, pair.target)">{{ pair.label }}</el-button>
      </div>
    </section>
    <section v-if="inputOptions.length" class="format-section">
      <div class="section-title">
        <h3>从源格式查找转换方式</h3>
        <p>无需选择文件。点击目标可预选转换方向，已有文件需确认后才会更新。</p>
      </div>
      <el-select v-model="source" class="source-select" placeholder="搜索源格式，如 PDF、DOCX" aria-label="搜索源格式" clearable filterable :disabled="engine.loading">
        <el-option v-for="item in inputOptions" :key="item" :label="item.toUpperCase()" :value="item" />
      </el-select>
      <div v-if="pending" role="status" class="lookup-status">正在查询本机引擎…</div>
      <div v-else-if="lookupError" role="alert" class="lookup-status">{{ lookupError }} <el-button text size="small" type="primary" @click="lookupTargets">重试</el-button></div>
      <template v-else-if="lookup">
        <div v-if="lookup.experimental" class="lookup-status">此格式仍处于试用阶段，请核对输出。</div>
        <div v-if="lookup.officeIssue" class="lookup-status">{{ lookup.officeIssue }}</div>
        <div class="available-targets">
          <el-button v-for="target in lookup.targets" :key="target" size="small" @click="emit('use-direction', source, target)">{{ outputLabel(target, source) }}</el-button>
        </div>
      </template>
    </section>
    <section v-if="groups.length" class="format-section">
      <div class="section-title">
        <h3>转换引擎格式概览</h3>
        <p>同组内不同源格式的支持范围可能不同，安装的本地组件也会影响可选目标，具体以上方查询为准。</p>
      </div>
      <div class="format-list">
        <article v-for="group in groups" :key="group.id">
          <b>{{ group.label }}</b>
          <p><span>输入</span>{{ group.inputs.join(' · ') || '—' }}</p>
          <p><span>输出</span>{{ group.targets.join(' · ') || '—' }}</p>
        </article>
      </div>
    </section>

    <section class="setup-section">
      <div class="section-title">
        <h3>内置运行时</h3>
        <p>完整安装包已经包含 FlyingMouse CLI、生产依赖和当前平台的 Node 运行时。</p>
      </div>
      <ol>
        <li>发布版优先使用包内 <code>vendor/flyingmouse-format</code> 与内置 Node</li>
        <li>开发环境运行 <code>git submodule update --init --recursive</code></li>
        <li>随后运行 <code>pnpm run prepare:flyingmouse</code> 安装生产依赖</li>
        <li><code>PPX_FLYINGMOUSE_CLI_PATH</code> 等变量仅用于调试覆盖</li>
        <li>内置组件损坏时请重新安装完整 PPX 安装包</li>
      </ol>
    </section>

    <footer class="license-note">
      <b>本项目非商用说明</b>
      <p>PPX 面向个人学习、研究及非商业用途，倡议非商用使用，请勿用于软件销售、付费分发或收费服务。代码授权条款以项目 LICENSE 为准。</p>
    </footer>
  </section>
</template>

<style scoped>
.engine-page {
  color: var(--ppx-text-secondary);
}
.engine-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 22px;
}
.eyebrow {
  color: var(--accent);
  font-size: 11px;
  font-weight: 750;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.engine-head h2 {
  margin: 5px 0 6px;
  color: var(--ppx-text-primary);
  font-size: 24px;
}
.engine-head p,
.status-line p,
.section-title p,
.license-note p {
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 12.5px;
  line-height: 1.6;
}
.status-line {
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 15px 16px;
  border: 1px solid color-mix(in srgb, var(--el-color-warning) 30%, var(--ppx-glass-border));
  border-radius: var(--ppx-radius-md);
  background: color-mix(in srgb, var(--el-color-warning) 7%, var(--ppx-bg-surface));
  color: var(--el-color-warning);
}
.status-line.ready {
  border-color: color-mix(in srgb, var(--el-color-success) 30%, var(--ppx-glass-border));
  background: color-mix(in srgb, var(--el-color-success) 6%, var(--ppx-bg-surface));
  color: var(--el-color-success);
}
.status-line b {
  color: var(--ppx-text-primary);
  font-size: 13px;
}
.source-select {
  width: min(100%, 300px);
}
.lookup-status,
.available-targets {
  margin-top: 12px;
  font-size: 13px;
}
.available-targets {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.available-targets .el-button {
  margin: 0;
}
.format-section,
.setup-section {
  margin-top: 28px;
}
.section-title {
  margin-bottom: 11px;
}
.section-title h3 {
  margin: 0 0 4px;
  color: var(--ppx-text-primary);
  font-size: 15px;
}
.format-list {
  border-top: 1px solid var(--ppx-glass-border);
}
.format-list article {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 6px 16px;
  padding: 13px 4px;
  border-bottom: 1px solid var(--ppx-glass-border);
}
.format-list article > b {
  grid-row: span 2;
  color: var(--ppx-text-primary);
  font-size: 12.5px;
}
.format-list p {
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 11.5px;
  line-height: 1.55;
  word-break: break-word;
}
.format-list p span {
  display: inline-block;
  width: 34px;
  color: var(--ppx-text-secondary);
  font-weight: 650;
}
.setup-section ol {
  margin: 0;
  padding: 13px 13px 13px 34px;
  border-radius: var(--ppx-radius-sm);
  background: var(--ppx-bg-inset);
  color: var(--ppx-text-secondary);
  font-size: 12px;
  line-height: 1.9;
}
code {
  font-family: var(--ppx-font-mono);
  color: var(--accent);
}
.license-note {
  margin-top: 28px;
  padding-top: 18px;
  border-top: 1px solid var(--ppx-glass-border);
}
.license-note b {
  display: block;
  margin-bottom: 5px;
  color: var(--ppx-text-primary);
  font-size: 13px;
}
@media (max-width: 680px) {
  .engine-head {
    flex-direction: column;
  }
  .format-list article {
    grid-template-columns: 1fr;
  }
  .format-list article > b {
    grid-row: auto;
  }
}
</style>
