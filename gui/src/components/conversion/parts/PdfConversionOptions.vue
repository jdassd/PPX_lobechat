<script setup>
import { computed, ref, watch } from 'vue'
import PdfPagePicker from '@/components/shared/PdfPagePicker.vue'
const props = defineProps({
  rows: { type: Array, required: true },
  common: { type: String, default: '' },
  disabled: Boolean,
  modes: { type: Object, required: true },
  wordMode: { type: String, default: 'editable' },
  pdfOcrForce: Boolean,
  excelMode: { type: String, default: 'tables' },
  imageMode: { type: String, default: 'render' },
  imageDpi: { type: Number, default: 150 },
  officeMode: { type: String, default: 'auto' },
  standardOfficeTypes: { type: Array, default: () => [] },
  ocr: { type: Object, default: () => ({}) }
})
const emit = defineEmits(['update:wordMode', 'update:pdfOcrForce', 'update:excelMode', 'update:imageMode', 'update:imageDpi', 'update:officeMode', 'update:common', 'set-pages', 'forget-passwords'])
const passwords = ref(false)
const hasPdf = computed(() => props.rows.some((item) => item.source === 'pdf'))
const nativeDocs = computed(() => props.rows.filter((item) => item.officePreview).length)
function togglePasswords() {
  passwords.value = !passwords.value
  if (!passwords.value) emit('forget-passwords')
  else if (multiple.value) expanded.value = true
}
const expanded = ref(false)
const page = ref(1)
const size = 6
const multiple = computed(() => props.rows.length > 1)
const separate = computed(() => props.rows.filter((row) => row.individual).length)
const hasOffice = computed(() => props.rows.some((row) => row.source !== 'pdf'))
const visible = computed(() => props.rows.slice((page.value - 1) * size, page.value * size))
const commonText = computed(() => (multiple.value ? props.common : props.rows[0]?.spec || ''))
const setCommon = (value) => {
  if (multiple.value) emit('update:common', value)
  else emit('set-pages', props.rows[0].path, { pageSpec: value })
}
watch(
  () => props.rows.length,
  (length) => {
    page.value = Math.min(page.value, Math.max(1, Math.ceil(length / size)))
    if (!length) {
      passwords.value = false
      expanded.value = false
    }
  }
)
</script>

