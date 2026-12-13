<script setup>
import { computed, ref, watch } from 'vue'
import { useDraft } from '@/utils/workspace'
import { usePdfOperation, usePdfPath } from './usePdfOperation'
import { usePdfPages } from './usePdfPages'
import SourceConversion from '@/components/shared/SourceConversion.vue'
import PdfResults from './PdfResults.vue'

const form = useDraft('pdf/parts/PageWorkbenchPanel/form', {
  filePath: '',
  password: '',
  outputDir: '',
  outputName: '',
  addPageNumbers: false,
  pageNumberStart: 1,
  pageNumberSkip: 0,
  pageNumberSize: 10,
  pageNumberFormat: 'number',
  pageNumberPosition: 'bottom-center'
})
const { inputFile, choosePdf, chooseOutput } = usePdfPath(form, 'pdf/pages', 'pages')
const { sourceSignature, sourceCount, pages, thumbnails, pageIndex, pageSize, firstIndex, visiblePages, loading, loadingThumbs, loadingOrientation, previewError, loadPages, loadVisible, range, selected, selectedSet, selectRange, selectPreset, toggle, canUndo, canRedo, undo, redo, restore, reverse, remove, rotate, move, moveTarget, moveSelected, dragPage, drop } = usePdfPages(form)
const pickAndLoad = async () => {
  if (await choosePdf()) await loadPages()
}

const presets = [
  ['all', '全部页面'],
  ['visible', '本屏页面'],
  ['odd', '原奇数页'],
  ['even', '原偶数页'],
  ['landscape', '当前横向页'],
  ['portrait', '当前纵向页'],
  ['invert', '反选'],
  ['none', '清空选择']
]
const positions = [
  ['bottom-center', '底部居中'],
  ['bottom-left', '底部左侧'],
  ['bottom-right', '底部右侧'],
  ['top-center', '顶部居中'],
  ['top-left', '顶部左侧'],
  ['top-right', '顶部右侧']
]
const scope = ref('all')
watch(sourceSignature, () => {
  scope.value = 'all'
})
const outputPages = computed(() => (scope.value === 'all' ? pages.value : pages.value.filter((page) => selectedSet.value.has(page.originalPage))))
const { shared, result, error, run } = usePdfOperation(() => ({
  method: 'pdf_page_workbench',
  inputAssets: [inputFile.value],
  options: {
    filePath: form.filePath,
    password: form.password,
    outputDir: form.outputDir,
    outputName: form.outputName,
    sourceSignature: sourceSignature.value,
    pageOrder: outputPages.value.map((page) => page.originalPage),
    rotations: Object.fromEntries(outputPages.value.filter((page) => page.rotateBy).map((page) => [String(page.originalPage), page.rotateBy])),
    separatePages: scope.value === 'separate',
    addPageNumbers: form.addPageNumbers,
    pageNumberStart: form.pageNumberStart,
    pageNumberSkip: form.pageNumberSkip,
    pageNumberSize: form.pageNumberSize,
    pageNumberFormat: form.pageNumberFormat,
    pageNumberPosition: form.pageNumberPosition
  }
}))
</script>

