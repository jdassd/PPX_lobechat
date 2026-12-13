<script setup>
import { computed } from 'vue'
import { useDraft } from '../../../utils/workspace'
import BatchSource from './BatchSource.vue'
import FileReview from './FileReview.vue'
import HistoryPicker from './HistoryPicker.vue'
import { parseExtensions, useFileBatch } from './useFileBatch'

const state = useDraft('file/parts/RenamePanel/state', {
  directory: '',
  keyword: '',
  extensions: '',
  recursive: false,
  rule: 'sequence',
  prefix: 'FILE_',
  start: 1,
  increment: 1,
  padding: 3,
  search: '',
  pattern: '',
  replace: '',
  template: '{date}_{name}',
  scope: 'stem',
  textCase: 'lower',
  caseSensitive: true,
  replaceAll: true,
  dateSource: 'now',
  history: null
})
const sequence = computed(() => ['sequence', 'timestamp', 'template'].includes(state.rule))
const replace = computed(() => ['replace', 'regex'].includes(state.rule))
const presetTemplates = [
  { label: '日期和序号', value: '{date}_{index:3}' },
  { label: '日期和原名', value: '{date}_{name}' },
  { label: '所在目录和原名', value: '{folder}_{name}' },
  { label: '原名加备份后缀', value: '{name}_backup' },
  { label: '四位序号', value: 'IMG_{index:4}' },
  { label: '年月日时分秒', value: '{datetime}_{index}' },
  { label: '年月和原名', value: '{year}{month}_{name}' }
]
const regexExamples = [
  { label: '空格转下划线', pattern: '\\s+', replace: '_' },
  { label: '去掉括号内容', pattern: '\\([^)]*\\)', replace: '' },
  { label: '去掉开头数字', pattern: '^\\d+[._-]?', replace: '' },
  { label: '非英数转下划线', pattern: '[^a-zA-Z0-9]', replace: '_' }
]
const buildParams = () => {
  if (sequence.value) {
    const numbers = { start: state.start, increment: state.increment, padding: state.padding }
    if (state.rule === 'sequence') return { ...numbers, prefix: state.prefix }
    return { ...numbers, dateSource: state.dateSource, ...(state.rule === 'template' ? { template: state.template } : {}) }
  }
  if (state.rule === 'case') return { scope: state.scope, textCase: state.textCase }
  return {
    ...(state.rule === 'regex' ? { pattern: state.pattern } : { search: state.search }),
    scope: state.scope,
    replace: state.replace,
    caseSensitive: state.caseSensitive,
    replaceAll: state.replaceAll
  }
}
const options = () => ({
  directory: state.directory,
  keyword: state.keyword,
  extensions: parseExtensions(state.extensions),
  recursive: state.recursive,
  rule: state.rule,
  ruleParams: buildParams(),
  conflictPolicy: 'skip'
})
const { busy, error, previewing, canExecute, selected, rows, result, recent, choose, execute, undo } = useFileBatch('file_batch_rename', state, options, {
  undoMethod: 'file_batch_rename_undo',
  confirmation: (count) => ({
    title: '确认批量重命名',
    message: '按预览名称重命名已选的 ' + count + ' 份文件。取消勾选不会改变其余文件的序号。',
    action: '执行改名'
  })
})
const invalidRule = computed(() => (state.rule === 'replace' && !state.search) || (state.rule === 'regex' && !state.pattern) || (state.rule === 'template' && !state.template) || (sequence.value && [state.start, state.increment, state.padding].some((value) => !Number.isInteger(value))))
</script>

