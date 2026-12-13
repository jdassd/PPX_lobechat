<script setup>
import ResultActions from '@/components/shared/ResultActions.vue'
import { openLocal } from './format'

defineProps({
  form: { type: Object, required: true },
  busy: Boolean,
  output: { type: Object, default: null }
})
defineEmits(['choose'])
</script>

<template>
  <el-form :disabled="busy" class="destination" label-position="top">
    <slot />
    <el-form-item label="输出目录">
      <el-input v-model="form.outputDir" clearable placeholder="默认保存到源文件目录">
        <template #append><el-button @click="$emit('choose')">选择</el-button></template>
      </el-input>
    </el-form-item>
    <el-form-item label="输出名称">
      <el-input v-model="form.outputName" clearable placeholder="自动命名，已有文件会保留" />
    </el-form-item>
  </el-form>
  <div class="actions"><slot name="actions" /></div>
  <div v-if="output" class="result" aria-live="polite">
    <strong>已保存 {{ output.outputs?.length || 0 }} 份文件</strong>
    <p v-if="output.sourceEncrypted">
      <span v-if="output.pdfOutput">可搜索 PDF 已沿用原文件的加密和权限设置。</span>
      <span v-if="output.textOutput">TXT 文件未加密。</span>
      <span v-if="output.rowCount != null">导出的表格文件未加密。</span>
    </p>
    <p v-if="output.sourceEncrypted && output.emptyPages?.length">未识别到内容的原页码 {{ output.emptyPages.slice(0, 20).join('、') }}{{ output.emptyPages.length > 20 ? ' 等' : '' }}。</p>
    <el-alert v-if="output.pdfOutput && output.omittedLines" type="warning" :closable="false" :title="'新增文字层 ' + output.writtenLines + ' 行，另有 ' + output.omittedLines + ' 行未能定位或写入，请核对 PDF。'">
      <span v-if="output.omittedPages?.length">涉及第 {{ output.omittedPages.slice(0, 20).join('、') }}{{ output.omittedPages.length > 20 ? ' 等' : '' }} 页。</span>
      <span v-if="output.textOutput">完整文字已另存到文本文件。</span>
    </el-alert>
    <p v-if="output.pendingReviewCount">
      本次导出仍有 {{ output.pendingReviewCount }} {{ output.rowCount == null ? '行文字' : '个单元格' }}待核对。<span v-if="output.markedCells">Excel 中已用浅黄色标出 {{ output.markedCells }} 格。</span>
    </p>
    <p v-if="output.unplaced">原图有 {{ output.unplaced }} 段文字未能自动放入表格，请核对是否已经补齐。</p>
    <p v-if="output.overlapPages?.length">以下原页已有文字，写入 OCR 层后可能出现重复内容。请核对第 {{ output.overlapPages.slice(0, 20).join('、') }}{{ output.overlapPages.length > 20 ? ' 等' : '' }} 页。</p>
    <p v-if="output.protectedCells">已为 {{ output.protectedCells }} 个可能被表格软件当作公式的 CSV 字段添加英文单引号。</p>
    <el-button v-for="path in output.outputs || []" :key="path" link type="primary" class="file" @click="openLocal(path)">{{ path }}</el-button>
    <ResultActions :assets="output.outputAssets || []" />
  </div>
</template>

<style scoped>
.destination {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
  gap: 0 16px;
  margin: 16px 0 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.actions :deep(.el-button) {
  margin-left: 0;
}
.result {
  border-top: 1px solid var(--ppx-glass-border);
  padding-top: 14px;
  margin-top: 14px;
}
.file {
  display: block;
  height: auto;
  text-align: left;
  white-space: normal;
  overflow-wrap: anywhere;
  margin: 8px 0;
}
</style>
