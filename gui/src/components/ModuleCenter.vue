<script setup>
import { computed, onMounted } from 'vue'
import { CircleCheck, Connection, Refresh, Tools, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { GROUPS, TOOLS } from '@/config/tools'
import { useCapabilities } from '@/composables/useCapabilities'
import { useToolRegistry } from '@/composables/useToolRegistry'

const emit = defineEmits(['open'])
const { isPlatformSupported, isToolEnabled, resetToolPreferences, setToolEnabled } = useToolRegistry()
const { state, loadCapabilities } = useCapabilities()

const groups = computed(() => GROUPS.map((group) => ({ ...group, tools: TOOLS.filter((tool) => tool.group === group.id) })).filter((group) => group.tools.length))
const ready = (item) => item.available && !item.partial
const capabilityItems = computed(() =>
  Object.values(state.capabilities || {})
    .filter((item) => item.id !== 'system')
    .sort((a, b) => Number(ready(a)) - Number(ready(b)))
)
const missing = computed(() => capabilityItems.value.filter((item) => !ready(item)).length)
const moduleWarning = (tool) => {
  const item = state.capabilities?.[tool.capability]
  if (!item) return ''
  if (tool.id === 'word' && item.components?.writer === false) return '缺少 LibreOffice Writer，按页处理和排版预览暂不可用'
  if (tool.id === 'conversion' && !item.available) return '外部引擎未就绪，仍可使用本机支持的格式'
  return item.available ? '' : item.detail
}
const affected = {
  ocr: '图片、扫描 PDF、表格识别和扫描页转 Word',
  ffmpeg: '视频压缩、截取、音频提取和合并',
  libreoffice: '按页处理 Word、Office 排版预览和本机 PDF 导出',
  flyingmouse: '多格式互转、原尺寸图片合成和引擎合并 PDF',
  playwright: '打开网页、点选字段和实时采集'
}
const repairGuide = {
  ocr: '请从完整安装包恢复本地 OCR 模型。模型齐全后重新检测，无需上传文件。',
  ffmpeg: '请确认 FFmpeg 和 ffprobe 均已安装并加入 PATH，重新打开 PPX 后再检测。',
  libreoffice: '请按需要补装 Writer（文字）、Calc（表格）或 Impress（演示），并确认 soffice 可用。按标题拆分、合并与批量替换 Word 仍可使用。'
}

const repairCapability = async (item) => {
  if (item.id === 'playwright') {
    emit('open', { tool: 'webauto', feature: 'collect' })
    ElMessage.info('请在网页采集页面选择下载源并安装 Chromium 内核')
    return
  }
  if (item.id === 'flyingmouse') {
    emit('open', { tool: 'conversion', feature: 'engine' })
    return
  }
  await ElMessageBox.alert(repairGuide[item.id] || item.detail, `${item.name}修复指引`, { confirmButtonText: '知道了' }).catch(() => {})
}

const toggle = (tool, value) => {
  setToolEnabled(tool.id, value)
  ElMessage.success(value ? `已启用${tool.name}` : `已停用${tool.name}`)
}

const reset = () => {
  resetToolPreferences()
  ElMessage.success('已恢复推荐模块配置')
}

onMounted(() => loadCapabilities())
</script>

<template>
  <div class="module-page">
    <header class="page-head">
      <div>
        <span class="eyebrow">按需启用</span>
        <h1>工具与能力</h1>
        <p>核心工具保留在侧栏。可选模块可以随时开启或隐藏，历史记录仍会保留。</p>
      </div>
      <div class="head-actions">
        <el-button :loading="state.loading" @click="loadCapabilities(true)"
          ><el-icon><Refresh /></el-icon>重新检测</el-button
        >
        <el-button @click="reset">恢复推荐配置</el-button>
        <el-button type="primary" plain @click="emit('open', 'maintenance')">设置与维护 →</el-button>
      </div>
    </header>

    <section class="capability-section">
      <div class="section-title">
        <div>
          <h2>本机能力</h2>
          <p>{{ state.loading ? '正在核对本机组件…' : missing ? missing + ' 项能力需要检查，已列在前面。' : '各工具按实际需要调用组件。' }}</p>
        </div>
        <el-tag v-if="state.platform" effect="plain">{{ state.platform }}</el-tag>
      </div>
      <el-alert v-if="state.error" type="warning" :closable="false" :title="state.error" />
      <div v-if="capabilityItems.length" class="capability-grid">
        <article v-for="item in capabilityItems" :key="item.id" class="capability-card">
          <span class="cap-icon" :class="{ ready: ready(item) }"
            ><el-icon><CircleCheck v-if="ready(item)" /><WarningFilled v-else /></el-icon
          ></span>
          <div>
            <b>{{ item.name }}</b>
            <p>{{ affected[item.id] }}</p>
            <p v-if="item.detail" class="cap-detail">{{ item.detail }}</p>
          </div>
          <div class="cap-actions">
            <el-tag :type="ready(item) ? 'success' : 'warning'" size="small" effect="plain">{{ item.partial ? '部分可用' : item.available ? '可用' : '未就绪' }}</el-tag>
            <el-button v-if="!ready(item)" text type="primary" size="small" @click="repairCapability(item)">{{ item.id === 'playwright' ? '管理内核' : item.id === 'flyingmouse' ? '查看引擎' : '查看处理方法' }}</el-button>
          </div>
        </article>
      </div>
      <div v-else-if="state.loading" class="loading-row">
        <el-icon class="spin"><Refresh /></el-icon>正在检测本机能力…
      </div>
    </section>

    <section v-for="group in groups" :key="group.id" class="module-section">
      <div class="section-title">
        <div>
          <h2>{{ group.label }}</h2>
        </div>
      </div>
      <div class="module-grid">
        <article v-for="tool in group.tools" :key="tool.id" class="module-card" :class="{ disabled: !isToolEnabled(tool) }">
          <span class="tool-icon" :style="{ background: tool.hue + '1a', color: tool.hue }"
            ><el-icon :size="22"><component :is="tool.icon" /></el-icon
          ></span>
          <div class="module-main">
            <div class="module-name-row">
              <h3>{{ tool.name }}</h3>
              <el-tag v-if="tool.badge" size="small" effect="plain">{{ tool.badge }}</el-tag>
            </div>
            <p>{{ tool.desc }}</p>
            <span v-if="!isPlatformSupported(tool)" class="module-warning"
              ><el-icon><Connection /></el-icon>当前平台不支持</span
            >
            <span v-else-if="moduleWarning(tool)" class="module-warning"
              ><el-icon><WarningFilled /></el-icon>{{ moduleWarning(tool) }}</span
            >
          </div>
          <div class="module-actions">
            <el-tag v-if="tool.locked" type="success" effect="plain" size="small">核心</el-tag>
            <el-switch v-else :model-value="isToolEnabled(tool)" :disabled="!isPlatformSupported(tool)" :aria-label="`${isToolEnabled(tool) ? '停用' : '启用'}${tool.name}`" @change="toggle(tool, $event)" />
            <el-button v-if="isToolEnabled(tool)" text type="primary" :aria-label="`打开${tool.name}`" @click="emit('open', tool.id)"
              ><el-icon><Tools /></el-icon>打开</el-button
            >
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.module-page {
  height: 100%;
  overflow-y: auto;
  padding: 32px clamp(22px, 4vw, 46px) 54px;
  box-sizing: border-box;
}
.page-head,
.module-section,
.capability-section {
  max-width: 1040px;
  margin-left: auto;
  margin-right: auto;
}
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 20px;
}
.eyebrow {
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1 {
  margin: 5px 0 7px;
  color: var(--ppx-text-primary);
  font-size: 30px;
}
.page-head p,
.section-title p {
  margin: 0;
  color: var(--ppx-text-muted);
}
.head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.head-actions .el-button {
  margin: 0;
}
.cap-detail,
.module-warning {
  overflow-wrap: anywhere;
}
.capability-section,
.module-section {
  margin-bottom: 24px;
}
.section-title {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  margin-bottom: 11px;
}
.section-title h2 {
  margin: 0 0 3px;
  color: var(--ppx-text-primary);
  font-size: 17px;
}
.section-title p {
  font-size: 12px;
}
.capability-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.capability-card,
.module-card {
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-surface);
}
.capability-card {
  display: grid;
  grid-template-columns: 36px minmax(0, 1fr) auto;
  align-items: center;
  gap: 11px;
  padding: 13px 14px;
}
.cap-icon {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 10px;
  background: color-mix(in srgb, var(--el-color-warning) 13%, transparent);
  color: var(--el-color-warning);
}
.cap-icon.ready {
  background: color-mix(in srgb, var(--el-color-success) 13%, transparent);
  color: var(--el-color-success);
}
.capability-card b {
  color: var(--ppx-text-primary);
  font-size: 13px;
}
.capability-card p {
  margin: 3px 0 0;
  color: var(--ppx-text-muted);
  font-size: 11.5px;
}
.cap-actions {
  display: flex;
  align-items: flex-end;
  flex-direction: column;
  gap: 3px;
}
.module-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.module-card {
  display: grid;
  grid-template-columns: 42px minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  padding: 15px;
  transition: opacity var(--ppx-transition-fast);
}
.module-card.disabled {
  opacity: 0.65;
}
.tool-icon {
  width: 40px;
  height: 40px;
  display: grid;
  place-items: center;
  border-radius: 11px;
}
.module-main {
  min-width: 0;
}
.module-name-row {
  display: flex;
  align-items: center;
  gap: 7px;
}
.module-name-row h3 {
  margin: 0;
  color: var(--ppx-text-primary);
  font-size: 14px;
}
.module-main > p {
  margin: 4px 0 0;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.module-warning {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  color: var(--el-color-warning);
  font-size: 11px;
}
.module-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 5px;
}
.loading-row {
  padding: 22px;
  border: 1px dashed var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  color: var(--ppx-text-muted);
  text-align: center;
}
.spin {
  margin-right: 8px;
  animation: spin 1.2s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (max-width: 900px) {
  .page-head {
    flex-direction: column;
  }
  .capability-grid,
  .module-grid {
    grid-template-columns: 1fr;
  }
}
</style>
