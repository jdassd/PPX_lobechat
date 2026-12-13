<script setup>
import { computed, nextTick, ref, toRefs } from 'vue'
import { ElMessage } from 'element-plus'
import OcrSourcePreview from './OcrSourcePreview.vue'
import { confidenceLabel } from './format'
import { useOcrEditor } from './useOcrSession'

const props = defineProps({
  result: { type: Object, required: true },
  filePath: { type: String, required: true },
  threshold: { type: Number, default: 0.8 },
  busy: Boolean
})
const emit = defineEmits(['edit'])
const { pages, pageNumber, lineIndex } = toRefs(
  useOcrEditor(props.result, () => ({
    pages: (props.result.pages || [props.result]).map((page) => ({
      page: page.page || 1,
      rotation: page.rotation || 0,
      embedded: Boolean(page.embedded),
      width: page.width,
      height: page.height,
      lines: page.lines.map((line) => ({ ...line, original: line.text, reviewed: Boolean(line.reviewed) }))
    })),
    pageNumber: 1,
    lineIndex: 0
  }))
)
const selectedPage = computed(() => pages.value[pageNumber.value - 1])
const selectedLine = computed(() => selectedPage.value?.lines[lineIndex.value])
const linePageSize = 15
const start = computed(() => Math.floor(lineIndex.value / linePageSize) * linePageSize)
const display = computed(() => selectedPage.value?.lines.slice(start.value, start.value + linePageSize) || [])
const list = ref(null)
const isLow = (line) => line.score != null && line.score < props.threshold
const pending = computed(() => {
  const items = []
  pages.value.forEach((page, index) => {
    if (page.embedded) return
    page.lines.forEach((line, row) => {
      if (!line.reviewed && isLow(line)) items.push({ page: index + 1, row })
    })
  })
  return items
})
const goTo = async (page, row) => {
  pageNumber.value = page
  lineIndex.value = row
  await nextTick()
  const target = list.value?.querySelector('[data-active="true"]')
  if (target && list.value) list.value.scrollTop = target.offsetTop - list.value.clientHeight / 2
}
const nextPending = (backward = false) => {
  if (!pending.value.length) return
  const items = backward ? [...pending.value].reverse() : pending.value
  const next =
    items.find((item) => {
      const direction = item.page === pageNumber.value ? item.row - lineIndex.value : item.page - pageNumber.value
      return backward ? direction < 0 : direction > 0
    }) || items[0]
  goTo(next.page, next.row)
}
const update = (line, value) => {
  line.text = value
  line.reviewed = value !== line.original
  emit('edit')
}
const accept = (line, index) => {
  lineIndex.value = start.value + index
  line.reviewed = true
  emit('edit')
  nextPending()
}
const copyPage = async () => {
  try {
    await navigator.clipboard.writeText(
      selectedPage.value.lines
        .map((line) => line.text)
        .filter((text) => text.trim())
        .join('\n')
    )
    ElMessage.success('本页文字已复制')
  } catch {
    ElMessage.warning('无法写入剪贴板，请导出文本文件')
  }
}
const reviewedPages = () =>
  pages.value.map((page) => ({
    page: page.page,
    width: page.width,
    height: page.height,
    rotation: page.rotation,
    embedded: page.embedded,
    lines: page.embedded ? [] : page.lines.map(({ box, text, score, reviewed }) => ({ box, text, score, reviewed }))
  }))
defineExpose({ reviewedPages })
</script>

