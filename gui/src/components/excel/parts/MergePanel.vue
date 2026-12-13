<template>
  <section class="panel">
    <header>
      <h4>合并为单个 Excel</h4>
      <p>按文件顺序追加数据，展开分表可指定表头行。合并后先去重再排序，未指定排序时保留原顺序。</p>
    </header>
    <el-radio-group v-model="merge.schemaMode" aria-label="合并列的方式">
      <el-radio-button value="first">按首表字段</el-radio-button>
      <el-radio-button value="union">保留全部列</el-radio-button>
    </el-radio-group>
    <p class="hint">{{ merge.schemaMode === 'first' ? '输出第一份分表的列，可手动关联异名字段。未关联的额外列会被忽略。' : '按列名和首次出现的顺序合并。不同名的列单独保留，缺少的单元格补空，不应用手工映射。' }}</p>
    <div class="subpanel">
      <div class="subpanel-head">
        <div>
          <h5>分表列表</h5>
          <p>支持多份文件，也可在工作表下方追加同一工作簿中的其他可见表。</p>
        </div>
        <div class="field-row">
          <el-button size="small" @click="selectExcel('mergeTables', true)">选择文件</el-button>
          <el-button size="small" text type="danger" :disabled="!merge.tables.length" @click="clearList('mergeTables')"> 清空 </el-button>
        </div>
      </div>
      <SourceTables v-if="merge.tables.length" :tables="merge.tables" :fields="schemaFields" :load-columns="loadTableColumns" :default-header="defaultHeader" :union="merge.schemaMode === 'union'" :add-sheets="addSheets" @remove="removeFile('mergeTables', $event)" @move="(index, delta) => moveFile('mergeTables', index, delta)" />
      <el-empty v-else description="尚未添加分表" />
    </div>
    <el-form :model="merge" label-width="120px" class="merge-form">
      <DeduplicateOptions :rules="merge" :fields="schemaFields" />
      <SortOptions :rules="merge" :fields="schemaFields" />
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="merge.outputDir" readonly placeholder="留空自动创建" />
          <el-button @click="selectDir('merge')">选择目录</el-button>
        </div>
      </el-form-item>
      <el-form-item label="输出文件名">
        <el-input v-model="merge.outputName" placeholder="例如：汇总主表.xlsx" />
      </el-form-item>
    </el-form>
    <el-alert v-if="issue" :title="issue" type="warning" :closable="false" />
    <div class="actions">
      <el-button :disabled="!merge.tables.length || !!issue" :loading="loading" @click="runMergeTables(true)">预览合并</el-button>
      <el-button type="primary" :disabled="!merge.tables.length || !!issue" :loading="loading" @click="runMergeTables(false)">开始合并</el-button>
    </div>
    <div v-if="merge.resultSummary" class="result-block">
      <strong>{{ merge.resultSummary.dryRun ? '合并预览' : '合并完成' }} · {{ merge.resultSummary.schema.length }} 列</strong>
      <p>输入 {{ merge.resultSummary.sourceRows }} 行，去重 {{ merge.resultSummary.removedDuplicates }} 行，保留 {{ merge.resultSummary.rows }} 行。</p>
      <p v-if="merge.resultSummary.sortBy">排序顺序为 {{ sortSummary(merge.resultSummary) }}。</p>
      <template v-if="merge.resultSummary.dryRun">
        <p class="hint">按所有分表统计，仅展示前 30 行。导出时会重新读取源文件。</p>
        <el-table :data="merge.resultSummary.sample" size="small" max-height="280">
          <el-table-column v-for="field in merge.resultSummary.schema" :key="field" :label="field" min-width="120" show-overflow-tooltip>
            <template #default="{ row }">{{ row[field] }}</template>
          </el-table-column>
        </el-table>
      </template>
    </div>
    <div v-if="merge.result" class="result-block">
      <p class="result-title">输出结果</p>
      <ResultActions :assets="merge.resultAssets" />
      <el-button class="output-path" type="primary" text @click="openPath(merge.result)">
        {{ merge.result }}
      </el-button>
    </div>
  </section>
</template>

<script setup>
import { sortSummary } from '../columnRules'
import DeduplicateOptions from './DeduplicateOptions.vue'
import SortOptions from './SortOptions.vue'
import SourceTables from './SourceTables.vue'
import ResultActions from '../../shared/ResultActions.vue'

defineProps({
  issue: { type: String, default: '' },
  schemaFields: { type: Array, required: true },
  defaultHeader: { type: Number, default: 1 },
  moveFile: { type: Function, required: true },
  loadTableColumns: { type: Function, required: true },
  addSheets: { type: Function, required: true },
  // state.merge 切片（reactive 引用，v-model 直接修改保持响应式）
  merge: {
    type: Object,
    required: true
  },
  // 共享 loading 标志（state.loading）
  loading: {
    type: Boolean,
    default: false
  },
  // 壳提供的共享处理函数
  selectExcel: {
    type: Function,
    required: true
  },
  selectDir: {
    type: Function,
    required: true
  },
  removeFile: {
    type: Function,
    required: true
  },
  clearList: {
    type: Function,
    required: true
  },
  openPath: {
    type: Function,
    required: true
  },
  runMergeTables: {
    type: Function,
    required: true
  }
})
</script>

<style scoped>
.hint {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
.result-block {
  margin-top: 16px;
}

.result-title {
  margin: 0 0 10px;
  font-weight: 600;
  color: var(--ppx-text-secondary);
}

.output-path {
  justify-content: flex-start;
  max-width: 100%;
  height: auto;
  min-height: 32px;
  padding: 8px 10px;
  text-align: left;
  white-space: normal;
}
.output-path :deep(span) {
  min-width: 0;
  overflow-wrap: anywhere;
  white-space: normal;
  line-height: 1.6;
}

.subpanel {
  margin-top: 18px;
  border: 1px dashed var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  padding: 12px;
  background: var(--ppx-glass-bg);
}

.subpanel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 10px;
}

.subpanel-head h5 {
  margin: 0;
  font-size: 15px;
  color: var(--ppx-text-primary);
}

.subpanel-head p {
  margin: 6px 0 0;
  color: var(--ppx-text-muted);
  font-size: 12px;
}

.actions {
  margin-top: 16px;
}

.merge-form {
  margin-top: 18px;
}
</style>
