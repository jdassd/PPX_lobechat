<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowRight, Clock, Grid, Search, Star, StarFilled, UploadFilled } from '@element-plus/icons-vue'
import { featureById, toolById, HOME_ACTION_ORDER } from '@/config/tools'
import { statusMeta } from '@/config/taskStatus'
import { useToolRegistry } from '@/composables/useToolRegistry'
import { useResultRoutes } from '@/composables/useResultRoutes'
import { commandsForTools } from '@/utils/commandSearch'
import { directionById } from '@/utils/conversionDirections'
import { actionKey } from '@/utils/toolTargets'
import { favoriteIds, toggleFavorite } from '@/utils/favorites'
import { recentActions, relativeTime } from '@/utils/recent'
import { recentTasks, runningTasks } from '@/utils/taskCenter'
import { handoffAssets, mergeFileQueue, pendingLaunchFiles, incomingAssets, incomingRouteId, incomingConversion, returnIncomingToHome } from '@/utils/workspace'
import { planResultHandoff, RESULT_ROUTES } from '@/utils/resultRouting.mjs'
import { droppedFiles } from '@/utils/fileDrop'
import { callApiRaw } from '@/utils/pyapi'
import FileSelector from '../shared/FileSelector.vue'

const emit = defineEmits(['open', 'search', 'modules', 'tasks'])
const { enabledTools } = useToolRegistry()
const enabledIds = computed(() => new Set(enabledTools.value.map((tool) => tool.id)))
const favoriteSet = computed(() => new Set(favoriteIds.value))
const showAll = ref(false)
const actions = computed(() => {
  const all = commandsForTools(enabledTools.value)
  const byKey = new Map(all.map((item) => [item.key, item]))
  const visibleKeys = new Set([...favoriteSet.value, ...HOME_ACTION_ORDER])
  const priority = [...visibleKeys].map((key) => byKey.get(key)).filter(Boolean)
  return [...priority, ...all.filter((item) => !visibleKeys.has(item.key) && item.featured)]
})
const featured = computed(() => (showAll.value ? actions.value : actions.value.slice(0, 8)))
const recentItems = computed(() => recentActions.value.map((item) => ({ ...item, toolMeta: toolById(item.tool), featureMeta: directionById(item.direction) || featureById(item.tool, item.feature) })).filter((item) => item.toolMeta && enabledIds.value.has(item.tool)))
const taskItems = computed(() =>
  recentTasks.value
    .slice(0, 5)
    .map((task) => ({ ...task, toolMeta: toolById(task.tool) }))
    .filter((task) => task.toolMeta)
)
const shortcutModifier = computed(() => {
  if (typeof navigator === 'undefined') return 'Ctrl'
  const platform = navigator.userAgentData?.platform || navigator.platform || ''
  return /mac|iphone|ipad|ipod/i.test(platform) ? '⌘' : 'Ctrl'
})

const homeDragOver = ref(false)
const droppedAssets = pendingLaunchFiles
const awaitingTarget = computed(() => RESULT_ROUTES.find((route) => route.id === incomingRouteId.value))
const checkedPaths = ref([])
// Preserve the list order, even when files were checked on different pages.
// Both the action list and the handoff use this exact set of file objects.
const dispatchAssets = computed(() => {
  if (!checkedPaths.value.length) return droppedAssets.value
  const checked = new Set(checkedPaths.value)
  return droppedAssets.value.filter((file) => checked.has(file.path))
})
const summary = computed(() => {
  const files = dispatchAssets.value.slice(0, 3)
  return {
    names: files.map((file) => file.filename).join('、') + (dispatchAssets.value.length > files.length ? ' 等' : ''),
    paths: files.map((file) => file.path).join('\n')
  }
})
const { routes, loadCapabilities } = useResultRoutes(dispatchAssets)
const droppedRoutes = computed(() => routes.value.filter((plan) => !plan.disabled))
const queueOpen = ref(false)
const showMoreRoutes = ref(false)
const visibleRoutes = computed(() => (showMoreRoutes.value ? droppedRoutes.value : droppedRoutes.value.slice(0, 6)))
let queueRevision = 0
watch(
  droppedAssets,
  (files, previous) => {
    // Permit consecutive appends, including files arriving from another launch.
    // A clear, removal or reorder invalidates earlier pending native selections.
    if (previous?.some((file, index) => file.path !== files[index]?.path)) {
      queueRevision++
      if (checkedPaths.value.length) {
        const live = new Set(files.map((file) => file.path))
        checkedPaths.value = checkedPaths.value.filter((path) => live.has(path))
      }
    }
    showMoreRoutes.value = false
    if (files.length) loadCapabilities()
    else queueOpen.value = false
  },
  { immediate: true, flush: 'sync' }
)
watch(checkedPaths, () => {
  showMoreRoutes.value = false
})

