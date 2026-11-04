<script setup>
import { computed, ref } from 'vue'
import { ArrowRight, Clock, Grid, Lock, Search, Star, StarFilled, UploadFilled } from '@element-plus/icons-vue'

import { FEATURED_ACTIONS, featureById, toolById } from '@/config/tools'
import { useToolRegistry } from '@/composables/useToolRegistry'
import { favoriteIds, toggleFavorite } from '@/utils/favorites'
import { recentActions, relativeTime } from '@/utils/recent'
import { getResultRoutes } from '@/utils/resultRouting.mjs'
import { recentTasks, runningTasks } from '@/utils/taskCenter'
import { handoffAssets } from '@/utils/workspace'

const emit = defineEmits(['open', 'search', 'modules', 'tasks'])
const { enabledTools } = useToolRegistry()

const enabledIds = computed(() => new Set(enabledTools.value.map((tool) => tool.id)))
const favoriteSet = computed(() => new Set(favoriteIds.value))
const actionKey = (action) => `${action.tool}:${action.id || action.feature || ''}`
const isActionFavorite = (action) => favoriteSet.value.has(actionKey(action)) || favoriteSet.value.has(action.tool)
const featured = computed(() =>
  FEATURED_ACTIONS.filter((item) => enabledIds.value.has(item.tool))
    .sort((left, right) => Number(isActionFavorite(right)) - Number(isActionFavorite(left)))
    .slice(0, 8)
)
const recentItems = computed(() => recentActions.value.map((item) => ({ ...item, toolMeta: toolById(item.tool), featureMeta: featureById(item.tool, item.feature) })).filter((item) => item.toolMeta && enabledIds.value.has(item.tool)))
const taskItems = computed(() =>
  recentTasks.value
    .slice(0, 5)
    .map((task) => ({ ...task, toolMeta: toolById(task.tool) }))
    .filter((task) => task.toolMeta)
)
const statusLabel = { running: '处理中', success: '已完成', failed: '失败', interrupted: '已中断' }
const statusType = { running: 'warning', success: 'success', failed: 'danger', interrupted: 'info' }

const greeting = computed(() => {
  const hour = new Date().getHours()
  if (hour < 6) return '夜深了'
  if (hour < 12) return '上午好'
  if (hour < 18) return '下午好'
  return '晚上好'
})
const shortcutModifier = computed(() => {
  if (typeof navigator === 'undefined') return 'Ctrl'
  const platform = navigator.userAgentData?.platform || navigator.platform || ''
  return /mac|iphone|ipad|ipod/i.test(platform) ? '⌘' : 'Ctrl'
})

const openAction = (action) => emit('open', { tool: action.tool, feature: action.id || action.feature })
const toggleActionFavorite = (action) => toggleFavorite(actionKey(action))

const homeDragOver = ref(false)
const droppedAssets = ref([])
const droppedRoutes = computed(() => getResultRoutes(droppedAssets.value).filter((plan) => enabledIds.value.has(plan.route.tool)))

const onHomeDragOver = (event) => {
  if (event.dataTransfer?.types?.includes('Files')) {
    homeDragOver.value = true
  }
}
const onHomeDrop = (event) => {
  homeDragOver.value = false
  const rawFiles = Array.from(event.dataTransfer?.files || [])
  const assets = rawFiles
    .map((f) => {
      const path = f.path || f.name || ''
      const name = f.name || path.split(/[\\/]/).pop() || ''
      return path ? { path, name, kind: 'file', exists: true } : null
    })
    .filter(Boolean)
  if (assets.length) {
    droppedAssets.value = assets
  }
}
const dispatchDroppedTo = (routeId) => {
  if (handoffAssets(droppedAssets.value, routeId)) {
    droppedAssets.value = []
  }
}
</script>

