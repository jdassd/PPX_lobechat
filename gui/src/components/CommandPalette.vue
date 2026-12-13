<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { ArrowRight, Clock, Grid, HomeFilled, Search, Star, StarFilled } from '@element-plus/icons-vue'

import { useToolRegistry } from '@/composables/useToolRegistry'
import { favoriteIds, toggleFavorite } from '@/utils/favorites'
import { commandsForTools, findCommands } from '@/utils/commandSearch'
import { recentActions } from '@/utils/recent'

const props = defineProps({ modelValue: Boolean })
const emit = defineEmits(['update:modelValue', 'select'])
const { enabledTools } = useToolRegistry()

const q = ref('')
const idx = ref(0)
const inputRef = ref(null)
const pinRef = ref(null)
const listRef = ref(null)
let previousFocus
const pages = [
  { key: 'page-home', name: '首页', desc: '返回工作台', target: 'home', icon: HomeFilled, hue: '#2b6fff', keywords: ['收藏', '常用'] },
  { key: 'page-tasks', name: '任务中心', desc: '查看处理记录与输出', target: 'tasks', icon: Clock, hue: '#5d6b7a', keywords: ['历史', '结果', '重试', '队列', '失败'] },
  { key: 'page-modules', name: '模块管理', desc: '开启可选工具与检查依赖', target: 'modules', icon: Grid, hue: '#7c5cff', keywords: ['功能', '依赖', '设置', '工具与能力'] }
]
const commands = computed(() => [...pages, ...commandsForTools(enabledTools.value)])
const filtered = computed(() => findCommands(commands.value, q.value, favoriteIds.value, recentActions.value))
const activeItem = computed(() => filtered.value[idx.value])
const reveal = () => nextTick(() => listRef.value?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' }))
const close = () => emit('update:modelValue', false)
const choose = (item) => {
  if (!item) return
  emit('select', item.target)
  close()
}

const togglePin = () => {
  const item = activeItem.value
  if (!item?.target?.tool) return
  toggleFavorite(item.key)
  idx.value = Math.max(
    0,
    filtered.value.findIndex((candidate) => candidate.key === item.key)
  )
  inputRef.value?.focus()
  reveal()
}

watch(
  () => props.modelValue,
  (value) => {
    if (!value) {
      const target = previousFocus
      nextTick(() => {
        if (target?.isConnected) target.focus({ preventScroll: true })
      })
      return
    }
    previousFocus = document.activeElement
    q.value = ''
    idx.value = 0
    nextTick(() => inputRef.value?.focus())
  }
)
watch(q, () => {
  idx.value = 0
  if (listRef.value) listRef.value.scrollTop = 0
})
watch(filtered, (items) => {
  idx.value = Math.max(0, Math.min(idx.value, items.length - 1))
})
watch(
  () => Boolean(activeItem.value?.target?.tool),
  (canPin) => {
    // Page commands remove the pin button. Restore focus before Vue removes it.
    if (props.modelValue && !canPin && pinRef.value && document.activeElement === pinRef.value) inputRef.value?.focus({ preventScroll: true })
  }
)

const onKey = (event) => {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close()
  } else if (event.key === 'Tab') {
    event.preventDefault()
    const target = event.target === inputRef.value && pinRef.value ? pinRef.value : inputRef.value
    target?.focus()
  } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'd') {
    event.preventDefault()
    togglePin()
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const count = filtered.value.length
    if (!count) return
    idx.value = (idx.value + (event.key === 'ArrowDown' ? 1 : -1) + count) % count
    reveal()
  } else if (event.key === 'Enter' && event.target === inputRef.value) {
    event.preventDefault()
    choose(activeItem.value)
  }
}
</script>