const addFiles = (files) => {
  if (!files?.length) return
  const existing = droppedAssets.value.length
  const next = mergeFileQueue(droppedAssets.value, files)
  const repeated = files.length - (next.length - existing)
  if (repeated) ElMessage.info('已忽略 ' + repeated + ' 个重复文件，原有顺序和勾选不变')
  droppedAssets.value = next
}
const picking = ref(false)
const chooseFiles = async () => {
  if (picking.value) return
  const revision = queueRevision
  picking.value = true
  try {
    const files = await callApiRaw('system_pyCreateFileDialog', ['全部文件 (*.*)'])
    if (revision === queueRevision) addFiles(files)
  } catch (error) {
    ElMessage.error(error.message || '无法选择文件')
  } finally {
    picking.value = false
  }
}
const onHomeDragOver = (event) => {
  if (event.dataTransfer?.types?.includes('Files')) homeDragOver.value = true
}
const onHomeDrop = async (event) => {
  homeDragOver.value = false
  if (event.target?.closest?.('.file-selector')) return
  const revision = queueRevision
  const files = await droppedFiles(event, () => revision === queueRevision)
  if (revision === queueRevision) addFiles(files)
}
const dispatchDroppedTo = (key) => {
  const item = droppedRoutes.value.find((route) => route.key === key)
  if (!item || item.unavailable) return
  const plan = planResultHandoff(dispatchAssets.value, item.route.id)
  if (!plan.acceptedCount || !handoffAssets(plan.assets, plan.route.id, '', { direction: item.direction })) return
  const used = new Set(plan.assets.map((file) => file.path))
  // A previous, unaccepted handoff may have returned to the home list.
  droppedAssets.value = droppedAssets.value.filter((file) => !used.has(file.path))
  if (droppedAssets.value.length) ElMessage.info('已发送 ' + used.size + ' 个文件，另有 ' + droppedAssets.value.length + ' 个文件留在首页')
}
</script>