<template>
  <section v-if="rows.length" class="page-options" aria-label="PDF 转换选项">
    <div v-if="modes.word" class="mode">
      <span>PDF 转 Word 方式</span>
      <el-radio-group :model-value="wordMode" :disabled="disabled" @update:model-value="emit('update:wordMode', $event)">
        <el-radio-button v-if="modes.wordEngine || wordMode === 'engine'" label="engine" :disabled="!modes.wordEngine">引擎自动识别</el-radio-button>
        <el-radio-button label="editable">可编辑文字与表格</el-radio-button>
        <el-radio-button label="ocr" :disabled="ocr.available === false">识别扫描页</el-radio-button>
        <el-radio-button label="pageImages">按页保留原貌</el-radio-button>
      </el-radio-group>
      <small v-if="wordMode === 'pageImages'">PPX 将每一页作为整张图片放入 Word。适合保留扫描件或复杂排版，文字无法直接编辑。</small>
      <small v-else-if="wordMode === 'editable'">提取文字、图片和能识别的表格。没有文字层或排版复杂的页面可能保留为整页图片。</small>
      <template v-else-if="wordMode === 'ocr'">
        <el-checkbox :model-value="pdfOcrForce" :disabled="disabled || ocr.available === false" @update:model-value="emit('update:pdfOcrForce', $event)">对所有选中页重新识别</el-checkbox>
        <small v-if="pdfOcrForce">选中页一律按页面图像识别，适合仅有页码、水印或隐藏文字乱码的扫描件。只保留识别出的行文字，不还原图片、签章或表格。</small>
        <small v-else>保留已有文字层，仅对无有效文字的页面使用本机 OCR。如果扫描件只有页码、水印或隐藏文字乱码，请勾选重新识别。</small>
        <small>识别把握较低的文字会在 Word 中标黄。识别失败或没有识别出文字时保留整页图片。</small>
      </template>
      <small v-else>由 FlyingMouse 识别文档结构。扫描件可能需要额外的 OCR 组件，请核对分栏、表格和数字。</small>
      <small v-if="ocr.available === false">扫描页识别不可用。{{ ocr.detail }}</small>
    </div>
    <div v-if="modes.excel" class="mode">
      <span>PDF 转 Excel</span>
      <el-radio-group :model-value="excelMode" :disabled="disabled" @update:model-value="emit('update:excelMode', $event)">
        <el-radio-button v-if="modes.excelEngine || excelMode === 'engine'" label="engine" :disabled="!modes.excelEngine">引擎自动识别</el-radio-button>
        <el-radio-button label="tables">每表一张工作表</el-radio-button>
        <el-radio-button label="pages">每页一张工作表</el-radio-button>
        <el-radio-button label="stack">合并相同表头</el-radio-button>
        <el-radio-button label="ocr" :disabled="ocr.available === false">识别扫描表格</el-radio-button>
      </el-radio-group>
      <small v-if="excelMode === 'engine'">由 FlyingMouse 自动识别表格和页面结构。</small>
      <template v-else>
        <small v-if="excelMode === 'ocr'">对选中页逐页识别，每页按一张表处理，适合规则的扫描表格。低置信度单元格会标黄。需要对照原图修订行列时，可使用文档中心的表格 OCR。</small>
        <small v-else>适用于有文字层且边框清晰的表格。{{ excelMode === 'pages' ? '同页表格依次写入同一张工作表，表间留空行。' : excelMode === 'stack' ? '相同表头的表格追加到同一张工作表，其余分开保存。' : '每张表独立保存，适合同页有多种表格的文档。' }}</small>
        <small>单元格按文本写入，保留前导零。可在「提取记录」核对原页和行号。</small>
      </template>
      <small v-if="ocr.available === false">扫描表格识别不可用。{{ ocr.detail }}</small>
    </div>
    <div v-if="modes.images" class="mode">
      <span>PDF 转图片</span>
      <el-radio-group v-if="modes.imageEngine || imageMode === 'engine'" :model-value="imageMode" :disabled="disabled" @update:model-value="emit('update:imageMode', $event)">
        <el-radio-button label="engine" :disabled="!modes.imageEngine">引擎默认</el-radio-button>
        <el-radio-button label="render">指定分辨率</el-radio-button>
      </el-radio-group>
      <template v-if="imageMode === 'render'">
        <el-input-number :model-value="imageDpi" :min="72" :max="600" :precision="0" :step="10" :disabled="disabled" aria-label="逐页图片分辨率（DPI）" controls-position="right" @update:model-value="emit('update:imageDpi', $event ?? 150)" /> DPI
        <el-button v-for="dpi in [96, 150, 300]" :key="dpi" size="small" :disabled="disabled" :type="imageDpi === dpi ? 'primary' : 'default'" @click="emit('update:imageDpi', dpi)">{{ dpi }} DPI</el-button>
        <small>每页生成一张图片。较高分辨率适合打印，也会占用更多内存和磁盘空间。</small>
      </template>
    </div>
    <div v-if="nativeDocs" class="mode">
      <span>Office 转 PDF</span>
      <el-radio-group :model-value="officeMode" :disabled="disabled" @update:model-value="emit('update:officeMode', $event)">
        <el-radio-button label="auto">标准</el-radio-button>
        <el-radio-button label="screen">较小体积</el-radio-button>
        <el-radio-button label="print">保留图片清晰度</el-radio-button>
      </el-radio-group>
      <small>适用于 {{ nativeDocs }} 份可用 LibreOffice 排版的文档。{{ officeMode === 'screen' ? '图片分辨率最高 150 DPI，JPEG 质量 75，适合发送。' : officeMode === 'print' ? '不降低图片分辨率，使用无损压缩，文件可能较大。' : '采用本机默认导出设置。' }}自定义质量需要 LibreOffice 7.4 或更高版本。</small>
      <small v-if="officeMode !== 'auto' && standardOfficeTypes.length">本批次的 {{ standardOfficeTypes.join('、').toUpperCase() }} 由转换引擎按标准质量导出。</small>
    </div>
    <div class="page-tools">
      <span>{{ multiple ? '统一页码' : '转换页码' }}</span>
      <el-input :model-value="commonText" placeholder="全部页，或填写 1-3,5" :disabled="disabled" clearable aria-label="转换页码" @update:model-value="setCommon" />
      <template v-if="multiple">
        <el-button size="small" :disabled="disabled" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起' : '分别设页' }}（{{ separate }} / {{ rows.length }}）</el-button>
        <el-button v-if="separate" type="primary" size="small" text :disabled="disabled" @click="emit('set-pages', '', null)">全部恢复统一页码</el-button>
      </template>
      <PdfPagePicker v-else-if="rows[0].source === 'pdf' || rows[0].officePreview" :key="rows[0].path" :file-path="rows[0].path" :page-spec="rows[0].spec" :password="rows[0].password" :office-mode="rows[0].officePreview ? officeMode : ''" :disabled="disabled" @apply="emit('set-pages', rows[0].path, $event)" />
      <el-button v-if="hasPdf" size="small" text type="primary" :disabled="disabled" :aria-expanded="passwords" @click="togglePasswords">{{ passwords ? '清空并收起密码' : '填写 PDF 密码' }}</el-button>
      <el-input v-if="passwords && hasPdf && !multiple" type="password" show-password autocomplete="new-password" :disabled="disabled" :model-value="rows[0].password" placeholder="仅用于本次转换" aria-label="PDF 打开或权限密码" @update:model-value="emit('set-pages', rows[0].path, { password: $event })" />
    </div>
    <small v-if="passwords && hasPdf">可填写打开密码。限制复制的 PDF 请填写所有者密码。仅供本次处理，输出不继承密码，重试需重新填写。</small>
    <small v-if="multiple">适用于 {{ rows.length }} 个可按页转换的文件。单独设置的页码优先，留空表示全部页。</small>
    <small v-if="hasOffice">Office 转 PDF 按完成排版后的 PDF 页码提取，超出范围的文件会单独报错。</small>
    <small v-if="!multiple && rows[0].pageCount">已核对原件共 {{ rows[0].pageCount }} 页。源文件变动后请重新看图选页。</small>
    <template v-if="expanded && multiple">
      <div v-for="row in visible" :key="row.path" class="page-row">
        <strong :title="row.path">{{ row.name }}</strong>
        <el-input :model-value="row.spec" size="small" :aria-label="row.name + ' 转换页码'" :disabled="disabled" :placeholder="row.individual ? '全部页' : '沿用统一页码'" clearable @update:model-value="emit('set-pages', row.path, { pageSpec: $event })" />
        <PdfPagePicker v-if="row.source === 'pdf' || row.officePreview" :file-path="row.path" :page-spec="row.spec" :password="row.password" :office-mode="row.officePreview ? officeMode : ''" :disabled="disabled" @apply="emit('set-pages', row.path, $event)" />
        <el-input v-if="passwords && row.source === 'pdf'" :model-value="row.password" type="password" size="small" show-password autocomplete="new-password" placeholder="PDF 密码（可选）" :aria-label="row.name + ' 打开或权限密码'" :disabled="disabled" @update:model-value="emit('set-pages', row.path, { password: $event })" />
        <el-button v-if="row.individual" size="small" text type="primary" :disabled="disabled" @click="emit('set-pages', row.path, null)">恢复统一</el-button>
        <small v-else>统一</small>
        <span v-if="row.error" class="invalid">{{ row.error }}</span>
      </div>
      <el-pagination v-if="rows.length > size" v-model:current-page="page" small :total="rows.length" :page-size="size" layout="prev,pager,next,total" />
    </template>
  </section>
</template>
<style scoped>
.page-options {
  display: grid;
  gap: 10px;
  margin-top: 16px;
  border-top: 1px solid var(--ppx-glass-border);
  padding-top: 16px;
  font-size: 13px;
}
.mode,
.page-tools,
.page-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}
.mode > span,
.page-tools > span {
  font-weight: 600;
  min-width: 7em;
}
.mode small {
  width: 100%;
}
.page-options small {
  color: var(--ppx-text-muted);
  line-height: 1.6;
  font-size: 12px;
}
.page-options .el-button {
  margin: 0;
}
.page-tools .el-input {
  flex: 0 1 258px;
}
.page-row strong {
  flex: 1 1 145px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}
.page-row .el-input {
  flex: 0 1 170px;
}
.page-row .invalid {
  width: 100%;
  color: var(--el-color-danger);
}
</style>
