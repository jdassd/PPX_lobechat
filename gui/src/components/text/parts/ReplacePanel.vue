<script setup>
import { computed } from 'vue'

import { useTextOperation } from '@/utils/textTransforms'
import { useDraft } from '@/utils/workspace'
import TextWorkspace from './TextWorkspace.vue'

let seed = 0
function newRule() {
  return { id: ++seed, enabled: true, search: '', replace: '', regex: false, caseSensitive: true, wholeWord: false, multiline: false, limit: 0 }
}
const state = useDraft('text/parts/ReplacePanel/state', { content: '', rules: [newRule()] })
for (const rule of state.rules) seed = Math.max(seed, Number(rule.id) || 0)

const enabled = computed(() => state.rules.filter((rule) => rule.enabled && rule.search?.length))
const { execute, loading, result, error } = useTextOperation('text_batch_replace', () => ({
  content: state.content,
  rules: state.rules
}))
const feedback = computed(() => new Map((result.value?.report || []).map((row) => [row.index, row])))

function remove(index) {
  state.rules.splice(index, 1)
  if (!state.rules.length) state.rules.push(newRule())
}
function move(index, direction) {
  const target = index + direction
  if (target < 0 || target >= state.rules.length) return
  const [rule] = state.rules.splice(index, 1)
  state.rules.splice(target, 0, rule)
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>按顺序批量替换</h4>
      <p>后一条规则处理前一条的结果。替换内容留空会删除命中项，次数设为 0 表示全部替换。</p>
    </header>
    <div class="rule-heading">
      <strong>有效规则 {{ enabled.length }} / {{ state.rules.length }}</strong>
      <el-button size="small" @click="state.rules.push(newRule())">添加规则</el-button>
    </div>
    <p v-if="enabled.some((rule) => rule.regex)" class="hint">正则采用 Python 语法，替换中可使用 \1 引用捕获组。选择多行锚点后，^ 和 $ 匹配每一行的开头和结尾。</p>
    <div class="rules">
      <section v-for="(rule, index) in state.rules" :key="rule.id" class="rule">
        <div class="rule-heading">
          <el-checkbox v-model="rule.enabled">规则 {{ index + 1 }}</el-checkbox>
          <el-tag v-if="feedback.has(index + 1)" :type="feedback.get(index + 1).count ? 'success' : 'info'" size="small"> 命中 {{ feedback.get(index + 1).count }} 次 </el-tag>
          <div class="reorder">
            <el-button text size="small" :disabled="index === 0" :aria-label="'上移规则 ' + (index + 1)" @click="move(index, -1)">上移</el-button>
            <el-button text size="small" :disabled="index === state.rules.length - 1" :aria-label="'下移规则 ' + (index + 1)" @click="move(index, 1)">下移</el-button>
            <el-button text size="small" type="danger" :aria-label="'删除规则 ' + (index + 1)" @click="remove(index)">移除</el-button>
          </div>
        </div>
        <div class="rule-inputs">
          <el-input v-model="rule.search" type="textarea" :autosize="{ minRows: 1, maxRows: 6 }" placeholder="查找，支持空格和换行" :aria-label="'查找内容 ' + (index + 1)" />
          <el-input v-model="rule.replace" type="textarea" :autosize="{ minRows: 1, maxRows: 6 }" placeholder="替换为，留空则删除" :aria-label="'替换内容 ' + (index + 1)" />
        </div>
        <div class="options">
          <el-checkbox v-model="rule.caseSensitive">区分大小写</el-checkbox>
          <el-checkbox v-model="rule.wholeWord">全词匹配</el-checkbox>
          <el-checkbox v-model="rule.regex">正则</el-checkbox>
          <el-checkbox v-if="rule.regex" v-model="rule.multiline">多行锚点</el-checkbox>
          <label>
            次数上限
            <el-input-number v-model="rule.limit" :min="0" :precision="0" size="small" style="width: 118px" />
          </label>
        </div>
        <div v-if="feedback.get(index + 1)?.line" class="sample">
          <span>首次命中第 {{ feedback.get(index + 1).line }} 行</span>
          <code>{{ feedback.get(index + 1).before || '空位置' }}</code>
          <span>→</span>
          <code>{{ feedback.get(index + 1).after || '空文本' }}</code>
        </div>
      </section>
    </div>
    <TextWorkspace v-model="state.content" action="预览替换" :disabled="!enabled.length" :loading="loading" :error="error" :output="result?.result ?? null" :output-title="result ? '已替换 ' + result.replaced + ' 次' : '替换结果'" @run="execute" />
  </section>
</template>

<style scoped>
.rule-heading,
.reorder,
.options,
.sample {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
}
.rule-heading,
.options {
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.rule-heading strong {
  margin-right: auto;
}
.reorder {
  margin-left: auto;
  gap: 2px;
}
.reorder .el-button + .el-button {
  margin-left: 0;
}
.rules {
  display: grid;
  gap: 10px;
  margin: 10px 0 18px;
}
.rule {
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  padding: 8px 12px;
  min-width: 0;
}
.rule-inputs {
  display: grid;
  gap: 8px;
  grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr));
  margin: 6px 0;
}
.options .el-checkbox,
.rule-heading .el-checkbox {
  margin-right: 0;
}
.options label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.sample,
.hint {
  font-size: 12px;
  color: var(--ppx-text-muted);
  line-height: 1.6;
}
.sample {
  padding: 8px 0 4px;
}
.sample code {
  color: var(--ppx-text-primary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
