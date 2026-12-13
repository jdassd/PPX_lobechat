<script setup>
import { computed } from 'vue'

import { useTextOperation } from '@/utils/textTransforms'
import { useDraft } from '@/utils/workspace'
import TextWorkspace from './TextWorkspace.vue'

const state = useDraft('text/parts/DedupPanel/state', {
  content: '',
  operation: 'deduplicate',
  sortMethod: 'alpha',
  descending: false,
  caseSensitive: true,
  trimWhitespace: true,
  keepEmpty: false,
  keepDuplicates: false,
  frequencyLimit: 100
})
const actions = { deduplicate: '按行去重', sort: '排序', frequency: '统计行频次' }
const { execute, loading, result, error } = useTextOperation('text_deduplicate_sort', () => ({
  content: state.content,
  operation: state.operation,
  sortMethod: state.sortMethod,
  descending: state.descending,
  caseSensitive: state.caseSensitive,
  trimWhitespace: state.trimWhitespace,
  keepEmpty: state.keepEmpty,
  keepDuplicates: state.keepDuplicates,
  frequencyLimit: state.frequencyLimit
}))
const stats = computed(() => result.value?.stats)
const output = computed(() => {
  if (!result.value) return null
  if (state.operation !== 'frequency') return result.value.result
  return result.value.frequency.map((item) => item.count + '\t' + item.value).join('\n')
})
</script>

<template>
  <section class="panel">
    <header>
      <h4>整理多行文本</h4>
      <p>每行一个条目。按行去重保留首次出现的内容，排序时可以保留重复行。</p>
    </header>
    <el-form :model="state" label-width="88px">
      <el-form-item label="操作">
        <el-radio-group v-model="state.operation">
          <el-radio-button v-for="(label, key) in actions" :key="key" :value="key">{{ label }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="state.operation === 'sort'" label="排序规则">
        <div class="field-row">
          <el-select v-model="state.sortMethod" style="width: 206px">
            <el-option label="字典序" value="alpha" />
            <el-option label="自然顺序 · 1、2、10" value="natural" />
            <el-option label="按长度" value="length" />
          </el-select>
          <el-checkbox v-model="state.descending">降序</el-checkbox>
          <el-checkbox v-model="state.keepDuplicates">保留重复行</el-checkbox>
        </div>
      </el-form-item>
      <el-form-item v-else-if="state.operation === 'frequency'" label="输出项数">
        <div class="field-row">
          <el-input-number v-model="state.frequencyLimit" :min="0" :precision="0" :step="10" />
          <span>按频次从高到低，0 表示全部</span>
        </div>
      </el-form-item>
      <el-form-item label="处理选项">
        <el-checkbox v-model="state.caseSensitive">区分大小写</el-checkbox>
        <el-checkbox v-model="state.trimWhitespace">去除首尾空白</el-checkbox>
        <el-checkbox v-model="state.keepEmpty">保留空行</el-checkbox>
      </el-form-item>
    </el-form>
    <TextWorkspace v-model="state.content" placeholder="每行一个条目" :action="actions[state.operation]" :disabled="!state.content" :loading="loading" :error="error" :output="output" :output-title="state.operation === 'frequency' ? '次数和内容 · 制表符分隔' : '处理结果'" :no-reuse="state.operation === 'frequency'" @run="execute" />
    <div v-if="stats" class="summary" role="status">
      <span>输入 {{ stats.originalCount }} 行</span>
      <span>跳过空行 {{ stats.skippedEmpty }}</span>
      <span>不同内容 {{ stats.uniqueCount }} 项</span>
      <span>重复 {{ stats.duplicateCount }} 行</span>
      <strong>输出 {{ stats.outputCount }} 项</strong>
      <span v-if="result.truncated">当前仅列出前 {{ stats.outputCount }} 项，将输出项数设为 0 可查看全部。</span>
    </div>
  </section>
</template>

<style scoped>
.summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: 16px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--ppx-text-secondary);
}
.summary strong {
  color: var(--ppx-text-primary);
}
</style>