<template>
  <section class="panel rename-panel">
    <header>
      <h4>批量重命名</h4>
      <p>按路径排序，先预览再勾选。名称冲突自动跳过，处理后可以撤销。</p>
    </header>
    <el-form :model="state" label-width="105px" :disabled="busy" @submit.prevent>
      <BatchSource v-model:keyword="state.keyword" v-model:extensions="state.extensions" v-model:recursive="state.recursive" :directory="state.directory" @choose="choose('directory')" />
      <el-form-item label="规则">
        <el-radio-group v-model="state.rule">
          <el-radio-button value="sequence">序号</el-radio-button>
          <el-radio-button value="timestamp">时间戳</el-radio-button>
          <el-radio-button value="replace">替换</el-radio-button>
          <el-radio-button value="template">模板</el-radio-button>
          <el-radio-button value="regex">正则</el-radio-button>
          <el-radio-button value="case">大小写</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="state.rule === 'sequence'" label="前缀">
        <el-input v-model="state.prefix" placeholder="留空使用 file_" clearable />
      </el-form-item>
      <el-form-item v-if="state.rule === 'template'" label="命名模板">
        <el-input v-model="state.template" placeholder="如 {date}_{name}">
          <template #append>
            <el-dropdown trigger="click" @command="state.template = $event">
              <el-button>常用模板</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item v-for="item in presetTemplates" :key="item.value" :command="item.value">{{ item.label }} · {{ item.value }}</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-input>
        <details>
          <summary>查看变量说明</summary>
          <p>原名 {name}，上级目录 {folder}，序号 {index}，固定位数 {index:4}。未写 {ext} 时自动保留原扩展名。</p>
          <p>日期 {date}，时间 {time}，日期时间 {datetime}。也可分别使用 {year}、{month}、{day}、{hour}、{minute}、{second}。</p>
        </details>
      </el-form-item>
      <el-form-item v-if="['timestamp', 'template'].includes(state.rule)" label="时间来源">
        <el-radio-group v-model="state.dateSource">
          <el-radio-button value="now">本次预览时间</el-radio-button>
          <el-radio-button value="modified">文件修改时间</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="sequence" label="序号">
        <div class="number-row">
          <label>起始值 <el-input-number v-model="state.start" :min="0" :precision="0" controls-position="right" /></label>
          <label>增量 <el-input-number v-model="state.increment" :min="1" :precision="0" controls-position="right" /></label>
          <label>位数 <el-input-number v-model="state.padding" :min="1" :max="12" :precision="0" controls-position="right" /></label>
        </div>
      </el-form-item>
      <el-form-item v-else label="应用范围">
        <el-radio-group v-model="state.scope">
          <el-radio-button value="stem">仅文件名</el-radio-button>
          <el-radio-button value="extension">仅扩展名</el-radio-button>
          <el-radio-button value="name">完整名称</el-radio-button>
        </el-radio-group>
        <small v-if="state.scope !== 'stem'">更改扩展名不会转换文件格式。只处理扩展名时不含前面的点。</small>
      </el-form-item>
      <el-form-item v-if="state.rule === 'case'" label="文本格式">
        <el-radio-group v-model="state.textCase">
          <el-radio-button value="lower">全部小写</el-radio-button>
          <el-radio-button value="upper">全部大写</el-radio-button>
          <el-radio-button value="title">单词首字母大写</el-radio-button>
          <el-radio-button value="sentence">首字母大写</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <template v-if="replace">
        <el-form-item v-if="state.rule === 'regex'" label="正则表达式">
          <el-input v-model="state.pattern" placeholder="如 \s+ 匹配空格" />
          <div class="examples">
            <el-button v-for="example in regexExamples" :key="example.label" link type="primary" @click="Object.assign(state, { pattern: example.pattern, replace: example.replace })">{{ example.label }}</el-button>
          </div>
        </el-form-item>
        <el-form-item v-else label="查找文本">
          <el-input v-model="state.search" placeholder="要替换的文字" clearable />
        </el-form-item>
        <el-form-item label="替换为">
          <el-input v-model="state.replace" placeholder="留空删除匹配内容" clearable />
          <small v-if="state.rule === 'regex'">使用 Python 正则语法，\1 引用第一个捕获组。</small>
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="state.caseSensitive">区分大小写</el-checkbox>
          <el-checkbox v-model="state.replaceAll">替换所有匹配</el-checkbox>
        </el-form-item>
      </template>
      <el-form-item>
        <el-button type="primary" plain :disabled="invalidRule || !state.directory" @click="execute(true)">预览结果</el-button>
        <el-button type="primary" :disabled="!canExecute" @click="execute(false)">执行改名{{ previewing ? '（' + selected.size + '）' : '' }}</el-button>
        <el-button v-if="recent" type="warning" plain @click="undo()">撤销上次改名</el-button>
        <HistoryPicker kind="rename" :directory="state.directory" :disabled="busy" @choose="undo" />
      </el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <FileReview v-model:selected="selected" :rows="rows" :disabled="busy" :previewing="previewing" :skipped-links="result?.skippedLinks" :skipped-internal="result?.skippedInternal" target-label="新文件名" />
  </section>
</template>

<style scoped>
.number-row,
.examples {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 16px;
}
.number-row label {
  white-space: nowrap;
}
.number-row :deep(.el-input-number) {
  width: 100px;
}
.examples {
  margin-top: 6px;
}
.examples :deep(.el-button) {
  margin: 0;
}
.rename-panel small,
.rename-panel details {
  width: 100%;
  margin-top: 6px;
  color: var(--ppx-text-muted);
  line-height: 1.65;
  font-size: 12px;
}
.rename-panel summary {
  cursor: pointer;
}
</style>
