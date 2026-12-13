<script setup>
import { inject } from 'vue'

const props = defineProps({
  form: { type: Object, required: true },
  nameLabel: { type: String, default: '' },
  nameHint: { type: String, default: '留空使用原文件名' },
  directoryHint: { type: String, default: '留空使用源文件所在目录' }
})
const { pickDir } = inject('pdfApi')
const selectDir = async () => {
  const directory = await pickDir(props.form.outputDir || '')
  if (directory) props.form.outputDir = directory
}
</script>

<template>
  <el-form-item label="输出目录">
    <div class="field-row pdf-directory">
      <el-input v-model="form.outputDir" :placeholder="directoryHint" :title="form.outputDir" readonly />
      <el-button @click="selectDir">选择目录</el-button>
      <el-button v-if="form.outputDir" text title="使用默认输出目录" @click="form.outputDir = ''">重置</el-button>
    </div>
  </el-form-item>
  <el-form-item v-if="nameLabel" :label="nameLabel">
    <el-input v-model="form.outputName" :placeholder="nameHint" clearable />
  </el-form-item>
</template>

<style scoped>
.pdf-directory {
  display: flex;
  width: 100%;
  min-width: 0;
  gap: 8px;
}
.pdf-directory > .el-input {
  min-width: 0;
  flex: 1 1 120px;
}
.pdf-directory > .el-button {
  margin-left: 0;
}
@media (max-width: 680px) {
  .pdf-directory {
    flex-wrap: wrap;
  }
}
</style>