<template>
  <teleport to="body">
    <transition name="cp">
      <div v-if="modelValue" class="cp-scrim" @click="close">
        <div class="cp-box" role="dialog" aria-modal="true" aria-label="搜索功能" @click.stop @keydown="onKey">
          <div class="cp-head">
            <el-icon :size="19" color="var(--ppx-text-muted)"><Search /></el-icon>
            <input ref="inputRef" v-model="q" class="cp-input" role="combobox" aria-label="搜索工具和功能" aria-autocomplete="list" aria-expanded="true" aria-controls="command-results" :aria-activedescendant="activeItem ? 'cmd-' + idx : undefined" placeholder="搜索工具或动作，如「PDF 合并」「两表核对」" />
            <kbd>ESC</kbd>
          </div>
          <div id="command-results" ref="listRef" class="cp-list" role="listbox" aria-label="搜索结果">
            <div v-if="!filtered.length" class="cp-empty">没有匹配项，试试文件类型或操作名称</div>
            <button v-for="(item, index) in filtered" :id="'cmd-' + index" :key="item.key" tabindex="-1" type="button" class="cp-item" :class="{ on: index === idx }" role="option" :aria-selected="index === idx" @mousemove="idx = index" @click="choose(item)">
              <span class="cp-ico" :style="{ background: item.hue + '1f', color: item.hue }">
                <el-icon :size="18"><component :is="item.icon" /></el-icon>
              </span>
              <span class="cp-meta"
                ><b>{{ item.name }}</b
                ><small>{{ item.desc }}</small></span
              >
              <el-icon v-if="item.favorite" class="cp-favorite" :size="14"><StarFilled /></el-icon>
              <el-icon v-if="index === idx" :size="15" color="var(--accent)"><ArrowRight /></el-icon>
            </button>
          </div>
          <div class="cp-foot">
            <span aria-live="polite">{{ filtered.length ? idx + 1 : 0 }} / {{ filtered.length }}</span>
            <span><kbd>↑</kbd><kbd>↓</kbd> 选择</span><span><kbd>↵</kbd> 打开</span>
            <button v-if="activeItem?.target?.tool" ref="pinRef" class="pin-command" type="button" :aria-pressed="activeItem.favorite" :aria-label="(activeItem.favorite ? '取消收藏' : '收藏') + activeItem.name" title="Ctrl / ⌘ + D" @click="togglePin">
              <el-icon><StarFilled v-if="activeItem.favorite" /><Star v-else /></el-icon>{{ activeItem.favorite ? '取消收藏' : '收藏到首页' }}
            </button>
          </div>
        </div>
      </div>
    </transition>
  </teleport>
</template>

<style scoped>
.cp-scrim {
  position: fixed;
  inset: 0;
  z-index: 3000;
  background: rgba(20, 24, 30, 0.32);
  backdrop-filter: blur(3px);
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding-top: 12vh;
}
:global([data-theme='dark']) .cp-scrim {
  background: rgba(0, 0, 0, 0.55);
}
.cp-box {
  width: min(92vw, 600px);
  background: var(--ppx-bg-surface);
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-lg);
  box-shadow: var(--ppx-shadow-lg);
  overflow: hidden;
}
.cp-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 15px 18px;
  border-bottom: 1px solid var(--ppx-glass-border);
}
.cp-input {
  flex: 1;
  min-width: 0;
  border: none;
  background: none;
  outline: none;
  font-size: 15.5px;
  color: var(--ppx-text-primary);
}
.cp-list {
  max-height: min(420px, 72vh - 112px);
  overflow-y: auto;
  padding: 8px;
}
.cp-empty {
  padding: 28px;
  text-align: center;
  color: var(--ppx-text-muted);
}
.cp-item {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 10px 12px;
  border: none;
  background: transparent;
  border-radius: var(--ppx-radius-sm);
  cursor: pointer;
  text-align: left;
  color: var(--ppx-text-primary);
}
.cp-item.on {
  background: var(--ppx-bg-active);
}
.cp-ico {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.cp-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.cp-meta b {
  font-size: 13.5px;
  font-weight: 600;
}
.cp-item.on .cp-meta b {
  color: var(--accent);
}
.cp-meta small {
  font-size: 11.5px;
  color: var(--ppx-text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cp-favorite {
  color: var(--el-color-warning);
}
.pin-command {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font: inherit;
  color: var(--accent);
  border: none;
  background: none;
  cursor: pointer;
}
.pin-command:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.cp-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 10px 18px;
  border-top: 1px solid var(--ppx-glass-border);
  font-size: 11.5px;
  color: var(--ppx-text-muted);
}
kbd {
  font-family: var(--ppx-font-mono);
  background: var(--ppx-bg-inset);
  padding: 1px 6px;
  border-radius: 5px;
  margin-right: 3px;
}
</style>
