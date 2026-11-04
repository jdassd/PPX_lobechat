<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw, callTaskApi, hasPyApi, selectInputFiles } from '@/utils/pyapi'
import { useDraft } from '@/utils/workspace'
import ResultActions from '../../shared/ResultActions.vue'

const emit = defineEmits(['log'])

const form = useDraft('excel/parts/ComparePanel/form', {
  filePath: '',
  sheetName: '',
  headerRow: 1,
  compareFilePath: '',
  compareSheetName: '',
  compareHeaderRow: 1,
  keyColumns: [],
  compareColumns: [],
  trimText: true,
  ignoreCase: false,
  outputDir: '',
  outputName: ''
})

const baseSheets = ref([])
const baseSchema = ref([])
const compareSheets = ref([])
const compareSchema = ref([])
const loading = ref(false)
const result = ref(null)
const activeResultTab = ref('diffs')

const sharedColumns = computed(() => {
  if (!baseSchema.value.length || !compareSchema.value.length) return baseSchema.value
  const compareSet = new Set(compareSchema.value)
  return baseSchema.value.filter((col) => compareSet.has(col))
})

const ensurePyReady = () => {
  if (!hasPyApi()) {
    ElMessage.warning('该功能需要在桌面客户端中运行')
    return false
  }
  return true
}

const loadPreview = async (side) => {
  if (!ensurePyReady()) return
  const isBase = side === 'base'
  const path = isBase ? form.filePath : form.compareFilePath
  if (!path) return
  try {
    const res = await callApiRaw('excel_preview', {
      filePath: path,
      sheetName: isBase ? form.sheetName || undefined : form.compareSheetName || undefined,
      headerRow: isBase ? form.headerRow : form.compareHeaderRow,
      limit: 5
    })
    if (res?.code === 0) {
      if (isBase) {
        baseSchema.value = res.schema || []
        baseSheets.value = res.sheets || []
        form.sheetName = res.sheet || form.sheetName
      } else {
        compareSchema.value = res.schema || []
        compareSheets.value = res.sheets || []
        form.compareSheetName = res.sheet || form.compareSheetName
      }
      if (sharedColumns.value.length && !form.keyColumns.length) {
        form.keyColumns = [sharedColumns.value[0]]
      }
    } else {
      ElMessage.error(res?.msg || '读取表头失败')
    }
  } catch (err) {
    ElMessage.error(err?.message || '读取表头失败')
  }
}

const selectExcel = async (side) => {
  if (!ensurePyReady()) return
  const files = await selectInputFiles(side === 'base' ? 'excel/compare' : '', 'Excel (*.xlsx;*.xlsm;*.xltx;*.xltm)')
  if (files?.length) {
    if (side === 'base') {
      form.filePath = files[0].path
      form.sheetName = ''
      await loadPreview('base')
      if (files.length >= 2) {
        form.compareFilePath = files[1].path
        form.compareSheetName = ''
        await loadPreview('compare')
      }
    } else {
      form.compareFilePath = files[0].path
      form.compareSheetName = ''
      await loadPreview('compare')
    }
  }
}

const selectDir = async () => {
  if (!ensurePyReady()) return
  const dir = await callApiRaw('system_pySelectDirDialog', form.outputDir)
  if (dir) form.outputDir = dir
}

const openPath = (path) => {
  if (!ensurePyReady() || !path) return
  callApiRaw('system_pyOpenFile', path)
}

