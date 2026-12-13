<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { textSummary } from '@/utils/textTransforms'

const props = defineProps({
  content: { type: String, default: null },
  title: { type: String, default: '处理结果' },
  noCopy: Boolean
})
const summary = computed(() => textSummary(props.content))
const body = ref(null)

async function copy() {
  if (!props.content) return
  try {
    await navigator.clipboard.writeText(props.content)
    ElMessage.success('已复制处理结果')
  } catch {
    const selection = window.getSelection()
    if (selection && body.value) {
      selection.selectAllChildren(body.value)
      ElMessage.info('已选中结果，请按 Ctrl+C 或 ⌘C 复制')
    } else ElMessage.error('请选中结果后手动复制')
  }
}
</script>

<template>
  <section class="text-result">
    <header>
      <strong>{{ title }}</strong>
      <span v-if="content !== null">{{ summary }}</span>
      <el-button v-if="!noCopy" size="small" text :disabled="!content" @click="copy">复制结果</el-button>
    </header>
    <pre v-if="content" ref="body" tabindex="0" :aria-label="title">{{ content }}</pre>
    <div v-else class="placeholder">{{ content === '' ? '处理完成，结果为空文本' : '结果会显示在这里' }}</div>
    <slot />
  </section>
</template>

<style scoped>
.text-result {
  min-width: 0;
}
.text-result header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  min-height: 30px;
  gap: 4px 10px;
  margin: 0 0 8px;
  color: var(--ppx-text-primary);
  font-size: 13px;
}
.text-result header span {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.text-result header .el-button {
  margin-left: auto;
}
.text-result pre,
.placeholder {
  box-sizing: border-box;
  min-height: 200px;
  max-height: 440px;
  overflow: auto;
  padding: 10px 12px;
  margin: 0;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-base);
  font-family: var(--ppx-font-mono);
  font-size: 13px;
  color: var(--ppx-text-primary);
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  tab-size: 4;
}
.placeholder {
  color: var(--ppx-text-muted);
}
</style>
