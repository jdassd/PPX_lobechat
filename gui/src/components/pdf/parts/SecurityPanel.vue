<script setup>
import { computed, ref, shallowRef, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useDraft } from '@/utils/workspace'
import { trackUnsavedChanges } from '@/composables/useExitNotice'
import PdfRedactionReview from './PdfRedactionReview.vue'
import { usePdfOperation, usePdfPath } from './usePdfOperation'
import PdfPlan from './PdfPlan.vue'
import PdfResults from './PdfResults.vue'

const form = useDraft('pdf/parts/SecurityPanel/form', {
  filePath: '',
  sourcePassword: '',
  outputDir: '',
  outputName: '',
  watermarkText: '',
  watermarkOpacity: 0.18,
  watermarkSize: 34,
  watermarkRotation: 0,
  removeMetadata: true,
  userPassword: '',
  ownerPassword: '',
  allowPrint: true,
  allowCopy: false
})
// Keep page selections and matched words out of saved presets.
const redactText = ref('')
const terms = computed(() => [
  ...new Set(
    redactText.value
      .split(/[\r\n]/)
      .map((line) => line.trim())
      .filter(Boolean)
  )
])
const tooManyTerms = computed(() => terms.value.length > 100)
const selection = shallowRef(null)
const count = computed(() => selection.value?.redactions.length || 0)
const pageCount = computed(() => new Set(selection.value?.redactions.map((item) => item.page)).size)
const reviewing = ref(0)
const hasMarks = computed(() => !!(redactText.value.trim() || count.value))
const { inputFile, choosePdf, chooseOutput } = usePdfPath(form, 'pdf/security', 'secure', 'sourcePassword')
let reviewedTextSource = ''
watch(
  redactText,
  () => {
    reviewedTextSource = ''
  },
  { flush: 'sync' }
)
watch(
  [() => form.filePath, inputFile],
  () => {
    reviewedTextSource = ''
    form.sourcePassword = ''
    selection.value = null
    reviewing.value = 0
    redactText.value = ''
    form.userPassword = ''
    form.ownerPassword = ''
  },
  { flush: 'sync' }
)
const hasAction = computed(() => form.watermarkText.trim() || hasMarks.value || form.removeMetadata || form.userPassword || form.ownerPassword)
const passwordIssue = computed(() => {
  if (form.ownerPassword && form.ownerPassword === form.userPassword) return '请为所有者设置与打开密码不同的密码。'
  for (const [label, value] of [
    ['打开密码', form.userPassword],
    ['所有者密码', form.ownerPassword]
  ]) {
    if (!value) continue
    if (value.includes('\0')) return label + '不能包含空字符。'
    if ([...value].length > 40) return label + '最多 40 个字符。'
    if (new TextEncoder().encode(value).length > 127) return label + '最多 127 个 UTF-8 字节，请缩短后重试。'
  }
  return ''
})
const { shared, result, error, checking, inspect, plan, run } = usePdfOperation(() => ({
  method: 'pdf_secure',
  inputAssets: [inputFile.value],
  options: {
    filePath: form.filePath,
    sourcePassword: form.sourcePassword,
    watermarkText: form.watermarkText,
    watermarkOpacity: form.watermarkOpacity,
    watermarkSize: form.watermarkSize,
    watermarkRotation: form.watermarkRotation,
    redactText: redactText.value.trim(),
    redactLines: true,
    ...(count.value ? { sourceSignature: selection.value.sourceSignature, redactions: selection.value.redactions } : {}),
    removeMetadata: form.removeMetadata,
    userPassword: form.userPassword,
    ownerPassword: form.ownerPassword,
    allowPrint: form.allowPrint,
    allowCopy: form.allowCopy,
    outputDir: form.outputDir,
    outputName: form.outputName
  }
}))
const hasUnsavedMarks = computed(() => hasMarks.value && !result.value?.output)
trackUnsavedChanges(hasUnsavedMarks)
async function chooseSource() {
  if (hasUnsavedMarks.value) {
    try {
      await ElMessageBox.confirm('更换文件会清除尚未导出的遮盖文字和手动区域。', '选择另一份 PDF', { confirmButtonText: '继续选择', cancelButtonText: '返回' })
    } catch {
      return
    }
  }
  await choosePdf()
}
async function clearSelection() {
  try {
    await ElMessageBox.confirm(`将移除 ${count.value} 个手动区域，保留按文字查找的设置。`, '清空手动区域', { confirmButtonText: '清空', cancelButtonText: '返回' })
    selection.value = null
  } catch {
    /* Keep current regions. */
  }
}
const review = (number) => {
  reviewing.value = number || selection.value?.redactions[0]?.page || plan.value?.rows?.[0]?.page || 1
}
function confirmReview(regions, signature) {
  selection.value = regions
  reviewedTextSource = redactText.value.trim() ? signature : ''
}
async function generate() {
  if (checking.value || shared.loading) return
  if (hasMarks.value) {
    if (!plan.value) await inspect()
    const checked = plan.value
    if (!checked?.sourceSignature) return
    if (reviewedTextSource && reviewedTextSource !== checked.sourceSignature) {
      ElMessage.warning('原文件已更新，请重新核对文字命中位置后再生成副本')
      review(checked.rows[0]?.page)
      return
    }
    try {
      await ElMessageBox.confirm(checked.msg + '。将永久移除副本中这些区域的内容。穿过选区的线条、图形也可能一并移除，请核对生成结果。', '确认遮盖范围', {
        type: 'warning',
        confirmButtonText: '生成安全副本',
        cancelButtonText: '返回核对'
      })
    } catch {
      return
    }
    if (plan.value !== checked) return
  }
  await run()
}
</script>

