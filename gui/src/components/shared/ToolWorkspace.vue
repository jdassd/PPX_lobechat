<!-- gui/src/components/shared/ToolWorkspace.vue
     通用工作区外壳: 左侧竖向子标签栏 + 右侧滚动内容区。
     用法(包裹现有 panel, 复用真实 API 逻辑):
       <ToolWorkspace v-model="activeTab" :tabs="tabs" accent="#2b6fff">
         <PrimaryPanel v-show="activeTab === 'primary'" ... />
         <CompressPanel v-show="activeTab === 'compress'" ... />
       </ToolWorkspace>
     - tabs: [{ name, label, icon? }]
     - 内容用 v-show 切换以保留各 panel 的内部状态。 -->
<script setup>
defineProps({
  modelValue: { type: String, required: true },
  tabs: { type: Array, required: true },
  accent: { type: String, default: 'var(--accent)' },
  contentWidth: { type: String, default: '1040px' }
})
const emit = defineEmits(['update:modelValue'])
</script>

<template>
  <div class="ws" :style="{ '--accent': accent }">
    <nav class="subtabs" aria-label="子功能">
      <button v-for="t in tabs" :key="t.name" class="subtab" :class="{ on: t.name === modelValue }" :aria-current="t.name === modelValue ? 'page' : undefined" @click="emit('update:modelValue', t.name)">
        <el-icon v-if="t.icon" :size="16" class="subtab-ico"><component :is="t.icon" /></el-icon>
        <span>{{ t.label }}</span>
      </button>
    </nav>

    <div class="form-area">
      <div class="form-inner" :style="{ maxWidth: contentWidth }">
        <slot />
      </div>
    </div>
  </div>
</template>

<style scoped>
.ws {
  display: flex;
  height: 100%;
  min-height: 0;
}
.subtabs {
  width: 172px;
  flex-shrink: 0;
  border-right: 1px solid var(--ppx-glass-border);
  padding: 14px 10px;
  overflow-y: auto;
  background: var(--ppx-bg-base);
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.subtab {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 11px;
  border: none;
  background: transparent;
  border-radius: var(--ppx-radius-sm);
  color: var(--ppx-text-secondary);
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  text-align: left;
  transition: all var(--ppx-transition-fast);
}
.subtab-ico {
  flex-shrink: 0;
}
.subtab:hover {
  background: var(--ppx-bg-hover);
  color: var(--ppx-text-primary);
}
.subtab:focus-visible {
  outline: 2px solid color-mix(in srgb, var(--accent) 45%, transparent);
  outline-offset: 1px;
}
.subtab.on {
  background: var(--ppx-bg-active);
  color: var(--accent);
  font-weight: 600;
  box-shadow: inset 3px 0 0 var(--accent);
}
.form-area {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 24px;
}
.form-inner {
  width: 100%;
  margin: 0 auto;
}
@media (max-width: 760px) {
  .ws {
    flex-direction: column;
  }
  .subtabs {
    width: auto;
    flex-direction: row;
    padding: 9px 12px;
    border-right: none;
    border-bottom: 1px solid var(--ppx-glass-border);
  }
  .subtab {
    flex: 0 0 auto;
  }
  .form-area {
    padding: 16px;
  }
}
</style>
