<script setup>
import { computed } from 'vue'
import PdfPagePicker from '../../shared/PdfPagePicker.vue'
import { extractionPages } from './usePdfOperation'

const props = defineProps({ form: { type: Object, required: true }, disabled: Boolean })
const emit = defineEmits(['apply'])
const mode = computed({
  get: () => extractionPages(props.form).pageMode,
  set: (value) => {
    props.form.pageMode = value
  }
})
</script>

<template>
  <el-form-item label="选择页面">
    <el-radio-group v-model="mode">
      <el-radio-button label="all">全部</el-radio-button>
      <el-radio-button label="range">区间</el-radio-button>
      <el-radio-button label="custom">指定页码</el-radio-button>
      <el-radio-button label="odd">奇数页</el-radio-button>
      <el-radio-button label="even">偶数页</el-radio-button>
    </el-radio-group>
  </el-form-item>
  <el-form-item v-if="mode === 'range'" label="起止页">
    <div class="field-row pdf-range">
      <el-input-number v-model="form.startPage" :min="1" :precision="0" aria-label="开始页" />
      <span>至</span>
      <el-input-number v-model="form.endPage" :min="1" :precision="0" aria-label="结束页" />
    </div>
  </el-form-item>
  <el-form-item v-if="mode === 'custom'" label="页码列表">
    <div class="field-row pdf-range">
      <el-input v-model="form.pageSpec" placeholder="例如 1-3,5,8" clearable />
      <PdfPagePicker v-if="form.file?.path" :file-path="form.file.path" :password="form.password" :page-spec="form.pageSpec" :disabled="disabled" @apply="emit('apply', $event)" />
    </div>
  </el-form-item>
</template>
