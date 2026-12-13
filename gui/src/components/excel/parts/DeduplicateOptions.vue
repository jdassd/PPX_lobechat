<script setup>
defineProps({
  rules: { type: Object, required: true },
  fields: { type: Array, required: true }
})
</script>

<template>
  <el-form-item label="去重字段">
    <div class="field-row">
      <el-select v-model="rules.deduplicateColumns" multiple filterable clearable collapse-tags collapse-tags-tooltip :max-collapse-tags="3" placeholder="留空不去重">
        <el-option v-for="field in fields" :key="field" :value="field" :label="field" />
      </el-select>
      <el-button text :disabled="!fields.length" @click="rules.deduplicateColumns = [...fields]">全选字段</el-button>
    </div>
  </el-form-item>
  <el-form-item v-if="rules.deduplicateColumns.length" label="重复行处理">
    <div>
      <el-radio-group v-model="rules.deduplicateKeep" size="small">
        <el-radio-button value="first">保留首行</el-radio-button>
        <el-radio-button value="last">保留末行</el-radio-button>
      </el-radio-group>
      <div class="field-row">
        <el-checkbox v-model="rules.deduplicateIgnoreCase">忽略大小写</el-checkbox>
        <el-checkbox v-model="rules.deduplicateIgnoreBlank">保留去重字段含空值的行</el-checkbox>
      </div>
      <p>按文件与原始行顺序判断，先清理空格再去重，最后排序。数字和文本分开判断。</p>
    </div>
  </el-form-item>
</template>

<style scoped>
.field-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  width: 100%;
}
.el-select {
  flex: 1 1 180px;
  min-width: 0;
}
p {
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
}
</style>
