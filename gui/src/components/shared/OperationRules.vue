<script setup>
import { computed } from 'vue'
import { ArrowDown, ArrowUp, Close } from '@element-plus/icons-vue'
import { useOrderedRows } from '@/composables/useOrderedRows'

const props = defineProps({
  modelValue: { type: Array, required: true },
  editor: { type: String, required: true },
  disabled: Boolean
})
const emit = defineEmits(['update:modelValue'])
const { page, pageSize, entries, replace, move, append } = useOrderedRows(props, emit, 6)
const sorting = computed(() => props.editor === 'sortLevels')
const text = computed(() => props.editor === 'textRules')
const extraFlags = { enabled: '启用', caseSensitive: '区分大小写', wholeWord: '全字匹配', regex: '正则', multiline: '多行' }
const newRow = () => append(sorting.value ? { field: '', order: 'asc' } : { search: '', replace: '' })
function edit(index, key, value) {
  const row = { ...props.modelValue[index], [key]: value }
  if (key === 'search') delete row.pattern
  if (key === 'replace') delete row.value
  replace(index, row)
}
</script>

<template>
  <div class="operation-rules">
    <small v-if="sorting">先按主字段排序，再按以下顺序处理相同值。</small>
    <small v-else>按顺序执行，替换内容留空会删除匹配的文字。</small>
    <div v-for="{ item, index } in entries" :key="index" class="rule-row">
      <div class="row-main">
        <span>{{ index + (sorting ? 2 : 1) }}</span>
        <template v-if="sorting">
          <el-input :model-value="item.field" placeholder="字段名称" :aria-label="'第 ' + (index + 2) + ' 级排序字段'" @update:model-value="edit(index, 'field', $event)" />
          <el-select :model-value="item.order || 'asc'" :aria-label="'第 ' + (index + 2) + ' 级排序方向'" @update:model-value="edit(index, 'order', $event)"> <el-option label="升序" value="asc" /><el-option label="降序" value="desc" /> </el-select>
        </template>
        <template v-else>
          <el-input :model-value="item.search ?? item.pattern ?? ''" type="textarea" :autosize="{ minRows: 1, maxRows: 5 }" placeholder="查找内容" :aria-label="'第 ' + (index + 1) + ' 条查找内容'" @update:model-value="edit(index, 'search', $event)" />
          <el-input :model-value="item.replace ?? item.value ?? ''" type="textarea" :autosize="{ minRows: 1, maxRows: 5 }" placeholder="替换为" :aria-label="'第 ' + (index + 1) + ' 条替换内容'" @update:model-value="edit(index, 'replace', $event)" />
        </template>
        <div class="buttons">
          <el-button :icon="ArrowUp" title="上移" aria-label="上移" size="small" text :disabled="disabled || index === 0" @click="move(index, -1)" />
          <el-button :icon="ArrowDown" title="下移" aria-label="下移" size="small" text :disabled="disabled || index === modelValue.length - 1" @click="move(index, 1)" />
          <el-button :icon="Close" title="移除" aria-label="移除" size="small" text :disabled="disabled" @click="move(index, 0)" />
        </div>
      </div>
      <div v-if="text" class="options">
        <template v-for="(label, key) in extraFlags" :key="key">
          <el-checkbox v-if="key !== 'multiline' || item.regex" :model-value="item[key] ?? ['enabled', 'caseSensitive'].includes(key)" @update:model-value="edit(index, key, $event)">{{ label }}</el-checkbox>
        </template>
        <label>次数上限 <el-input-number :model-value="Number(item.limit || 0)" size="small" :min="0" :precision="0" controls-position="right" aria-label="次数上限，0 表示不限" @update:model-value="edit(index, 'limit', $event ?? 0)" /></label>
      </div>
    </div>
    <div class="bottom">
      <el-button size="small" :disabled="disabled" @click="newRow">{{ sorting ? '添加排序级别' : '添加替换规则' }}</el-button>
      <el-pagination v-if="modelValue.length > pageSize" v-model:current-page="page" small :page-size="pageSize" :total="modelValue.length" layout="prev, pager, next, total" />
    </div>
  </div>
</template>

<style scoped>
.operation-rules {
  width: 100%;
  display: grid;
  gap: 8px;
  min-width: 0;
}
small {
  color: var(--ppx-text-muted);
  line-height: 1.5;
}
.rule-row {
  padding: 8px;
  background: var(--ppx-bg-base);
  border-radius: var(--ppx-radius-md);
}
.row-main,
.options,
.buttons,
.bottom {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.row-main > .el-input,
.row-main > .el-textarea {
  flex: 1 1 132px;
  min-width: 0;
}
.row-main > .el-select {
  width: 100px;
}
.options {
  margin-top: 6px;
  gap: 2px 14px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.options .el-checkbox,
.buttons .el-button {
  margin: 0;
}
.options .el-input-number {
  width: 90px;
}
.buttons {
  margin-left: auto;
  gap: 2px;
}
.bottom {
  justify-content: space-between;
}
</style>
