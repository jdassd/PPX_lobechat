<script setup>
import { computed, nextTick, ref, watch } from 'vue'

import { useTextOperation } from '@/utils/textTransforms'
import { useDraft } from '@/utils/workspace'
import TextResult from './TextResult.vue'

const state = useDraft('text/parts/DiffPanel/state', {
  left: '',
  right: '',
  mode: 'lines',
  ignoreWhitespace: false,
  ignoreCase: false,
  hideUnchanged: false,
  contextLines: 3
})
const { execute, loading, result, error } = useTextOperation('text_compare', () => ({
  left: state.left,
  right: state.right,
  mode: state.mode,
  ignoreWhitespace: state.ignoreWhitespace,
  ignoreCase: state.ignoreCase,
  contextLines: state.contextLines
}))

const operationLabel = { equal: '相同', replace: '修改', delete: '删除', insert: '新增' }
const operationType = { equal: 'info', replace: 'warning', delete: 'danger', insert: 'success' }
const groupSize = 24
const page = ref(1)
const cursor = ref(0)
const list = ref(null)
const groups = computed(() => result.value?.operations || [])
const changes = computed(() => groups.value.filter((group) => group.type !== 'equal'))
const visible = computed(() => (state.hideUnchanged ? changes.value : groups.value))
const paged = computed(() => visible.value.slice((page.value - 1) * groupSize, page.value * groupSize))
const current = computed(() => changes.value[cursor.value])
const unit = computed(() => ({ lines: '行', words: '个片段', chars: '个字符' })[state.mode])

function show(items) {
  if (!items.length) return '∅'
  return items.join(state.mode === 'lines' ? '\n' : '') || '空行'
}

function location(start, count) {
  if (!count) return '—'
  return '第 ' + start + (count > 1 ? '–' + (start + count - 1) : '') + ' ' + unit.value
}

function swap() {
  const left = state.left
  state.left = state.right
  state.right = left
}

function selectPage(next) {
  if (next === page.value) return
  page.value = next
  const change = paged.value.find((item) => item.type !== 'equal')
  if (change) cursor.value = changes.value.indexOf(change)
}

async function navigate(delta) {
  const count = changes.value.length
  if (!count) return
  cursor.value = (cursor.value + delta + count) % count
  page.value = Math.floor(visible.value.indexOf(current.value) / groupSize) + 1
  await nextTick()
  list.value?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: 'nearest' })
}

watch(result, () => {
  page.value = 1
  cursor.value = 0
})
watch(
  () => state.hideUnchanged,
  () => {
    page.value = Math.floor(Math.max(0, visible.value.indexOf(current.value)) / groupSize) + 1
  }
)
</script>

