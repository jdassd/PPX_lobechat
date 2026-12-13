<script setup>
import { useDraft } from '../../../utils/workspace'
import BatchSource from './BatchSource.vue'
import FileReview from './FileReview.vue'
import { openPath, parseExtensions, useFileBatch } from './useFileBatch'

const state = useDraft('file/parts/CopyPanel/state', {
  sourceDir: '',
  targetDir: '',
  keyword: '',
  extensions: '',
  recursive: true,
  conflictPolicy: 'skip'
})
if (state.conflictPolicy === 'overwrite') state.conflictPolicy = 'rename'
const options = () => ({
  sourceDir: state.sourceDir,
  targetDir: state.targetDir,
  keyword: state.keyword,
  extensions: parseExtensions(state.extensions),
  recursive: state.recursive,
  conflictPolicy: state.conflictPolicy
})
const { busy, error, previewing, canExecute, needsPreview, selected, rows, result, choose, execute } = useFileBatch('file_batch_copy', state, options, {
  requireReview: () => false
})
</script>

<template>
  <section class="panel copy-panel">
    <header>
      <h4>批量复制文件</h4>
      <p>保留目录结构，自动排除源目录内的目标文件夹。可直接复制，或先预览并勾选文件。</p>
    </header>
    <el-form :model="state" label-width="105px" :disabled="busy" @submit.prevent>
      <BatchSource v-model:keyword="state.keyword" v-model:extensions="state.extensions" v-model:recursive="state.recursive" :directory="state.sourceDir" @choose="choose('sourceDir')" />
      <el-form-item label="目标目录">
        <div class="field-row">
          <el-input v-model="state.targetDir" placeholder="选择目标目录" :title="state.targetDir" readonly />
          <el-button @click="choose('targetDir')">选择目录</el-button>
        </div>
      </el-form-item>
      <el-form-item label="遇到同名">
        <el-radio-group v-model="state.conflictPolicy">
          <el-radio-button value="skip">跳过</el-radio-button>
          <el-radio-button value="rename">保留两份，自动编号</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" plain :disabled="!state.sourceDir || !state.targetDir" @click="execute(true)">{{ needsPreview ? '重新预览去向' : '预览去向' }}</el-button>
        <el-button type="primary" :disabled="!state.sourceDir || !state.targetDir || !canExecute" @click="execute(false)">{{ previewing ? '复制所选（' + selected.size + '）' : '开始复制' }}</el-button>
        <el-button v-if="result?.copied" text @click="openPath(result.outputDir)">打开目标目录</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <p v-if="needsPreview" class="scope-note">再次复制前请重新预览。上次有失败项时，只会预选仍可处理的失败文件。</p>
    <FileReview v-model:selected="selected" :rows="rows" :disabled="busy" :previewing="previewing" :skipped-links="result?.skippedLinks" :skipped-internal="result?.skippedInternal" />
  </section>
</template>

<style scoped>
.copy-panel .field-row {
  min-width: 0;
  flex-wrap: wrap;
}
.copy-panel .field-row .el-input {
  flex: 1 1 170px;
  min-width: 100px;
}
.scope-note {
  color: var(--ppx-text-muted);
  font-size: 13px;
}
</style>
