<script setup>
import { computed } from 'vue'
import { incomingRouteId } from '@/utils/workspace'
import { useOcrPdfAccess } from './useOcrSession'

const props = defineProps({
  form: { type: Object, required: true },
  route: { type: String, required: true },
  filePath: { type: String, default: '' },
  busy: Boolean,
  dirty: Boolean
})
defineEmits(['select', 'remove', 'discard'])
const { password } = useOcrPdfAccess()
const isTable = computed(() => props.route === 'document/table')
const isPdf = computed(() => props.route === 'pdf/ocr' || /\.pdf$/i.test(props.filePath))
const label = computed(() => (isTable.value ? '图片或 PDF' : isPdf.value ? 'PDF' : '图片'))
const setPath = (raw) => {
  const path = raw.trim()
  if (path !== props.filePath) props.form.file = path ? { path, filename: path.split(/[\\/]/).pop() } : null
}
const percent = computed({
  get: () => Math.round(props.form.confidenceThreshold * 10000) / 100,
  set: (number) => {
    props.form.confidenceThreshold = (number ?? 80) / 100
  }
})
</script>

<template>
  <div class="source-row">
    <el-button :disabled="busy" @click="$emit('select')">{{ incomingRouteId === route ? '接收上一步的文件' : '选择' + label }}</el-button>
    <el-input v-if="isTable" :model-value="filePath" :disabled="busy || dirty" placeholder="也可填写本机图片或 PDF 路径" aria-label="表格源文件" @change="setPath" />
    <span v-else-if="filePath">{{ filePath }}</span>
    <span v-else>仅在本机识别，首次使用需要加载模型。</span>
    <el-button v-if="filePath" text type="danger" :disabled="busy" @click="$emit('remove')">移除</el-button>
  </div>
  <p class="language-note">默认本机模型支持简繁中文、英文等多种语言，无需指定语种。自定义模型的识别范围取决于本机配置。置信度只影响核对提醒。</p>
  <el-alert v-if="dirty" type="warning" :closable="false">校对内容仅在本次使用中保留。退出软件或更改识别参数前，请先导出。<el-button text :disabled="busy" @click="$emit('discard')">放弃修改</el-button></el-alert>
  <el-form label-position="top" :disabled="busy" class="ocr-settings">
    <el-form-item v-if="isPdf && filePath" label="PDF 密码（选填）" class="wide">
      <el-input v-model="password" type="password" show-password clearable autocomplete="off" placeholder="填写打开密码，限制复制时请填写所有者密码" />
      <p>更换文件会清空密码，密码不会保存到历史记录或预设。{{ isTable ? '导出的 Excel、CSV 和 JSON 文件均不加密。' : '可搜索副本沿用原 PDF 的加密设置，TXT 文件不加密。' }}</p>
    </el-form-item>
    <el-form-item v-if="isPdf" label="识别页码">
      <el-input v-model="form.pageSpec" :disabled="dirty" clearable placeholder="留空识别全部，例如 1-3,5" />
    </el-form-item>
    <el-form-item v-if="isPdf" label="扫描清晰度（DPI）">
      <el-input-number v-model="form.dpi" :disabled="dirty" :min="120" :max="400" :step="10" :precision="0" />
    </el-form-item>
    <el-form-item label="方向校正">
      <div class="setting-line">
        <el-select v-if="!form.autoRotate" v-model="form.rotation" :disabled="dirty" aria-label="逆时针校正角度" style="width: 120px">
          <el-option v-for="angle in [0, 90, 180, 270]" :key="angle" :value="angle" :label="angle ? '逆时针 ' + angle + '°' : '原方向'" />
        </el-select>
        <el-checkbox v-model="form.autoRotate" :disabled="dirty">自动比较四个方向</el-checkbox>
      </div>
    </el-form-item>
    <el-form-item :label="isTable ? '提示置信度低于此值的单元格' : '提示置信度低于此值的文字行'"> <el-input-number v-model="percent" :min="0" :max="100" :step="5" :precision="2" />&nbsp;% </el-form-item>
    <el-form-item v-if="isTable" label="列对齐容差（像素，0 为自动）">
      <el-input-number v-model="form.columnTolerance" :disabled="dirty" :min="0" :max="500" />
    </el-form-item>
    <el-form-item v-if="route === 'pdf/ocr'" class="wide">
      <el-checkbox v-model="form.reuseTextLayer" :disabled="dirty">已含文字的页面直接提取文字，跳过该页 OCR</el-checkbox>
      <p>适用于扫描页和电子页面混合的文档。若同一页仅有页码或水印能选中，建议关闭此选项并核对识别结果。</p>
      <p v-if="!form.reuseTextLayer && form.outputMode !== 'text'">原页已有的文字会保留。对同一段文字再写入识别结果后，复制或搜索时可能出现重复内容。</p>
    </el-form-item>
  </el-form>
</template>

<style scoped>
.source-row,
.setting-line {
  display: flex;
  gap: 8px 12px;
  align-items: center;
  flex-wrap: wrap;
}
.source-row {
  margin: 14px 0;
}
.source-row span,
.source-row .el-input {
  flex: 1 1 180px;
  overflow-wrap: anywhere;
  font-size: 13px;
  color: var(--ppx-text-secondary);
}
.ocr-settings {
  margin-top: 16px;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));
  column-gap: 20px;
}
.wide {
  grid-column: 1 / -1;
}
.language-note,
.wide p {
  flex-basis: 100%;
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
  margin: 0;
}
.wide .el-checkbox {
  min-height: 32px;
  height: auto;
  white-space: normal;
}
</style>
