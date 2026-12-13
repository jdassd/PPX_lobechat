<script setup>
import { computed, ref, shallowRef, watch } from 'vue'

import { textSummary } from '@/utils/textTransforms'
import TextResult from './TextResult.vue'

const props = defineProps({
  modelValue: { type: String, default: '' },
  output: { type: String, default: null },
  outputTitle: { type: String, default: '处理结果' },
  placeholder: { type: String, default: '输入原始文本' },
  action: { type: String, required: true },
  error: { type: Object, default: null },
  loading: Boolean,
  disabled: Boolean,
  noReuse: Boolean
})
const emit = defineEmits(['update:modelValue', 'run'])
const input = ref(null)
const previous = shallowRef(null)
const summary = computed(() => textSummary(props.modelValue))
const canApply = computed(() => !props.noReuse && props.output !== null && props.output !== props.modelValue)

function apply() {
  if (!canApply.value) return
  previous.value = { before: props.modelValue, after: props.output }
  emit('update:modelValue', props.output)
}

function undo() {
  if (!previous.value) return
  emit('update:modelValue', previous.value.before)
  previous.value = null
}

watch(
  () => props.modelValue,
  (value) => {
    if (value !== previous.value?.after) previous.value = null
  }
)

function locate() {
  const text = input.value?.textarea
  if (!text || !Number.isInteger(props.error?.offset)) return
  const index = Math.min(text.value.length, props.error.offset)
  text.focus()
  text.setSelectionRange(index, Math.min(index + 1, text.value.length))
}

function execute() {
  if (!props.disabled && !props.loading) emit('run')
}
</script>

<template>
  <div class="editor">
    <section class="source">
      <div class="source-heading">
        <strong>原始内容</strong>
        <span>{{ summary }}</span>
        <el-button v-if="previous" size="small" text @click="undo">撤销使用结果</el-button>
      </div>
      <el-input ref="input" :model-value="modelValue" :placeholder="placeholder" type="textarea" spellcheck="false" :rows="10" resize="vertical" aria-label="原始内容" @update:model-value="emit('update:modelValue', $event)" @keydown.ctrl.enter.prevent="execute" @keydown.meta.enter.prevent="execute" />
    </section>
    <TextResult :content="output" :title="outputTitle" />
    <div v-if="error" class="issue" role="alert">
      <span>{{ error.message }}</span>
      <el-button v-if="Number.isInteger(error.offset)" size="small" text @click="locate">定位错误</el-button>
    </div>
    <div class="actions">
      <el-button type="primary" :loading="loading" :disabled="disabled" @click="execute">{{ action }}</el-button>
      <el-button v-if="canApply" @click="apply">用结果继续处理</el-button>
      <span>Ctrl / ⌘ + Enter · 本地预览不写入任务历史</span>
    </div>
  </div>
</template>

<style scoped>
.editor {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px 16px;
  align-items: start;
}
.source {
  min-width: 0;
}
.source-heading,
.actions,
.issue {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
}
.source-heading {
  color: var(--ppx-text-primary);
  min-height: 30px;
  margin-bottom: 8px;
  font-size: 13px;
}
.source-heading .el-button {
  margin-left: auto;
}
.source :deep(.el-textarea__inner) {
  font-family: var(--ppx-font-mono);
  line-height: 1.6;
  tab-size: 4;
}
.source-heading span,
.actions span {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.actions,
.issue {
  grid-column: 1 / -1;
}
.actions {
  gap: 8px;
}
.actions .el-button + .el-button {
  margin-left: 0;
}
.issue {
  color: var(--el-color-danger);
  font-size: 13px;
  overflow-wrap: anywhere;
}
@media (max-width: 850px) {
  .editor {
    grid-template-columns: 1fr;
  }
}
</style>
