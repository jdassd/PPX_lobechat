<script setup>
import { computed, inject, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw, callTaskApi } from '@/utils/pyapi'
import { mergeFileQueue, useDraft } from '@/utils/workspace'
import FileSelector from '../../shared/FileSelector.vue'
import ResultActions from '../../shared/ResultActions.vue'

const { ensurePyReady, openPath, pickDocx, pickDir, pushLog } = inject('wordApi')
const form = useDraft('word/parts/ReplacePanel/form', {
  files: [],
  rules: [{ search: '', replace: '' }],
  matchCase: true,
  wholeWord: false,
  includeBody: true,
  includeTables: true,
  includeHeadersFooters: true,
  outputDir: ''
})

const busy = ref('')
const preview = ref(null)
const inspected = shallowRef(new Map())
const result = ref(null)
const error = ref('')
const pathOf = (file) => file?.path || file
// Removing non-matches must not invalidate the versions of retained files.
// A new selection or recovered task gets fresh file objects and no old versions.
const executionFiles = computed(() =>
  form.files.map((file) => {
    const path = pathOf(file)
    const item = inspected.value.get(file)
    return item?.sourceSignature && path === item.source ? { path, sourceSignature: item.sourceSignature } : path
  })
)
const checkedCount = computed(() => executionFiles.value.filter((file) => file?.sourceSignature).length)
const nameOf = (path) => path.split(/[\\/]/).pop()
const activeRules = computed(() => form.rules.filter((rule) => rule.search || rule.replace))
const ruleNumbers = computed(() => form.rules.map((rule, index) => (rule.search || rule.replace ? index + 1 : 0)).filter(Boolean))
const unmatched = computed(() => new Set((preview.value?.items || []).filter((item) => item.replaced === 0).map((item) => item.source)))
const replaced = computed(() => (result.value?.items || []).reduce((count, item) => count + item.replaced, 0))

let revision = 0
watch(
  form,
  () => {
    revision += 1
    const current = new Set(form.files)
    for (const file of inspected.value.keys()) if (!current.has(file)) inspected.value.delete(file)
    preview.value = null
    result.value = null
    error.value = ''
  },
  { deep: true, flush: 'sync' }
)

const selectDocs = async () => {
  const files = await pickDocx('word/replace')
  if (files.length) form.files = mergeFileQueue(form.files, files)
}
const selectDir = async () => {
  const dir = await pickDir(form.outputDir)
  if (dir) form.outputDir = dir
}
const removeRule = (index) => {
  if (form.rules.length === 1) form.rules[0] = { search: '', replace: '' }
  else form.rules.splice(index, 1)
}
const moveRule = (index, delta) => {
  const [rule] = form.rules.splice(index, 1)
  form.rules.splice(index + delta, 0, rule)
}
const removeUnmatched = () => {
  form.files = form.files.filter((file) => !unmatched.value.has(pathOf(file)))
}