<template>
  <div class="home-scroll" :class="{ 'home-drag-over': homeDragOver }" @dragover.prevent="onHomeDragOver" @dragleave="homeDragOver = false" @drop.prevent="onHomeDrop">
    <div class="home-inner">
      <section class="hero">
        <div class="hero-row">
          <h1>工作台</h1>
          <button class="search-command" type="button" aria-label="搜索工具或功能" @click="emit('search')">
            <el-icon :size="17"><Search /></el-icon><span>搜索工具或动作</span><kbd>{{ shortcutModifier }} K</kbd>
          </button>
        </div>
        <div v-if="incomingAssets.length && awaitingTarget" class="awaiting-files">
          <span>{{ incomingAssets.length }} 个文件待「{{ incomingConversion?.label || awaitingTarget.label }}」接收</span>
          <el-button text size="small" type="primary" @click="emit('open', awaitingTarget)">继续接收</el-button>
          <el-button text size="small" @click="returnIncomingToHome()">放回首页清单</el-button>
        </div>
        <div v-if="!droppedAssets.length" class="start-files">
          <div>
            <strong>拖入文件，查看可用操作</strong>
            <p>可同时选择多种格式。文件在本机处理，确认参数后才执行。</p>
          </div>
          <el-button type="primary" :loading="picking" :icon="UploadFilled" @click="chooseFiles">选择文件</el-button>
        </div>
        <div v-else class="drop-dispatcher">
          <div class="drop-head">
            <div class="drop-summary" role="status">
              <strong v-if="checkedPaths.length">已勾选 {{ dispatchAssets.length }} / {{ droppedAssets.length }} 个文件</strong>
              <strong v-else>清单共 {{ droppedAssets.length }} 个文件</strong>
              <small :title="summary.paths">{{ summary.names }}</small>
            </div>
            <el-button v-if="checkedPaths.length" text size="small" @click="checkedPaths = []">取消勾选</el-button>
            <el-button text size="small" :aria-expanded="queueOpen" @click="queueOpen = !queueOpen">{{ queueOpen ? '收起清单' : '勾选与排序' }}</el-button>
            <el-button text size="small" :loading="picking" @click="chooseFiles">追加文件</el-button>
            <el-button text size="small" @click="droppedAssets = []">清空清单</el-button>
          </div>
          <FileSelector v-show="queueOpen" v-model:files="droppedAssets" v-model:selection="checkedPaths" hide-picker :max-display="5" />
          <p v-if="checkedPaths.length">下方操作只使用勾选的文件。新加入的文件不会自动勾选。</p>
          <p v-else-if="droppedAssets.length > 1">未勾选时，下方操作使用清单中的全部文件。</p>
          <div class="drop-routes" aria-label="可用操作">
            <span v-for="plan in visibleRoutes" :key="plan.key" :title="plan.unavailable || plan.route.description">
              <el-button :disabled="!!plan.unavailable" plain size="small" @click="dispatchDroppedTo(plan.key)">
                {{ plan.route.label }}<span v-if="plan.skippedCount">（{{ plan.acceptedCount }} / {{ dispatchAssets.length }}）</span>
              </el-button>
            </span>
            <el-button v-if="droppedRoutes.length > 6" text size="small" @click="showMoreRoutes = !showMoreRoutes">
              {{ showMoreRoutes ? '收起' : '更多操作 +' + (droppedRoutes.length - 6) }}
            </el-button>
          </div>
          <p v-if="!visibleRoutes.length">当前范围没有可用操作，请调整勾选或在「工具与能力」中启用相应工具。</p>
          <p v-else-if="visibleRoutes.some((plan) => plan.skippedCount)">带数量的操作只接收兼容文件，其余文件会留在首页。</p>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <span>常用动作</span><small>收藏的动作优先显示</small>
          <button v-if="actions.length > 8" class="panel-link" type="button" :aria-expanded="showAll" @click="showAll = !showAll">
            {{ showAll ? '收起' : '展开全部 ' + actions.length + ' 项' }}
          </button>
        </div>
        <div class="action-grid">
          <article v-for="action in featured" :key="action.key" class="action-card" :style="{ '--hue': action.hue }">
            <button class="action-open" type="button" @click="emit('open', action.target)">
              <span class="action-icon"
                ><el-icon :size="19"><component :is="action.icon" /></el-icon
              ></span>
              <span class="action-meta">
                <b :title="action.name">{{ action.name }}</b>
                <small>{{ action.target.feature ? action.desc : '工具首页' }}</small>
              </span>
            </button>
            <button class="favorite-toggle" :class="{ active: favoriteSet.has(action.key) }" type="button" :aria-pressed="favoriteSet.has(action.key)" :title="favoriteSet.has(action.key) ? '取消收藏' : '收藏动作'" :aria-label="(favoriteSet.has(action.key) ? '取消收藏' : '收藏') + action.name" @click="toggleFavorite(action.key)">
              <el-icon><StarFilled v-if="favoriteSet.has(action.key)" /><Star v-else /></el-icon>
            </button>
          </article>
        </div>
        <div v-if="recentItems.length" class="recent-actions">
          <span>最近使用</span>
          <button v-for="item in recentItems" :key="actionKey(item)" type="button" @click="emit('open', item)">
            <b>{{ item.featureMeta?.label || item.toolMeta.name }}</b
            ><small>{{ relativeTime(item.ts) }}</small>
          </button>
        </div>
      </section>

      <section class="work-grid">
        <div class="panel task-panel">
          <div class="panel-head">
            <div>
              <span>最近任务</span><small v-if="runningTasks.length">{{ runningTasks.length }} 个正在处理</small><small v-else>输出和失败记录都在这里</small>
            </div>
            <button class="panel-link" type="button" @click="emit('tasks')">全部任务</button>
          </div>
          <div v-if="taskItems.length" class="task-list">
            <button v-for="task in taskItems" :key="task.id" type="button" class="task-row" :title="'查看任务记录 · ' + task.label" @click="emit('open', { tool: 'tasks', feature: task.id })">
              <span class="task-icon" :style="{ background: task.toolMeta.hue + '18', color: task.toolMeta.hue }"
                ><el-icon><component :is="task.toolMeta.icon" /></el-icon
              ></span>
              <span class="task-meta"
                ><b>{{ task.label }}</b
                ><small>{{ task.message }}</small></span
              >
              <el-tag :type="statusMeta[task.status]?.type || 'info'" size="small" effect="plain">{{ statusMeta[task.status]?.label || task.status }}</el-tag>
            </button>
          </div>
          <div v-else class="empty-tasks">
            <el-icon :size="24"><Clock /></el-icon><span>完成一次文件处理后，结果会保留在这里</span>
          </div>
        </div>

        <div class="panel module-panel">
          <div class="panel-head">
            <div>
              <span>已启用模块</span><small>{{ enabledTools.length }} 个模块可用</small>
            </div>
            <button class="panel-link" type="button" @click="emit('modules')">管理</button>
          </div>
          <div class="module-list">
            <button v-for="tool in enabledTools" :key="tool.id" type="button" @click="emit('open', { tool: tool.id })">
              <span :style="{ background: tool.hue + '18', color: tool.hue }"
                ><el-icon><component :is="tool.icon" /></el-icon
              ></span>
              <b>{{ tool.name }}</b>
            </button>
          </div>
          <button class="module-cta" type="button" @click="emit('modules')">
            <el-icon><Grid /></el-icon>管理模块与依赖 <el-icon><ArrowRight /></el-icon>
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.awaiting-files {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  margin-bottom: 12px;
  padding: 8px 12px;
  border-radius: var(--ppx-radius-sm);
  font-size: 13px;
  background: var(--ppx-bg-inset);
}
.awaiting-files span {
  margin-right: auto;
}
.home-scroll {
  height: 100%;
  overflow: auto;
  transition: background var(--ppx-transition-fast);
}
.home-scroll.home-drag-over {
  background: color-mix(in srgb, var(--accent) 5%, transparent);
}
.home-inner {
  container-type: inline-size;
  max-width: 1120px;
  margin: 0 auto;
  padding: clamp(16px, 3vw, 32px) clamp(20px, 4vw, 42px) 44px;
}
.hero-row,
.start-files,
.drop-head,
.drop-routes {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.hero-row,
.start-files {
  justify-content: space-between;
}
h1 {
  margin: 0;
  font-size: clamp(23px, 3cqi, 30px);
  font-weight: 680;
  color: var(--ppx-text-primary);
}
.start-files,
.drop-dispatcher {
  margin-top: 16px;
  padding: 18px 20px;
  border-radius: var(--ppx-radius-md);
  border: 1px dashed var(--ppx-glass-border-hover);
  background: var(--ppx-bg-surface);
  font-size: 14px;
  color: var(--ppx-text-primary);
}
.home-drag-over .start-files,
.home-drag-over .drop-dispatcher {
  border-color: var(--accent);
  background: var(--ppx-bg-active);
}
.drop-head {
  margin-bottom: 10px;
}
.drop-head :deep(.el-button + .el-button),
.drop-routes :deep(.el-button + .el-button) {
  margin-left: 0;
}
.drop-summary {
  flex: 1 1 180px;
  min-width: 0;
}
.drop-routes {
  margin-top: 12px;
  gap: 8px;
}
.drop-summary small {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.hero p,
.drop-summary small {
  margin: 5px 0 0;
  color: var(--ppx-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}
.section-head .panel-link {
  margin-left: auto;
}
.search-command {
  min-width: min(320px, 65%);
  height: 38px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 13px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 12px;
  background: var(--ppx-bg-surface);
  color: var(--ppx-text-muted);
  box-shadow: var(--ppx-shadow-sm);
  cursor: pointer;
  text-align: left;
}
.search-command span {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
kbd {
  padding: 3px 7px;
  border-radius: 6px;
  background: var(--ppx-bg-inset);
  font: 11px var(--ppx-font-mono);
}
.section {
  margin-top: 30px;
  animation: ppx-fade-in-up 0.32s ease 0.08s both;
}
.section-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 13px;
}
.section-head span,
.panel-head span {
  color: var(--ppx-text-primary);
  font-size: 14px;
  font-weight: 750;
}
.section-head small,
.panel-head small {
  color: var(--ppx-text-muted);
  font-size: 11.5px;
}
.action-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.action-grid .action-card {
  animation: ppx-fade-in-up 0.28s ease both;
}
.action-grid .action-card:nth-child(2) {
  animation-delay: 0.03s;
}
.action-grid .action-card:nth-child(3) {
  animation-delay: 0.06s;
}
.action-grid .action-card:nth-child(4) {
  animation-delay: 0.09s;
}
.action-grid .action-card:nth-child(5) {
  animation-delay: 0.12s;
}
.action-grid .action-card:nth-child(6) {
  animation-delay: 0.15s;
}
.action-grid .action-card:nth-child(7) {
  animation-delay: 0.18s;
}
.action-grid .action-card:nth-child(8) {
  animation-delay: 0.21s;
}
.action-card {
  position: relative;
  min-width: 0;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 12px;
  background: var(--ppx-bg-surface);
  color: var(--ppx-text-primary);
  transition:
    border-color 0.18s ease,
    box-shadow 0.18s ease;
}
.action-open {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-width: 0;
  padding: 12px 38px 12px 12px;
  border: 0;
  border-radius: inherit;
  background: transparent;
  color: inherit;
  cursor: pointer;
  text-align: left;
  font: inherit;
  transition: transform 0.18s ease;
}
.action-open:focus-visible {
  outline: 2px solid color-mix(in srgb, var(--hue) 58%, transparent);
  outline-offset: -2px;
}
.favorite-toggle {
  position: absolute;
  top: 5px;
  right: 5px;
  width: 25px;
  height: 25px;
  display: grid;
  place-items: center;
  padding: 0;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--hue);
  cursor: pointer;
  opacity: 0;
}
.action-card:hover .favorite-toggle,
.favorite-toggle:focus-visible {
  opacity: 1;
  background: color-mix(in srgb, var(--hue) 10%, var(--ppx-bg-surface));
}
.favorite-toggle.active {
  opacity: 1;
}
.recent-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 11px;
  overflow-x: auto;
  color: var(--ppx-text-muted);
  font-size: 11px;
}
.recent-actions > span {
  flex: 0 0 auto;
  font-weight: 650;
}
.recent-actions button {
  display: flex;
  align-items: baseline;
  gap: 6px;
  flex: 0 0 auto;
  padding: 6px 9px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 8px;
  background: var(--ppx-bg-surface);
  color: var(--ppx-text-primary);
  cursor: pointer;
}
.recent-actions button:hover {
  border-color: var(--accent);
}
.recent-actions b {
  font-size: 11.5px;
}
.recent-actions small {
  color: var(--ppx-text-muted);
  font-size: 10px;
}
.action-card:hover {
  border-color: var(--hue);
  box-shadow: var(--ppx-shadow-sm);
}
.action-card:hover .action-open {
  transform: translateY(-2px);
}
.action-icon {
  width: 36px;
  height: 36px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  border-radius: 10px;
  background: color-mix(in srgb, var(--hue) 11%, transparent);
  color: var(--hue);
}
.action-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.action-meta b {
  font-size: 12.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.action-meta small {
  margin-top: 2px;
  color: var(--ppx-text-muted);
  font-size: 10.5px;
}
.arrow {
  color: var(--hue);
  opacity: 0.65;
}
.work-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(300px, 0.65fr);
  gap: 14px;
  margin-top: 28px;
  animation: ppx-fade-in-up 0.32s ease 0.16s both;
}
.panel {
  border: 1px solid var(--ppx-glass-border);
  border-radius: 16px;
  background: var(--ppx-bg-surface);
  padding: 16px;
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.panel-head > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.panel-link {
  padding: 5px 8px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--accent);
  cursor: pointer;
  font: inherit;
  font-size: 12px;
}
.panel-link:hover {
  background: var(--ppx-bg-hover);
}
.task-list {
  display: flex;
  flex-direction: column;
}
.task-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 6px;
  border: none;
  border-top: 1px solid var(--ppx-glass-border);
  background: transparent;
  color: var(--ppx-text-primary);
  cursor: pointer;
  text-align: left;
}
.task-row:first-child {
  border-top: none;
}
.task-row:hover {
  background: var(--ppx-bg-hover);
}
.task-icon {
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border-radius: 9px;
}
.task-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.task-meta b {
  font-size: 12.5px;
}
.task-meta small {
  margin-top: 2px;
  color: var(--ppx-text-muted);
  font-size: 10.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.empty-tasks {
  min-height: 168px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 9px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.module-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px;
}
.module-list button {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 8px;
  border: none;
  border-radius: 9px;
  background: var(--ppx-bg-inset);
  color: var(--ppx-text-primary);
  cursor: pointer;
  text-align: left;
}
.module-list button:hover {
  background: var(--ppx-bg-hover);
}
.module-list button span {
  width: 27px;
  height: 27px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  border-radius: 8px;
}
.module-list button b {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
}
.module-cta {
  width: 100%;
  margin-top: 10px;
  padding: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  border: 1px dashed var(--ppx-glass-border-hover);
  border-radius: 9px;
  background: transparent;
  color: var(--accent);
  cursor: pointer;
  font-size: 11.5px;
}
@container (max-width: 960px) {
  .action-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .work-grid {
    grid-template-columns: 1fr;
  }
}
@container (max-width: 560px) {
  .action-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
