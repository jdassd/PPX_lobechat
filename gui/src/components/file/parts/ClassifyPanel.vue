<script setup>
import { useDraft } from '../../../utils/workspace'
import BatchSource from './BatchSource.vue'
import FileReview from './FileReview.vue'
import HistoryPicker from './HistoryPicker.vue'
import { openPath, parseExtensions, useFileBatch } from './useFileBatch'

const state = useDraft('file/parts/ClassifyPanel/state', {
  directory: '',
  targetDir: '',
  keyword: '',
  extensions: '',
  mode: 'type',
  typeMap: '',
  dateFormat: '%Y-%m',
  operation: 'copy',
  recursive: true,
  conflictPolicy: 'rename',
  history: null
})
if (state.conflictPolicy === 'overwrite') state.conflictPolicy = 'rename'
if (Array.isArray(state.typeMap)) state.typeMap = JSON.stringify(state.typeMap)
const options = () => ({
  directory: state.directory,
  targetDir: state.targetDir,
  mode: state.mode,
  ...(state.mode === 'type' && state.typeMap ? { typeMap: state.typeMap } : {}),
  ...(state.mode === 'date' ? { dateFormat: state.dateFormat } : {}),
  operation: state.operation,
  keyword: state.keyword,
  extensions: parseExtensions(state.extensions),
  recursive: state.recursive,
  conflictPolicy: state.conflictPolicy
})
const { busy, error, previewing, canExecute, needsPreview, selected, rows, result, recent, choose, execute, undo } = useFileBatch('file_auto_classify', state, options, {
  undoMethod: 'file_classify_undo',
  requireReview: () => state.operation === 'move',
  confirmation: (count) =>
    state.operation === 'move' && {
      title: '确认移动分类',
      message: '将已选的 ' + count + ' 份文件移入分类目录，原位置不再保留副本。',
      action: '移动文件'
    }
})
</script>

<template>
  <section class="panel classify-panel">
    <header>
      <h4>自动分类文件</h4>
      <p>复制时保留原件。移动前请先预览，可以逐份取消勾选，处理后可以撤销。</p>
    </header>
    <el-form :model="state" label-width="105px" :disabled="busy" @submit.prevent>
      <BatchSource v-model:keyword="state.keyword" v-model:extensions="state.extensions" v-model:recursive="state.recursive" :directory="state.directory" @choose="choose('directory')" />
      <el-form-item label="目标目录">
        <div class="field-row">
          <el-input v-model="state.targetDir" :title="state.targetDir" placeholder="留空则在源目录创建 _classified" readonly />
          <el-button @click="choose('targetDir')">选择目录</el-button>
          <el-button v-if="state.targetDir" text @click="state.targetDir = ''">恢复默认</el-button>
        </div>
      </el-form-item>
      <el-form-item label="分类依据">
        <el-radio-group v-model="state.mode">
          <el-radio-button value="type">文件类型</el-radio-button>
          <el-radio-button value="size">文件大小</el-radio-button>
          <el-radio-button value="date">修改日期</el-radio-button>
        </el-radio-group>
        <small v-if="state.mode === 'type'">{{ state.typeMap ? '使用自定义分类，未匹配的文件按扩展名分组。' : '常用文件按图片、文档、音频等分类，其他类型按扩展名分组。' }}</small>
        <small v-if="state.mode === 'size'">按小于 1 MB、1 至 10 MB、10 至 100 MB、100 MB 及以上分组，临界值计入较大一组。</small>
      </el-form-item>
      <el-form-item v-if="state.mode === 'type'" label="自定义分类">
        <details class="type-rules" :open="!!state.typeMap">
          <summary>{{ state.typeMap ? '查看或修改规则' : '按扩展名指定分类目录' }}</summary>
          <el-input v-model="state.typeMap" type="textarea" :autosize="{ minRows: 2, maxRows: 8 }" :placeholder="'合同 = pdf,docx\n设计图 = psd,ai,svg'" aria-label="自定义分类规则" />
          <small>每行一条，从上到下取第一条匹配的规则。留空使用默认分类。</small>
          <el-button v-if="state.typeMap" text @click="state.typeMap = ''">恢复默认分类</el-button>
        </details>
      </el-form-item>
      <el-form-item v-if="state.mode === 'date'" label="日期粒度">
        <el-radio-group v-model="state.dateFormat">
          <el-radio-button value="%Y">年</el-radio-button>
          <el-radio-button value="%Y-%m">月</el-radio-button>
          <el-radio-button value="%Y-%m-%d">日</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="操作方式">
        <el-radio-group v-model="state.operation">
          <el-radio-button value="copy">复制</el-radio-button>
          <el-radio-button value="move">移动</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="遇到同名">
        <el-radio-group v-model="state.conflictPolicy">
          <el-radio-button value="skip">跳过</el-radio-button>
          <el-radio-button value="rename">保留两份，自动编号</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item>
        <el-button type="primary" plain :disabled="!state.directory" @click="execute(true)">{{ needsPreview ? '重新预览分类' : '预览分类' }}</el-button>
        <el-button type="primary" :disabled="!state.directory || !canExecute" @click="execute(false)">{{ state.operation === 'move' ? '移动' : '复制' }}分类{{ previewing ? '（' + selected.size + '）' : '' }}</el-button>
        <el-button v-if="recent" type="warning" plain @click="undo()">撤销上次分类</el-button>
        <HistoryPicker kind="classify" :directory="state.directory" :disabled="busy" @choose="undo" />
        <el-button v-if="!previewing && result?.operations?.length" text @click="openPath(result.outputDir)">打开目标目录</el-button>
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <p v-if="needsPreview" class="scope-note">再次分类前请重新预览。上次有失败项时，只会预选仍可处理的失败文件。</p>
    <div v-if="result?.categories?.length" class="categories">
      <span>{{ previewing ? '全部可处理文件' : '已处理文件' }}</span>
      <el-tag v-for="item in result.categories" :key="item.label" effect="plain" type="info">{{ item.label }} · {{ item.count }}</el-tag>
    </div>
    <FileReview v-model:selected="selected" :rows="rows" :disabled="busy" :previewing="previewing" :skipped-links="result?.skippedLinks" :skipped-internal="result?.skippedInternal" target-label="分类去向" />
  </section>
</template>

<style scoped>
.classify-panel .field-row {
  flex-wrap: wrap;
  min-width: 0;
}
.scope-note {
  color: var(--ppx-text-muted);
  font-size: 13px;
}
.type-rules {
  width: 100%;
}
.type-rules summary {
  cursor: pointer;
  color: var(--el-color-primary);
}
.type-rules small {
  display: block;
}
.classify-panel .field-row .el-input {
  flex: 1 1 170px;
  min-width: 100px;
}
.classify-panel small,
.categories {
  width: 100%;
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
  margin-top: 6px;
}
.categories {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}
</style>