const run = async (previewOnly) => {
  if (busy.value || !ensurePyReady()) return
  if (!form.files.length) return ElMessage.warning('请先选择 Word 文档')
  if (!activeRules.value.length || activeRules.value.some((rule) => !rule.search)) return ElMessage.warning('请填写查找内容')
  if (!form.includeBody && !form.includeTables && !form.includeHeadersFooters) return ElMessage.warning('请至少选择一个替换范围')
  const current = revision
  busy.value = previewOnly ? 'preview' : 'replace'
  error.value = ''
  result.value = null
  preview.value = null
  try {
    const payload = {
      files: previewOnly ? form.files.map(pathOf) : executionFiles.value,
      rules: activeRules.value.map((rule) => ({ search: rule.search, replace: rule.replace ?? '' })),
      matchCase: form.matchCase,
      wholeWord: form.wholeWord,
      includeBody: form.includeBody,
      includeTables: form.includeTables,
      includeHeadersFooters: form.includeHeadersFooters,
      outputDir: form.outputDir
    }
    if (previewOnly) {
      const data = await callApiRaw('word_batch_replace_preview', payload)
      if (current !== revision) return
      if (data?.code !== 0) throw new Error(data?.msg || '预览失败')
      inspected.value = new Map(form.files.map((file, index) => [file, data.items?.[index]]))
      preview.value = data
      return
    }
    const { ok, data, message } = await callTaskApi('word_batch_replace', payload, form.files)
    if (current !== revision) return
    result.value = data
    if (!ok) throw new Error(message || '批量替换失败')
    const summary = '已生成 ' + data.items.length + ' 份副本，共替换 ' + replaced.value + ' 处' + (data.partial ? '，另有 ' + data.failures.length + ' 份失败' : '')
    pushLog(data.partial ? 'warning' : 'success', summary, '批量替换', { output: data.outputDir })
    if (data.partial) ElMessage.warning(summary)
    else ElMessage.success(summary)
  } catch (cause) {
    if (current === revision) error.value = cause.message || '处理失败'
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>多文档批量查找替换</h4>
      <p>先核对命中位置，再将 .docx 另存为副本。跨样式匹配时，新文字沿用首个命中字符的样式。</p>
    </header>

    <FileSelector v-model:files="form.files" label="Word 文档队列" incoming-route="word/replace" @select="selectDocs" />

    <el-form :model="form" label-width="100px" class="form-block">
      <el-form-item label="替换规则">
        <div class="rules-box">
          <div v-for="(rule, index) in form.rules" :key="index" class="rule-row">
            <el-input v-model="rule.search" :aria-label="'规则 ' + (index + 1) + ' 查找内容'" placeholder="查找内容" clearable
              ><template #prepend>{{ index + 1 }}</template></el-input
            >
            <span aria-hidden="true">→</span>
            <el-input v-model="rule.replace" :aria-label="'规则 ' + (index + 1) + ' 替换内容'" placeholder="留空即删除" clearable />
            <div class="rule-actions">
              <el-button v-if="form.rules.length > 1" text :disabled="!index" :aria-label="'上移规则 ' + (index + 1)" @click="moveRule(index, -1)">↑</el-button>
              <el-button v-if="form.rules.length > 1" text :disabled="index === form.rules.length - 1" :aria-label="'下移规则 ' + (index + 1)" @click="moveRule(index, 1)">↓</el-button>
              <el-button text type="danger" :aria-label="'删除规则 ' + (index + 1)" @click="removeRule(index)">删除</el-button>
            </div>
          </div>
          <div class="field-row">
            <el-button size="small" @click="form.rules.push({ search: '', replace: '' })">添加规则</el-button>
            <span class="hint">按顺序逐条执行，下一条会匹配上一条的结果。空白字符也参与查找。</span>
          </div>
        </div>
      </el-form-item>
      <el-form-item label="匹配方式">
        <div>
          <el-checkbox v-model="form.matchCase">区分大小写</el-checkbox>
          <el-checkbox v-model="form.wholeWord">全字匹配</el-checkbox>
          <p v-if="form.wholeWord" class="hint">匹配项两侧不能紧邻汉字、字母、数字或下划线。连续中文句子中查找词语时可关闭。</p>
        </div>
      </el-form-item>
      <el-form-item label="替换范围">
        <div class="field-row">
          <el-checkbox v-model="form.includeBody">正文段落</el-checkbox>
          <el-checkbox v-model="form.includeTables">表格</el-checkbox>
          <el-checkbox v-model="form.includeHeadersFooters">页眉与页脚</el-checkbox>
          <span v-if="form.includeHeadersFooters && !form.includeTables" class="hint">页眉页脚中的表格会跳过。</span>
        </div>
      </el-form-item>
      <el-form-item label="输出目录">
        <div class="field-row">
          <el-input v-model="form.outputDir" placeholder="默认在源文档旁建立专用目录" readonly />
          <el-button @click="selectDir">选择目录</el-button>
          <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item>
        <el-button :loading="busy === 'preview'" :disabled="!!busy || !form.files.length" @click="run(true)">预览替换</el-button>
        <el-button type="primary" :loading="busy === 'replace'" :disabled="!!busy || !form.files.length" @click="run(false)">开始批量替换</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <p v-if="checkedCount && !preview && !result" class="hint">执行前将核对 {{ checkedCount }} 份已预览文档的文件状态。若原件有修改，请重新预览。</p>
    <section v-if="preview" class="details" aria-live="polite">
      <div class="field-row">
        <strong>{{ preview.msg }}</strong>
        <el-button v-if="unmatched.size" size="small" @click="removeUnmatched">从队列移除 {{ unmatched.size }} 份未命中文档</el-button>
      </div>
      <p class="hint">执行时重新读取文档。已预览的原件若有变化会跳过并报告，队列中未命中的文档也会生成副本。</p>
      <div class="rules-summary">
        <el-tag v-for="(count, index) in preview.ruleCounts" :key="index" effect="plain" :type="count ? 'success' : 'info'">规则 {{ ruleNumbers[index] }} · {{ count }} 处</el-tag>
      </div>
      <el-table :data="preview.items" size="small" max-height="220">
        <el-table-column label="文档" prop="source" min-width="180" show-overflow-tooltip />
        <el-table-column label="预计替换" min-width="100">
          <template #default="{ row }">
            <span v-if="row.error" class="warning">{{ row.error }}</span>
            <span v-else>{{ row.replaced }} 处</span>
          </template>
        </el-table-column>
        <el-table-column width="80">
          <template #default="{ row }">
            <el-button text size="small" @click="form.files = form.files.filter((file) => pathOf(file) !== row.source)">移除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <template v-if="preview.samples.length">
        <p class="hint">逐条规则的命中片段，每份最多显示 5 处，合计最多 100 处。段落序号包含表格内段落。</p>
        <el-scrollbar max-height="320px">
          <div v-for="(sample, index) in preview.samples" :key="index" class="sample">
            <small :title="sample.source">{{ nameOf(sample.source) }} · {{ sample.area }} · 第 {{ sample.paragraph }} 段 · 规则 {{ ruleNumbers[sample.rule - 1] }}</small>
            <div>
              {{ sample.prefix }}<del>{{ sample.before }}</del
              ><ins>{{ sample.after }}</ins
              >{{ sample.suffix }}
            </div>
          </div>
        </el-scrollbar>
      </template>
    </section>
    <section v-if="result?.items?.length" class="details">
      <div class="field-row">
        <strong>已生成 {{ result.items.length }} 份副本，共替换 {{ replaced }} 处</strong>
        <el-button v-if="result.outputDir" text type="primary" @click="openPath(result.outputDir)">打开输出目录</el-button>
        <ResultActions :assets="result.outputAssets || []" />
      </div>
      <el-table :data="result.items" size="small" max-height="260">
        <el-table-column prop="source" label="原文档" min-width="150" show-overflow-tooltip />
        <el-table-column label="输出副本" min-width="160" show-overflow-tooltip>
          <template #default="{ row }"
            ><el-link type="primary" :title="row.output" @click="openPath(row.output)">{{ nameOf(row.output) }}</el-link></template
          >
        </el-table-column>
        <el-table-column prop="replaced" label="替换处数" width="100" />
      </el-table>
    </section>
    <el-table v-if="result?.failures?.length" :data="result.failures" size="small" max-height="220">
      <el-table-column prop="input" label="失败文档" min-width="160" show-overflow-tooltip />
      <el-table-column prop="error" label="原因" min-width="160" />
    </el-table>
  </section>
</template>

<style scoped>
.form-block,
.details {
  margin-top: 16px;
}
.rules-box {
  width: 100%;
  display: grid;
  gap: 8px;
  container-type: inline-size;
}
.rule-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
}
.rule-actions {
  display: flex;
}
.rule-actions .el-button {
  margin: 0;
  padding: 6px;
}
.hint,
.sample small {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
  margin: 4px 0;
}
.rules-summary {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin: 10px 0;
}
.sample {
  padding: 8px 0;
  border-bottom: 1px solid var(--ppx-glass-border);
  overflow-wrap: anywhere;
  line-height: 1.7;
}
.sample div {
  white-space: pre-wrap;
}
.warning,
.sample del {
  color: var(--el-color-danger);
}
.sample ins {
  color: var(--el-color-success);
  font-weight: 600;
  margin-left: 3px;
}
@container (max-width: 490px) {
  .rule-row {
    grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  }
  .rule-actions {
    grid-column: 1 / -1;
    justify-self: end;
  }
}
</style>