<template>
  <section v-if="selectedPage" class="text-review">
    <div class="toolbar">
      <strong>{{ result.pageCount }} 页 · {{ result.lineCount }} 行</strong>
      <span v-if="result.confidenceSampleCount">OCR 平均置信度 {{ confidenceLabel(result.averageConfidence) }}</span>
      <el-tag :type="pending.length ? 'warning' : 'success'" effect="plain">{{ pending.length }} 行待核对</el-tag>
      <el-button-group v-if="pending.length">
        <el-button size="small" @click="nextPending(true)">上一处</el-button>
        <el-button size="small" @click="nextPending()">下一处</el-button>
      </el-button-group>
    </div>
    <p v-if="result.emptyPages?.length">未读出文字的页码 {{ result.emptyPages.slice(0, 20).join('、') }}{{ result.emptyPages.length > 20 ? ' 等' : '' }}</p>
    <p v-if="result.reusedPages?.length">已直接提取 {{ result.reusedPages.length }} 页原有文字，这些页面不计入 OCR 置信度。</p>
    <p v-if="result.overlapPages?.length" class="warning">有 {{ result.overlapPages.length }} 页已含文字层，再写入 OCR 结果可能产生重复文字。可启用“已含文字的页面直接提取文字”后重新识别。</p>
    <div class="toolbar">
      <el-select v-if="pages.length > 1" :model-value="pageNumber" style="width: 210px" aria-label="选择识别页" @change="goTo($event, 0)">
        <el-option v-for="(page, index) in pages" :key="page.page" :value="index + 1" :label="'第 ' + page.page + ' 页 · ' + (page.embedded ? '原有文字' : page.lines.length + ' 行')" />
      </el-select>
      <span>方向校正 {{ selectedPage.rotation }}°</span>
      <el-button text :disabled="!selectedPage.lines.length" @click="copyPage">复制本页文字</el-button>
    </div>
    <p>{{ selectedPage.embedded ? '原有文字层只读，保留源 PDF 中的可见文字。' : '点击文字行对照原图，直接输入更正内容。清空该行可从导出文字中移除，原图保持不变。' }}</p>
    <div class="review-layout">
      <OcrSourcePreview :file-path="filePath" :source-version="result.sourceVersion" :page="selectedPage" :box="selectedLine?.box" :label="selectedLine ? '第 ' + (lineIndex + 1) + ' 行原文' : '原页'" />
      <div class="editor">
        <el-pagination v-if="selectedPage.lines.length" :current-page="Math.floor(lineIndex / linePageSize) + 1" :page-size="linePageSize" :total="selectedPage.lines.length" :pager-count="5" size="small" layout="prev, pager, next" @current-change="goTo(pageNumber, ($event - 1) * linePageSize)" />
        <div ref="list" class="line-list">
          <div v-for="(line, index) in display" :key="start + index" class="text-line" :class="{ active: lineIndex === start + index, low: isLow(line) && !line.reviewed }" :data-active="lineIndex === start + index" @click="lineIndex = start + index">
            <div class="toolbar">
              <span>第 {{ start + index + 1 }} 行</span>
              <span v-if="line.score != null">{{ confidenceLabel(line.score, threshold) }}</span>
              <span v-if="line.text !== line.original">{{ line.text.trim() ? '已修改' : '已移除' }}</span>
              <span v-else-if="line.reviewed">已核对</span>
              <el-button v-if="!selectedPage.embedded && isLow(line) && !line.reviewed" link type="primary" :disabled="busy" @click.stop="accept(line, index)">确认原文</el-button>
              <el-button v-if="line.reviewed" link :disabled="busy" @click="update(line, line.original)">恢复</el-button>
            </div>
            <el-input type="textarea" :model-value="line.text" :readonly="selectedPage.embedded || busy" :autosize="{ minRows: 1, maxRows: 5 }" :aria-label="'第 ' + (start + index + 1) + ' 行文字'" @focus="lineIndex = start + index" @update:model-value="update(line, $event)" />
          </div>
          <el-empty v-if="!selectedPage.lines.length" :image-size="52" description="本页未识别到文字" />
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.text-review {
  container-type: inline-size;
  padding: 12px 0 8px;
  border-block: 1px solid var(--ppx-glass-border);
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 12px;
  margin-bottom: 8px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.text-review p {
  color: var(--ppx-text-muted);
  line-height: 1.6;
  margin: 8px 0;
  font-size: 13px;
}
.text-review p.warning {
  color: var(--el-color-warning-dark-2);
}
.review-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
}
.line-list {
  position: relative;
  margin-top: 8px;
  max-height: 480px;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.text-line {
  padding: 8px;
  border-left: 3px solid transparent;
}
.text-line.active {
  border-left-color: var(--el-color-primary);
  background: var(--ppx-bg-active);
}
.text-line.low {
  background: var(--el-color-warning-light-9);
}
.text-line .toolbar {
  font-size: 12px;
  min-height: 20px;
  margin-bottom: 4px;
}
@container (max-width: 690px) {
  .review-layout {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
