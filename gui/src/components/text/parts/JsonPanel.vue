<script setup>
import { computed } from 'vue'

import { useTextOperation } from '@/utils/textTransforms'
import { useDraft } from '@/utils/workspace'
import TextWorkspace from './TextWorkspace.vue'

const state = useDraft('text/parts/JsonPanel/state', {
  operation: 'format',
  input: '',
  path: '',
  indent: 2,
  sortKeys: false
})
const actions = { format: '美化', compress: '压缩', validate: '校验', query: '查询' }
const { execute, loading, result, error } = useTextOperation('text_format_json', () => ({
  operation: state.operation,
  content: state.input,
  path: state.path,
  indent: state.indent,
  sortKeys: state.sortKeys
}))

const output = computed(() => {
  if (!result.value) return null
  if (state.operation === 'validate') return 'JSON 格式校验通过'
  return result.value.displayValue ?? result.value.result
})
const title = computed(() => {
  if (!result.value) return '处理结果'
  const { kind, count } = result.value
  return (kind || '处理结果') + (Number.isInteger(count) ? ' · ' + count + ' 项' : '')
})
</script>

<template>
  <section class="panel">
    <header>
      <h4>JSON 格式化、校验与查询</h4>
      <p>美化和压缩保留数值原文。遇到重复键会停止处理，避免后一个值覆盖前一个。</p>
    </header>
    <el-form :model="state" label-width="88px">
      <el-form-item label="操作">
        <el-radio-group v-model="state.operation">
          <el-radio-button v-for="(label, key) in actions" :key="key" :value="key">{{ label }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="state.operation === 'query'" label="查询路径">
        <el-input v-model="state.path" placeholder="$.items[0].name" clearable @keydown.enter.prevent="execute" />
        <small>留空返回根节点。用 $.items[*].name 提取多项，用 $["a.b"] 读取含点的键。数组下标从 0 开始，可用 [-1] 取末项。</small>
      </el-form-item>
      <el-form-item v-else-if="state.operation !== 'validate'" label="格式">
        <div class="field-row">
          <el-select v-if="state.operation === 'format'" v-model="state.indent" style="width: 170px" aria-label="缩进空格数">
            <el-option v-for="width in 9" :key="width" :value="width - 1" :label="width === 1 ? '仅换行' : '缩进 ' + (width - 1) + ' 个空格'" />
          </el-select>
          <el-checkbox v-model="state.sortKeys">按键名排序</el-checkbox>
        </div>
      </el-form-item>
    </el-form>
    <TextWorkspace v-model="state.input" placeholder="粘贴标准 JSON" :action="actions[state.operation]" :loading="loading" :error="error" :output="output" :output-title="title" :no-reuse="state.operation === 'validate'" @run="execute" />
  </section>
</template>

<style scoped>
small {
  color: var(--ppx-text-muted);
  margin-top: 6px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
</style>
