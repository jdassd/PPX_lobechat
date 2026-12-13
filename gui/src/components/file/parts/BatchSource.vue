<script setup>
defineProps({
  directory: { type: String, default: '' },
  recursive: Boolean,
  keyword: { type: String, default: '' },
  extensions: { type: [String, Array], default: '' }
})
const emit = defineEmits(['choose', 'update:recursive', 'update:keyword', 'update:extensions'])
</script>

<template>
  <el-form-item label="源目录">
    <div class="source-row">
      <el-input :model-value="directory" placeholder="选择要处理的目录" :title="directory" readonly />
      <el-button @click="emit('choose')">选择目录</el-button>
      <el-checkbox :model-value="recursive" @change="emit('update:recursive', $event)">包含子目录</el-checkbox>
    </div>
  </el-form-item>
  <el-form-item label="筛选文件">
    <div class="source-row">
      <el-input :model-value="keyword" placeholder="文件名包含，留空不限" aria-label="文件名包含" clearable @update:model-value="emit('update:keyword', $event)" />
      <el-input :model-value="Array.isArray(extensions) ? extensions.join(',') : extensions" placeholder="扩展名，如 pdf,docx" aria-label="扩展名" clearable @update:model-value="emit('update:extensions', $event)" />
    </div>
  </el-form-item>
</template>

<style scoped>
.source-row {
  display: flex;
  gap: 8px 12px;
  width: 100%;
  min-width: 0;
  align-items: center;
  flex-wrap: wrap;
}
.source-row > .el-input {
  flex: 1 1 175px;
  min-width: 120px;
}
</style>
