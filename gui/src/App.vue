<script setup>
import { computed, defineAsyncComponent, nextTick, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import { currentTarget } from './utils/toolTargets'
import { version as appVersion } from '../package.json'
import WorkspacePresets from './components/shared/WorkspacePresets.vue'
import ResultActions from './components/shared/ResultActions.vue'
import { currentIncomingAssets as incomingAssets, returnIncomingToHome, incomingRouteId, incomingConversion, pendingConversionDirection, workspaceFeatures, workspaceTool } from './utils/workspace'
import { useLaunchFiles } from './composables/useLaunchFiles'
import { directionById } from './utils/conversionDirections'
import { RESULT_ROUTES } from './utils/resultRouting.mjs'
import { loadOperationCatalog, runningTasks, tasks } from './utils/taskCenter'
import { List, Moon, Search, SetUp, Sunny } from '@element-plus/icons-vue'

import { toolById } from './config/tools'
import { pushRecent } from './utils/recent'
import BtnUpdate from './components/BtnUpdate.vue'
import CommandPalette from './components/CommandPalette.vue'
const HomeLauncher = defineAsyncComponent(() => import('./components/home/HomeLauncher.vue'))
const ModuleCenter = defineAsyncComponent(() => import('./components/ModuleCenter.vue'))
import Sidebar from './components/Sidebar.vue'
const TaskCenter = defineAsyncComponent(() => import('./components/TaskCenter.vue'))
import WindowResizeHandles from './components/WindowResizeHandles.vue'
import WindowTitleBar from './components/WindowTitleBar.vue'

const ExcelTool = defineAsyncComponent(() => import('./components/excel/ExcelTool.vue'))
const ConversionCenter = defineAsyncComponent(() => import('./components/conversion/ConversionCenter.vue'))
const DocumentTool = defineAsyncComponent(() => import('./components/document/DocumentTool.vue'))
const FileTool = defineAsyncComponent(() => import('./components/file/FileTool.vue'))
const ImageTool = defineAsyncComponent(() => import('./components/image/ImageTool.vue'))
const MaintenanceTool = defineAsyncComponent(() => import('./components/maintenance/MaintenanceTool.vue'))
const PdfTool = defineAsyncComponent(() => import('./components/pdf/PdfTool.vue'))
const SealTool = defineAsyncComponent(() => import('./components/seal/SealTool.vue'))
const TextTool = defineAsyncComponent(() => import('./components/text/TextTool.vue'))
const VideoTool = defineAsyncComponent(() => import('./components/video/VideoTool.vue'))
const WebAutoTool = defineAsyncComponent(() => import('./components/webauto/WebAutoTool.vue'))
const WordTool = defineAsyncComponent(() => import('./components/word/WordTool.vue'))
const WorkflowTool = defineAsyncComponent(() => import('./components/workflow/WorkflowTool.vue'))

const VIEWS = {
  home: HomeLauncher,
  tasks: TaskCenter,
  modules: ModuleCenter,
  conversion: ConversionCenter,
  image: ImageTool,
  pdf: PdfTool,
  word: WordTool,
  excel: ExcelTool,
  document: DocumentTool,
  text: TextTool,
  video: VideoTool,
  file: FileTool,
  webauto: WebAutoTool,
  maintenance: MaintenanceTool,
  seal: SealTool,
  workflow: WorkflowTool
}

const active = ref('home')
watchEffect(() => {
  workspaceTool.value = active.value
})
const activeFeature = ref('')
const incomingTarget = computed(() => RESULT_ROUTES.find((route) => route.id === incomingRouteId.value))
const displayPreference = (key, fallback, allowed) => {
  const value = ref(fallback)
  try {
    const stored = localStorage.getItem(key)
    if (allowed.includes(stored)) value.value = stored
  } catch {
    // Theme and layout remain available in this session even without storage.
  }
  watch(value, (next) => {
    try {
      localStorage.setItem(key, next)
    } catch {
      /* Keep the selected value in memory. */
    }
  })
  return value
}
const sidebarState = displayPreference('ppx-sidebar-collapsed', '0', ['0', '1'])
const collapsed = computed({
  get: () => sidebarState.value === '1',
  set: (value) => {
    sidebarState.value = value ? '1' : '0'
  }
})
const cmdOpen = ref(false)
const theme = displayPreference('ppx-theme', 'light', ['light', 'dark'])
const density = displayPreference('ppx-density', 'regular', ['compact', 'regular', 'comfy'])
const searchShortcutModifier = computed(() => {
  if (typeof navigator === 'undefined') return 'Ctrl'
  const platform = navigator.userAgentData?.platform || navigator.platform || ''
  return /mac|iphone|ipad|ipod/i.test(platform) ? '⌘' : 'Ctrl'
})

const activeTool = computed(() => toolById(active.value))
const activeView = computed(() => VIEWS[active.value] || HomeLauncher)
const currentFeature = computed(() => workspaceFeatures[active.value] || activeFeature.value)
const latestOutputTask = computed(() =>
  tasks.value.find((task) => {
    if (!task.outputs?.length) return false
    const target = currentTarget(task.tool, task.feature)
    return target.tool === active.value && (!currentFeature.value || target.feature === currentFeature.value)
  })
)
onMounted(() => {
  if (window.pywebview?.api) loadOperationCatalog()
  else window.addEventListener('pywebviewready', loadOperationCatalog, { once: true })
})

watchEffect(() => {
  const el = document.documentElement
  el.dataset.theme = theme.value
  el.dataset.density = density.value
  el.classList.toggle('dark', theme.value === 'dark')
})

// The title bar stays above the page for native window controls. Do not let
// it or a global shortcut navigate out from under a modal editing session.
// Dialog-owned actions can still navigate explicitly through ppx-navigate.
const dialogOpen = () => document.body.classList.contains('el-popup-parent--hidden') || [...document.querySelectorAll('[role="dialog"][aria-modal="true"], [role="alertdialog"]')].some((dialog) => dialog.getClientRects().length > 0)
const guardTitleActions = (event) => {
  if (cmdOpen.value || dialogOpen()) {
    event.preventDefault()
    event.stopPropagation()
  }
}
const onKey = (event) => {
  if (!event.isComposing && !event.repeat && (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    if (cmdOpen.value || !dialogOpen()) cmdOpen.value = !cmdOpen.value
  }
}

onMounted(() => window.addEventListener('keydown', onKey))
onUnmounted(() => window.removeEventListener('keydown', onKey))

let navigationSequence = 0
const go = (target) => {
  const rawId = typeof target === 'string' ? target : target?.tool || target?.id
  const rawFeature = typeof target === 'object' ? target?.feature || '' : ''
  const { tool: id, feature, direction } = currentTarget(rawId, rawFeature, target?.direction)
  if (!id) return
  const sequence = ++navigationSequence
  cmdOpen.value = false
  pendingConversionDirection.value = direction && !target?.fromHandoff ? { ...directionById(direction) } : null
  active.value = id
  activeFeature.value = ''
  nextTick(() => {
    if (sequence === navigationSequence) activeFeature.value = feature
  })
  if (toolById(id)) pushRecent(id, feature, direction)
}

useLaunchFiles(() => navigationSequence === 0 && !cmdOpen.value && !dialogOpen(), go)

const onNavigate = (event) => go(event.detail)
onMounted(() => window.addEventListener('ppx-navigate', onNavigate))
onUnmounted(() => window.removeEventListener('ppx-navigate', onNavigate))

const toggleTheme = () => {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
}

const DENSITY_LABELS = { compact: '紧凑', regular: '标准', comfy: '宽松' }
const cycleDensity = () => {
  const order = ['compact', 'regular', 'comfy']
  density.value = order[(order.indexOf(density.value) + 1) % order.length]
}
</script>

<template>
  <div class="app-shell">
    <WindowTitleBar>
      <template #left>
        <div class="logo-area">
          <img class="logo-image" src="/logo.png" alt="" />
          <span class="logo-label"
            >多功能工具箱 <small>{{ appVersion }}</small></span
          >
        </div>
      </template>
      <template #right>
        <div class="title-actions" @click.capture="guardTitleActions">
          <el-button text circle title="任务中心" aria-label="打开任务中心" class="title-task-btn" @click="go('tasks')">
            <el-icon :size="18"><List /></el-icon>
            <span v-if="runningTasks.length" class="title-task-badge" aria-hidden="true">{{ runningTasks.length }}</span>
          </el-button>
          <el-button text circle title="模块管理" aria-label="打开模块管理" @click="go('modules')">
            <el-icon :size="18"><SetUp /></el-icon>
          </el-button>
          <el-button text circle :title="`搜索 (${searchShortcutModifier} + K)`" aria-label="搜索功能" @click="cmdOpen = true">
            <el-icon :size="18"><Search /></el-icon>
          </el-button>
          <el-button text size="small" class="density-btn" :title="`界面密度：${DENSITY_LABELS[density] || '标准'}（点击切换）`" aria-label="切换界面密度" @click="cycleDensity">
            {{ DENSITY_LABELS[density] || '标准' }}
          </el-button>
          <el-button text circle title="切换主题" aria-label="切换主题" @click="toggleTheme">
            <el-icon :size="18"><component :is="theme === 'dark' ? Sunny : Moon" /></el-icon>
          </el-button>
          <BtnUpdate />
        </div>
      </template>
    </WindowTitleBar>

    <WindowResizeHandles />

    <div class="app-body">
      <Sidebar :active="active" :collapsed="collapsed" @select="go" @toggle="collapsed = !collapsed" />

      <main class="workspace">
        <header v-if="activeTool" class="tool-bar">
          <span class="tool-ico" :style="{ background: activeTool.hue + '1f', color: activeTool.hue }">
            <el-icon :size="19"><component :is="activeTool.icon" /></el-icon>
          </span>
          <div class="tool-meta">
            <div class="tool-name">{{ activeTool.name }}</div>
            <div class="tool-desc">{{ activeTool.desc }}</div>
          </div>
          <WorkspacePresets :tool="active" :active-feature="currentFeature" />
          <ResultActions recent :assets="latestOutputTask?.outputs || []" :source-task-id="latestOutputTask?.id || ''" />
          <el-tag v-if="activeTool.badge" class="tool-badge" size="small" effect="plain">{{ activeTool.badge }}</el-tag>
        </header>

        <div class="tool-content">
          <el-alert v-if="incomingAssets.length" class="incoming-notice" :title="`待接收 ${incomingAssets.length} 个文件 → ${incomingConversion?.label || incomingTarget?.label || activeTool?.name || '下一工具'}`" type="info" show-icon :closable="false">
            <p v-if="incomingConversion">接收时仅为本次文件设置目标格式。同路径文件沿用原顺序，接收后不会自动执行。</p>
            <p v-else>点击目标工具的主文件选择按钮接收。{{ incomingTarget?.capability?.maximumAssets === 2 ? '将按顺序替换主表和对照表。' : incomingTarget?.capability?.maximumAssets === 1 ? '将替换当前源文件。' : '将追加到队列并去重。' }} 接收后不会自动执行。</p>
            <el-button text type="primary" size="small" @click="go(incomingTarget)">返回目标操作</el-button>
            <el-button text size="small" @click="returnIncomingToHome()">放回首页清单</el-button>
          </el-alert>
          <div class="active-tool-view">
            <transition name="view" mode="out-in">
              <KeepAlive>
                <component :is="activeView" :key="active" :data-tool-view="active" :initial-tab="activeFeature" @open="go" @search="cmdOpen = true" @modules="go('modules')" @tasks="go('tasks')" />
              </KeepAlive>
            </transition>
          </div>
        </div>
      </main>
    </div>

    <CommandPalette v-model="cmdOpen" @select="go" />
  </div>
</template>

<style scoped>
.app-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding-top: var(--titlebar-height, 35px);
  box-sizing: border-box;
  background: var(--ppx-bg-deep);
  --titlebar-height: 35px;
}
.title-actions {
  display: flex;
  align-items: center;
  gap: inherit;
}
:global(body.el-popup-parent--hidden .title-actions) {
  opacity: 0.55;
}
.app-body {
  flex: 1;
  display: flex;
  min-height: 0;
}
.workspace {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.tool-bar {
  height: 56px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 22px;
  border-bottom: 1px solid var(--ppx-glass-border);
  background: var(--ppx-bg-elevated);
}
.tool-ico {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.tool-meta {
  min-width: 0;
}
.tool-name {
  font-size: 15px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--ppx-text-primary);
}
.tool-desc {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--ppx-text-muted);
}
.tool-badge {
  margin-left: auto;
}
.tool-content {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.active-tool-view {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
.incoming-notice {
  flex-shrink: 0;
}
.logo-area {
  display: flex;
  align-items: center;
  gap: 9px;
}
.logo-image {
  width: 18px;
  height: 18px;
  object-fit: contain;
}
.logo-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--ppx-text-secondary);
}
.logo-label small {
  margin-left: 4px;
  color: var(--accent);
  font-size: 10px;
}
.title-task-btn {
  position: relative;
}
.title-task-badge {
  position: absolute;
  top: 2px;
  right: 2px;
  min-width: 14px;
  height: 14px;
  padding: 0 3px;
  border-radius: 99px;
  background: var(--accent);
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 14px;
  text-align: center;
}
.density-btn {
  padding: 0 7px;
  height: 24px;
  font-size: 11.5px;
  color: var(--ppx-text-secondary);
}
</style>
