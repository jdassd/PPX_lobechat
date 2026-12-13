<script setup>
import { useDraft } from '../../../utils/workspace'
import BatchSource from './BatchSource.vue'
import FileReview from './FileReview.vue'
import { parseExtensions, useFileBatch } from './useFileBatch'

const emit = defineEmits(['recycle'])
const state = useDraft('file/parts/DeletePanel/state', {
  directory: '',
  keyword: '',
  extensions: '',
  recursive: true
})
const options = () => ({
  directory: state.directory,
  keyword: state.keyword,
  extensions: parseExtensions(state.extensions),
  recursive: state.recursive,
  deletePolicy: 'recycle'
})
const { busy, error, previewing, canExecute, selected, rows, result, choose, execute } = useFileBatch('file_batch_delete', state, options, {
  confirmation: (count) => ({
    title: '确认移入回收目录',
    message: '将已选的 ' + count + ' 份文件移入源目录下的 .ppx_recycle。可在回收与恢复中找回。',
    action: '移入回收目录'
  })
})
</script>

<template>
  <section class="panel">
    <header>
      <h4>按条件移入回收目录</h4>
      <p>先预览再勾选。文件暂存于源目录的 .ppx_recycle 中，清理回收批次前仍占用磁盘空间。</p>
    </header>
    <el-form :model="state" label-width="105px" :disabled="busy" @submit.prevent>
      <BatchSource v-model:keyword="state.keyword" v-model:extensions="state.extensions" v-model:recursive="state.recursive" :directory="state.directory" @choose="choose('directory')" />
      <el-form-item>
        <el-button type="primary" plain :disabled="!state.directory" @click="execute(true)">预览删除列表</el-button>
        <el-button type="danger" :disabled="!canExecute" @click="execute(false)">移入回收目录{{ previewing ? '（' + selected.size + '）' : '' }}</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <div v-if="result?.deleted" class="recycle-result">
      <strong>已回收 {{ result.deleted }} 项 · {{ result.sizeText }}</strong>
      <el-button type="primary" plain @click="emit('recycle', { directory: state.directory, id: result.id })">查看或恢复本批文件</el-button>
    </div>
    <FileReview v-model:selected="selected" :rows="rows" :disabled="busy" :previewing="previewing" :skipped-links="result?.skippedLinks" :skipped-internal="result?.skippedInternal" hide-target :source-label="previewing ? '待回收文件' : '未完成文件'" />
  </section>
</template>

<style scoped>
.recycle-result {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  font-size: 13px;
}
</style>
