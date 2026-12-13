<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw } from '@/utils/pyapi'
import ResultActions from '../../shared/ResultActions.vue'

const props = defineProps({ result: { type: Object, required: true } })
const summary = computed(() => props.result.summary)
const active = ref(summary.value.unresolvedRows ? 'unresolved' : summary.value.diffCells ? 'diffs' : summary.value.missingRows ? 'missing' : summary.value.addedRows ? 'added' : 'diffs')
const singles = [
  { key: 'missing', label: '仅在主表' },
  { key: 'added', label: '仅在对照表' }
]
const visibleValue = (value) => {
  if (value === '') return '（空）'
  return String(value).replace(/^\s+|\s+$/gu, (spaces) => spaces.replace(/ /g, '·').replace(/\t/g, '⇥').replace(/\n/g, '↵'))
}
const open = async (path) => {
  try {
    await callApiRaw('system_pyOpenFile', path)
  } catch (cause) {
    ElMessage.error(cause.message || '无法打开报告，请检查路径')
  }
}
</script>

<template>
  <section class="compare-result" aria-live="polite">
    <div class="heading">
      <strong>{{ result.dryRun ? '核对预览' : '核对报告' }}</strong>
      <span class="note">主表 {{ summary.baseInputRows }} 行 · 对照表 {{ summary.compareInputRows }} 行 · {{ summary.compareColumns.length }} 个比对字段</span>
    </div>
    <div class="stats">
      <div>
        <span>{{ summary.compareColumns.length ? '所选字段一致' : '主键匹配' }}</span>
        <strong>{{ summary.unchangedRows }} 行</strong>
      </div>
      <div>
        <span>存在差异</span>
        <strong>{{ summary.modifiedRows }} 行 · {{ summary.diffCells }} 处</strong>
      </div>
      <div>
        <span>仅在主表</span>
        <strong>{{ summary.missingRows }} 行</strong>
      </div>
      <div>
        <span>仅在对照表</span>
        <strong>{{ summary.addedRows }} 行</strong>
      </div>
      <div>
        <span>待核对</span>
        <strong :class="{ warning: summary.unresolvedRows }">{{ summary.unresolvedRows }} 行</strong>
      </div>
    </div>
    <el-alert v-if="summary.unresolvedRows" type="warning" :closable="false" :title="'主表 ' + summary.unresolvedBaseRows + ' 行、对照表 ' + summary.unresolvedCompareRows + ' 行无法唯一匹配。请检查空值、错误值和重复主键。这些行未计入其他结果。'" />
    <p v-if="result.dryRun" class="note">已核对两张完整工作表，未写入文件。导出时会重新读取两份文件。</p>
    <div v-else class="report">
      <span>{{ result.output }}</span>
      <el-button size="small" type="primary" plain @click="open(result.output)">打开核对报告</el-button>
      <el-button size="small" @click="open(result.outputDir)">打开目录</el-button>
      <ResultActions :assets="result.outputAssets || []" />
    </div>
    <p class="note">下方最多展示 100 处差异、100 行待核对数据，单侧记录各展示前 30 行、100 列。长值截取前 512 字，完整数据请查看报告。</p>
    <el-tabs v-model="active">
      <el-tab-pane :label="'差异明细（' + summary.diffCells + '）'" name="diffs">
        <template v-if="result.diffs.length">
          <p class="note">首尾空格以 · 标记，⇥ 表示制表符，↵ 表示换行。</p>
          <el-table :data="result.diffs" size="small" max-height="320">
            <el-table-column prop="key" label="主键值" min-width="120" show-overflow-tooltip />
            <el-table-column label="比对字段" min-width="130" show-overflow-tooltip>
              <template #default="{ row }">{{ row.column }}{{ row.compareColumn !== row.column ? ' → ' + row.compareColumn : '' }}</template>
            </el-table-column>
            <el-table-column label="主表值" min-width="160" show-overflow-tooltip>
              <template #default="{ row }"
                ><small>第 {{ row.baseRow }} 行 {{ row.baseType }}</small> {{ visibleValue(row.baseValue) }}</template
              >
            </el-table-column>
            <el-table-column label="对照表值" min-width="160" show-overflow-tooltip>
              <template #default="{ row }"
                ><small>第 {{ row.compareRow }} 行 {{ row.compareType }}</small> {{ visibleValue(row.compareValue) }}</template
              >
            </el-table-column>
          </el-table>
        </template>
        <el-empty v-else :image-size="42" :description="summary.compareColumns.length ? '已匹配的行未发现字段差异' : '仅检查主键是否存在，未比对其他字段'" />
      </el-tab-pane>
      <el-tab-pane v-for="side in singles" :key="side.key" :label="side.label + '（' + summary[side.key + 'Rows'] + '）'" :name="side.key">
        <el-table v-if="result[side.key + 'Sample'].length" :data="result[side.key + 'Sample']" size="small" max-height="320">
          <el-table-column label="原行号" width="86" fixed>
            <template #default="{ $index }">{{ result[side.key + 'RowsSample'][$index] }}</template>
          </el-table-column>
          <el-table-column v-for="name in Object.keys(result[side.key + 'Sample'][0])" :key="name" :label="name" min-width="125" show-overflow-tooltip>
            <template #default="{ row }">{{ row[name] }}</template>
          </el-table-column>
        </el-table>
        <el-empty v-else :image-size="42" description="没有仅此表存在的有效主键" />
      </el-tab-pane>
      <el-tab-pane :label="'待核对（' + summary.unresolvedRows + '）'" name="unresolved">
        <el-table v-if="result.unresolvedSample.length" :data="result.unresolvedSample" size="small" max-height="320">
          <el-table-column prop="side" label="来源" width="86" />
          <el-table-column prop="row" label="原行号" width="86" />
          <el-table-column prop="key" label="主键值" min-width="130" show-overflow-tooltip />
          <el-table-column prop="reason" label="原因" min-width="160" />
          <el-table-column label="主表 / 对照表同键行数" min-width="155">
            <template #default="{ row }">{{ row.baseCount }} / {{ row.compareCount }}</template>
          </el-table-column>
        </el-table>
        <el-empty v-else :image-size="42" description="未发现不完整、出错或重复的主键" />
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.compare-result {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--ppx-glass-border);
}
.heading,
.report {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.report {
  margin-top: 12px;
}
.report span {
  font-size: 13px;
  overflow-wrap: anywhere;
}
.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
  gap: 10px;
  margin: 12px 0;
  padding: 12px;
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-base);
}
.stats span,
.note,
small {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
.stats strong {
  font-size: 15px;
  display: block;
  margin-top: 4px;
}
.warning {
  color: var(--el-color-warning-dark-2);
}
</style>
