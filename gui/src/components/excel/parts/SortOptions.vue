<script setup>
import { computed } from 'vue'
import { defaultSort, sortLevels } from '../columnRules'

const props = defineProps({
  rules: { type: Object, required: true },
  fields: { type: Array, required: true }
})
const levels = computed(() => sortLevels(props.rules))
const used = computed(() => new Set(levels.value.map(({ field }) => field)))
const nextField = computed(() => props.fields.find((field) => !used.value.has(field)))

const update = (rows) => {
  const [first, ...rest] = rows
  Object.assign(props.rules, first ? { sortBy: first.field, sortOrder: first.order, sortLevels: rest } : defaultSort())
}
const change = (index, patch) => {
  const rows = [...levels.value]
  rows[index] = { ...rows[index], ...patch }
  update(rows)
}
const remove = (index) => update(levels.value.filter((_, position) => position !== index))
const move = (index, delta) => {
  const rows = [...levels.value]
  rows.splice(index + delta, 0, rows.splice(index, 1)[0])
  update(rows)
}
const append = () => {
  if (nextField.value) update([...levels.value, { field: nextField.value, order: 'asc' }])
}
</script>

<template>
  <el-form-item v-for="(level, index) in levels" :key="index" :label="index ? '第 ' + (index + 1) + ' 关键字' : '排序字段'">
    <div class="level">
      <el-select :model-value="level.field" :aria-label="'第 ' + (index + 1) + ' 级排序字段'" placeholder="不排序" :disabled="!fields.length" filterable @change="change(index, { field: $event })">
        <el-option v-for="field in fields" :key="field" :value="field" :label="field" :disabled="level.field !== field && used.has(field)" />
      </el-select>
      <el-radio-group :model-value="level.order" :aria-label="'第 ' + (index + 1) + ' 级排序方向'" size="small" :disabled="!level.field" @change="change(index, { order: $event })">
        <el-radio-button value="asc">升序</el-radio-button>
        <el-radio-button value="desc">降序</el-radio-button>
      </el-radio-group>
      <div v-if="level.field || levels.length > 1" class="buttons">
        <template v-if="levels.length > 1">
          <el-button link :disabled="!index" :aria-label="'上移排序字段 ' + level.field" @click="move(index, -1)">↑</el-button>
          <el-button link :disabled="index + 1 === levels.length" :aria-label="'下移排序字段 ' + level.field" @click="move(index, 1)">↓</el-button>
        </template>
        <el-button link :aria-label="'移除排序字段 ' + level.field" @click="remove(index)">移除</el-button>
      </div>
    </div>
  </el-form-item>
  <el-form-item v-if="rules.sortBy || rules.sortLevels.length">
    <div class="buttons">
      <el-button size="small" :disabled="!rules.sortBy || !nextField || levels.length >= 64" @click="append">添加排序级别</el-button>
      <el-button v-if="levels.length > 1" size="small" text @click="update([])">清除排序</el-button>
      <span class="hint">前一列相同时再比较下一列。空值始终排在末尾。</span>
    </div>
  </el-form-item>
</template>

<style scoped>
.level,
.buttons {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
}
.level {
  width: 100%;
}
.level .el-select {
  flex: 1 1 180px;
  max-width: 300px;
  min-width: 0;
}
.buttons .el-button {
  margin-left: 0;
}
.hint {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
</style>