<template>
  <div class="home-scroll" :class="{ 'home-drag-over': homeDragOver }" @dragover.prevent="onHomeDragOver" @dragleave="homeDragOver = false" @drop.prevent="onHomeDrop">
    <div class="home-inner">
      <section class="hero">
        <div class="eyebrow">
          <el-icon><Lock /></el-icon>全程本地处理，文件不离开电脑
        </div>
        <div class="hero-row">
          <div>
            <h1>{{ greeting }}，<span>欢迎使用工具箱。</span></h1>
            <p>图片、PDF、Word、Excel 与文件整理，全部在本机完成。</p>
          </div>
          <button class="search-command" type="button" aria-label="搜索工具或功能" @click="emit('search')">
            <el-icon :size="19"><Search /></el-icon><span>搜索工具或功能，例如「压缩」</span><kbd>{{ shortcutModifier }} K</kbd>
          </button>
        </div>
      </section>

      <section v-if="droppedAssets.length" class="drop-dispatcher">
        <div class="drop-head">
          <div>
            <strong
              ><el-icon><UploadFilled /></el-icon> 已拖入 {{ droppedAssets.length }} 个文件</strong
            >
            <small
              >{{
                droppedAssets
                  .slice(0, 3)
                  .map((a) => a.name)
                  .join('、')
              }}{{ droppedAssets.length > 3 ? ' 等' : '' }} — 请选择要执行的操作：</small
            >
          </div>
          <el-button text size="small" @click="droppedAssets = []">清除</el-button>
        </div>
        <div class="drop-routes">
          <el-button v-for="plan in droppedRoutes" :key="plan.route.id" type="primary" plain size="small" @click="dispatchDroppedTo(plan.route.id)"> {{ plan.route.label }}（{{ plan.acceptedCount }}） </el-button>
        </div>
      </section>

      <section class="section">
        <div class="section-head"><span>常用动作</span><small>直接进入具体步骤</small></div>
        <div class="action-grid">
          <article v-for="action in featured" :key="`${action.tool}-${action.id}`" class="action-card" :style="{ '--hue': action.hue }">
            <button class="action-open" type="button" @click="openAction(action)">
              <span class="action-icon"
                ><el-icon :size="19"><component :is="action.icon" /></el-icon
              ></span>
              <span class="action-meta"
                ><b>{{ action.label }}</b
                ><small>{{ action.toolName }}</small></span
              >
              <el-icon class="arrow"><ArrowRight /></el-icon>
            </button>
            <button class="favorite-toggle" :class="{ active: isActionFavorite(action) }" type="button" :title="isActionFavorite(action) ? '取消收藏' : '收藏动作'" :aria-label="`${isActionFavorite(action) ? '取消收藏' : '收藏'}${action.label}`" @click="toggleActionFavorite(action)">
              <el-icon><StarFilled v-if="isActionFavorite(action)" /><Star v-else /></el-icon>
            </button>
          </article>
        </div>
        <div v-if="recentItems.length" class="recent-actions">
          <span>最近使用</span>
          <button v-for="item in recentItems" :key="`${item.tool}:${item.feature}`" type="button" @click="emit('open', { tool: item.tool, feature: item.feature })">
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
            <button v-for="task in taskItems" :key="task.id" type="button" class="task-row" @click="emit('open', { tool: task.tool, feature: task.feature })">
              <span class="task-icon" :style="{ background: task.toolMeta.hue + '18', color: task.toolMeta.hue }"
                ><el-icon><component :is="task.toolMeta.icon" /></el-icon
              ></span>
              <span class="task-meta"
                ><b>{{ task.label }}</b
                ><small>{{ task.message }}</small></span
              >
              <el-tag :type="statusType[task.status]" size="small" effect="plain">{{ statusLabel[task.status] }}</el-tag>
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
            <button v-for="tool in enabledTools.slice(0, 7)" :key="tool.id" type="button" @click="emit('open', { tool: tool.id })">
              <span :style="{ background: tool.hue + '18', color: tool.hue }"
                ><el-icon><component :is="tool.icon" /></el-icon
              ></span>
              <b>{{ tool.name }}</b>
            </button>
          </div>
          <button class="module-cta" type="button" @click="emit('modules')">
            <el-icon><Grid /></el-icon>开启视频、印章或高级模块
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.home-scroll {
  height: 100%;
  overflow: auto;
  transition: background var(--ppx-transition-fast);
}
.home-scroll.home-drag-over {
  background: color-mix(in srgb, var(--accent) 5%, transparent);
}
.drop-dispatcher {
  margin-top: 16px;
  padding: 16px 20px;
  border: 1px dashed var(--accent);
  border-radius: 14px;
  background: var(--ppx-bg-surface);
}
.drop-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.drop-head strong {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ppx-text-primary);
  font-size: 14px;
}
.drop-head small {
  margin-left: 8px;
  color: var(--ppx-text-secondary);
  font-size: 12.5px;
}
.drop-routes {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}
.home-inner {
  container-type: inline-size;
  max-width: 1120px;
  margin: 0 auto;
  padding: clamp(24px, 4vw, 46px) clamp(20px, 4vw, 42px) 52px;
}
.hero {
  padding: clamp(22px, 3vw, 32px);
  border: 1px solid var(--ppx-glass-border);
  border-radius: 20px;
  background: linear-gradient(135deg, var(--ppx-bg-surface), color-mix(in srgb, var(--accent) 7%, var(--ppx-bg-surface)));
  box-shadow: var(--ppx-shadow-sm);
  animation: ppx-fade-in-up 0.32s ease both;
}
.eyebrow {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--accent);
  font-size: 12.5px;
  font-weight: 650;
}
.hero-row {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 28px;
  margin-top: 12px;
}
h1 {
  margin: 0;
  font-size: clamp(26px, 3.4cqi, 38px);
  line-height: 1.15;
  letter-spacing: -0.035em;
  color: var(--ppx-text-primary);
}
h1 span {
  color: var(--accent);
  white-space: nowrap;
}
.hero p {
  margin: 10px 0 0;
  color: var(--ppx-text-muted);
  font-size: 14px;
}
.search-command {
  min-width: 286px;
  height: 48px;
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
  .hero-row {
    align-items: stretch;
    flex-direction: column;
  }
  .search-command {
    width: 100%;
    min-width: 0;
  }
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