const runCompare = async () => {
  if (!ensurePyReady()) return
  if (!form.filePath || !form.compareFilePath) {
    ElMessage.warning('请先选择主表与对照表文件')
    return
  }
  loading.value = true
  try {
    const payload = {
      filePath: form.filePath,
      sheetName: form.sheetName || undefined,
      headerRow: form.headerRow,
      compareFilePath: form.compareFilePath,
      compareSheetName: form.compareSheetName || undefined,
      compareHeaderRow: form.compareHeaderRow,
      keyColumns: form.keyColumns,
      compareColumns: form.compareColumns,
      trimText: form.trimText,
      ignoreCase: form.ignoreCase,
      outputDir: form.outputDir,
      outputName: form.outputName
    }
    const { ok, data: res, message } = await callTaskApi('excel_compare', payload)
    if (ok) {
      result.value = res
      emit('log', 'success', res.msg || '两表核对完成', res.output || 'excel_compare')
      ElMessage.success(message || '两表核对完成')
    } else {
      ElMessage.error(message || '核对失败')
    }
  } catch (err) {
    ElMessage.error(err?.message || '核对失败')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>Excel 两表核对</h4>
      <p>按主键列比对两份工作簿，自动找出数值/文本差异、缺失行与新增行，并生成四分表核对报告</p>
    </header>

    <el-form :model="form" label-width="120px" class="form-block">
      <el-form-item label="主表文件">
        <div class="field-row">
          <el-input v-model="form.filePath" placeholder="选择基准 Excel 文件 (.xlsx)" readonly />
          <el-button @click="selectExcel('base')">选择主表</el-button>
          <el-button type="primary" plain :disabled="!form.filePath" @click="loadPreview('base')">读取表头</el-button>
        </div>
      </el-form-item>
      <el-form-item v-if="baseSheets.length" label="主表工作表">
        <div class="field-row">
          <el-select v-model="form.sheetName" placeholder="默认首个工作表" style="width: 220px" @change="loadPreview('base')">
            <el-option v-for="name in baseSheets" :key="name" :label="name" :value="name" />
          </el-select>
          <span>表头行</span>
          <el-input-number v-model="form.headerRow" :min="1" :max="50" @change="loadPreview('base')" />
        </div>
      </el-form-item>

      <el-form-item label="对照表文件">
        <div class="field-row">
          <el-input v-model="form.compareFilePath" placeholder="选择待核对的 Excel 文件 (.xlsx)" readonly />
          <el-button @click="selectExcel('compare')">选择对照表</el-button>
          <el-button type="primary" plain :disabled="!form.compareFilePath" @click="loadPreview('compare')">读取表头</el-button>
        </div>
      </el-form-item>
      <el-form-item v-if="compareSheets.length" label="对照工作表">
        <div class="field-row">
          <el-select v-model="form.compareSheetName" placeholder="默认首个工作表" style="width: 220px" @change="loadPreview('compare')">
            <el-option v-for="name in compareSheets" :key="name" :label="name" :value="name" />
          </el-select>
          <span>表头行</span>
          <el-input-number v-model="form.compareHeaderRow" :min="1" :max="50" @change="loadPreview('compare')" />
        </div>
      </el-form-item>

      <el-form-item label="主键字段">
        <el-select v-model="form.keyColumns" multiple filterable allow-create default-first-option placeholder="选择或输入用于对齐两表的主键列（如工号、订单号）" style="width: 100%">
          <el-option v-for="col in sharedColumns" :key="col" :label="col" :value="col" />
        </el-select>
      </el-form-item>

      <el-form-item label="比对字段">
        <el-select v-model="form.compareColumns" multiple filterable clearable placeholder="留空默认比对两表所有共有非主键列" style="width: 100%">
          <el-option v-for="col in sharedColumns.filter((c) => !form.keyColumns.includes(c))" :key="col" :label="col" :value="col" />
        </el-select>
      </el-form-item>

      <el-form-item label="比对规则">
        <div class="field-row">
          <el-checkbox v-model="form.trimText">忽略文本首尾空格</el-checkbox>
          <el-checkbox v-model="form.ignoreCase">忽略英文字母大小写</el-checkbox>
        </div>
      </el-form-item>

      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="默认保存在主表同级 compare 目录" readonly />
          <el-button @click="selectDir">选择目录</el-button>
        </div>
      </el-form-item>

      <el-form-item>
        <el-button type="primary" :loading="loading" @click="runCompare">开始核对并导出报告</el-button>
      </el-form-item>
    </el-form>

    <div v-if="result?.summary" class="compare-result">
      <div class="summary-cards">
        <div class="summary-card ok">
          <span>完全一致</span>
          <strong>{{ result.summary.unchangedRows }} 行</strong>
        </div>
        <div class="summary-card warn">
          <span>存在差异</span>
          <strong>{{ result.summary.modifiedRows }} 行（{{ result.summary.diffCells }} 处）</strong>
        </div>
        <div class="summary-card danger">
          <span>仅在主表（缺失）</span>
          <strong>{{ result.summary.missingRows }} 行</strong>
        </div>
        <div class="summary-card info">
          <span>仅在对照表（新增）</span>
          <strong>{{ result.summary.addedRows }} 行</strong>
        </div>
      </div>

      <div class="result-bar">
        <span>报告路径：{{ result.output }}</span>
        <div class="field-row">
          <el-button size="small" type="primary" plain @click="openPath(result.output)">打开核对报告</el-button>
          <el-button size="small" @click="openPath(result.outputDir)">打开目录</el-button>
          <ResultActions v-if="result.output" :assets="[{ path: result.output, name: result.output.split(/[\\\\/]/).pop(), kind: 'file', exists: true }]" />
        </div>
      </div>

      <el-tabs v-model="activeResultTab" style="margin-top: 12px">
        <el-tab-pane :label="`差异明细 (${result.diffs?.length || 0})`" name="diffs">
          <el-table v-if="result.diffs?.length" :data="result.diffs" border size="small" max-height="320">
            <el-table-column prop="key" label="主键值" min-width="140" show-overflow-tooltip />
            <el-table-column prop="column" label="差异字段" width="140" show-overflow-tooltip />
            <el-table-column prop="baseValue" label="主表值" min-width="160" show-overflow-tooltip />
            <el-table-column prop="compareValue" label="对照表值" min-width="160" show-overflow-tooltip />
          </el-table>
          <el-empty v-else :image-size="48" description="未发现字段值差异" />
        </el-tab-pane>
        <el-tab-pane :label="`仅在主表 (${result.missingSample?.length || 0})`" name="missing">
          <el-table v-if="result.missingSample?.length" :data="result.missingSample" border size="small" max-height="320">
            <el-table-column v-for="col in Object.keys(result.missingSample[0] || {})" :key="col" :prop="col" :label="col" min-width="120" show-overflow-tooltip />
          </el-table>
          <el-empty v-else :image-size="48" description="主表所有主键均在对照表中存在" />
        </el-tab-pane>
        <el-tab-pane :label="`仅在对照表 (${result.addedSample?.length || 0})`" name="added">
          <el-table v-if="result.addedSample?.length" :data="result.addedSample" border size="small" max-height="320">
            <el-table-column v-for="col in Object.keys(result.addedSample[0] || {})" :key="col" :prop="col" :label="col" min-width="120" show-overflow-tooltip />
          </el-table>
          <el-empty v-else :image-size="48" description="对照表没有新增主键行" />
        </el-tab-pane>
      </el-tabs>
    </div>
  </section>
</template>

<style scoped>
.form-block {
  margin-top: 14px;
}
.compare-result {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--ppx-glass-border);
}
.summary-cards {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
  margin-bottom: 14px;
}
.summary-card {
  padding: 12px 14px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 10px;
  background: var(--ppx-bg-base);
}
.summary-card span {
  display: block;
  font-size: 12px;
  color: var(--ppx-text-muted);
}
.summary-card strong {
  display: block;
  margin-top: 4px;
  font-size: 16px;
  color: var(--ppx-text-primary);
}
.summary-card.ok strong {
  color: #1f9d55;
}
.summary-card.warn strong {
  color: #d97706;
}
.summary-card.danger strong {
  color: #dc2626;
}
.result-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--ppx-bg-base);
  font-size: 12.5px;
  color: var(--ppx-text-secondary);
}
</style>