<template>
  <section class="panel">
    <header class="panel-header-flex">
      <div>
        <h4>PDF 安全副本</h4>
        <p>处理结果另存为副本，原文件保持不变。可先检查遮盖范围。</p>
      </div>
      <el-button :disabled="checking || shared.loading" @click="chooseSource">选择 PDF</el-button>
    </header>
    <el-form label-position="top" class="secure-form" :disabled="shared.loading" @submit.prevent>
      <div class="two-columns">
        <el-form-item label="源 PDF"><el-input v-model="form.filePath" :readonly="!!count" :title="count ? '使用选择 PDF 按钮更换文件，或清空手动区域' : form.filePath" placeholder="选择文件或输入完整路径" /></el-form-item>
        <el-form-item label="源文件密码（如有）"><el-input v-model="form.sourcePassword" type="password" autocomplete="new-password" placeholder="已限制权限的文件请填写所有者密码" show-password /></el-form-item>
      </div>

      <el-divider content-position="left">水印与脱敏</el-divider>
      <el-form-item label="可见水印文字">
        <el-input v-model="form.watermarkText" clearable placeholder="留空则不添加" />
      </el-form-item>
      <div v-if="form.watermarkText.trim()" class="three-columns">
        <el-form-item label="不透明度"><el-slider v-model="form.watermarkOpacity" :min="0.05" :max="1" :step="0.05" /></el-form-item>
        <el-form-item label="字号"><el-input-number v-model="form.watermarkSize" :min="8" :max="120" /></el-form-item>
        <el-form-item label="旋转">
          <el-select v-model="form.watermarkRotation">
            <el-option v-for="angle in [0, 90, 180, 270]" :key="angle" :label="angle + '°'" :value="angle" />
          </el-select>
        </el-form-item>
      </div>
      <el-form-item label="遮盖文字或图像">
        <div class="redact-row">
          <el-input v-model="redactText" type="textarea" :autosize="{ minRows: 2, maxRows: 6 }" aria-label="遮盖文字，每行一个词或短语" placeholder="每行一个词或短语，留空仅处理手动框选" autocomplete="off" spellcheck="false" />
          <el-button :disabled="!form.filePath || checking || tooManyTerms" @click="review()">看图框选</el-button>
          <el-button :loading="checking" :disabled="!form.filePath || !hasMarks || tooManyTerms" @click="inspect">检查范围</el-button>
        </div>
        <div v-if="redactText" class="redact-row scope">
          <span :class="{ 'over-limit': tooManyTerms }" role="status">已去重，共 {{ terms.length }} 项，最多 100 项。任一项未命中都会停止生成。</span>
          <el-button text size="small" :disabled="checking" @click="redactText = ''">清空查找词</el-button>
        </div>
        <div v-if="plan?.termStats?.length > 1" class="term-stats" aria-label="逐项检查结果">
          <el-button v-for="item in plan.termStats" :key="item.index" link type="primary" :title="'查看第 ' + item.firstPage + ' 页'" @click="review(item.firstPage)">
            <span class="term">{{ item.index }}. {{ terms[item.index - 1] }}</span>
            <span>{{ item.pageCount }} 页 · {{ item.regionCount }} 处</span>
          </el-button>
        </div>
        <div v-if="count" class="redact-row scope" role="status">
          <strong>已框选 {{ pageCount }} 页，共 {{ count }} 个手动区域</strong>
          <el-button text type="danger" :disabled="checking" @click="clearSelection">清空手动区域</el-button>
        </div>
        <span class="pdf-note">扫描件和图片可手动框选。文字查找仅匹配可搜索内容，同一位置的重复命中合并遮盖。附件、批注、表单、隐藏图层和替代文字需另行核对。</span>
      </el-form-item>
      <PdfPlan v-if="plan" :plan="plan">
        <template #action="{ row }"><el-button v-if="row.page" link type="primary" @click="review(row.page)">查看原页</el-button></template>
      </PdfPlan>
      <el-checkbox v-model="form.removeMetadata">清除标题、作者等文档信息及文档级 XMP 元数据</el-checkbox>

      <el-divider content-position="left">打开密码与权限</el-divider>
      <div class="two-columns">
        <el-form-item label="新的打开密码"><el-input v-model="form.userPassword" type="password" autocomplete="new-password" show-password placeholder="留空可直接打开副本" /></el-form-item>
        <el-form-item label="新的所有者密码"><el-input v-model="form.ownerPassword" type="password" autocomplete="new-password" show-password placeholder="用于更改权限" /></el-form-item>
      </div>
      <div v-if="form.ownerPassword" class="permission-row">
        <el-checkbox v-model="form.allowPrint">允许打印</el-checkbox>
        <el-checkbox v-model="form.allowCopy">允许复制文字和图片</el-checkbox>
      </div>
      <span v-else class="pdf-note">副本使用本次设置。需要限制打印或复制时，请设置独立的所有者密码。</span>
      <div v-if="passwordIssue" role="alert" class="over-limit">{{ passwordIssue }}</div>

      <el-divider content-position="left">输出</el-divider>
      <div class="two-columns">
        <el-form-item label="输出目录">
          <el-input v-model="form.outputDir" placeholder="留空使用源文件所在目录">
            <template #append><el-button @click="chooseOutput">选择</el-button></template>
          </el-input>
        </el-form-item>
        <el-form-item label="输出文件名"><el-input v-model="form.outputName" /></el-form-item>
      </div>
      <el-form-item>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.filePath || !hasAction || checking || !!passwordIssue || tooManyTerms" @click="generate">生成安全副本</el-button>
      </el-form-item>
    </el-form>
    <PdfRedactionReview v-if="reviewing" :file-path="form.filePath" :password="form.sourcePassword" :query="redactText.trim()" :selection="selection" :plan="plan" :start-page="reviewing" @apply="confirmReview" @close="reviewing = 0" />
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <PdfResults :result="result" />
  </section>
</template>

<style scoped>
.secure-form {
  margin-top: 16px;
}
.two-columns,
.three-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 14px;
}
.three-columns {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.redact-row,
.permission-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  width: 100%;
}
.scope {
  font-size: 13px;
  margin-top: 6px;
}
.redact-row .el-textarea {
  flex: 1 1 220px;
  min-width: 0;
}
.over-limit {
  color: var(--el-color-danger);
}
.term-stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr));
  gap: 4px 12px;
  width: 100%;
  max-height: 160px;
  overflow: auto;
  margin: 6px 0;
}
.term-stats .el-button {
  justify-content: flex-start;
  margin: 0;
  min-width: 0;
  padding: 5px 2px;
}
.term-stats :deep(.el-button > span) {
  display: flex;
  min-width: 0;
  gap: 8px;
}
.term {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
@container (max-width: 560px) {
  .two-columns,
  .three-columns {
    grid-template-columns: 1fr;
  }
}
</style>
