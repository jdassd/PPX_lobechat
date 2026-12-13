<script setup>
import { computed, inject, watch } from 'vue'
import SourceConversion from '@/components/shared/SourceConversion.vue'
import { currentIncomingAssets, incomingRouteId } from '@/utils/workspace'
import { singlePdf } from './usePdfOperation'

const props = defineProps({
  form: { type: Object, required: true },
  route: { type: String, required: true }
})
const { pickPdf } = inject('pdfApi')
const hasIncoming = computed(() => incomingRouteId.value === props.route && currentIncomingAssets.value.length === 1)
watch(
  () => props.form.file?.path,
  () => {
    props.form.password = ''
  },
  { flush: 'sync' }
)

const choose = async () => {
  const file = await singlePdf(pickPdf, props.route)
  if (file) {
    props.form.file = file
    props.form.password = ''
  }
}
</script>

<template>
  <el-form-item label="源 PDF">
    <div class="field-row pdf-picker">
      <el-button :type="hasIncoming ? 'primary' : 'default'" @click="choose">{{ hasIncoming ? '使用上一步结果' : '选择 PDF' }}</el-button>
      <span v-if="form.file" class="file-chip" :title="form.file.path">{{ form.file.filename }}</span>
      <el-tag v-else type="info" effect="plain">尚未选择</el-tag>
      <SourceConversion v-if="form.file" :files="[form.file]" />
    </div>
  </el-form-item>
  <el-form-item label="PDF 密码">
    <el-input v-model="form.password" type="password" show-password autocomplete="new-password" placeholder="按需填写打开密码或权限密码，切换文件后清空" />
    <span v-if="form.password && ['pdf/split', 'pdf/cut', 'pdf/images', 'pdf/text'].includes(route)" class="pdf-note">导出的文件不继承源 PDF 的密码。</span>
  </el-form-item>
</template>

<style scoped>
.pdf-picker {
  min-width: 0;
  flex-wrap: wrap;
}
.file-chip {
  max-width: 100%;
  text-overflow: ellipsis;
  overflow: hidden;
}
</style>