<template>
  <section class="panel">
    <header>
      <h4>文本差异比较</h4>
      <p>按词比较时，中文按字拆分，英文单词、标点和空白分别计数。按行比较可复制统一差异文本。</p>
    </header>
    <div class="options">
      <el-radio-group v-model="state.mode">
        <el-radio-button value="lines">按行</el-radio-button>
        <el-radio-button value="words">按词</el-radio-button>
        <el-radio-button value="chars">按字符</el-radio-button>
      </el-radio-group>
      <el-checkbox v-model="state.ignoreWhitespace">忽略空白差异</el-checkbox>
      <el-checkbox v-model="state.ignoreCase">忽略大小写</el-checkbox>
      <label v-if="state.mode === 'lines'">
        上下文行数
        <el-input-number v-model="state.contextLines" :min="0" :max="20" :precision="0" size="small" style="width: 110px" />
      </label>
    </div>
    <div class="inputs">
      <el-input v-model="state.left" type="textarea" :rows="10" resize="vertical" placeholder="左侧 · 原始内容" aria-label="原始内容" spellcheck="false" />
      <el-input v-model="state.right" type="textarea" :rows="10" resize="vertical" placeholder="右侧 · 新内容" aria-label="新内容" spellcheck="false" />
    </div>
    <div class="actions">
      <el-button type="primary" :loading="loading" :disabled="!state.left && !state.right" @click="execute">开始比较</el-button>
      <el-button @click="swap">交换两侧</el-button>
      <span v-if="error" class="error" role="alert">{{ error.message }}</span>
    </div>
    <template v-if="result">
      <div class="report" aria-live="polite">
        <strong>相似度 {{ result.similarity }}%</strong>
        <span>新增 {{ result.stats.added }} {{ unit }}</span>
        <span>删除 {{ result.stats.removed }} {{ unit }}</span>
        <span>共 {{ result.stats.changedGroups }} 处变化</span>
      </div>
      <el-alert v-if="result.identical" type="info" :closable="false" title="按当前选项，两侧内容一致" />
      <div v-else class="actions">
        <el-checkbox v-model="state.hideUnchanged">隐藏相同内容</el-checkbox>
        <el-button size="small" @click="navigate(-1)">上一处</el-button>
        <span>{{ cursor + 1 }} / {{ changes.length }}</span>
        <el-button size="small" @click="navigate(1)">下一处</el-button>
      </div>
      <div v-if="!result.identical" ref="list" class="operations">
        <article v-for="(group, index) in paged" :key="index" :class="['operation', group.type]" :aria-current="group === current ? 'true' : undefined">
          <el-tag :type="operationType[group.type]" size="small" effect="plain">{{ operationLabel[group.type] }}</el-tag>
          <div class="left">
            <small>左侧 · {{ location(group.leftStart, group.left.length) }}{{ group.leftNoNewline ? ' · 末行无换行' : '' }}</small>
            <pre>{{ show(group.left) }}</pre>
          </div>
          <div class="right">
            <small>右侧 · {{ location(group.rightStart, group.right.length) }}{{ group.rightNoNewline ? ' · 末行无换行' : '' }}</small>
            <pre>{{ show(group.right) }}</pre>
          </div>
        </article>
      </div>
      <el-pagination v-if="visible.length > groupSize" :current-page="page" :page-size="groupSize" :total="visible.length" layout="prev, pager, next" small @current-change="selectPage" />
      <details v-if="result.unifiedDiff || result.diffTruncated" class="unified">
        <summary>统一差异文本 · Unified Diff</summary>
        <p v-if="result.diffTruncated" class="error">统一差异超过 50 万字符，当前仅展示完整行构成的摘要。请缩小比较范围后复制。</p>
        <p v-else-if="state.ignoreCase || state.ignoreWhitespace">已跳过当前选项忽略的变化，请勿直接用作完整补丁。</p>
        <TextResult v-if="result.unifiedDiff" title="行差异" :content="result.unifiedDiff" :no-copy="result.diffTruncated" />
      </details>
    </template>
  </section>
</template>

<style scoped>
.options,
.actions,
.report {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin: 12px 0;
  font-size: 13px;
  color: var(--ppx-text-secondary);
}
.options label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.actions .el-button + .el-button {
  margin-left: 0;
}
.options .el-checkbox,
.actions .el-checkbox {
  margin-right: 0;
}
.inputs,
.operations {
  display: grid;
  gap: 10px;
}
.inputs {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.inputs :deep(.el-textarea__inner) {
  font-family: var(--ppx-font-mono);
}
.report {
  padding-top: 12px;
  border-top: 1px solid var(--ppx-glass-border);
  font-variant-numeric: tabular-nums;
}
.report strong {
  color: var(--ppx-text-primary);
}
.error {
  color: var(--el-color-danger);
}
.operation {
  display: grid;
  grid-template-columns: 50px minmax(0, 1fr) minmax(0, 1fr);
  align-items: start;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
}
.operation[aria-current='true'] {
  border-color: var(--accent);
}
.operation small {
  font-size: 12px;
  color: var(--ppx-text-muted);
}
.operation pre {
  max-height: 200px;
  margin: 4px 0 0;
  padding: 8px;
  overflow: auto;
  border-radius: 6px;
  background: var(--ppx-bg-base);
  color: var(--ppx-text-primary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.operation.delete .left pre,
.operation.replace .left pre {
  background: color-mix(in srgb, var(--el-color-danger) 10%, var(--ppx-bg-base));
}
.operation.insert .right pre,
.operation.replace .right pre {
  background: color-mix(in srgb, var(--el-color-success) 10%, var(--ppx-bg-base));
}
.unified {
  margin-top: 16px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.unified summary {
  cursor: pointer;
  margin-bottom: 10px;
}
@media (max-width: 850px) {
  .inputs,
  .operation {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
