<script setup>
import { useTextOperation } from '@/utils/textTransforms'
import { useDraft } from '@/utils/workspace'
import TextWorkspace from './TextWorkspace.vue'

const state = useDraft('text/parts/TransformPanel/state', { mode: 'upper', input: '', perLine: false })
const modes = {
  upper: '全部大写',
  lower: '全部小写',
  swap: '反转大小写',
  title: '单词首字母大写',
  sentence: '句首大写',
  camel: '小驼峰 · camelCase',
  pascal: '大驼峰 · PascalCase',
  snake: '下划线 · snake_case',
  kebab: '短横线 · kebab-case',
  constant: '常量名 · CONSTANT_CASE'
}
const { execute, loading, result, error } = useTextOperation('text_case_transform', () => ({
  mode: state.mode,
  content: state.input,
  perLine: state.perLine
}))
</script>

<template>
  <section class="panel">
    <header>
      <h4>大小写和命名转换</h4>
      <p>命名转换保留中文，识别 HTTPServer 等连续大写缩写。处理多行字段名时可选择逐行转换。</p>
    </header>
    <el-form :model="state" label-width="88px">
      <el-form-item label="转换方式">
        <div class="field-row">
          <el-select v-model="state.mode" style="width: 240px">
            <el-option v-for="(label, key) in modes" :key="key" :label="label" :value="key" />
          </el-select>
          <el-checkbox v-model="state.perLine">逐行转换，保留换行</el-checkbox>
        </div>
      </el-form-item>
    </el-form>
    <TextWorkspace v-model="state.input" action="转换" :loading="loading" :error="error" :output="result?.result ?? null" :disabled="!state.input" @run="execute" />
  </section>
</template>
