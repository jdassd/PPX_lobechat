<script setup>
import { computed, nextTick, ref, toRefs } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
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
const makeCell = (text) => ({ original: text, text, box: null, score: null, reviewed: false })
const makePage = (page) => {
  const columns = page.rows.reduce((count, row) => Math.max(count, row.length), 1)
  const rows = page.rows.map((row) => Array.from({ length: columns }, (_, index) => (row[index] == null || row[index] === '' ? null : makeCell(String(row[index])))))
  for (const meta of page.cells || []) {
    const entry = rows[meta.row - 1]?.[meta.column - 1]
    if (entry) Object.assign(entry, { score: meta.score, box: meta.box })
  }
  return { page: page.page, width: page.width, height: page.height, rotation: page.rotation, unplaced: page.unplaced ?? 0, columns, rows }
}
const editor = useOcrEditor(props.result, () => ({
  pages: props.result.tables.map(makePage),
  cursor: { page: 0, row: 0, column: 0 },
  showSource: true
}))
const { pages, showSource } = toRefs(editor)
const cursor = editor.cursor
const sheet = computed(() => pages.value[cursor.page])
const cell = computed(() => sheet.value?.rows[cursor.row]?.[cursor.column])
const grid = ref(null)
const rowsPerPage = 15
const columnsPerPage = 10
const firstRow = computed(() => Math.floor(cursor.row / rowsPerPage) * rowsPerPage)
const firstColumn = computed(() => Math.floor(cursor.column / columnsPerPage) * columnsPerPage)
const visibleRows = computed(() => sheet.value.rows.slice(firstRow.value, firstRow.value + rowsPerPage))
const visibleColumns = computed(() => Array.from({ length: Math.min(columnsPerPage, sheet.value.columns - firstColumn.value) }, (_, index) => firstColumn.value + index))
const totalRows = computed(() => pages.value.reduce((count, page) => count + page.rows.length, 0))
const columnName = (index) => {
  let result = ''
  for (let number = index + 1; number; number = Math.floor((number - 1) / 26)) result = String.fromCharCode(65 + ((number - 1) % 26)) + result
  return result
}
const coordinate = computed(() => columnName(cursor.column) + (cursor.row + 1))
const needsReview = (entry) => entry?.score != null && entry.score < props.threshold && !entry.reviewed
const pending = computed(() => {
  const result = []
  pages.value.forEach((page, index) => {
    page.rows.forEach((row, rowNumber) => {
      row.forEach((entry, column) => {
        if (needsReview(entry)) result.push({ page: index, row: rowNumber, column })
      })
    })
  })
  return result
})

const place = async (page, row, column, focus = false) => {
  const selected = pages.value[page]
  if (!selected) return
  Object.assign(cursor, {
    page,
    row: Math.max(0, Math.min(row, selected.rows.length - 1)),
    column: Math.max(0, Math.min(column, selected.columns - 1))
  })
  if (!focus) return
  await nextTick()
  const input = grid.value?.querySelector('td.active input')
  input?.focus({ preventScroll: true })
  input?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}
