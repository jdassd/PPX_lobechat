<script setup>
import { computed, getCurrentInstance, onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { callApi } from '@/utils/pyapi'
import { compactSelection, parseSelection, selectedNumbers } from '@/utils/pdfSelection'

const props = defineProps({
  filePath: { type: String, required: true },
  pageSpec: { type: String, default: '' },
  password: { type: String, default: '' },
  officeMode: { type: String, default: '' },
  disabled: Boolean
})
const emit = defineEmits(['apply'])
const open = ref(false)
const page = ref(1)
const size = 8
const total = ref(0)
const thumbnails = shallowRef([])
const signature = ref('')
const raw = ref('')
const clear = ref(false)
const loading = ref(false)
const error = ref('')
const range = computed(() => parseSelection(raw.value, total.value))
const numbers = computed(() => (clear.value ? [] : selectedNumbers(range.value, total.value)))
const selected = computed(() => new Set(numbers.value))
const name = computed(() => props.filePath.split(/[\\/]/).pop())
const owner = getCurrentInstance().uid
let previewSession = ''
let request = 0
function release(session) {
  if (session) callApi('format_center_office_preview', { release: true, previewSession: session }).catch(() => {})
}
async function readPage(index, reset = false) {
  if (!open.value) return
  const current = ++request
  const session = previewSession
  loading.value = true
  error.value = ''
  thumbnails.value = []
  page.value = index
  if (reset) {
    total.value = 0
    signature.value = ''
  }
  try {
    const result = await callApi(session ? 'format_center_office_preview' : 'pdf_page_preview', {
      filePath: props.filePath,
      password: props.password,
      limit: size,
      offset: (index - 1) * size,
      width: 180,
      sourceSignature: signature.value || undefined,
      officePdfMode: props.officeMode,
      previewSession: session
    })
    if (!open.value || current !== request) {
      if (session !== previewSession) release(session)
      return
    }
    if (!result.ok) throw new Error(result.message || '无法读取 PDF 页面')
    thumbnails.value = result.data.pages || []
    total.value = result.data.pageCount
    signature.value = result.data.sourceSignature
  } catch (cause) {
    if (current === request) error.value = cause.message || '无法预览，请确认源文件'
  } finally {
    if (current === request) loading.value = false
  }
}
function show() {
  if (props.disabled || !props.filePath) return
  previewSession = props.officeMode ? owner + '-' + Date.now() + '-' + request : ''
  raw.value = props.pageSpec
  clear.value = false
  open.value = true
  readPage(1, true)
}
function select(list) {
  clear.value = !list.length
  raw.value = list.length === total.value && list.every((v, i) => v === i + 1) ? '' : compactSelection(list)
}
function choose(mode) {
  const list = []
  for (let index = 1; index <= total.value; index++) {
    if (mode === 'all' || (mode === 'odd' && index % 2) || (mode === 'even' && !(index % 2)) || (mode === 'invert' && !selected.value.has(index))) list.push(index)
  }
  select(list)
}
function toggle(number) {
  if (range.value.error) return
  const before = new Set(numbers.value)
  if (before.has(number)) before.delete(number)
  else before.add(number)
  select([...before])
}
function apply() {
  if (!open.value || props.disabled || loading.value || error.value || !numbers.value.length) return
  emit('apply', { pageSpec: raw.value.trim(), pageCount: total.value, sourceSignature: signature.value })
  open.value = false
}
watch([() => props.filePath, () => props.officeMode, () => props.password, () => props.disabled], () => {
  open.value = false
})
watch(
  open,
  (value) => {
    if (!value) {
      request++
      release(previewSession)
      previewSession = ''
      thumbnails.value = []
      total.value = 0
      signature.value = ''
      loading.value = false
    }
  },
  { flush: 'sync' }
)
onDeactivated(() => {
  open.value = false
})
onBeforeUnmount(() => {
  open.value = false
})
</script>

<template>
  <el-button :disabled="disabled || !filePath" size="small" @click="show">看图选页</el-button>
  <el-dialog v-model="open" append-to-body destroy-on-close width="min(840px,94vw)" :title="officeMode ? '核对文档排版并选页' : '选择 PDF 页面'" top="5vh" @close="open = false">
    <div class="picker-content">
      <div class="heading">
        <strong :title="filePath">{{ name }}</strong
        ><span aria-live="polite">已选 {{ numbers.length }} / {{ total }} 页</span>
      </div>
      <div class="tools">
        <el-input v-model="raw" clearable :disabled="!total" :placeholder="clear ? '尚未选页' : '留空为全部页面，可填 1-3,5'" aria-label="页码范围" @input="clear = false" />
        <el-button size="small" :disabled="!total" @click="choose('all')">全选</el-button>
        <el-button size="small" :disabled="!total" @click="select([])">清空</el-button>
        <el-button size="small" :disabled="!total" @click="choose('odd')">奇数页</el-button>
        <el-button size="small" :disabled="!total" @click="choose('even')">偶数页</el-button>
        <el-button size="small" :disabled="!total || !!range.error" @click="choose('invert')">反选</el-button>
      </div>
      <p v-if="range.error" class="invalid" role="alert">{{ range.error }}</p>
      <p v-else class="hint">按选择顺序输出，区间内按页码升序排列。重复的页码只保留一次。</p>
      <el-alert v-if="error" type="error" :title="error" :closable="false"><el-button text type="primary" @click="readPage(1, true)">重新读取</el-button></el-alert>
      <div v-else-if="loading" class="hint" role="status">{{ officeMode ? '正在本机排版并读取缩略图…' : '正在读取缩略图…' }}</div>
      <div v-else class="thumb-grid">
        <button v-for="item in thumbnails" :key="item.page" type="button" :aria-pressed="selected.has(item.page)" :disabled="!!range.error" @click="toggle(item.page)">
          <img :src="item.preview" alt="" />
          <span>{{ selected.has(item.page) ? '已选 · ' : '' }}第 {{ item.page }} 页</span>
        </button>
      </div>
      <el-pagination v-if="total > size" :current-page="page" :page-size="size" :total="total" :pager-count="5" layout="prev,pager,next,jumper" small @current-change="readPage($event)" />
    </div>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :disabled="disabled || loading || !!error || !numbers.length" @click="apply">使用选中页（{{ numbers.length }}）</el-button>
    </template>
  </el-dialog>
</template>
<style scoped>
.picker-content {
  display: grid;
  gap: 12px;
  max-height: 66vh;
  overflow: auto;
  padding: 2px;
}
.heading,
.tools {
  display: flex;
  align-items: center;
  gap: 8px;
}
.heading {
  justify-content: space-between;
}
.heading strong {
  max-width: 70%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.heading span {
  font-variant-numeric: tabular-nums;
}
.tools {
  flex-wrap: wrap;
}
.tools .el-input {
  flex: 1 1 220px;
}
.tools .el-button {
  margin: 0;
}
.hint,
.invalid {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: var(--ppx-text-muted);
}
.invalid {
  color: var(--el-color-danger);
}
.thumb-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
.thumb-grid button {
  display: grid;
  justify-items: center;
  gap: 6px;
  background: var(--ppx-bg-base);
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  padding: 8px;
  cursor: pointer;
  color: inherit;
  font: inherit;
}
.thumb-grid button:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}
.thumb-grid button[aria-pressed='true'] {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
}
.thumb-grid img {
  width: 100%;
  height: clamp(110px, 17vh, 180px);
  object-fit: contain;
}
@media (max-width: 600px) {
  .thumb-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
