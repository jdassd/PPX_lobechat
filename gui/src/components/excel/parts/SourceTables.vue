<script setup>
import { computed } from 'vue'
import { fileIdentity } from '@/utils/workspace'
import { sourceField, tableIdentity } from '../columnRules'

const props = defineProps({
  tables: { type: Array, required: true },
  fields: { type: Array, required: true },
  union: { type: Boolean, default: false },
  defaultHeader: { type: Number, default: 1 },
  loadColumns: { type: Function, required: true },
  addSheets: { type: Function, default: null }
})
const emit = defineEmits(['remove', 'move'])
const selectedSheets = computed(() => new Set(props.tables.map(tableIdentity)))
const selected = (row, name) => selectedSheets.value.has(fileIdentity(row.path) + '\n' + name)
const statuses = computed(() =>
  props.tables.map((item) => {
    const source = new Set(item.columns)
    const mapped = new Set(props.fields.map((field) => sourceField(item, field, props.union)))
    return {
      remaining: (item.visibleSheets || []).filter((name) => !selected(item, name)),
      missing: props.fields.filter((field) => !source.has(sourceField(item, field, props.union))),
      extra: item.columns.filter((field) => !mapped.has(field))
    }
  })
)
const setMapping = (item, field, source) => {
  item.fieldMapping = { ...item.fieldMapping, [field]: source }
}
const setHeader = (item, value) => {
  item.headerRow = value || null
  props.loadColumns(item)
}
</script>

<template>
  <el-table :data="tables" :row-key="tableIdentity" size="small" border>
    <el-table-column type="expand">
      <template #default="{ row, $index }">
        <div class="details">
          <div class="field-row">
            <span>本表表头行</span>
            <el-input-number :model-value="row.headerRow || defaultHeader" :min="1" :max="1048576" :precision="0" size="small" @change="setHeader(row, $event)" />
            <el-button v-if="row.headerRow" text size="small" @click="setHeader(row, null)">跟随公共设置</el-button>
            <el-button size="small" :loading="row.reading" @click="loadColumns(row)">重新读取</el-button>
          </div>
          <p v-if="row.error" class="warning">{{ row.error }}</p>
          <p v-if="statuses[$index].missing.length" :class="{ warning: !union }">{{ union ? '以下列将补空' : '请指定以下字段的来源' }} · {{ statuses[$index].missing.join('、') }}</p>
          <p v-if="statuses[$index].extra.length">不参与合并的列 · {{ statuses[$index].extra.join('、') }}</p>
          <template v-if="!union && row.columns.length && fields.length">
            <p>左侧为输出字段，右侧为本表的来源字段。</p>
            <el-scrollbar max-height="280px">
              <div v-for="column in fields" :key="column" class="pair">
                <span :class="{ warning: statuses[$index].missing.includes(column) }">{{ column }}</span>
                <el-select :model-value="row.columns.includes(sourceField(row, column)) ? sourceField(row, column) : ''" filterable :aria-label="column + ' 的来源字段'" placeholder="请选择来源字段" @update:model-value="setMapping(row, column, $event)">
                  <el-option v-for="source in row.columns" :key="source" :value="source" :label="source" />
                </el-select>
              </div>
            </el-scrollbar>
          </template>
        </div>
      </template>
    </el-table-column>
    <el-table-column type="index" width="44" label="#" />
    <el-table-column label="文件（展开查看字段）" min-width="162" show-overflow-tooltip>
      <template #default="{ row, $index }">
        <span :title="row.path">{{ row.filename || row.path }}</span>
        <div v-if="row.reading">正在读取表头</div>
        <div v-else-if="row.error" class="warning">{{ row.error }}</div>
        <div v-else>
          第 {{ row.headerRow || defaultHeader }} 行 · {{ row.columns.length }} 列
          <span v-if="statuses[$index].missing.length" :class="{ warning: !union }"> · {{ union ? '补空' : '待对应' }} {{ statuses[$index].missing.length }} 列</span>
          <span v-if="statuses[$index].extra.length" class="warning"> · 忽略 {{ statuses[$index].extra.length }} 列</span>
        </div>
      </template>
    </el-table-column>
    <el-table-column label="工作表" min-width="148">
      <template #default="{ row, $index }">
        <el-select v-if="row.sheets?.length" v-model="row.sheet" filterable :aria-label="row.filename + ' 工作表'" @change="loadColumns(row)">
          <el-option v-for="name in row.sheets" :key="name" :value="name" :label="row.visibleSheets && !row.visibleSheets.includes(name) ? name + '（隐藏）' : name" :disabled="name !== row.sheet && selected(row, name)" />
        </el-select>
        <el-input v-else v-model="row.sheet" placeholder="默认工作表" @change="loadColumns(row)" />
        <el-button v-if="addSheets && !row.reading && statuses[$index].remaining.length === 1" link type="primary" size="small" @click="addSheets(row, statuses[$index].remaining)">追加 {{ statuses[$index].remaining[0] }}</el-button>
        <el-dropdown v-else-if="addSheets && !row.reading && statuses[$index].remaining.length" trigger="click" @command="(item) => addSheets(row, item.names)">
          <el-button link type="primary" size="small">追加同一文件的表 ▾</el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item :command="{ names: statuses[$index].remaining }">追加其余 {{ statuses[$index].remaining.length }} 张可见表</el-dropdown-item>
              <el-dropdown-item v-for="(name, index) in statuses[$index].remaining" :key="name" :command="{ names: [name] }" :divided="index === 0">{{ name }}</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </template>
    </el-table-column>
    <el-table-column label="顺序" width="108" fixed="right">
      <template #default="{ row, $index }">
        <el-button link :disabled="!$index" :aria-label="'上移 ' + row.filename" @click="emit('move', $index, -1)">↑</el-button>
        <el-button link :disabled="$index === tables.length - 1" :aria-label="'下移 ' + row.filename" @click="emit('move', $index, 1)">↓</el-button>
        <el-button link type="danger" @click="emit('remove', $index)">移除</el-button>
      </template>
    </el-table-column>
  </el-table>
</template>

<style scoped>
.details {
  padding: 12px;
  overflow-wrap: anywhere;
}
.details p {
  margin: 8px 0;
}
.warning {
  color: var(--el-color-warning-dark-2);
}
.pair {
  display: grid;
  grid-template-columns: minmax(110px, 1fr) minmax(150px, 2fr);
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}
</style>