const nextPending = (backward = false) => {
  if (!pending.value.length) return
  const candidates = backward ? [...pending.value].reverse() : pending.value
  const next =
    candidates.find((item) => {
      const comparison = item.page - cursor.page || item.row - cursor.row || item.column - cursor.column
      return backward ? comparison < 0 : comparison > 0
    }) || candidates[0]
  place(next.page, next.row, next.column, true)
}
const update = (row, column, text) => {
  if (props.busy) return
  if (!row[column]) row[column] = makeCell('')
  row[column].text = text
  row[column].reviewed = text !== row[column].original
  emit('edit')
}
const accept = () => {
  if (!cell.value || props.busy) return
  cell.value.reviewed = true
  emit('edit')
  nextPending()
}
const restoreCell = () => {
  if (!cell.value) return
  update(sheet.value.rows[cursor.row], cursor.column, cell.value.original)
}
const advance = (event, row, column) => {
  // Enter also commits a Chinese IME candidate. Only a second Enter advances.
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  place(cursor.page, row + 1, column, true)
}
const rightCell = computed(() => sheet.value?.rows[cursor.row]?.[cursor.column + 1])
const splitText = () => {
  const row = sheet.value?.rows[cursor.row]
  const text = cell.value?.text
  if (props.busy || !row || !text) return
  const offset = grid.value?.querySelector('td.active input')?.selectionStart
  if (!(offset > 0 && offset < text.length)) return ElMessage.warning('请先将光标放在两段文字之间')
  if (cursor.column + 1 >= sheet.value.columns || rightCell.value?.text) return ElMessage.warning('右侧需要一个空格，请先在当前列右侧插入一列')
  update(row, cursor.column, text.slice(0, offset))
  update(row, cursor.column + 1, text.slice(offset))
  place(cursor.page, cursor.row, cursor.column + 1, true)
}
const joinText = () => {
  const row = sheet.value?.rows[cursor.row]
  if (props.busy || !row || !rightCell.value?.text) return
  update(row, cursor.column, (cell.value?.text ?? '') + rightCell.value.text)
  update(row, cursor.column + 1, '')
  place(cursor.page, cursor.row, cursor.column, true)
}
const restructure = async (command) => {
  if (props.busy) return
  const page = sheet.value
  const { row, column } = cursor
  if (command === 'deleteColumn' && page.columns === 1) return ElMessage.warning('至少需要保留一列')
  const prompts = {
    deleteRow: '移除第 ' + (row + 1) + ' 行及其内容？',
    deleteColumn: '移除 ' + columnName(column) + ' 列及其内容？',
    reset: '放弃本页修改，恢复识别时的表格？'
  }
  if (prompts[command]) {
    try {
      await ElMessageBox.confirm(prompts[command], '调整表格', { type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消' })
    } catch {
      return
    }
  }
  if (page !== sheet.value || props.busy) return
  let targetRow = row
  let targetColumn = column
  if (command === 'reset') {
    pages.value[cursor.page] = makePage(props.result.tables[cursor.page])
    targetRow = targetColumn = 0
  } else if (command === 'deleteRow') page.rows.splice(row, 1)
  else if (command === 'deleteColumn') {
    page.rows.forEach((values) => values.splice(column, 1))
    page.columns -= 1
  } else if (command === 'addRow' || command === 'appendRow') {
    targetRow = command === 'appendRow' ? page.rows.length : row
    page.rows.splice(targetRow, 0, Array(page.columns).fill(null))
  } else if (command === 'addColumn' || command === 'addAfter' || command === 'appendColumn') {
    if (page.columns >= 16384) return ElMessage.warning('列数已达到 Excel 工作表上限')
    targetColumn = command === 'appendColumn' ? page.columns : command === 'addAfter' ? column + 1 : column
    page.rows.forEach((values) => values.splice(targetColumn, 0, null))
    page.columns += 1
  } else return
  emit('edit')
  place(cursor.page, targetRow, targetColumn, true)
}
const reviewedTables = () => {
  if (!totalRows.value) throw new Error('请至少保留一行表格数据')
  return pages.value.map((page) => {
    const uncertain = []
    const pendingCells = []
    const rows = page.rows.map((row, rowIndex) =>
      row.map((entry, columnIndex) => {
        if (needsReview(entry)) {
          uncertain.push(entry.text)
          pendingCells.push([rowIndex + 1, columnIndex + 1])
        }
        return entry?.text ?? ''
      })
    )
    return { page: page.page, rotation: page.rotation, rows, uncertain, pendingCells, unplaced: page.unplaced }
  })
}
defineExpose({ reviewedTables })
</script>

<template>
  <section v-if="sheet" class="review">
    <div class="toolbar">
      <strong>{{ pages.length }} 页，共 {{ totalRows }} 行</strong>
      <el-tag effect="plain" :type="pending.length ? 'warning' : 'success'">{{ pending.length }} 个单元格待核对</el-tag>
      <el-button-group v-if="pending.length">
        <el-button size="small" @click="nextPending(true)">上一处</el-button>
        <el-button size="small" @click="nextPending()">下一处</el-button>
      </el-button-group>
      <el-checkbox v-model="showSource">对照原图</el-checkbox>
    </div>
    <el-alert v-if="result.unplaced" :closable="false" type="warning" :title="result.unplaced + ' 段文字缺少有效的定位信息，未自动放入表格。请核对原图并补充。'" />
    <p v-if="result.emptyPages?.length">未识别出表格的原页 {{ result.emptyPages.slice(0, 20).join('、') }}{{ result.emptyPages.length > 20 ? ' 等' : '' }}。可以手动补充，导出 CSV 时会跳过空页。</p>
    <div class="toolbar">
      <el-select v-if="pages.length > 1" :model-value="cursor.page" aria-label="选择表格页" style="width: 215px" @change="place($event, 0, 0)">
        <el-option v-for="(page, index) in pages" :key="page.page" :value="index" :label="'源第 ' + page.page + ' 页 · ' + page.rows.length + ' 行 × ' + page.columns + ' 列'" />
      </el-select>
      <span v-else>当前 {{ sheet.rows.length }} 行 × {{ sheet.columns }} 列</span>
      <span>方向校正 {{ sheet.rotation }}°</span>
      <el-dropdown trigger="click" :disabled="busy" @command="restructure">
        <el-button size="small" :disabled="busy">调整行列 ▾</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="addRow">在当前行上方插入一行</el-dropdown-item>
            <el-dropdown-item command="appendRow">在末尾添加一行</el-dropdown-item>
            <el-dropdown-item command="deleteRow" :disabled="!sheet.rows.length">删除当前行</el-dropdown-item>
            <el-dropdown-item divided command="addColumn">在当前列左侧插入一列</el-dropdown-item>
            <el-dropdown-item command="addAfter">在当前列右侧插入一列</el-dropdown-item>
            <el-dropdown-item command="appendColumn">在末尾添加一列</el-dropdown-item>
            <el-dropdown-item command="deleteColumn" :disabled="sheet.columns <= 1">删除当前列</el-dropdown-item>
            <el-dropdown-item divided command="reset">恢复本页识别结果</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
    <div class="review-layout" :class="{ paired: showSource }">
      <OcrSourcePreview v-if="showSource" :file-path="filePath" :source-version="result.sourceVersion" :page="sheet" :box="cell?.box" :label="cell?.box ? coordinate + ' 对应原文' : '原页'" />
      <div class="editor">
        <div v-if="sheet.rows.length" class="toolbar">
          <strong>{{ coordinate }}</strong>
          <span v-if="cell?.score != null">置信度 {{ confidenceLabel(cell.score, threshold) }}</span>
          <span v-if="cell?.reviewed">{{ cell.text === cell.original ? '已核对' : '已修改' }}</span>
          <el-button v-if="needsReview(cell)" link type="primary" :disabled="busy" @click="accept">确认原文并继续</el-button>
          <el-button v-if="cell?.reviewed" link :disabled="busy" @click="restoreCell">恢复此格</el-button>
          <el-button v-if="(cell?.text?.length ?? 0) > 1" link :disabled="busy" @mousedown.prevent @click="splitText">从光标处分到右格</el-button>
          <el-button v-if="rightCell?.text" link :disabled="busy" @click="joinText">合入右格文字并清空右格</el-button>
        </div>
        <p v-if="cell?.text !== cell?.original" class="original">识别原文 {{ cell.original || '（空）' }}</p>
        <div v-if="visibleRows.length" ref="grid" class="grid">
          <table>
            <thead>
              <tr>
                <th scope="col">行</th>
                <th v-for="column in visibleColumns" :key="column" scope="col">{{ columnName(column) }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, rowIndex) in visibleRows" :key="firstRow + rowIndex">
                <th scope="row">{{ firstRow + rowIndex + 1 }}</th>
                <td v-for="column in visibleColumns" :key="column" :class="{ active: cursor.row === firstRow + rowIndex && cursor.column === column, low: needsReview(row[column]), checked: row[column]?.reviewed }">
                  <input :value="row[column]?.text ?? ''" :title="row[column]?.text || ''" :aria-label="columnName(column) + (firstRow + rowIndex + 1) + (needsReview(row[column]) ? ' 待核对' : '')" :readonly="busy" @focus="place(cursor.page, firstRow + rowIndex, column)" @input="update(row, column, $event.target.value)" @keydown.enter="advance($event, firstRow + rowIndex, column)" />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <el-empty v-else description="当前页没有表格行" :image-size="40">
          <el-button size="small" :disabled="busy" @click="restructure('appendRow')">添加行</el-button>
        </el-empty>
        <div v-if="sheet.rows.length > rowsPerPage" class="toolbar pages">
          <span>行</span>
          <el-pagination size="small" :pager-count="5" :current-page="Math.floor(cursor.row / rowsPerPage) + 1" :page-size="rowsPerPage" :total="sheet.rows.length" layout="prev, pager, next" @current-change="place(cursor.page, ($event - 1) * rowsPerPage, cursor.column, true)" />
        </div>
        <div v-if="sheet.columns > columnsPerPage" class="toolbar pages">
          <span>列</span>
          <el-pagination size="small" :pager-count="5" :current-page="Math.floor(cursor.column / columnsPerPage) + 1" :page-size="columnsPerPage" :total="sheet.columns" layout="prev, pager, next" @current-change="place(cursor.page, cursor.row, ($event - 1) * columnsPerPage, true)" />
        </div>
      </div>
    </div>
    <p>黄色单元格需要核对，绿色表示已确认或修改。输入会按文本保存，保留前导零。上方行列数会随编辑更新。</p>
  </section>
</template>

<style scoped>
.review {
  container-type: inline-size;
  border-block: 1px solid var(--ppx-glass-border);
  margin-top: 18px;
  padding: 12px 0;
}
.toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  min-height: 32px;
  margin-bottom: 8px;
  color: var(--ppx-text-secondary);
  font-size: 13px;
}
.review p,
.pages {
  margin: 8px 0;
  font-size: 12px;
  color: var(--ppx-text-muted);
  line-height: 1.65;
}
.original {
  overflow-wrap: anywhere;
}
.paired {
  display: grid;
  grid-template-columns: minmax(0, 4fr) minmax(0, 6fr);
  gap: 16px;
}
.editor {
  min-width: 0;
}
.grid {
  max-height: 480px;
  overflow: auto;
  overscroll-behavior: contain;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-sm);
}
table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
}
th,
td {
  padding: 0;
  font-size: 13px;
  border-right: 1px solid var(--ppx-glass-border);
  border-bottom: 1px solid var(--ppx-glass-border);
}
th {
  position: sticky;
  min-width: 44px;
  padding: 7px 5px;
  background: var(--ppx-bg-elevated);
  color: var(--ppx-text-secondary);
  z-index: 1;
}
thead th {
  top: 0;
}
th:first-child {
  left: 0;
}
thead th:first-child {
  z-index: 2;
}
td {
  min-width: 116px;
}
td input {
  width: 100%;
  box-sizing: border-box;
  color: var(--ppx-text-primary);
  outline: none;
  background: transparent;
  padding: 9px;
  border: none;
  font: inherit;
}
td.low {
  background: var(--el-color-warning-light-8);
}
td.checked {
  background: var(--el-color-success-light-9);
}
td.active {
  box-shadow: inset 0 0 0 2px var(--el-color-primary);
}
@container (max-width: 720px) {
  .paired {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
