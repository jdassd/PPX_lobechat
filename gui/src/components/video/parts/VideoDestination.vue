<script setup>
import { computed } from 'vue'
import { ElMessage } from 'element-plus'

import { callApiRaw } from '@/utils/pyapi'
import { videoPath } from '../videoMedia'

const props = defineProps({
  form: { type: Object, required: true },
  folder: { type: String, required: true },
  extension: { type: String, required: true }
})

const automaticName = computed(() => {
  const name = videoPath(props.form.file || props.form.files?.[0])
    .split(/[\\/]/)
    .pop()
  return name ? name.replace(/\.[^.]+$/, '') + '_' + props.folder : '自动命名'
})

async function choose() {
  try {
    const path = await callApiRaw('system_pySelectDirDialog', props.form.outputDir)
    if (path) props.form.outputDir = path
  } catch (error) {
    ElMessage.error(error.message || '选择目录失败')
  }
}
</script>

<template>
  <el-form-item label="输出目录">
    <div class="field-row">
      <el-input :model-value="form.outputDir" :placeholder="'源文件旁的 ' + folder + ' 文件夹'" readonly />
      <el-button @click="choose">选择目录</el-button>
      <el-button v-if="form.outputDir" text @click="form.outputDir = ''">恢复默认</el-button>
    </div>
  </el-form-item>
  <el-form-item label="文件名">
    <el-input v-model="form.outputName" clearable :placeholder="automaticName">
      <template #append>.{{ extension }}</template>
    </el-input>
    <small>遇到同名文件会自动添加编号，保留原文件。</small>
  </el-form-item>
</template>

<style scoped>
small {
  color: var(--ppx-text-muted);
  line-height: 1.6;
  margin-top: 6px;
}
</style>