<template>
  <section class="panel page-workbench">
    <header class="panel-header-flex">
      <div>
        <h4>PDF 页面工作台</h4>
        <p>拖动缩略图重排，按住 Shift 点击可连续选择。导出时沿用当前顺序和旋转角度。</p>
      </div>
      <el-button :loading="loading" @click="pickAndLoad">选择 PDF</el-button>
    </header>
    <el-form label-position="top" @submit.prevent>
      <div class="path-row">
        <el-input v-model="form.filePath" placeholder="选择 PDF 文件" aria-label="源 PDF" @change="loadPages" />
        <el-input v-model="form.password" type="password" show-password autocomplete="new-password" placeholder="源文件密码（如有）" aria-label="源文件密码" @keyup.enter="loadPages" />
      </div>
      <span v-if="form.password" class="pdf-note">导出的文件不继承源 PDF 的密码。</span>
      <div class="page-toolbar">
        <strong>原 {{ sourceCount }} 页 → 保留 {{ pages.length }} 页</strong>
        <el-button size="small" :disabled="!canUndo" @click="undo">撤销</el-button>
        <el-button size="small" :disabled="!canRedo" @click="redo">重做</el-button>
        <el-button size="small" :disabled="pages.length < 2" @click="reverse">整本倒序</el-button>
        <el-button size="small" :disabled="!pages.length" @click="restore">恢复原顺序</el-button>
        <el-button size="small" :disabled="!form.filePath" :loading="loading" @click="loadPages">重新载入</el-button>
        <SourceConversion v-if="form.filePath" :files="[inputFile || form.filePath]" :disabled="loading" />
      </div>
      <el-alert v-if="previewError" :title="previewError" type="error" :closable="false">
        <el-button v-if="pages.length" link type="primary" @click="loadVisible">重试缩略图</el-button>
      </el-alert>

      <template v-if="pages.length">
        <div class="selection-row">
          <el-input v-model="range" class="range-input" placeholder="原页码范围：1-8,12" aria-label="原页码范围" clearable @keyup.enter="selectRange" />
          <el-button @click="selectRange">批选</el-button>
          <el-dropdown trigger="click" @command="selectPreset">
            <el-button :loading="loadingOrientation">快速选择 ▾</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-for="item in presets" :key="item[0]" :command="item[0]" :divided="item[0] === 'invert'">{{ item[1] }}</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <span class="selection-count" aria-live="polite">已选 {{ selected.length }} 页</span>
          <el-button v-if="selected.length" text size="small" @click="selectPreset('none')">清空</el-button>
        </div>
        <div v-if="selected.length" class="page-toolbar selected-actions">
          <el-button size="small" @click="rotate(selected, -90)">向左旋转</el-button>
          <el-button size="small" title="顺时针旋转 90°" @click="rotate(selected)">旋转所选</el-button>
          <el-button size="small" type="danger" plain :disabled="selected.length === pages.length" @click="remove(selected)">删除所选 {{ selected.length }}</el-button>
          <span>移至第</span>
          <el-input-number v-model="moveTarget" size="small" aria-label="移动目标位置" :precision="0" :min="1" :max="pages.length - selected.length + 1" />
          <el-button size="small" :disabled="!moveTarget || selected.length === pages.length" @click="moveSelected">移动</el-button>
        </div>
        <el-pagination v-if="pages.length > pageSize" v-model:current-page="pageIndex" small :pager-count="5" :page-size="pageSize" :total="pages.length" layout="prev, pager, next, jumper" />
        <div class="page-grid" :aria-busy="loadingThumbs">
          <article v-for="(page, index) in visiblePages" :key="page.originalPage" class="page-card" :class="{ selected: selectedSet.has(page.originalPage) }" draggable="true" @dragstart="dragPage = page.originalPage" @dragend="dragPage = null" @dragover.prevent @drop.stop.prevent="drop(firstIndex + index)">
            <button type="button" class="thumb-wrap" :aria-label="'选择原第 ' + page.originalPage + ' 页'" :aria-pressed="selectedSet.has(page.originalPage)" @click="toggle(page.originalPage, $event.shiftKey)">
              <img v-if="thumbnails.has(page.originalPage)" :src="thumbnails.get(page.originalPage)" draggable="false" alt="" :style="{ transform: 'rotate(' + page.rotateBy + 'deg)' }" />
              <span v-else>{{ loadingThumbs ? '正在加载缩略图' : '暂无缩略图' }}</span>
            </button>
            <el-checkbox :model-value="selectedSet.has(page.originalPage)" @change="toggle(page.originalPage)">原第 {{ page.originalPage }} 页</el-checkbox>
            <small
              >新第 {{ firstIndex + index + 1 }} 页<span v-if="page.rotateBy"> · 旋转 {{ page.rotateBy }}°</span></small
            >
            <div class="page-actions">
              <el-button text size="small" aria-label="前移一页" :disabled="firstIndex + index === 0" @click="move(firstIndex + index, -1)">←</el-button>
              <el-button text size="small" @click="rotate([page.originalPage])">旋转</el-button>
              <el-button text size="small" aria-label="后移一页" :disabled="firstIndex + index === pages.length - 1" @click="move(firstIndex + index, 1)">→</el-button>
              <el-button text size="small" type="danger" :disabled="pages.length === 1" @click="remove([page.originalPage])">删除</el-button>
            </div>
          </article>
        </div>
      </template>
      <el-empty v-else-if="!previewError" :image-size="60" :description="loading ? '正在载入页面' : '选择 PDF 后显示页面缩略图'" />

      <div v-if="pages.length" class="export-options">
        <el-radio-group v-model="scope" aria-label="导出范围">
          <el-radio-button label="all">保留全部 {{ pages.length }} 页</el-radio-button>
          <el-radio-button label="selected">只提取所选</el-radio-button>
          <el-radio-button label="separate">所选每页一份</el-radio-button>
        </el-radio-group>
        <el-checkbox v-model="form.addPageNumbers">添加页码</el-checkbox>
      </div>
      <div v-if="pages.length && form.addPageNumbers" class="number-options">
        <el-form-item label="跳过封面页数"><el-input-number v-model="form.pageNumberSkip" :min="0" :max="Math.max(0, outputPages.length - 1)" :precision="0" /></el-form-item>
        <el-form-item label="起始编号"><el-input-number v-model="form.pageNumberStart" :min="0" :precision="0" /></el-form-item>
        <el-form-item label="字号"><el-input-number v-model="form.pageNumberSize" :min="6" :max="48" /></el-form-item>
        <el-form-item label="位置">
          <el-select v-model="form.pageNumberPosition"><el-option v-for="item in positions" :key="item[0]" :value="item[0]" :label="item[1]" /></el-select>
        </el-form-item>
        <el-form-item label="格式">
          <el-select v-model="form.pageNumberFormat"><el-option label="仅页码" value="number" /><el-option label="页码 / 总页数" value="total" /></el-select>
        </el-form-item>
      </div>
      <div class="path-row output-row">
        <el-input v-model="form.outputDir" placeholder="输出目录" aria-label="输出目录">
          <template #append><el-button @click="chooseOutput">选择</el-button></template>
        </el-input>
        <el-input v-model="form.outputName" :placeholder="scope === 'separate' ? '文件名前缀' : '输出文件名'" aria-label="输出文件名" />
      </div>
      <div class="footer-actions">
        <span v-if="pages.length" class="pdf-note">{{ !outputPages.length ? '请先选择页面' : '将导出 ' + outputPages.length + ' 页，共 ' + (scope === 'separate' ? outputPages.length : 1) + ' 份 PDF' }}</span>
        <el-button type="primary" :loading="shared.loading" :disabled="!outputPages.length || loadingOrientation" @click="run">生成新 PDF</el-button>
      </div>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
    </el-form>
    <PdfResults :result="result" />
  </section>
