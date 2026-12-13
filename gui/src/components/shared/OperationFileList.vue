<script setup>
import { computed } from 'vue'
import { useOrderedRows } from '@/composables/useOrderedRows'
import { ArrowDown, ArrowUp, Close } from '@element-plus/icons-vue'

const props = defineProps({
  modelValue: { type: Array, required: true },
  pageRanges: Boolean,
  conversion: Boolean,
  disabled: Boolean
})
const emit = defineEmits(['update:modelValue'])
const { page, pageSize, entries, replace, move, append } = useOrderedRows(props, emit)
const rows = computed(() =>
  entries.value.map(({ item, index }) => ({
    index,
    path: typeof item === 'string' ? item : item?.path || '',
    pageSpec: item?.pageSpec || '',
    allPages: props.conversion && item?.pageSpec === ''
  }))
)
function edit(index, key, value) {
  const original = props.modelValue[index]
  if (typeof original === 'string' && key === 'path') replace(index, value)
  else {
    const next = { ...(typeof original === 'string' ? { path: original } : original) }
    if (props.conversion && key === 'allPages') {
      if (value) next.pageSpec = ''
      else delete next.pageSpec
    } else if (props.conversion && key === 'pageSpec' && !value.trim()) delete next.pageSpec
    else next[key] = value
    if (key === 'path') delete next.sourceSignature
    replace(index, next)
  }
}
const appendPath = () => append('')
</script>

<template>
  <div class="operation-files">
    <small v-if="conversion">PDF 输入和 Office 转 PDF 留空沿用统一页码，勾选“全部页”可单独导出全文。同一文件的不同页码请分批转换。其他格式无需设页。</small>
    <small v-else-if="pageRanges">按下列顺序合并。留空采用全部页面，同一文件可多次添加。</small>
    <div v-for="row in rows" :key="row.index" class="entry">
      <span>{{ row.index + 1 }}</span>
      <el-input :model-value="row.path" :disabled="disabled" :aria-label="'第 ' + (row.index + 1) + ' 项路径'" placeholder="文件路径或变量" @update:model-value="edit(row.index, 'path', $event)" />
      <el-input v-if="pageRanges" class="pages" :model-value="row.pageSpec" :disabled="disabled || row.allPages" :aria-label="'第 ' + (row.index + 1) + ' 项页码'" :placeholder="row.allPages ? '全部页' : conversion ? '统一页码或 1-3,5' : '全部页或 1-3,5'" @update:model-value="edit(row.index, 'pageSpec', $event)" />
      <el-checkbox v-if="conversion && pageRanges" :model-value="row.allPages" :disabled="disabled" :aria-label="'第 ' + (row.index + 1) + ' 项导出全部页'" @change="edit(row.index, 'allPages', $event)">全部页</el-checkbox>
      <div class="buttons">
        <el-button :icon="ArrowUp" title="上移" aria-label="上移" size="small" text :disabled="disabled || row.index === 0" @click="move(row.index, -1)" />
        <el-button :icon="ArrowDown" title="下移" aria-label="下移" size="small" text :disabled="disabled || row.index === modelValue.length - 1" @click="move(row.index, 1)" />
        <el-button :icon="Close" title="移除" aria-label="移除" size="small" text :disabled="disabled" @click="move(row.index, 0)" />
      </div>
    </div>
    <div class="footer">
      <el-button size="small" :disabled="disabled" @click="appendPath">手动添加路径</el-button>
      <el-pagination v-if="modelValue.length > pageSize" v-model:current-page="page" small :page-size="pageSize" :total="modelValue.length" layout="prev, pager, next, total" />
    </div>
  </div>
</template>

<style scoped>
.operation-files {
  display: grid;
  width: 100%;
  min-width: 0;
  gap: 6px;
  container-type: inline-size;
}
.operation-files small {
  color: var(--ppx-text-muted);
  line-height: 1.6;
}
.entry,
.buttons,
.footer {
  display: flex;
  align-items: center;
  gap: 4px;
}
.entry > span {
  min-width: 2em;
  color: var(--ppx-text-muted);
  font-variant-numeric: tabular-nums;
}
.entry .el-input {
  flex: 1;
  min-width: 0;
}
.entry .pages {
  flex: 0 1 145px;
}
.buttons .el-button {
  margin: 0;
  padding: 5px;
}
.footer {
  justify-content: space-between;
  flex-wrap: wrap;
}
@container (max-width:550px) {
  .entry {
    flex-wrap: wrap;
  }
  .entry .el-input:first-of-type,
  .entry .el-input:nth-child(2) {
    flex: 1 0 80%;
  }
  .entry .pages {
    flex: 1 1 132px;
    margin-left: 2em;
  }
  .buttons {
    margin-left: auto;
  }
}
</style>