</template>

<style scoped>
.page-toolbar,
.selection-row,
.footer-actions,
.export-options {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0;
}
.page-workbench .el-button + .el-button {
  margin-left: 0;
}
.path-row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 10px;
}
.page-toolbar,
.selection-count {
  font-size: 13px;
  color: var(--ppx-text-secondary);
}
.page-toolbar strong,
.footer-actions span {
  margin-right: auto;
}
.selected-actions {
  padding: 9px;
  border-radius: var(--ppx-radius-sm);
  background: var(--ppx-bg-active);
}
.selected-actions > span,
.selection-count {
  margin-left: auto;
}
.range-input {
  width: min(180px, 100%);
}
.page-workbench .el-pagination {
  flex-wrap: wrap;
  margin: 8px 0;
}
.page-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 100%), 1fr));
  gap: 10px;
  max-height: clamp(250px, 45vh, 480px);
  overflow: auto;
  padding: 3px;
  overscroll-behavior: contain;
}
.page-card {
  min-width: 0;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  padding: 8px;
  display: flex;
  flex-direction: column;
  background: var(--ppx-bg-base);
}
.page-card.selected {
  background: var(--ppx-bg-active);
  border-color: var(--accent);
}
.thumb-wrap {
  padding: 0;
  aspect-ratio: 1;
  display: grid;
  place-items: center;
  overflow: hidden;
  background: #fff;
  color: #55616f;
  border-radius: var(--ppx-radius-sm);
  border: 0;
  cursor: pointer;
}
.thumb-wrap:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
}
.thumb-wrap img {
  object-fit: contain;
  width: 100%;
  height: 100%;
  min-height: 0;
  min-width: 0;
}
.page-card small {
  color: var(--ppx-text-muted);
}
.page-actions {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  margin-top: 4px;
}
.page-actions .el-button {
  padding: 5px;
}
.number-options {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(152px, 1fr));
  gap: 0 10px;
}
.number-options .el-input-number,
.number-options .el-select {
  width: 100%;
}
.footer-actions {
  justify-content: flex-end;
}
@container (max-width: 540px) {
  .path-row {
    grid-template-columns: 1fr;
  }
}
</style>
